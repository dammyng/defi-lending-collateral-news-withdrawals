"""Chunk 11: R14, the withdrawals that failed (Experimental design v2, the raw tables: "Reverted withdrawal attempt:
tx hash, block, sender, target, asset, amount, revert reason; BigQuery transactions with failed status, and traces;
months with any pool above 95%"), for assumption A5's check: in a full pool a withdrawal fails, and the outcome
counts only those that went through.

A withdrawal sent straight to a pool that failed is in R13 already (status 0, with its selector). One made through a
router, a gateway, a bulker or a wallet contract left no log and was not sent to the pool, so only the transaction's
traces show it: a call to the pool with a withdrawal's selector. R14 reads them from BigQuery's `traces`: the calls,
at any depth, to the Pool of each Aave-family market (`withdraw(address,uint256,address)`) and to each Compound v3
market (`withdraw`, `withdrawTo`, `withdrawFrom`), kept when the call failed (the trace's `error`) or its
transaction did (`receipts.status` 0, which undoes a call that went through), with the transaction's sender and
target (`transactions`). Calls sent straight to the pool are kept too (`direct`), so that R14 is whole on its own.

Months: those of the extraction window in which some lending or low-utilisation pool of D6_pools passed 95%
utilisation in an hour (D6_state), the design's rule; `--start-month` and `--end-month` narrow them.

The traces table is the dataset's largest, partitioned by month on `block_timestamp` and not clustered, so a month's
query pays for each column it names over the whole month, the calls' input above all, however few rows it keeps.
Which columns it names is read from the tables' metadata (free): `traces` has them either at the top or in its
`action` and `result` records. Every month is dry-run first (free) and bq.py's guards apply. `--revert-data` also
reads the calls' output, the revert data that names the error, at a further cost that the dry run shows.

Tables:

* `source/bigquery_failed/month=…/`: the stored answers, as returned, with the query's key;
* R14_failed_withdrawals (raw, month): one row per call: its market, block, time, transaction, depth and place in
  the transaction (`trace_address`), the transaction's sender and target, the call's caller and pool, the function,
  the asset, the amount (text: a uint256; `withdraw_all` for the maximum, Aave's "all of it"), whose balance it
  draws on (`owner`: the caller, or `withdrawFrom`'s source) and who would be paid (`receiver`), whether the asset is
  the market's base token (Compound v3; always true on Aave), whether the call failed and whether its transaction
  did, BigQuery's error text, and with `--revert-data`, for a call that failed, its revert data and their reason:
  `Error(string)`'s text (Aave's codes such as "32" before July 2025), `Panic(uint256)`'s code ("Panic(0x11)": a
  checked subtraction that went below zero), a known custom error's signature (`ERRORS`), else its selector. A call
  that went through in a transaction that failed has neither: its output is what it returned.

`ch1runs failed-withdrawals --dry-run` prints the months and what each would scan and cost, with and without the
revert data, and writes the same to reports/bigquery/r14_dry_run.json; nothing is billed. Without `--dry-run` it
scans the months not yet answered and builds R14.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.abi import selector
from ch1runs.bq import GIB, Budget, Job, gib
from ch1runs.storage import sha256_text
from ch1runs.util import iter_months, month_start, next_month_start

log = logging.getLogger("ch1runs.failed")

SOURCE = "source/bigquery_failed"
R14 = "raw/R14_failed_withdrawals"
JOB_FILE = "job.json"      # beside a month's answer: a job that ran but whose rows were not stored yet
RULES = 2                  # raise when the way R14 is built from the stored answers changes (2: reasons)
D6_STATE = "derived/D6_state"
POOLS_FILE = ("derived", "D6_pools.parquet")
CLASSES = ("lending", "low utilisation")   # the pools whose utilisation picks the months
FULL = 0.95                # the design: months with any pool above 95%
MAX_UINT = (1 << 256) - 1  # Aave's withdraw(asset, type(uint256).max, to) takes the whole balance

# The withdrawals' functions: name, selector, and where the owner, the receiver, the asset and the amount sit among
# the 32-byte arguments (None: the caller).
AAVE_FUNCTIONS = {"withdraw(address,uint256,address)": ("withdraw", None, 2, 0, 1)}
COMET_FUNCTIONS = {
    "withdraw(address,uint256)": ("withdraw", None, None, 0, 1),
    "withdrawTo(address,address,uint256)": ("withdrawTo", None, 0, 1, 2),
    "withdrawFrom(address,address,address,uint256)": ("withdrawFrom", 0, 1, 2, 3),
}
ERROR_STRING = "0x08c379a0"   # Error(string), the revert reason of require(..., "text")
PANIC = "0x4e487b71"          # Panic(uint256), Solidity's own checks (0x11: arithmetic below zero or past the top)
# The custom errors a withdrawal can revert with, named by their selectors: the Aave-family Pool's (from July 2025 on
# Aave's markets, in place of the string codes "26", "32", "35" and "57"), Compound v3's, and OpenZeppelin's ERC-20s'.
ERRORS = {"0x" + selector(s).hex(): s for s in (
    "InvalidAmount()", "NotEnoughAvailableUserBalance()", "HealthFactorLowerThanLiquidationThreshold()",
    "LtvValidationFailed()", "ReserveInactive()", "ReservePaused()", "ReserveFrozen()", "CollateralBalanceIsZero()",
    "NotCollateralized()", "BorrowTooSmall()", "Paused()", "Unauthorized()", "InsufficientReserves()",
    "TransferOutFailed()", "InvalidUInt64()", "InvalidUInt104()", "InvalidUInt128()", "InvalidInt104()",
    "InvalidInt256()", "NegativeNumber()", "ERC20InsufficientBalance(address,uint256,uint256)",
    "SafeERC20FailedOperation(address)")}
PANIC_UNDERFLOW = PANIC + f"{0x11:064x}"   # Panic(0x11): how an Aave-family Pool fails a withdrawal above its cash

# What the query reads from `traces`: the first of these names the table has (Google's Blockchain Analytics keeps
# a trace's call in the record `action`, and its result in `result`; Ethereum ETL's tables keep them at the top).
TRACE_COLUMNS = {
    "block_timestamp": ("block_timestamp",),
    "transaction_hash": ("transaction_hash",),
    "trace_address": ("trace_address",),
    "from_address": ("action.from_address", "from_address"),
    "to_address": ("action.to_address", "to_address"),
    "input": ("action.input", "input"),
    "error": ("error",),
}
OUTPUT_COLUMN = ("result.output", "output")
TX_COLUMNS = ("block_timestamp", "block_number", "transaction_hash", "transaction_index", "from_address",
              "to_address")
RECEIPT_COLUMNS = ("block_timestamp", "transaction_hash", "status")

SQL = """\
-- ch1runs, R14: calls to the study's pools with a withdrawal's selector, at any depth, in [@start, @stop), that
-- failed or whose transaction failed, with the transaction's sender, target and status. Every table is filtered
-- on its partition column (block_timestamp, by month), so that only this month is scanned.
WITH calls AS (
  SELECT block_timestamp, transaction_hash, TO_JSON_STRING({trace_address}) AS trace_address,
         {from_address} AS caller, {to_address} AS target, {input} AS input, {error} AS error{output}
  FROM `{dataset}.traces`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND {to_address} IN UNNEST(@targets)
    AND LOWER(SUBSTR({input}, 1, 10)) IN UNNEST(@selectors)
),
sent AS (
  SELECT block_number, transaction_index, transaction_hash, from_address AS sender, to_address AS tx_target
  FROM `{dataset}.transactions`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
),
done AS (
  SELECT transaction_hash, status
  FROM `{dataset}.receipts`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
)
SELECT s.block_number, c.block_timestamp, c.transaction_hash, s.transaction_index, c.trace_address, c.caller,
       c.target, c.input, c.error{output_out}, s.sender, s.tx_target, CAST(d.status AS INT64) AS status
