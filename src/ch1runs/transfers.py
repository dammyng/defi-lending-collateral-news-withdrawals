"""Chunk 6: where withdrawn funds go (R12's transfers), from Google's public BigQuery dataset.

The design's R12 holds the transfers of lent assets out of withdrawers' wallets within an hour of a withdrawal,
for the secondary outcome "where withdrawn funds go within an hour (another lending venue, an exchange, or
held)"; the decision of 24 October 2026 adds one more hop, so that an exchange's deposit address can be told by
its forwarding what it receives to the exchange's own wallets. Which destinations are lending venues or
exchanges is decided later (D6, chunk 9); R12 records the transfers.

The withdrawals are the ledger's (D1, channel `withdrawal`), so that a withdrawal routed through a gateway or a
router belongs to the wallet whose balance fell. Each is timed by its block (R13). Three kinds of window are
searched, each for one token, out of one address, after one log:

* owner: the withdrawal's token out of the owner's wallet, after the withdrawal's log and within an hour of
  its block's time (both ends included). An owner's windows for one token that overlap are searched as one
  (`merged`), and their transfers given back to each withdrawal whose own hour holds them;
* receiver: when the withdrawn funds were paid to another address (Withdraw's `to`: a gateway, a router,
  another wallet), the token out of that address later in the same transaction, which shows where a router
  sent them;
* forward (the second hop): the token out of an address that received withdrawn funds (from an owner window,
  a receiver window, or paid to it directly) within 24 hours of receiving them. An address is searched after
  its first two receipts of the month, and not at all when funds of more than five owners reached it that
  month: such an address is a hub (a router, a pool, an exchange's own wallet), not a deposit address, which
  serves one customer.

Each window returns its first transfers only: 100 for each withdrawal of an owner window (at most 20,000 for
a merged one), 100 for a receiver window, 10 for a forward window. One more is asked for, so that a window cut
short is marked (`capped`) rather than mistaken for a complete one.

Queries. Google's `token_transfers` is partitioned by month on `block_timestamp` and not clustered, so a query
pays for every column it reads over every month it touches, whatever it keeps. Each month is scanned twice,
once for the owner and receiver windows (hop 1), once for the forward windows (hop 2), which depend on what
hop 1 found; each scan reads eight columns (the transaction hash, the widest, is not read: a transfer is
identified by its block and log index). The windows are passed as query parameters (a few MB for the busiest
months). bq.py's guards apply: every query is dry-run first (free), a command stops above its budget, and
each job is capped at its estimate plus 10%. A month's answers are stored as returned, in
source/bigquery_transfers/hop=1|2/month=…/, with the hash of the windows they answer; the R12 tables are built
from them, and rebuilt free when only the rules change.

Months. R12 covers the withdrawals from `state_start` (the pilot window's start) to the extraction's end. A
window that runs into the next month is searched in both months' scans (each scans its own month only), and
its transfers are filed under the month in which they happened. A window that runs past the extraction's end
is searched up to it (`beyond_extraction`). A month's forward windows need the previous month's hop-1 answer,
for the receipts of its last day.

Not followed: ether. A withdrawal of WETH paid out as ether (Aave's WETH gateways, Compound's bulker) leaves no
token transfer; ether moves are in BigQuery's `traces` and `transactions`, which R12 does not read. Its
receiver window is empty, and the receiver names the gateway.
"""

from __future__ import annotations

import bisect
import datetime as dt
import json
import logging
import os
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.bq import GIB, Budget, Job, gib
from ch1runs.ledger import D1
from ch1runs.logs import month_block_range
from ch1runs.storage import sha256_text
from ch1runs.tx_meta import R13
from ch1runs.util import ZERO_ADDRESS, iso, iter_months, midnight_utc, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.transfers")

SOURCE = "source/bigquery_transfers"
R12_WINDOWS = "raw/R12_withdrawal_windows"
R12_TRANSFERS = "raw/R12_withdrawal_transfers"
R12_FORWARD_WINDOWS = "raw/R12_forward_windows"
R12_FORWARDS = "raw/R12_forward_transfers"
TABLES = (R12_WINDOWS, R12_TRANSFERS, R12_FORWARD_WINDOWS, R12_FORWARDS)
JOB_FILE = "job.json"   # beside a month's answer: a job that ran but whose rows were not stored yet
RULES = 1               # raise when the way R12 is built from the stored answers changes: every month is rebuilt

HOUR, DAY = 3600, 86_400
CAP = 100               # transfers returned for each withdrawal of an owner window, and for a receiver window
CAP_MERGED = 20_000     # at most, for a merged owner window
CAP_FORWARD = 10        # for a forward window
FIRST_RECEIPTS = 2      # forward windows of an address and token in a month: after its first receipts
MAX_OWNERS = 5          # an address reached by more owners' funds in a month is a hub, not searched
CHUNK = 1000            # windows per query parameter string
PARAM_LIMIT = 9_000_000  # bytes of query parameters (BigQuery refuses a request above 10 MB)

TABLE = "token_transfers"
REQUIRED = ("block_timestamp", "block_number", "transaction_index", "address", "from_address", "to_address",
            "quantity")
EXACT_TYPES = {"STRING", "NUMERIC", "BIGNUMERIC", "BIGDECIMAL", "INTEGER", "INT64"}
DEC = pa.decimal128(38, 0)
_TS = pa.timestamp("s", tz="UTC")

