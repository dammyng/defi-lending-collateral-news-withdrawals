"""Chunk 10, decided on 26 October 2026 (docs/decisions.md, second table, 1a): the ether paid out for withdrawn
WETH, followed through the owners' own payments of ether within the hour after the withdrawal (R12's third scan).

Aave's WETH gateways and Compound's bulker withdraw WETH and pay it out as ether, which leaves no token transfer:
R12's receiver window of such a withdrawal is empty (the address paid sent no WETH on in the transaction). The ether
goes to the address the caller names, nearly always the caller, the owner whose aTokens were burnt (checked on a
sample from the endpoint by `qa destinations`). What the owner then pays out in ether is in the transactions it
sends: BigQuery's `transactions` (sender, recipient, value) with `receipts` (that each succeeded), scanned month by
month as hops 1 and 2 are. Ether that a contract moves (a Safe, a smart account) is in no transaction of its own, so
D6_destinations follows the payments only of owners whose R15 type is an account (`plain`, or an EIP-7702
delegated account) and leaves the rest unobserved.

Windows: one for each candidate, a withdrawal of WETH paid to another address that sent no WETH on in the
transaction (R12's windows: `receiver_transfers` 0; D6_destinations decides whether it was paid out as ether), out
of the owner's account, after the withdrawal's transaction (its block and index in the block, from R13) and within
an hour of its block's time (both ends included). An owner's windows that overlap are searched as one. Each window
keeps its first 100 payments (a merged window 100 per member, at most 20,000) and asks for one more, so that a
window cut short shows. A month's scan reads that month only: a window that runs into the next month is searched
again in the next month's scan, and each payment is filed under the month in which it was made.

Tables:

* `source/bigquery_transfers/hop=3/month=…/`: the stored answers, with the windows' digest;
* R12_ether_windows (raw, month): one row per candidate and month searched: its key, owner and receiver, its times,
  the payments found that month and whether the window was cut short (`carried`: a withdrawal of the month before);
* R12_ether_payments (raw, month): the payments, each with its withdrawal's key, recipient, value (wei) and seconds
  after the withdrawal. A payment that created a contract has no recipient (`to_address` null, from 0.11.1): the
  answer does not carry the new contract's address.

`ch1runs transfers --ether` builds them (dry-run first, with `--dry-run`, free); `ch1runs destination-probes` then
reads the recipients that no token reached, and `ch1runs destinations` follows the ether.
"""

from __future__ import annotations

import bisect
import datetime as dt
import json
import logging
import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.bq import GIB, Budget, Job, gib
from ch1runs.storage import sha256_text
from ch1runs.transfers import (
    CAP,
    CAP_MERGED,
    CHUNK,
    DEC,
    HOUR,
    JOB_FILE,
    PARAM_LIMIT,
    R12_WINDOWS,
    SOURCE,
    Context,
    Plan,
    Window,
    _amount,
    _previous,
    param_bytes,
)
from ch1runs.tx_meta import R13
from ch1runs.util import ZERO_ADDRESS

log = logging.getLogger("ch1runs.ether")

HOP = 3
RULES = 1
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
R12_ETHER_WINDOWS = "raw/R12_ether_windows"
R12_ETHER_PAYMENTS = "raw/R12_ether_payments"
TABLES = (R12_ETHER_WINDOWS, R12_ETHER_PAYMENTS)
UNKNOWN_INDEX = 1 << 30   # a withdrawal whose transaction R13 lacks: the rest of its block is left out
_TS = pa.timestamp("s", tz="UTC")