FROM calls AS c
JOIN sent AS s ON s.transaction_hash = c.transaction_hash
JOIN done AS d ON d.transaction_hash = c.transaction_hash
WHERE c.error IS NOT NULL OR CAST(d.status AS INT64) = 0
ORDER BY s.block_number, s.transaction_index
"""

ANSWER_SCHEMA = pa.schema([
    ("block_number", pa.int64()), ("block_timestamp", pa.timestamp("us", tz="UTC")), ("transaction_hash", pa.string()),
    ("transaction_index", pa.int64()), ("trace_address", pa.string()), ("caller", pa.string()), ("target", pa.string()),
    ("input", pa.string()), ("error", pa.string()), ("output", pa.string()), ("sender", pa.string()),
    ("tx_target", pa.string()), ("status", pa.int64()),
])
_TS = pa.timestamp("s", tz="UTC")
R14_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_timestamp", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("trace_address", pa.string(), nullable=False),
    pa.field("depth", pa.int16(), nullable=False),
    pa.field("direct", pa.bool_(), nullable=False),
    pa.field("sender", pa.string()),
    pa.field("tx_target", pa.string()),
    pa.field("caller", pa.string(), nullable=False),
    pa.field("target", pa.string(), nullable=False),
    pa.field("function", pa.string(), nullable=False),
    pa.field("asset", pa.string()),
    pa.field("amount", pa.string()),
    pa.field("withdraw_all", pa.bool_()),
    pa.field("owner", pa.string()),
    pa.field("receiver", pa.string()),
    pa.field("base_asset", pa.bool_()),
    pa.field("call_failed", pa.bool_(), nullable=False),
    pa.field("tx_failed", pa.bool_(), nullable=False),
    pa.field("error", pa.string()),
    pa.field("revert_data", pa.string()),
    pa.field("reason", pa.string()),
    pa.field("malformed", pa.bool_(), nullable=False),
])


# ---------------------------------------------------------------------------- what the query looks for

@dataclass(frozen=True)
class Target:
    """A pool the query asks about: its market, address, base token (Compound v3) and functions by selector."""

    market: str
    address: str
    base_token: str | None
    functions: dict[str, tuple[str, int | None, int | None, int, int]]


def targets(settings) -> list[Target]:
    """The Pool of each Aave-family market and each Compound v3 market, with their withdrawals' selectors."""
    def fns(table) -> dict[str, tuple]:
        return {"0x" + selector(sig).hex(): spec for sig, spec in table.items()}

    out = [Target(k, m.pool.lower(), None, fns(AAVE_FUNCTIONS)) for k, m in sorted(settings.markets.items())]
    out += [Target(k, c.comet.lower(), c.base_token.lower(), fns(COMET_FUNCTIONS))
            for k, c in sorted(settings.comets.items())]
    return out