SQL = """\
-- ch1runs, R12: transfers of tokens out of given wallets within given windows, in blocks @first_block to
-- @last_block ([@start, @stop)). token_transfers is filtered on its partition column (block_timestamp, by
-- month), so that only this month is scanned, and it is read once. A window, in @windows as
-- "id|wallet|token|block|log|stop|tx|cap" (indexes into @wallets and @tokens; the block as an offset from
-- @first_block; the stop in seconds from @start), asks for the token's transfers out of the wallet after the log
-- (block, log index; exclusive) and at or before the stop (inclusive), within one transaction when tx >= 0. Its
-- first cap + 1 transfers are returned in order (n), so that a window cut short shows. Amounts are text.
WITH windows AS (
  SELECT CAST(f[OFFSET(0)] AS INT64) AS window_id,
         @wallets[OFFSET(CAST(f[OFFSET(1)] AS INT64))] AS wallet,
         @tokens[OFFSET(CAST(f[OFFSET(2)] AS INT64))] AS token,
         @first_block + CAST(f[OFFSET(3)] AS INT64) AS start_block,
         CAST(f[OFFSET(4)] AS INT64) AS start_log,
         TIMESTAMP_SECONDS(UNIX_SECONDS(@start) + CAST(f[OFFSET(5)] AS INT64)) AS stop_time,
         CAST(f[OFFSET(6)] AS INT64) AS tx,
         CAST(f[OFFSET(7)] AS INT64) AS cap
  FROM (SELECT SPLIT(w, '|') AS f FROM UNNEST(@windows) AS chunk, UNNEST(SPLIT(chunk, ';')) AS w)
),
month_transfers AS (
  SELECT block_number, block_timestamp, transaction_index, {log_index} AS log_index, address AS token,
         from_address, to_address, CAST(quantity AS STRING) AS quantity
  FROM `{dataset}.token_transfers`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
    AND address IN UNNEST(@tokens)
    AND from_address IN UNNEST(@wallets){removed}
)
SELECT w.window_id,
       ROW_NUMBER() OVER (PARTITION BY w.window_id ORDER BY t.block_number, t.log_index) AS n,
       t.block_number, t.block_timestamp, t.transaction_index, t.log_index, t.token, t.from_address,
       t.to_address, t.quantity
FROM month_transfers AS t
JOIN windows AS w
  ON t.from_address = w.wallet AND t.token = w.token
WHERE (t.block_number > w.start_block OR (t.block_number = w.start_block AND t.log_index > w.start_log))
  AND t.block_timestamp <= w.stop_time
  AND (w.tx < 0 OR (t.block_number = w.start_block AND t.transaction_index = w.tx))
QUALIFY n <= w.cap + 1
ORDER BY w.window_id, n
"""

ANSWER_SCHEMA = pa.schema([
    ("window_id", pa.int64()), ("n", pa.int64()), ("block_number", pa.int64()),
    ("block_timestamp", pa.timestamp("us", tz="UTC")), ("transaction_index", pa.int64()), ("log_index", pa.int64()),
    ("token", pa.string()), ("from_address", pa.string()), ("to_address", pa.string()), ("quantity", pa.string()),
])