SQL = """\
-- ch1runs, R12 (ether, hop 3): payments of ether by given accounts within given windows, in blocks @first_block to
-- @last_block ([@start, @stop)): the top-level transactions they sent that succeeded and carried value. A window, in
-- @windows as "id|wallet|block|tx|stop|cap" (an index into @wallets; the block as an offset from @first_block; the
-- stop in seconds from @start), asks for the account's transactions after transaction `tx` of `block` (exclusive)
-- and at or before the stop (inclusive). Its first cap + 1 payments are returned in order (n), so that a window cut
-- short shows. `transactions` and `receipts` are filtered on their partition column (block_timestamp, by month), so
-- that only this month is scanned; values are text (wei).
WITH windows AS (
  SELECT CAST(f[OFFSET(0)] AS INT64) AS window_id,
         @wallets[OFFSET(CAST(f[OFFSET(1)] AS INT64))] AS wallet,
         @first_block + CAST(f[OFFSET(2)] AS INT64) AS start_block,
         CAST(f[OFFSET(3)] AS INT64) AS start_tx,
         TIMESTAMP_SECONDS(UNIX_SECONDS(@start) + CAST(f[OFFSET(4)] AS INT64)) AS stop_time,
         CAST(f[OFFSET(5)] AS INT64) AS cap
  FROM (SELECT SPLIT(w, '|') AS f FROM UNNEST(@windows) AS chunk, UNNEST(SPLIT(chunk, ';')) AS w)
),
paid AS (
  SELECT block_number, block_timestamp, transaction_index, from_address, to_address, {value} AS value
  FROM `{dataset}.transactions`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
    AND from_address IN UNNEST(@wallets)
    AND {value} != '0'
),
succeeded AS (
  SELECT block_number, transaction_index
  FROM `{dataset}.receipts`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
    AND status = 1
)
SELECT w.window_id,
       ROW_NUMBER() OVER (PARTITION BY w.window_id ORDER BY p.block_number, p.transaction_index) AS n,
       p.block_number, p.block_timestamp, p.transaction_index, p.to_address, p.value
FROM paid AS p
JOIN succeeded AS s ON s.block_number = p.block_number AND s.transaction_index = p.transaction_index
JOIN windows AS w ON p.from_address = w.wallet
WHERE (p.block_number > w.start_block OR (p.block_number = w.start_block AND p.transaction_index > w.start_tx))
  AND p.block_timestamp <= w.stop_time
QUALIFY n <= w.cap + 1
ORDER BY w.window_id, n
"""

ANSWER_SCHEMA = pa.schema([
    ("window_id", pa.int64()), ("n", pa.int64()), ("block_number", pa.int64()),
    ("block_timestamp", pa.timestamp("us", tz="UTC")), ("transaction_index", pa.int64()), ("to_address", pa.string()),
    ("value", pa.string()),
])
WINDOWS_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("part", pa.int16(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("receiver", pa.string(), nullable=False),
    pa.field("withdrawal_time", _TS, nullable=False),
    pa.field("time_exact", pa.bool_(), nullable=False),
    pa.field("window_end", _TS, nullable=False),
    pa.field("searched_from", _TS, nullable=False),
    pa.field("searched_to", _TS, nullable=False),
    pa.field("carried", pa.bool_(), nullable=False),
    pa.field("payments", pa.int32(), nullable=False),
    pa.field("capped", pa.bool_(), nullable=False),
    pa.field("beyond_extraction", pa.bool_(), nullable=False),
])
PAYMENTS_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("withdrawal_block", pa.int64(), nullable=False),
    pa.field("withdrawal_transaction_hash", pa.string(), nullable=False),
    pa.field("withdrawal_log_index", pa.int32(), nullable=False),
    pa.field("withdrawal_part", pa.int16(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_timestamp", _TS, nullable=False),
    pa.field("transaction_index", pa.int32(), nullable=False),
    pa.field("to_address", pa.string()),             # null: the transaction created a contract (0.11.1)
    pa.field("amount", DEC),
    pa.field("seconds_after", pa.int32()),
])


def query_sql(dataset: str, columns: dict[str, Any]) -> str:
    return SQL.replace("{dataset}", dataset).replace("{value}", columns["value"])


def table_columns(runner, dataset: str) -> dict[str, Any]:
    """The value column the query reads (`value_lossless`, or an exact `value` cast to text), from the tables'
    metadata (free); stops if a column the query needs is missing."""
    tx = {c["name"]: str(c["type"]).upper() for c in runner.describe(f"{dataset}.transactions")["columns"]}
    rc = {c["name"]: str(c["type"]).upper() for c in runner.describe(f"{dataset}.receipts")["columns"]}
    missing = [f"transactions.{c}" for c in ("block_timestamp", "block_number", "transaction_index", "from_address",
                                             "to_address") if c not in tx]
    missing += [f"receipts.{c}" for c in ("block_timestamp", "block_number", "transaction_index", "status")
                if c not in rc]
    if "value_lossless" in tx:
        value = "value_lossless"
    elif tx.get("value") in ("NUMERIC", "BIGNUMERIC", "BIGDECIMAL", "STRING"):
        value = "CAST(value AS STRING)"
    else:
        value = ""
        missing.append("transactions.value_lossless (or an exact value)")
    if missing:
        raise SystemExit(f"{dataset} lacks {', '.join(missing)}: R12's ether scan cannot run on it")
    return {"value": value}