def full_months(store, settings, first: str | None = None, last: str | None = None) -> dict[str, list[str]]:
    """The months of the extraction window (narrowed by `first` and `last`) in which some lending or
    low-utilisation pool's utilisation passed 95% in an hour, each with those pools (D6_pools, D6_state: no outcome,
    no shock). Stops if D6_state or D6_pools is not built yet."""
    pools_path = store.file(*POOLS_FILE)
    if not pools_path.is_file() or not store.files(D6_STATE):
        raise SystemExit("R14's months come from D6_state and D6_pools: run `ch1runs panel` first")
    pools = store.read(pools_path, columns=["market", "reserve", "symbol", "class"]).to_pylist()
    chosen = {(p["market"], p["reserve"].lower()): f"{p['market']} {p['symbol']}" for p in pools
              if p["class"] in CLASSES}
    window = set(iter_months(settings.state_start, settings.extraction_end))
    found: dict[str, set[str]] = {}
    for path in store.files(D6_STATE):
        parts = dict(p.split("=", 1) for p in path.parts if "=" in p)
        market, month = parts.get("market"), parts.get("month")
        if month not in window or (first and month < first) or (last and month > last):
            continue
        t = store.read(path, columns=["reserve", "utilisation"])
        above = t.filter(pc.greater(pc.fill_null(t["utilisation"], 0.0), FULL))
        for reserve in set(above["reserve"].to_pylist()):
            name = chosen.get((market, str(reserve).lower()))
            if name:
                found.setdefault(month, set()).add(name)
    return {m: sorted(found[m]) for m in sorted(found)}


def bounds(settings, month: str) -> tuple[dt.datetime, dt.datetime]:
    """The month's [start, stop), the stop no later than the end of the extraction window."""
    end = dt.datetime.combine(settings.extraction_end + dt.timedelta(days=1), dt.time(), dt.UTC)
    return month_start(month), min(next_month_start(month), end)