WINDOWS_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("part", pa.int16(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("receiver", pa.string()),
    pa.field("routed_via", pa.string()),
    pa.field("token", pa.string(), nullable=False),
    pa.field("withdrawal_time", _TS, nullable=False),
    pa.field("time_exact", pa.bool_(), nullable=False),
    pa.field("window_end", _TS, nullable=False),
    pa.field("searched_from", _TS, nullable=False),
    pa.field("searched_to", _TS, nullable=False),
    pa.field("owner_transfers", pa.int32(), nullable=False),
    pa.field("owner_capped", pa.bool_(), nullable=False),
    pa.field("receiver_transfers", pa.int32()),
    pa.field("receiver_capped", pa.bool_()),
    pa.field("beyond_extraction", pa.bool_(), nullable=False),
])
TRANSFERS_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("withdrawal_block", pa.int64(), nullable=False),
    pa.field("withdrawal_transaction_hash", pa.string(), nullable=False),
    pa.field("withdrawal_log_index", pa.int32(), nullable=False),
    pa.field("withdrawal_part", pa.int16(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("kind", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_timestamp", _TS, nullable=False),
    pa.field("transaction_index", pa.int32(), nullable=False),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("from_address", pa.string(), nullable=False),
    pa.field("to_address", pa.string(), nullable=False),
    pa.field("amount", DEC),
    pa.field("seconds_after", pa.int32()),
])
FORWARD_WINDOWS_SCHEMA = pa.schema([
    pa.field("candidate", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("receipt_block", pa.int64(), nullable=False),
    pa.field("receipt_log_index", pa.int32(), nullable=False),
    pa.field("receipt_time", _TS, nullable=False),
    pa.field("receipt_kind", pa.string(), nullable=False),
    pa.field("receipt_from", pa.string()),
    pa.field("owners", pa.list_(pa.string()), nullable=False),
    pa.field("carried", pa.bool_(), nullable=False),
    pa.field("searched", pa.bool_(), nullable=False),
    pa.field("reason", pa.string(), nullable=False),
    pa.field("window_end", _TS, nullable=False),
    pa.field("forwards", pa.int32()),
    pa.field("capped", pa.bool_()),
    pa.field("beyond_extraction", pa.bool_(), nullable=False),
])
FORWARDS_SCHEMA = pa.schema([
    pa.field("candidate", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("receipt_block", pa.int64(), nullable=False),
    pa.field("receipt_log_index", pa.int32(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_timestamp", _TS, nullable=False),
    pa.field("transaction_index", pa.int32(), nullable=False),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("to_address", pa.string(), nullable=False),
    pa.field("amount", DEC),
    pa.field("seconds_after", pa.int32(), nullable=False),
])


def query_sql(dataset: str, columns: dict[str, Any]) -> str:
    """The query, for the dataset and the names `token_transfers` uses (see `table_columns`)."""
    removed = "\n    AND removed IS NOT TRUE" if columns.get("removed") else ""
    return (SQL.replace("{dataset}", dataset).replace("{log_index}", columns["log_index"])
            .replace("{removed}", removed))


def table_columns(runner, dataset: str) -> dict[str, Any]:
    """The names of the columns the query reads, from the table's metadata (free); stops if one is missing, or
    if amounts are of a type that rounds. The log index is `log_index` or, as Google names it in this table,
    `event_index`; a `removed` flag (logs undone by a reorganisation), if present, is filtered on."""
    info = runner.describe(f"{dataset}.{TABLE}")
    types = {c["name"]: str(c["type"]).upper() for c in info["columns"]}
    index = next((c for c in ("log_index", "event_index") if c in types), None)
    missing = [c for c in REQUIRED if c not in types] + ([] if index else ["log_index (or event_index)"])
    if missing:
        raise SystemExit(f"{dataset}.{TABLE} lacks {', '.join(missing)}: R12's query cannot run on it")
    if types["quantity"] not in EXACT_TYPES:
        raise SystemExit(f"{dataset}.{TABLE}: quantity is {types['quantity']}, a type that would round amounts")
    return {"log_index": index, "removed": "removed" in types}


# ---------------------------------------------------------------------------- months

def _previous(month: str) -> str:
    return (month_start(month) - dt.timedelta(days=1)).strftime("%Y-%m")


def first_month(settings) -> str:
    return settings.state_start.strftime("%Y-%m")


def transfer_months(settings, first: str | None = None, last: str | None = None) -> list[str]:
    months = iter_months(settings.state_start, settings.extraction_end)
    return [m for m in months if (not first or m >= first) and (not last or m <= last)]


@dataclass(frozen=True)
class Bounds:
    month: str
    first_block: int
    last_block: int
    lo: int      # unix seconds: the month's start (or the hour index's)
    hi: int      # the month's end (or the extraction's), exclusive


# ---------------------------------------------------------------------------- withdrawals and windows

@dataclass(frozen=True)
class Withdrawal:
    """A withdrawal of the ledger (D1): its row's key, its owner and receiver, its token, its block's time."""

    market: str
    block: int
    tx_hash: str
    tx_index: int | None
    log_index: int
    part: int
    owner: str
    receiver: str | None
    routed_via: str | None
    token: str
    ts: int
    exact: bool   # the block's time from R13; else the last second of its hour (a window too long, never too short)

    @property
    def key(self) -> tuple[int, int]:
        return self.block, self.log_index

    @property
    def stop(self) -> int:
        return self.ts + HOUR

    @property
    def paid_elsewhere(self) -> bool:
        return bool(self.receiver) and self.receiver != self.owner


@dataclass(frozen=True)
class Receipt:
    """Withdrawn funds arriving at an address: by a transfer from an owner or receiver window, or paid to it by
    the withdrawal itself (`direct`)."""

    candidate: str
    token: str
    block: int
    log_index: int
    ts: int
    kind: str
    sender: str | None
    owners: frozenset[str]

    @property
    def key(self) -> tuple[int, int]:
        return self.block, self.log_index


@dataclass(frozen=True)
class Window:
    """Transfers of `token` out of `wallet` after the log (`start_block`, `start_log`) and at or before `stop`
    (unix seconds), within transaction `tx` of `start_block` when tx >= 0; the first `cap` are kept."""

    kind: str
    wallet: str
    token: str
    start_block: int
    start_log: int
    stop: int
    tx: int
    cap: int


@dataclass
class Plan:
    """One scan: a month's windows, and what each serves (withdrawals for hop 1, a receipt for hop 2)."""

    hop: int
    bounds: Bounds
    windows: list[Window]
    members: list[Any]
    hubs: list[dict[str, Any]] = field(default_factory=list)
    carried_from: int | None = None   # hop 2: windows from this index on are the previous month's
    skipped: int = 0                  # hop 1: withdrawals paid elsewhere whose transaction index is unknown

    def tokens(self) -> list[str]:
        return sorted({w.token for w in self.windows})

    def wallets(self) -> list[str]:
        return sorted({w.wallet for w in self.windows})

    def params(self) -> dict[str, Any]:
        b = self.bounds
        tokens, wallets = self.tokens(), self.wallets()
        ti = {t: i for i, t in enumerate(tokens)}
        wi = {a: i for i, a in enumerate(wallets)}
        items = [f"{i}|{wi[w.wallet]}|{ti[w.token]}|{w.start_block - b.first_block}|{w.start_log}|{w.stop - b.lo}|"
                 f"{w.tx}|{w.cap}" for i, w in enumerate(self.windows)]
        return {"start": dt.datetime.fromtimestamp(b.lo, dt.UTC), "stop": dt.datetime.fromtimestamp(b.hi, dt.UTC),
                "first_block": b.first_block, "last_block": b.last_block, "tokens": tokens, "wallets": wallets,
                "windows": [";".join(items[k:k + CHUNK]) for k in range(0, len(items), CHUNK)]}

    def digest(self) -> str:
        return sha256_text(json.dumps(self.params(), default=str, sort_keys=True))

    def key(self, dataset: str, columns: dict[str, Any]) -> dict[str, Any]:
        """What the stored answer of this scan depends on."""
        return {"month": self.bounds.month, "hop": self.hop, "dataset": dataset, "columns": columns,
                "sql_sha256": sha256_text(query_sql(dataset, columns)), "plan_sha256": self.digest(),
                "windows": len(self.windows)}


def param_bytes(params: dict[str, Any]) -> int:
    """About the size of the parameters in BigQuery's request (JSON, with some 14 bytes around each value)."""
    n = 0
    for value in params.values():
        values = value if isinstance(value, list) else [value]
        n += sum(len(str(v)) + 14 for v in values) + 100
    return n


class Context:
    """The months' withdrawals, plans and stored answers, read once each."""

    def __init__(self, settings, store, hour_index, registry=None, comets=None):
        self.settings, self.store, self.hour_index = settings, store, hour_index
        self.registry, self.comets = registry, comets
        self.first = first_month(settings)
        self.scope_start = max(to_unix(midnight_utc(settings.state_start)), hour_index.first_unix)
        self.scope_stop = min(to_unix(midnight_utc(settings.extraction_end + dt.timedelta(days=1))),
                              hour_index.last_unix)
        self._withdrawals: dict[str, list[Withdrawal]] = {}
        self._plans: dict[tuple[int, str], Plan] = {}
        self._rows: dict[tuple[int, str], dict[int, list[dict[str, Any]]]] = {}
        self._excluded: dict[str, frozenset[str]] = {}

    @property
    def dataset(self) -> str:
        return self.settings.bigquery.dataset

    def markets(self) -> list[str]:
        return [*self.settings.markets, *self.settings.comets]

    def bounds(self, month: str) -> Bounds:
        lo = max(to_unix(month_start(month)), self.scope_start)
        hi = min(to_unix(next_month_start(month)), self.scope_stop)
        rng = month_block_range(self.hour_index, month, lo, hi)
        if rng is None:
            raise SystemExit(f"{month} lies outside the hour index ({iso(self.hour_index.first_unix)} to "
                             f"{iso(self.hour_index.last_unix)}): run `ch1runs hours` first")
        return Bounds(month, rng[0], rng[1], lo, hi)

    # ------------------------------------------------------------------ inputs
    def input_paths(self, month: str) -> list[Path]:
        paths = [self.store.partition(D1, market=m, month=month) for m in self.markets()]
        paths.append(self.store.partition(R13, month=month))
        return [p for p in paths if p.is_file()]

    def inputs_digest(self, months: Iterable[str]) -> str:
        return sha256_text(";".join(f"{self.store.relative(p)}:{self.store.manifest(p).get('sha256')}"
                                    for m in months for p in self.input_paths(m)))

    def withdrawals(self, month: str) -> list[Withdrawal]:
        """The month's withdrawals in R12's scope, timed by R13, in the order of the chain."""
        if month < self.first:
            return []
        if month in self._withdrawals:
            return self._withdrawals[month]
        times: dict[str, tuple[int, int]] = {}
        r13 = self.store.partition(R13, month=month)
        if r13.is_file():
            t = self.store.read(r13, columns=["transaction_hash", "block_timestamp", "transaction_index"])
            for h, ts, i in zip(*(t.column(c).to_pylist() for c in t.column_names), strict=True):
                times[h] = (int(ts.timestamp()), i)
        columns = ["block_number", "hour_utc", "transaction_hash", "transaction_index", "log_index", "part", "reserve",
                   "owner", "channel", "counterparty", "routed_via"]
        out: list[Withdrawal] = []
        missing = 0
        for market in self.markets():
            path = self.store.partition(D1, market=market, month=month)
            if not path.is_file():
                continue
            t = self.store.read(path, columns=columns)
            t = t.filter(pc.equal(t["channel"], "withdrawal"))
            for r in t.to_pylist():
                timed = times.get(r["transaction_hash"])
                if timed is None:
                    missing += 1
                    ts, exact = int(r["hour_utc"].timestamp()) + HOUR - 1, False
                else:
                    ts, exact = timed[0], True
                if not self.scope_start <= ts < self.scope_stop:
                    continue
                tx_index = r["transaction_index"] if r["transaction_index"] is not None else (timed or (0, None))[1]
                out.append(Withdrawal(market, r["block_number"], r["transaction_hash"], tx_index, r["log_index"],
                                      r["part"], r["owner"], r["counterparty"], r["routed_via"], r["reserve"], ts,
                                      exact))
        if missing:
            log.warning("R12 %s: %d withdrawals' transactions are not in R13; their windows are timed from the end of "
                        "their block's hour (`time_exact` false)", month, missing)
        out.sort(key=lambda w: (w.block, w.log_index, w.part, w.market))
        self._withdrawals[month] = out
        return out

    def excluded(self, month: str) -> frozenset[str]:
        """Addresses never searched for forwards: the study's lending contracts (their outflows are other users'
        withdrawals and borrows) and the zero address."""
        if month in self._excluded:
            return self._excluded[month]
        last = self.bounds(month).last_block
        out = {ZERO_ADDRESS}
        if self.registry is not None:
            for market in self.registry.markets():
                out.update(a.lower() for a in self.registry.addresses_for(market, up_to_block=last))
        if self.comets is not None:
            for market in self.comets.markets():
                row = self.comets.market(market)
                if row is not None:
                    out.update(str(row[k]).lower() for k in ("comet", "configurator") if row.get(k))
        self._excluded[month] = frozenset(out)
        return self._excluded[month]

    # ------------------------------------------------------------------ plans
    def plan(self, hop: int, month: str) -> Plan:
        key = (hop, month)
        if key not in self._plans:
            self._plans[key] = self._plan1(month) if hop == 1 else self._plan2(month)
        return self._plans[key]

    def _plan1(self, month: str) -> Plan:
        b = self.bounds(month)
        current = [w for w in self.withdrawals(month) if b.lo <= w.ts < b.hi]
        earlier = [w for w in self.withdrawals(_previous(month)) if w.stop >= b.lo]
        windows: list[Window] = []
        members: list[Any] = []
        by_owner: dict[tuple[str, str], list[Withdrawal]] = defaultdict(list)
        for w in earlier + current:
            by_owner[(w.owner, w.token)].append(w)
        for (owner, token), group in sorted(by_owner.items()):
            group.sort(key=lambda w: (w.key, w.part, w.market))
            run, stop = [group[0]], group[0].stop
            for w in group[1:]:
                if w.ts <= stop:
                    run.append(w)
                    stop = max(stop, w.stop)
                    continue
                windows.append(Window("owner", owner, token, run[0].block, run[0].log_index, stop, -1,
                                      min(CAP * len(run), CAP_MERGED)))
                members.append(tuple(run))
                run, stop = [w], w.stop
            windows.append(Window("owner", owner, token, run[0].block, run[0].log_index, stop, -1,
                                  min(CAP * len(run), CAP_MERGED)))
            members.append(tuple(run))
        by_tx: dict[tuple[int, int, str, str], list[Withdrawal]] = defaultdict(list)
        skipped = 0
        for w in current:
            if not w.paid_elsewhere:
                continue
            if w.tx_index is None:
                skipped += 1
                continue
            by_tx[(w.block, w.tx_index, w.receiver, w.token)].append(w)
        for (block, tx, receiver, token), group in sorted(by_tx.items()):
            windows.append(Window("receiver", receiver, token, block, min(w.log_index for w in group),
                                  max(w.ts for w in group), tx, CAP))
            members.append(tuple(group))
        return Plan(1, b, windows, members, skipped=skipped)

    def receipts(self, month: str) -> list[Receipt]:
        """Where the month's withdrawn funds arrived: the transfers hop 1 found, and receivers paid directly."""
        plan, rows = self.plan(1, month), self.rows(1, month)
        b = plan.bounds
        found: dict[tuple[str, str, int, int], Receipt] = {}
        for i, win in enumerate(plan.windows):
            owners = frozenset(w.owner for w in plan.members[i])
            for r in rows.get(i, []):
                if r["n"] > win.cap or (win.kind == "receiver" and r["to_address"] in owners):
                    continue
                k = (r["to_address"], win.token, r["block_number"], r["log_index"])
                had = found.get(k)
                if had is None:
                    found[k] = Receipt(r["to_address"], win.token, r["block_number"], r["log_index"],
                                       int(r["block_timestamp"].timestamp()), win.kind, r["from_address"], owners)
                else:  # the same transfer in two windows: an owner's, if one of them is
                    kind = "owner" if "owner" in (had.kind, win.kind) else had.kind
                    found[k] = Receipt(had.candidate, had.token, had.block, had.log_index, had.ts, kind, had.sender,
                                       had.owners | owners)
        for w in self.withdrawals(month):
            if b.lo <= w.ts < b.hi and w.paid_elsewhere:
                k = (w.receiver, w.token, w.block, w.log_index)
                had = found.get(k)
                owners = frozenset([w.owner]) | (had.owners if had else frozenset())
                found[k] = Receipt(w.receiver, w.token, w.block, w.log_index, w.ts, "direct", None, owners)
        return sorted(found.values(), key=lambda r: (r.candidate, r.token, r.key))

    def forward_windows(self, month: str) -> tuple[list[Window], list[Receipt], list[dict[str, Any]]]:
        """The month's own forward windows (after each address's first receipts) and its hubs."""
        excluded = self.excluded(month)
        groups: dict[tuple[str, str], list[Receipt]] = defaultdict(list)
        for rc in self.receipts(month):
            if rc.candidate not in excluded and rc.candidate != rc.token:
                groups[(rc.candidate, rc.token)].append(rc)
        windows, members, hubs = [], [], []
        for (candidate, token), group in sorted(groups.items()):
            group.sort(key=lambda r: r.key)
            owners = frozenset().union(*(r.owners for r in group))
            if len(owners) > MAX_OWNERS:
                hubs.append({"receipt": group[0], "owners": len(owners), "receipts": len(group)})
                continue
            for rc in group[:FIRST_RECEIPTS]:
                windows.append(Window("forward", candidate, token, rc.block, rc.log_index, rc.ts + DAY, -1,
                                      CAP_FORWARD))
                members.append(rc)
        return windows, members, hubs

    def _plan2(self, month: str) -> Plan:
        b = self.bounds(month)
        windows, members, hubs = self.forward_windows(month)
        carried_from = len(windows)
        prev = _previous(month)
        if prev >= self.first:
            for w, rc in zip(*self.forward_windows(prev)[:2], strict=True):
                if w.stop >= b.lo:
                    windows.append(w)
                    members.append(rc)
        return Plan(2, b, windows, members, hubs, carried_from)

    # ------------------------------------------------------------------ stored answers
    def source(self, hop: int, month: str) -> Path:
        return self.store.partition(SOURCE, hop=str(hop), month=month)

    def stored_columns(self, hop: int, month: str) -> dict[str, Any] | None:
        return self.store.manifest(self.source(hop, month)).get("params", {}).get("columns")

    def current(self, hop: int, month: str) -> bool:
        """The month's answer is stored and answers the windows the inputs give now."""
        if month < self.first:
            return True
        path = self.source(hop, month)
        columns = self.stored_columns(hop, month)
        if columns is None or not path.is_file():
            return False
        if hop == 2 and not (self.current(1, month) and self.current(1, _previous(month))):
            return False
        return self.store.is_complete(path, self.plan(hop, month).key(self.dataset, columns))

    def rows(self, hop: int, month: str) -> dict[int, list[dict[str, Any]]]:
        """The stored answer, by window, in order."""
        key = (hop, month)
        if key in self._rows:
            return self._rows[key]
        if month < self.first:
            return {}
        if not self.current(hop, month):
            raise SystemExit(f"R12 {month}: BigQuery's hop-{hop} answer is missing or answers other windows; run "
                             f"`ch1runs transfers` for {month}")
        by: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for r in self.store.read(self.source(hop, month)).to_pylist():
            by[r["window_id"]].append(r)
        for got in by.values():
            got.sort(key=lambda r: r["n"])
        self._rows[key] = dict(by)
        return self._rows[key]

    def forget(self, hop: int, month: str) -> None:
        self._rows.pop((hop, month), None)
        for k in [k for k in self._plans if k[0] == 2]:
            self._plans.pop(k)

    def trim(self, month: str) -> None:
        """Let go of the months before the previous one: a month's plans need only it and the month before."""
        keep = _previous(month)
        for cache in (self._withdrawals, self._excluded):
            for k in [k for k in cache if k < keep]:
                del cache[k]
        for cache in (self._plans, self._rows):
            for k in [k for k in cache if k[1] < keep]:
                del cache[k]


# ---------------------------------------------------------------------------- R12

def _amount(text: str | None) -> Decimal | None:
    """A transfer's amount; None for one too large for the column (38 digits), which no lent asset reaches."""
    if text is None or not text.isdigit() or len(text) > 38:
        return None
    return Decimal(text)


def _time(seconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(seconds, dt.UTC)


def _cut(win: Window, got: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """A window's transfers kept, and the first one beyond its cap (None when the window is complete)."""
    if len(got) > win.cap:
        return got[:win.cap], got[win.cap]
    return got, None


def _expected(ctx: Context, month: str) -> dict[str, Any]:
    answers = [ctx.store.manifest(ctx.source(hop, m)).get("sha256")
               for hop, m in ((1, month), (2, month), (1, _previous(month)))]
    return {"month": month, "rules": RULES, "answers_sha256": answers,
            "inputs_sha256": ctx.inputs_digest([_previous(month), month])}


def build_r12_month(ctx: Context, month: str, *, force: bool = False) -> dict[str, Any]:
    """R12's four tables for one month, from the stored answers of its two scans (see the module's notes)."""
    store = ctx.store
    paths = {t: store.partition(t, month=month) for t in TABLES}
    p1, p2 = ctx.plan(1, month), ctx.plan(2, month)
    rows1, rows2 = ctx.rows(1, month), ctx.rows(2, month)
    expect = _expected(ctx, month)
    if not force and all(store.is_complete(p, expect) for p in paths.values()):
        return {"month": month, "status": "skipped (complete)"}
    b = p1.bounds
    end = ctx.scope_stop

    # Hop 1: each window's transfers given back to the withdrawals it serves.
    found: dict[Withdrawal, dict[str, Any]] = {}
    transfers: list[dict[str, Any]] = []
    for i, win in enumerate(p1.windows):
        kept, beyond = _cut(win, rows1.get(i, []))
        keys = [(r["block_number"], r["log_index"]) for r in kept]       # in the chain's order, and so in time
        times = [int(r["block_timestamp"].timestamp()) for r in kept]
        for w in p1.members[i]:
            if win.kind == "owner":
                mine = kept[bisect.bisect_right(keys, w.key):bisect.bisect_right(times, w.stop)]
                capped = beyond is not None and int(beyond["block_timestamp"].timestamp()) <= w.stop
            else:
                mine = [r for r in kept if r["log_index"] > w.log_index]
                capped = beyond is not None
            entry = found.setdefault(w, {})
            entry[win.kind] = (len(mine), capped)
            for r in mine:
                ts = int(r["block_timestamp"].timestamp())
                transfers.append({
                    "market": w.market, "withdrawal_block": w.block, "withdrawal_transaction_hash": w.tx_hash,
                    "withdrawal_log_index": w.log_index, "withdrawal_part": w.part, "owner": w.owner,
                    "token": w.token, "kind": win.kind, "block_number": r["block_number"], "block_timestamp": _time(ts),
                    "transaction_index": r["transaction_index"], "log_index": r["log_index"],
                    "from_address": r["from_address"], "to_address": r["to_address"], "amount": _amount(r["quantity"]),
                    "seconds_after": ts - w.ts if w.exact else None})
    windows = []
    for w, entry in sorted(found.items(), key=lambda kv: (kv[0].key, kv[0].part, kv[0].market)):
        n_owner, owner_capped = entry.get("owner", (0, False))
        receiver = entry.get("receiver")
        windows.append({
            "market": w.market, "block_number": w.block, "transaction_hash": w.tx_hash, "log_index": w.log_index,
            "part": w.part, "owner": w.owner, "receiver": w.receiver, "routed_via": w.routed_via, "token": w.token,
            "withdrawal_time": _time(w.ts), "time_exact": w.exact, "window_end": _time(w.stop),
            "searched_from": _time(max(w.ts, b.lo)), "searched_to": _time(min(w.stop, b.hi - 1)),
            "owner_transfers": n_owner, "owner_capped": owner_capped,
            "receiver_transfers": receiver[0] if receiver else None,
            "receiver_capped": receiver[1] if receiver else None, "beyond_extraction": w.stop >= end})
    transfers.sort(key=lambda r: (r["withdrawal_block"], r["withdrawal_log_index"], r["withdrawal_part"],
                                  r["market"], r["kind"], r["block_number"], r["log_index"]))

    # Hop 2: forward windows, and the hubs not searched.
    fwindows, forwards = [], []
    for i, win in enumerate(p2.windows):
        rc: Receipt = p2.members[i]
        kept, beyond = _cut(win, rows2.get(i, []))
        fwindows.append(_forward_row(rc, carried=i >= (p2.carried_from or 0), searched=True, reason="searched",
                                     forwards=len(kept), capped=beyond is not None, end=end))
        for r in kept:
            ts = int(r["block_timestamp"].timestamp())
            forwards.append({
                "candidate": rc.candidate, "token": rc.token, "receipt_block": rc.block,
                "receipt_log_index": rc.log_index, "block_number": r["block_number"], "block_timestamp": _time(ts),
                "transaction_index": r["transaction_index"], "log_index": r["log_index"],
                "to_address": r["to_address"], "amount": _amount(r["quantity"]), "seconds_after": ts - rc.ts})
    for hub in p2.hubs:
        fwindows.append(_forward_row(hub["receipt"], carried=False, searched=False,
                                     reason=f"hub: funds of {hub['owners']} owners, {hub['receipts']} receipts",
                                     forwards=None, capped=None, end=end))

    stats = {
        "withdrawals": len(windows),
        "withdrawals_from_previous_month": sum(r["searched_from"] > r["withdrawal_time"] for r in windows),
        "owner_windows": sum(w.kind == "owner" for w in p1.windows),
        "receiver_windows": sum(w.kind == "receiver" for w in p1.windows),
        "receiver_windows_skipped": p1.skipped,
        "with_owner_transfer": sum(r["owner_transfers"] > 0 for r in windows),
        "owner_capped": sum(r["owner_capped"] for r in windows),
        "with_receiver_transfer": sum((r["receiver_transfers"] or 0) > 0 for r in windows),
        "receiver_capped": sum(bool(r["receiver_capped"]) for r in windows),
        "time_not_exact": sum(not r["time_exact"] for r in windows),
        "transfers": len(transfers),
        "amounts_too_large": sum(r["amount"] is None for r in transfers + forwards),
        "forward_windows": len(p2.windows),
        "forward_windows_carried": len(p2.windows) - (p2.carried_from or 0),
        "hubs": len(p2.hubs),
        "forwards": len(forwards),
        "forward_capped": sum(bool(r["capped"]) for r in fwindows),
    }
    params = {**expect, **stats}
    inputs = [ctx.source(1, month), ctx.source(2, month), *ctx.input_paths(_previous(month)),
              *ctx.input_paths(month)]
    for table, rows, schema in ((R12_WINDOWS, windows, WINDOWS_SCHEMA), (R12_TRANSFERS, transfers, TRANSFERS_SCHEMA),
                                (R12_FORWARD_WINDOWS, fwindows, FORWARD_WINDOWS_SCHEMA),
                                (R12_FORWARDS, forwards, FORWARDS_SCHEMA)):
        store.write(pa.Table.from_pylist(rows, schema=schema), paths[table], name=table.split("/", 1)[1],
                    params=params, inputs=inputs)
    log.info("R12 %s: %d withdrawals (%d with a transfer out of the owner within the hour, %d capped), %d transfers; "
             "%d forward windows (%d hubs not searched), %d forwards", month, len(windows),
             stats["with_owner_transfer"], stats["owner_capped"], len(transfers), len(p2.windows), len(p2.hubs),
             len(forwards))
    return {"month": month, "status": "built", "withdrawals": len(windows), "transfers": len(transfers),
            "forwards": len(forwards)}


def _forward_row(rc: Receipt, *, carried: bool, searched: bool, reason: str, forwards: int | None,
                 capped: bool | None, end: int) -> dict[str, Any]:
    return {"candidate": rc.candidate, "token": rc.token, "receipt_block": rc.block, "receipt_log_index": rc.log_index,
            "receipt_time": _time(rc.ts), "receipt_kind": rc.kind, "receipt_from": rc.sender,
            "owners": sorted(rc.owners), "carried": carried, "searched": searched, "reason": reason,
            "window_end": _time(rc.ts + DAY), "forwards": forwards, "capped": capped,
            "beyond_extraction": rc.ts + DAY >= end}


# ---------------------------------------------------------------------------- queries

def _estimate_params(plan: Plan) -> dict[str, Any]:
    """Parameters for a month's dry run: its hop-1 windows, or one empty window if it has none (a scan's cost
    depends on the columns and the month, not on the windows)."""
    if plan.windows:
        return plan.params()
    b = plan.bounds
    return Plan(plan.hop, b, [Window("owner", ZERO_ADDRESS, ZERO_ADDRESS, b.first_block, 0, b.lo, -1, 1)],
                [()]).params()


def _job_path(ctx: Context, hop: int, month: str) -> Path:
    return ctx.source(hop, month).with_name(JOB_FILE)


def _save_job(path: Path, key: dict[str, Any], job: Job, estimate: int, project: str | None) -> None:
    """Keep a finished job's id (and its project) beside the answer until its rows are stored (atomically)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"query_key": key, "job": job.as_dict(), "project": project,
                               "estimate_bytes": estimate}, indent=2, default=str))
    os.replace(tmp, path)


def _saved_job(path: Path, key: dict[str, Any]) -> dict[str, Any] | None:
    """The saved job, if it ran the query this scan needs now."""
    if not path.is_file():
        return None
    try:
        saved = json.loads(path.read_text())
        job_id = saved["job"]["job_id"]
    except (ValueError, KeyError, TypeError):
        log.warning("%s is unreadable; ignoring it (the scan will run again)", path)
        return None
    return saved if job_id and saved.get("query_key") == json.loads(json.dumps(key, default=str)) else None


def _store_answer(ctx: Context, hop: int, month: str, table: pa.Table, key: dict[str, Any], **extra: Any) -> None:
    ctx.store.write(table, ctx.source(hop, month), name=f"source_bigquery_transfers_hop{hop}",
                    params={**key, **extra}, inputs=ctx.input_paths(_previous(month)) + ctx.input_paths(month))
    _job_path(ctx, hop, month).unlink(missing_ok=True)
    ctx.forget(hop, month)


def _scan(ctx: Context, runner, budget: Budget, hop: int, month: str, columns: dict[str, Any], estimate: int,
          *, requery: bool) -> str:
    """Answer one scan: from a job that ran before (free), else by running the query. Returns what was done."""
    plan = ctx.plan(hop, month)
    key = plan.key(ctx.dataset, columns)
    if not plan.windows:
        _store_answer(ctx, hop, month, ANSWER_SCHEMA.empty_table(), key, job=None)
        return "no windows"
    path = _job_path(ctx, hop, month)
    saved = None if requery else _saved_job(path, key)
    if saved is not None:
        got = runner.recover(saved["job"]["job_id"], saved.get("project"))
        if got is not None:
            table, job = got
            _store_answer(ctx, hop, month, table, key, job=job.as_dict(), estimate_bytes=saved.get("estimate_bytes"),
                          recovered=True)
            log.info("R12 %s hop %d: stored the rows of BigQuery job %s, which had run before (no new query)", month,
                     hop, job.job_id)
            return "recovered"
        log.warning("R12 %s hop %d: BigQuery no longer has the rows of job %s; the month is queried again", month,
                    hop, saved["job"]["job_id"])
    params = plan.params()
    size = param_bytes(params)
    if size > PARAM_LIMIT:
        raise SystemExit(f"R12 {month} hop {hop}: its {len(plan.windows):,} windows need about {size / 1e6:.1f} MB of "
                         f"query parameters, above the {PARAM_LIMIT / 1e6:.0f} MB this pipeline allows (BigQuery "
                         "refuses requests above 10 MB); nothing was run")
    sql = query_sql(ctx.dataset, columns)
    what = f"R12 {month} hop {hop}"
    cfg = ctx.settings.bigquery

    def finished(job: Job) -> None:
        _save_job(path, key, job, estimate, cfg.project)  # before the rows download: the job is billed either way
        budget.record(what, job, dataset=ctx.dataset, estimate_bytes=estimate, sql_sha256=key["sql_sha256"],
                      windows=len(plan.windows))

    def cancelled(job: Job) -> None:
        budget.record(f"{what} (cancelled)", job, dataset=ctx.dataset, estimate_bytes=estimate,
                      sql_sha256=key["sql_sha256"])

    log.info("%s: %d windows, %.1f MB of parameters, about %.2f GiB to scan", what, len(plan.windows), size / 1e6,
             estimate / GIB)
    table, job = runner.run(sql, params, max_bytes_billed=budget.cap(estimate),
                            labels={"pipeline": "ch1runs", "table": "r12", "hop": str(hop), "month": month},
                            on_done=finished, on_cancel=cancelled)
    _store_answer(ctx, hop, month, table, key, job=job.as_dict(), estimate_bytes=estimate,
                  usd_at_list_price=budget.usd(job.bytes_billed), parameter_bytes=size)
    return "queried"


def build_transfers(settings, store, runner, hour_index, registry, comets, months: list[str], *,
                    force: bool = False, requery: bool = False, dry_run: bool = False,
                    max_usd: float | None = None, max_gib: float | None = None) -> dict[str, Any]:
    """R12's transfers for `months`: dry-run each month's scan, check the total against the budget, then scan
    (hop 1, then hop 2) and build, month by month, oldest first.

    A scan whose answer is stored for the same windows, SQL and dataset is not run again unless `requery`;
    `force` rebuilds the R12 tables from the stored answers (free). A scan whose last job ran but whose rows were
    not stored has them fetched from that job, free. With `max_gib`, months are scanned oldest first only while
    this run's estimates add up to no more than that many GiB; the rest are left for a later run, in this
    project or another."""
    cfg = settings.bigquery
    if cfg is None:
        raise SystemExit("config/study.yaml has no `bigquery:` section")
    ctx = Context(settings, store, hour_index, registry, comets)
    months = sorted(m for m in months if m >= ctx.first)
    if not months:
        return {"months": 0}
    budget = Budget(cfg, settings.reports_dir, "transfers", max_usd)

    # A month's hop 2 is due when its hop 1 is, when the previous month's hop 1 is (its last day's receipts), or
    # when its own answer is missing or answers other windows. Both scans of a month read the same columns of the
    # same month, so one dry run prices both.
    pending: dict[str, list[int]] = {}
    columns: dict[str, Any] | None = None
    estimates: dict[str, int] = {}
    sizes: dict[str, float] = {}
    for m in months:
        if requery:
            pending[m] = [1, 2]
        else:
            a = not ctx.current(1, m)
            b = a or 1 in pending.get(_previous(m), []) or not ctx.current(2, m)
            pending[m] = [h for h, due in ((1, a), (2, b)) if due]
        if m == months[0] and 2 in pending[m] and _previous(m) >= ctx.first and not ctx.current(1, _previous(m)):
            raise SystemExit(f"R12 {m}: its forward windows need the hop-1 answer of {_previous(m)}, which is not "
                             f"stored; run from {_previous(m)} (--start-month {_previous(m)}, or without "
                             "--start-month)")
        if pending[m]:
            if columns is None:
                columns = table_columns(runner, ctx.dataset)
            params = _estimate_params(ctx.plan(1, m))
            sizes[m] = param_bytes(params) / 1e6
            estimates[m] = runner.dry_run(query_sql(ctx.dataset, columns), params)
            budget.check_query(f"R12 {m}", estimates[m])
        ctx.trim(m)
    cost = {m: estimates.get(m, 0) * len(pending[m]) for m in months}
    left: list[str] = []
    if max_gib is not None:
        allowed, used = int(max_gib * GIB), 0
        for i, m in enumerate(months):
            if used + cost[m] > allowed:
                left = months[i:]
                break
            used += cost[m]
    to_scan = {m: pending[m] for m in months if pending[m] and m not in left}
    total = sum(cost[m] for m in to_scan)
    summary: dict[str, Any] = {
        "months": len(months), "months_to_scan": len(to_scan), "scans": sum(len(s) for s in to_scan.values()),
        "gib_to_scan": gib(total), "usd_at_list_price": budget.usd(total),
        "note": "two scans a month (hop 1, then hop 2); list price before the free TiB a month; dry runs cost nothing"}
    if max_gib is not None:
        summary["max_gib"] = max_gib
        summary["months_left_for_a_later_run"] = f"{len(left)}: {left[0]} to {left[-1]}" if left else 0
    if dry_run:
        summary["gib_by_month"] = {m: {"scans": len(s), "gib_each": gib(estimates.get(m, 0))}
                                   for m, s in to_scan.items()}
        if sizes:
            biggest = max(sizes, key=sizes.get)
            summary["largest_parameters_hop1"] = (f"{sizes[biggest]:.2f} MB ({biggest}; the limit is "
                                                  f"{PARAM_LIMIT / 1e6:.0f})")
        return summary
    budget.check_total({f"{m} hop {h}": estimates.get(m, 0) for m, s in to_scan.items() for h in s})
    built = []
    for m in months:
        if m in left:
            continue
        done = []
        for hop in to_scan.get(m, []):
            if hop == 2 and not requery and ctx.current(2, m):
                continue  # hop 1 answered the same windows again
            done.append(_scan(ctx, runner, budget, hop, m, columns, estimates.get(m, 0), requery=requery))
        built.append(build_r12_month(ctx, m, force=force or bool(done)))
        ctx.trim(m)
    summary["built"] = [b for b in built if b["status"] != "skipped (complete)"] or "all months already complete"
    return summary