@dataclass(frozen=True)
class Candidate:
    """A withdrawal of WETH paid to another address that sent no WETH on in the transaction."""

    market: str
    block: int
    tx_hash: str
    tx_index: int
    log_index: int
    part: int
    owner: str
    receiver: str
    ts: int
    exact: bool

    @property
    def key(self) -> tuple[int, int]:
        return self.block, self.tx_index

    @property
    def stop(self) -> int:
        return self.ts + HOUR


class EtherPlan(Plan):
    """A month's windows over `transactions`: the wallet, the start (block, transaction index), the stop, the cap."""

    def params(self) -> dict[str, Any]:
        b = self.bounds
        wallets = self.wallets()
        wi = {a: i for i, a in enumerate(wallets)}
        items = [f"{i}|{wi[w.wallet]}|{w.start_block - b.first_block}|{w.start_log}|{w.stop - b.lo}|{w.cap}"
                 for i, w in enumerate(self.windows)]
        return {"start": dt.datetime.fromtimestamp(b.lo, dt.UTC), "stop": dt.datetime.fromtimestamp(b.hi, dt.UTC),
                "first_block": b.first_block, "last_block": b.last_block, "wallets": wallets,
                "windows": [";".join(items[k:k + CHUNK]) for k in range(0, len(items), CHUNK)]}

    def key(self, dataset: str, columns: dict[str, Any]) -> dict[str, Any]:
        return {"month": self.bounds.month, "hop": HOP, "dataset": dataset, "columns": columns,
                "sql_sha256": sha256_text(query_sql(dataset, columns)), "plan_sha256": self.digest(),
                "windows": len(self.windows), "rules": RULES}


class EtherContext:
    """The months' candidates, plans and stored answers (R12's own context for the months' bounds)."""

    def __init__(self, settings, store, hour_index):
        self.settings, self.store, self.hour_index = settings, store, hour_index
        self.r12 = Context(settings, store, hour_index)
        self.first = self.r12.first
        self._candidates: dict[str, list[Candidate]] = {}
        self._plans: dict[str, EtherPlan] = {}
        self._rows: dict[str, dict[int, list[dict[str, Any]]]] = {}

    @property
    def dataset(self) -> str:
        return self.r12.dataset

    def input_paths(self, month: str) -> list[Path]:
        paths = [self.store.partition(R12_WINDOWS, month=m) for m in (_previous(month), month)]
        paths += [self.store.partition(R13, month=m) for m in (_previous(month), month)]
        return [p for p in paths if p.is_file()]

    def candidates(self, month: str) -> list[Candidate]:
        """The month's own candidates (R12's windows of its withdrawals), timed and indexed by R13."""
        if month < self.first:
            return []
        if month in self._candidates:
            return self._candidates[month]
        p = self.store.partition(R12_WINDOWS, month=month)
        if not p.is_file():
            raise SystemExit(f"R12 {month} is not built: run `ch1runs transfers` for it before the ether scan")
        cols = ["market", "block_number", "transaction_hash", "log_index", "part", "owner", "receiver", "token",
                "withdrawal_time", "time_exact", "receiver_transfers"]
        t = self.store.read(p, columns=cols)
        t = t.filter(pc.and_(pc.equal(pc.utf8_lower(t["token"]), WETH), pc.equal(t["receiver_transfers"], 0)))
        index: dict[str, int] = {}
        r13 = self.store.partition(R13, month=month)
        if r13.is_file() and t.num_rows:
            rt = self.store.read(r13, columns=["transaction_hash", "transaction_index"])
            rt = rt.filter(pc.is_in(rt["transaction_hash"], value_set=pc.unique(t["transaction_hash"])))
            index = dict(zip(rt["transaction_hash"].to_pylist(), rt["transaction_index"].to_pylist(), strict=True))
        out = []
        for r in t.to_pylist():
            owner, receiver = r["owner"].lower(), (r["receiver"] or "").lower()
            if not receiver or receiver == owner:
                continue
            tx_index = index.get(r["transaction_hash"])
            out.append(Candidate(r["market"], int(r["block_number"]), r["transaction_hash"],
                                 UNKNOWN_INDEX if tx_index is None else int(tx_index), int(r["log_index"]),
                                 int(r["part"]), owner, receiver, int(r["withdrawal_time"].timestamp()),
                                 bool(r["time_exact"])))
        out.sort(key=lambda c: (c.block, c.log_index, c.part, c.market))
        self._candidates[month] = out
        return out

    def plan(self, month: str) -> EtherPlan:
        if month in self._plans:
            return self._plans[month]
        b = self.r12.bounds(month)
        current = [c for c in self.candidates(month) if b.lo <= c.ts < b.hi]
        prev = _previous(month)
        earlier = [c for c in self.candidates(prev) if c.stop >= b.lo] if prev >= self.first else []
        by_owner: dict[str, list[Candidate]] = defaultdict(list)
        for c in earlier + current:
            by_owner[c.owner].append(c)
        windows: list[Window] = []
        members: list[Any] = []
        for owner, group in sorted(by_owner.items()):
            group.sort(key=lambda c: (c.key, c.log_index, c.part, c.market))
            run, stop = [group[0]], group[0].stop
            for c in group[1:]:
                if c.ts <= stop:
                    run.append(c)
                    stop = max(stop, c.stop)
                    continue
                windows.append(Window("ether", owner, WETH, run[0].block, run[0].tx_index, stop, -1,
                                      min(CAP * len(run), CAP_MERGED)))
                members.append(tuple(run))
                run, stop = [c], c.stop
            windows.append(Window("ether", owner, WETH, run[0].block, run[0].tx_index, stop, -1,
                                  min(CAP * len(run), CAP_MERGED)))
            members.append(tuple(run))
        self._plans[month] = EtherPlan(HOP, b, windows, members)
        return self._plans[month]

    def source(self, month: str) -> Path:
        return self.store.partition(SOURCE, hop=str(HOP), month=month)

    def current(self, month: str) -> bool:
        """The month's answer is stored and answers the windows the inputs give now."""
        if month < self.first:
            return True
        path = self.source(month)
        columns = self.store.manifest(path).get("params", {}).get("columns")
        if columns is None or not path.is_file():
            return False
        return self.store.is_complete(path, self.plan(month).key(self.dataset, columns))

    def rows(self, month: str) -> dict[int, list[dict[str, Any]]]:
        if month in self._rows:
            return self._rows[month]
        if not self.current(month):
            raise SystemExit(f"R12 ether {month}: BigQuery's answer is missing or answers other windows; run "
                             f"`ch1runs transfers --ether` for {month}")
        by: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for r in self.store.read(self.source(month)).to_pylist():
            by[r["window_id"]].append(r)
        for got in by.values():
            got.sort(key=lambda r: r["n"])
        self._rows[month] = dict(by)
        return self._rows[month]

    def trim(self, month: str) -> None:
        keep = _previous(month)
        for cache in (self._candidates, self._plans, self._rows):
            for k in [k for k in cache if k < keep]:
                del cache[k]