# ---------------------------------------------------------------------------- the query

def leaf_names(described: dict[str, Any]) -> set[str]:
    """A table's column names, nested ones as `record.field` (`describe`'s `leaves`, else its top-level columns)."""
    return {c["name"] for c in (described.get("leaves") or described["columns"])}


def columns(runner, dataset: str) -> dict[str, str]:
    """The names the query reads in `traces` (and whether it has an output column), from the tables' metadata
    (free); stops, naming what is there, if `traces`, `transactions` or `receipts` lacks a column it needs."""
    traces = leaf_names(runner.describe(f"{dataset}.traces"))
    out: dict[str, str] = {}
    missing = []
    for key, names in TRACE_COLUMNS.items():
        hit = next((n for n in names if n in traces), None)
        if hit is None:
            missing.append(f"traces.{' or '.join(names)}")
        else:
            out[key] = hit
    out["output"] = next((n for n in OUTPUT_COLUMN if n in traces), "")
    for table, need in (("transactions", TX_COLUMNS), ("receipts", RECEIPT_COLUMNS)):
        have = leaf_names(runner.describe(f"{dataset}.{table}"))
        missing += [f"{table}.{c}" for c in need if c not in have]
    if missing:
        raise SystemExit(f"{dataset} lacks {', '.join(missing)}: R14's scan cannot run on it (traces has: "
                         f"{', '.join(sorted(traces))})")
    return out


def query_sql(dataset: str, cols: dict[str, str], revert_data: bool) -> str:
    if revert_data and not cols.get("output"):
        raise SystemExit(f"{dataset}.traces has no output column ({' or '.join(OUTPUT_COLUMN)}): --revert-data "
                         "cannot be read")
    sql = SQL.replace("{dataset}", dataset)
    for key in TRACE_COLUMNS:
        sql = sql.replace("{" + key + "}", cols[key])
    return (sql.replace("{output}", f", {cols['output']} AS output" if revert_data else "")
            .replace("{output_out}", ", c.output" if revert_data else ""))


def params(settings, month: str, tgts: list[Target]) -> dict[str, Any]:
    start, stop = bounds(settings, month)
    sels = sorted({s for t in tgts for s in t.functions})
    return {"start": start, "stop": stop, "targets": [t.address for t in tgts], "selectors": sels}


def query_key(settings, month: str, tgts: list[Target], cols: dict[str, str], revert_data: bool) -> dict[str, Any]:
    """What an answer is for: a change to any of it means the month is scanned again."""
    p = params(settings, month, tgts)
    return {"month": month, "dataset": settings.bigquery.dataset, "revert_data": revert_data,
            "sql_sha256": sha256_text(query_sql(settings.bigquery.dataset, cols, revert_data)),
            "start": p["start"].isoformat(), "stop": p["stop"].isoformat(), "targets": p["targets"],
            "selectors": p["selectors"]}


# ---------------------------------------------------------------------------- the stored answers

def _source(store, month: str) -> Path:
    return store.partition(SOURCE, month=month)


def _current(store, path: Path, key: dict[str, Any]) -> bool:
    return store.is_complete(path, {"query_key": json.loads(json.dumps(key, default=str))})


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


def _store_answer(store, month: str, table: pa.Table, key: dict[str, Any], **extra: Any) -> None:
    want = [f.name for f in ANSWER_SCHEMA]
    for name in want:
        if name not in table.column_names:
            table = table.append_column(name, pa.nulls(table.num_rows, ANSWER_SCHEMA.field(name).type))
    table = table.select(want).cast(ANSWER_SCHEMA)
    path = _source(store, month)
    store.write(table, path, name="source_bigquery_failed",
                params={"query_key": json.loads(json.dumps(key, default=str)), **extra})
    path.with_name(JOB_FILE).unlink(missing_ok=True)


def _scan(settings, store, runner, budget: Budget, month: str, tgts: list[Target], cols: dict[str, str],
          revert_data: bool, estimate: int, *, requery: bool) -> str:
    """Answer one month: from a job that ran before (free), else by running the query."""
    key = query_key(settings, month, tgts, cols, revert_data)
    path = _source(store, month).with_name(JOB_FILE)
    saved = None if requery else _saved_job(path, key)
    if saved is not None:
        got = runner.recover(saved["job"]["job_id"], saved.get("project"))
        if got is not None:
            table, job = got
            _store_answer(store, month, table, key, job=job.as_dict(), estimate_bytes=saved.get("estimate_bytes"),
                          recovered=True)
            return "recovered"
    what = f"R14 {month}"
    cfg = settings.bigquery

    def finished(job: Job) -> None:
        _save_job(path, key, job, estimate, cfg.project)
        budget.record(what, job, dataset=cfg.dataset, estimate_bytes=estimate, sql_sha256=key["sql_sha256"])

    def cancelled(job: Job) -> None:
        budget.record(f"{what} (cancelled)", job, dataset=cfg.dataset, estimate_bytes=estimate,
                      sql_sha256=key["sql_sha256"])

    log.info("%s: about %.2f GiB to scan", what, estimate / GIB)
    table, job = runner.run(query_sql(cfg.dataset, cols, revert_data), params(settings, month, tgts),
                            max_bytes_billed=budget.cap(estimate),
                            labels={"pipeline": "ch1runs", "table": "r14", "month": month},
                            on_done=finished, on_cancel=cancelled)
    _store_answer(store, month, table, key, job=job.as_dict(), estimate_bytes=estimate,
                  usd_at_list_price=budget.usd(job.bytes_billed))
    return "queried"


# ---------------------------------------------------------------------------- R14 from an answer

def _word(data: str, i: int) -> str | None:
    """The i-th 32-byte argument of a call's input (hex after the selector), or None past its end."""
    w = data[10 + 64 * i: 10 + 64 * (i + 1)]
    return w if len(w) == 64 else None


def _address(word: str | None) -> str | None:
    return None if word is None else "0x" + word[-40:].lower()


def _trace(raw: str | None) -> list[int] | None:
    """The call's place in its transaction ([] for the top-level call) from TO_JSON_STRING of the column: an array of
    integers, or a text of comma-separated integers (Ethereum ETL's); None if it is neither."""
    if not raw:
        return []
    try:
        value = json.loads(raw)
        if value is None:
            return []
        if isinstance(value, str):
            return [int(p) for p in value.split(",") if p.strip()]
        return [int(p) for p in value]
    except (ValueError, TypeError):
        return None


def _reason(output: str | None) -> str | None:
    """Revert data's reason: Error(string)'s text, Panic(uint256)'s code, a known custom error's signature, else the
    selector."""
    if not output or len(output) < 10:
        return None
    out = output.lower()
    if out.startswith(ERROR_STRING):
        try:
            body = bytes.fromhex(out[10:])
            offset = int.from_bytes(body[:32], "big")
            size = int.from_bytes(body[offset:offset + 32], "big")
            return body[offset + 32:offset + 32 + size].decode("utf-8", errors="replace")
        except (ValueError, IndexError):
            return ERROR_STRING
    if out.startswith(PANIC):
        code = out[10:74]
        return f"Panic({hex(int(code, 16))})" if len(code) == 64 and all(c in "0123456789abcdef" for c in code) \
            else PANIC
    return ERRORS.get(out[:10], out[:10])