# ---------------------------------------------------------------------------- the scan

def _estimate_params(plan: EtherPlan) -> dict[str, Any]:
    """A month's dry run: its windows, or one empty window (the cost depends on the columns and the month)."""
    if plan.windows:
        return plan.params()
    b = plan.bounds
    return EtherPlan(HOP, b, [Window("ether", ZERO_ADDRESS, WETH, b.first_block, 0, b.lo, -1, 1)], [()]).params()


def _store_answer(ectx: EtherContext, month: str, table: pa.Table, key: dict[str, Any], **extra: Any) -> None:
    ectx.store.write(table, ectx.source(month), name="source_bigquery_transfers_hop3", params={**key, **extra},
                     inputs=ectx.input_paths(month))
    ectx.source(month).with_name(JOB_FILE).unlink(missing_ok=True)
    ectx._rows.pop(month, None)


def _save_job(path: Path, key: dict[str, Any], job: Job, estimate: int, project: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"query_key": key, "job": job.as_dict(), "project": project, "estimate_bytes": estimate},
                              indent=2, default=str))
    os.replace(tmp, path)


def _saved_job(path: Path, key: dict[str, Any]) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        saved = json.loads(path.read_text())
        job_id = saved["job"]["job_id"]
    except (ValueError, KeyError, TypeError):
        return None
    return saved if job_id and saved.get("query_key") == json.loads(json.dumps(key, default=str)) else None