def decode(row: dict[str, Any], by_address: dict[str, Target]) -> dict[str, Any]:
    """One R14 row from one call of an answer."""
    tgt = by_address[row["target"].lower()]
    data = (row["input"] or "").lower()
    name, owner_at, receiver_at, asset_at, amount_at = tgt.functions.get(data[:10], ("unknown", None, None, 0, 1))
    caller = row["caller"].lower()
    asset, amount_word = _address(_word(data, asset_at)), _word(data, amount_at)
    amount = None if amount_word is None else int(amount_word, 16)
    owner = caller if owner_at is None else _address(_word(data, owner_at))
    receiver = caller if receiver_at is None else _address(_word(data, receiver_at))
    place = _trace(row["trace_address"])
    malformed = (name == "unknown" or asset is None or amount is None or owner is None or receiver is None
                 or place is None)
    depth = -1 if place is None else len(place)
    trace = (row["trace_address"] or "") if place is None else json.dumps(place, separators=(",", ":"))
    ts = row["block_timestamp"]
    failed_call = row["error"] is not None      # else the output is what the call returned, not why it failed
    output = row.get("output") if failed_call else None
    return {
        "market": tgt.market, "block_number": int(row["block_number"]),
        "block_timestamp": ts.replace(microsecond=0) if isinstance(ts, dt.datetime) else ts,
        "transaction_hash": row["transaction_hash"].lower(), "transaction_index": row["transaction_index"],
        "trace_address": trace, "depth": depth, "direct": depth == 0,
        "sender": (row["sender"] or "").lower() or None, "tx_target": (row["tx_target"] or "").lower() or None,
        "caller": caller, "target": tgt.address, "function": name, "asset": asset,
        "amount": None if amount is None else str(amount),
        "withdraw_all": None if amount is None else amount == MAX_UINT,
        "owner": owner, "receiver": receiver,
        "base_asset": True if tgt.base_token is None else (None if asset is None else asset == tgt.base_token),
        "call_failed": failed_call, "tx_failed": row["status"] == 0, "error": row["error"],
        "revert_data": output, "reason": _reason(output), "malformed": malformed,
    }


def build_month(settings, store, month: str, tgts: list[Target], *, force: bool = False) -> dict[str, Any]:
    """The month's R14 table, from its stored answer."""
    src = _source(store, month)
    out = store.partition(R14, month=month)
    expect = {"month": month, "rules": RULES, "answer_sha256": store.manifest(src).get("sha256")}
    if not force and store.is_complete(out, expect):
        return {"month": month, "status": "skipped (complete)"}
    by_address = {t.address: t for t in tgts}
    rows = [decode(r, by_address) for r in store.read(src).to_pylist()]
    rows.sort(key=lambda r: (r["block_number"], r["transaction_index"] if r["transaction_index"] is not None else -1,
                             r["trace_address"]))
    stats = {"calls": len(rows), "direct": sum(r["direct"] for r in rows),
             "through_contracts": sum(not r["direct"] for r in rows),
             "call_failed": sum(r["call_failed"] for r in rows),
             "only_the_transaction_failed": sum(r["tx_failed"] and not r["call_failed"] for r in rows),
             "malformed": sum(r["malformed"] for r in rows),
             "failed_with_revert_data": sum(r["call_failed"] and len(r["revert_data"] or "") > 2 for r in rows),
             "by_market": {m: sum(r["market"] == m for r in rows) for m in sorted({r["market"] for r in rows})}}
    store.write(pa.Table.from_pylist(rows, schema=R14_SCHEMA), out, name="R14_failed_withdrawals",
                params={**expect, **stats,
                        "revert_data": store.manifest(src).get("params", {}).get("query_key", {}).get("revert_data")},
                inputs=[src])
    log.info("R14 %s: %d failed withdrawal calls, %d through contracts", month, stats["calls"],
             stats["through_contracts"])
    return {"month": month, "status": "built", "calls": stats["calls"], "through_contracts": stats["through_contracts"]}


# ---------------------------------------------------------------------------- A5's reading of R14

def cash_failures(store, market: str, months: list[str]) -> pa.Table | None:
    """A5's withdrawals that failed for want of cash (decided with the author on 29 October 2026, docs/decisions.md):
    the calls to the Pool of the Aave-family `market` that failed themselves with `Panic(0x11)`, the pool's checked
    subtraction of the amount from its cash going below zero (79% of them asked for more than D6_state's spare cash
    at the hour's start, against 0 to 2% of the refusals for health factor, balance or a zero amount). From R14's
    months among `months`; None when it has none of them (the months without a pool above 95%). Columns: owner,
    sender, block_number, block_timestamp, asset, amount (text) and withdraw_all."""
    cols = ["market", "owner", "sender", "block_number", "block_timestamp", "asset", "amount", "withdraw_all",
            "call_failed", "revert_data"]
    tabs = []
    for m in months:
        p = store.partition(R14, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=cols)
        panic = pc.equal(pc.utf8_lower(pc.fill_null(t["revert_data"], "")), PANIC_UNDERFLOW)
        keep = pc.and_(pc.and_(pc.equal(t["market"], market), pc.fill_null(t["call_failed"], False)), panic)
        tabs.append(t.filter(keep).select(cols[1:8]))
    return pa.concat_tables(tabs) if tabs else None


# ---------------------------------------------------------------------------- the command

def build_failed(settings, store, runner, *, first: str | None = None, last: str | None = None,
                 revert_data: bool = False, dry_run: bool = False, force: bool = False, requery: bool = False,
                 max_usd: float | None = None, max_gib: float | None = None) -> dict[str, Any]:
    """R14 for the months of the design's rule: dry-run each month not answered yet (free), check them against the
    budget, then scan and build month by month, oldest first; with `max_gib`, the months beyond it are left for a
    later run. A dry run estimates the months both without and with the revert data and runs nothing."""
    cfg = settings.bigquery
    if cfg is None:
        raise SystemExit("config/study.yaml has no `bigquery:` section")
    chosen = full_months(store, settings, first, last)
    window = [m for m in iter_months(settings.state_start, settings.extraction_end)
              if (not first or m >= first) and (not last or m <= last)]
    tgts = targets(settings)
    budget = Budget(cfg, settings.reports_dir, "failed-withdrawals", max_usd)
    summary: dict[str, Any] = {
        "months_in_window": len(window), "months_with_a_pool_above_95%": len(chosen),
        "months_without": [m for m in window if m not in chosen],
        "pools": len(tgts), "selectors": len({s for t in tgts for s in t.functions}), "revert_data": revert_data}
    if not chosen:
        return summary
    cols = columns(runner, cfg.dataset)

    def answered(m: str) -> bool:             # an answer with the revert data serves a run without it too
        kinds = (revert_data, True) if not revert_data and cols.get("output") else (revert_data,)
        return any(_current(store, _source(store, m), query_key(settings, m, tgts, cols, k)) for k in kinds)

    pending = [m for m in chosen if requery or not answered(m)]
    estimates = {m: runner.dry_run(query_sql(cfg.dataset, cols, revert_data), params(settings, m, tgts))
                 for m in pending}
    over = {m: gib(e) for m, e in estimates.items() if e > budget.max_query}
    if not dry_run:
        for m in pending:
            budget.check_query(f"R14 {m}", estimates[m])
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
    summary.update({"months_to_scan": len(to_scan), "gib_to_scan": gib(total), "usd_at_list_price": budget.usd(total),
                    "note": "one query a month (traces with transactions and receipts); list price before the free "
                            "TiB a month; dry runs cost nothing"})
    if max_gib is not None:
        summary["max_gib"] = max_gib
        summary["months_left_for_a_later_run"] = f"{len(left)}: {left[0]} to {left[-1]}" if left else 0
    if dry_run:
        summary["gib_by_month"] = {m: gib(estimates[m]) for m in to_scan}
        summary["pools_above_95%_by_month"] = {m: chosen[m] for m in to_scan}
        if over:
            summary["months_above_max_gib_per_query"] = {
                "limit_gib": cfg.max_gib_per_query, "months": over,
                "note": "a run stops at the first of these: raise bigquery.max_gib_per_query in config/study.yaml"}
        if not revert_data and cols.get("output") and to_scan:
            other = {m: runner.dry_run(query_sql(cfg.dataset, cols, True), params(settings, m, tgts)) for m in to_scan}
            summary["with_revert_data"] = {"gib_to_scan": gib(sum(other.values())),
                                           "usd_at_list_price": budget.usd(sum(other.values())),
                                           "largest_month_gib": gib(max(other.values()))}
        summary["columns_read"] = {k: v for k, v in cols.items() if v}
        out = Path(settings.reports_dir) / "bigquery" / "r14_dry_run.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2, default=str))
        summary["written_to"] = str(out)
        return summary
    budget.check_total({f"R14 {m}": estimates[m] for m in to_scan})
    built = []
    for m in chosen:
        if m in left:
            continue
        done = _scan(settings, store, runner, budget, m, tgts, cols, revert_data, estimates[m], requery=requery) \
            if m in to_scan else None
        built.append(build_month(settings, store, m, tgts, force=force or bool(done)))
    summary["built"] = [b for b in built if b["status"] != "skipped (complete)"] or "all months already complete"
    return summary