def _scan(ectx: EtherContext, runner, budget: Budget, month: str, columns: dict[str, Any], estimate: int, *,
          requery: bool) -> str:
    """Answer one month's scan: from a job that ran before (free), else by running the query."""
    plan = ectx.plan(month)
    key = plan.key(ectx.dataset, columns)
    if not plan.windows:
        _store_answer(ectx, month, ANSWER_SCHEMA.empty_table(), key, job=None)
        return "no windows"
    path = ectx.source(month).with_name(JOB_FILE)
    saved = None if requery else _saved_job(path, key)
    if saved is not None:
        got = runner.recover(saved["job"]["job_id"], saved.get("project"))
        if got is not None:
            table, job = got
            _store_answer(ectx, month, table, key, job=job.as_dict(), estimate_bytes=saved.get("estimate_bytes"),
                          recovered=True)
            return "recovered"
    params = plan.params()
    size = param_bytes(params)
    if size > PARAM_LIMIT:
        raise SystemExit(f"R12 ether {month}: its {len(plan.windows):,} windows need about {size / 1e6:.1f} MB of "
                         f"query parameters, above the {PARAM_LIMIT / 1e6:.0f} MB allowed; nothing was run")
    what = f"R12 ether {month}"
    cfg = ectx.settings.bigquery

    def finished(job: Job) -> None:
        _save_job(path, key, job, estimate, cfg.project)
        budget.record(what, job, dataset=ectx.dataset, estimate_bytes=estimate, sql_sha256=key["sql_sha256"],
                      windows=len(plan.windows))

    def cancelled(job: Job) -> None:
        budget.record(f"{what} (cancelled)", job, dataset=ectx.dataset, estimate_bytes=estimate,
                      sql_sha256=key["sql_sha256"])

    log.info("%s: %d windows, %.1f MB of parameters, about %.2f GiB to scan", what, len(plan.windows), size / 1e6,
             estimate / GIB)
    table, job = runner.run(query_sql(ectx.dataset, columns), params, max_bytes_billed=budget.cap(estimate),
                            labels={"pipeline": "ch1runs", "table": "r12", "hop": str(HOP), "month": month},
                            on_done=finished, on_cancel=cancelled)
    _store_answer(ectx, month, table, key, job=job.as_dict(), estimate_bytes=estimate,
                  usd_at_list_price=budget.usd(job.bytes_billed), parameter_bytes=size)
    return "queried"


def _time(seconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(seconds, dt.UTC)


def build_ether_month(ectx: EtherContext, month: str, *, force: bool = False) -> dict[str, Any]:
    """The month's two ether tables, from its stored answer."""
    store = ectx.store
    paths = {t: store.partition(t, month=month) for t in TABLES}
    plan, rows = ectx.plan(month), ectx.rows(month)
    expect = {"month": month, "rules": RULES, "plan_sha256": plan.digest(),
              "answer_sha256": store.manifest(ectx.source(month)).get("sha256")}
    if not force and all(store.is_complete(p, expect) for p in paths.values()):
        return {"month": month, "status": "skipped (complete)"}
    b, end = plan.bounds, ectx.r12.scope_stop
    windows, payments = [], []
    for i, win in enumerate(plan.windows):
        got = rows.get(i, [])
        kept, beyond = (got[:win.cap], got[win.cap]) if len(got) > win.cap else (got, None)
        keys = [(r["block_number"], r["transaction_index"]) for r in kept]       # in the chain's order, so in time
        times = [int(r["block_timestamp"].timestamp()) for r in kept]
        for c in plan.members[i]:
            mine = kept[bisect.bisect_right(keys, c.key):bisect.bisect_right(times, c.stop)]
            capped = beyond is not None and int(beyond["block_timestamp"].timestamp()) <= c.stop
            windows.append({
                "market": c.market, "block_number": c.block, "transaction_hash": c.tx_hash,
                "transaction_index": None if c.tx_index == UNKNOWN_INDEX else c.tx_index, "log_index": c.log_index,
                "part": c.part, "owner": c.owner, "receiver": c.receiver, "withdrawal_time": _time(c.ts),
                "time_exact": c.exact, "window_end": _time(c.stop), "searched_from": _time(max(c.ts, b.lo)),
                "searched_to": _time(min(c.stop, b.hi - 1)), "carried": c.ts < b.lo, "payments": len(mine),
                "capped": capped, "beyond_extraction": c.stop >= end})
            for r in mine:
                ts = int(r["block_timestamp"].timestamp())
                to = r["to_address"].lower() if r["to_address"] else None      # none: it created a contract
                payments.append({
                    "market": c.market, "withdrawal_block": c.block, "withdrawal_transaction_hash": c.tx_hash,
                    "withdrawal_log_index": c.log_index, "withdrawal_part": c.part, "owner": c.owner,
                    "block_number": r["block_number"], "block_timestamp": _time(ts),
                    "transaction_index": r["transaction_index"], "to_address": to,
                    "amount": _amount(r["value"]), "seconds_after": ts - c.ts if c.exact else None})
    windows.sort(key=lambda r: (r["block_number"], r["log_index"], r["part"], r["market"]))
    payments.sort(key=lambda r: (r["withdrawal_block"], r["withdrawal_log_index"], r["withdrawal_part"], r["market"],
                                 r["block_number"], r["transaction_index"]))
    stats = {"candidates": sum(not r["carried"] for r in windows), "carried": sum(r["carried"] for r in windows),
             "windows": len(plan.windows), "with_a_payment": sum(r["payments"] > 0 for r in windows),
             "capped": sum(r["capped"] for r in windows), "payments": len(payments),
             "index_unknown": sum(r["transaction_index"] is None for r in windows),
             "amounts_too_large": sum(r["amount"] is None for r in payments),
             "contract_creations": sum(r["to_address"] is None for r in payments)}
    for table, rws, schema in ((R12_ETHER_WINDOWS, windows, WINDOWS_SCHEMA), (R12_ETHER_PAYMENTS, payments,
                                                                               PAYMENTS_SCHEMA)):
        store.write(pa.Table.from_pylist(rws, schema=schema), paths[table], name=table.split("/", 1)[1],
                    params={**expect, **stats}, inputs=[ectx.source(month), *ectx.input_paths(month)])
    log.info("R12 ether %s: %d candidates (%d carried), %d with a payment within the hour, %d payments", month,
             stats["candidates"], stats["carried"], stats["with_a_payment"], stats["payments"])
    return {"month": month, "status": "built", **{k: stats[k] for k in ("candidates", "payments")}}


def build_ether(settings, store, runner, hour_index, months: list[str], *, force: bool = False,
                requery: bool = False, dry_run: bool = False, max_usd: float | None = None,
                max_gib: float | None = None) -> dict[str, Any]:
    """R12's ether scan for `months` (after R12's transfers): dry-run each month, check the total against the
    budget, then scan and build month by month, oldest first; as `build_transfers`, a month answered for the same
    windows is not scanned again, and with `max_gib` the months beyond it are left for a later run."""
    cfg = settings.bigquery
    if cfg is None:
        raise SystemExit("config/study.yaml has no `bigquery:` section")
    ectx = EtherContext(settings, store, hour_index)
    months = sorted(m for m in months if m >= ectx.first)
    if not months:
        return {"months": 0}
    budget = Budget(cfg, settings.reports_dir, "transfers", max_usd)
    columns: dict[str, Any] | None = None
    estimates: dict[str, int] = {}
    pending: list[str] = []
    for m in months:
        if requery or not ectx.current(m):
            if columns is None:
                columns = table_columns(runner, ectx.dataset)
            estimates[m] = runner.dry_run(query_sql(ectx.dataset, columns), _estimate_params(ectx.plan(m)))
            budget.check_query(f"R12 ether {m}", estimates[m])
            pending.append(m)
        ectx.trim(m)
    left: list[str] = []
    if max_gib is not None:
        allowed, used = int(max_gib * GIB), 0
        for i, m in enumerate(pending):
            if used + estimates[m] > allowed:
                left = pending[i:]
                break
            used += estimates[m]
    to_scan = [m for m in pending if m not in left]
    total = sum(estimates[m] for m in to_scan)
    summary: dict[str, Any] = {
        "months": len(months), "months_to_scan": len(to_scan), "gib_to_scan": gib(total),
        "usd_at_list_price": budget.usd(total),
        "note": "one scan a month (transactions with receipts); list price before the free TiB a month; dry runs "
                "cost nothing"}
    if max_gib is not None:
        summary["max_gib"] = max_gib
        summary["months_left_for_a_later_run"] = f"{len(left)}: {left[0]} to {left[-1]}" if left else 0
    if dry_run:
        summary["gib_by_month"] = {m: gib(estimates[m]) for m in to_scan}
        summary["candidates_by_month"] = {m: len(ectx.candidates(m)) for m in to_scan}
        return summary
    budget.check_total({f"ether {m}": estimates[m] for m in to_scan})
    built = []
    for m in months:
        if m in left:
            continue
        done = _scan(ectx, runner, budget, m, columns, estimates[m], requery=requery) if m in to_scan else None
        built.append(build_ether_month(ectx, m, force=force or bool(done)))
        ectx.trim(m)
    summary["built"] = [b for b in built if b["status"] != "skipped (complete)"] or "all months already complete"
    return summary


def ether_months(store) -> set[str]:
    """The months R12's ether tables are built for."""
    return {p.parent.name.split("=", 1)[1] for p in store.files(R12_ETHER_WINDOWS)}
