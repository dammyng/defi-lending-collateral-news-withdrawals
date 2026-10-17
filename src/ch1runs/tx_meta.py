"""Chunk 6: transaction metadata (R13) from Google's public BigQuery dataset, checked against the endpoint.

A transaction is in R13 when a lending contract of the study emitted a log in it, or when it was sent to one,
so that calls that failed (and so emitted nothing) are in too. The lending contracts are the addresses whose
logs chunks 2 and 4 store, from the month each protocol's logs start (Aave and SparkLend from
`history_start`, Compound v3 from `comet_history_start`): every address of the Aave Core, Aave Prime and
SparkLend registries (pools, configurators, providers, oracles, rate strategies, aTokens and debt tokens) and
each Compound v3 market, with the configurator they share. Each row gives the sender, the target, the method
selector, the value, the gas limit and fee caps, the status, the gas used and the effective gas price, the
block's base fee, and the lending contracts' logs in the transaction.

One query a month gives these rows. It filters every table on its partition column, so that only that month
is scanned, and bq.py guards what it costs. Its answer is stored as returned, in source/bigquery_tx_meta/, and
R13 is built from it and the logs stored by chunks 2 and 4, so that no query runs again when only they change:

* The logs are compared one by one. A log that BigQuery has and the stored logs lack means the endpoint
  missed it: `ch1runs logs` (or `comet-logs`) must fetch the month again, and `qa tx` fails until it has. One
  that the stored logs have and BigQuery lacks is BigQuery's gap; such gaps are counted day by day against
  the design's tolerance (daily log counts within 0.1%).
* A transaction that BigQuery lacks, lacks the receipt or block of, lacks a field of, or holds twice, is read
  from the endpoint instead and marked `source = rpc`. More than 2% of a month's transactions (and over 100)
  stops the build: a gap that wide is a problem with the dataset, not a few missing rows.
* Twelve transactions a month, chosen by hash, are read from the endpoint as well, and every field must agree
  with BigQuery's, and every lending log BigQuery gives must be in the receipt, or the build stops.

The shared Compound v3 configurator logs events about every Compound v3 market. Chunk 4 keeps those about the
study's markets, by their first topic, which the query cannot read without scanning every log's topics, the
costliest column. So the receipts of the transactions in which BigQuery has a configurator log that the stored
logs lack (a few a month) are read from the endpoint, and their topics decide: an event about one of the
study's markets is a log the stored logs miss; any other is dropped, with any transaction left without a
lending log (another market's governance). Direct calls to the configurator are not taken to touch a market.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa

from ch1runs.bq import GIB, Budget, Job, gib, usd
from ch1runs.comet import LOGS_TABLE as COMET_LOGS
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.logs import month_block_range
from ch1runs.storage import sha256_text
from ch1runs.util import from_unix, iso, month_start, next_month_start, to_hex, to_unix

log = logging.getLogger("ch1runs.tx_meta")

SOURCE = "source/bigquery_tx_meta"
R13 = "raw/R13_tx_meta"
JOB_FILE = "job.json"  # beside a month's answer: a job that ran but whose rows were not stored yet
RULES = 1             # raise when the way R13 is built from the stored answers changes: every month is rebuilt
SAMPLE = 12           # transactions a month read from the endpoint to check BigQuery's fields
FILL_SHARE, FILL_MIN = 0.02, 100
TOLERANCE = 0.001     # Experimental design v2: daily log counts match BigQuery within 0.1%
LISTED = 20           # mismatches named in a manifest, of each kind
KEY = 1_000_000       # a log's key: block number * KEY + log index, as in logs.merge_tables

WEI = pa.decimal128(38, 0)  # any amount of ether in wei, and any fee per gas, fits in 38 digits
LOG = pa.struct([pa.field("log_index", pa.int32()), pa.field("address", pa.string())])
R13_SCHEMA = pa.schema([
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_timestamp", pa.timestamp("s", tz="UTC"), nullable=False),
    pa.field("transaction_index", pa.int32(), nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("from_address", pa.string(), nullable=False),
    pa.field("to_address", pa.string()),
    pa.field("selector", pa.string()),
    pa.field("value_wei", WEI, nullable=False),
    pa.field("gas_limit", pa.int64(), nullable=False),
    pa.field("max_fee_per_gas", WEI),
    pa.field("max_priority_fee_per_gas", WEI),
    pa.field("effective_gas_price", WEI, nullable=False),
    pa.field("base_fee_per_gas", WEI, nullable=False),
    pa.field("gas_used", pa.int64(), nullable=False),
    pa.field("status", pa.int8(), nullable=False),
    pa.field("transaction_type", pa.int8(), nullable=False),
    pa.field("lending_logs", pa.list_(LOG), nullable=False),
    pa.field("markets", pa.list_(pa.string()), nullable=False),
    pa.field("source", pa.string(), nullable=False),
])
FIELDS = ("block_number", "block_timestamp", "transaction_index", "transaction_hash", "from_address", "to_address",
          "selector", "value_wei", "gas_limit", "max_fee_per_gas", "max_priority_fee_per_gas",
          "effective_gas_price", "base_fee_per_gas", "gas_used", "status", "transaction_type")
# The answer's columns that every transaction has (fee caps only from type 2; `to` not for a creation).
ANSWERED = ("transaction_index", "from_address", "value", "gas", "transaction_type", "status", "gas_used",
            "effective_gas_price", "block_timestamp", "base_fee_per_gas")

# The columns the query reads; `bq-probe` checks that the dataset has them, with types that hold whole numbers
# exactly, before anything is billed.
TABLES = ("logs", "transactions", "receipts", "blocks")
REQUIRED = {
    "logs": ("block_timestamp", "block_number", "transaction_hash", "log_index", "address"),
    "transactions": ("block_timestamp", "block_number", "transaction_hash", "transaction_index", "from_address",
                     "to_address", "input", "value", "gas", "max_fee_per_gas", "max_priority_fee_per_gas",
                     "transaction_type"),
    "receipts": ("block_timestamp", "block_number", "transaction_hash", "status", "gas_used", "effective_gas_price"),
    "blocks": ("block_timestamp", "block_number", "base_fee_per_gas"),
}
WHOLE = {"logs": ("block_number", "log_index"),
         "transactions": ("block_number", "transaction_index", "value", "gas", "max_fee_per_gas",
                          "max_priority_fee_per_gas", "transaction_type"),
         "receipts": ("block_number", "status", "gas_used", "effective_gas_price"),
         "blocks": ("block_number", "base_fee_per_gas")}
EXACT_TYPES = {"INTEGER", "INT64", "NUMERIC", "BIGNUMERIC", "BIGDECIMAL", "STRING", "BOOLEAN", "BOOL"}

SQL = """\
-- ch1runs, R13: transactions in which a lending contract of the study emitted a log, or that were sent to
-- one, in blocks @first_block to @last_block ([@start, @stop)). Every table is filtered on its partition
-- column (block_timestamp, by month), so that only this month is scanned, and each table is read once.
-- Numbers are returned as text, so that no type BigQuery uses can round them. A transaction appears once;
-- `copies` counts the rows the joins gave it (more than one: the dataset holds it twice, and the pipeline
-- reads it from the endpoint instead).
WITH month_logs AS (
  SELECT DISTINCT block_number, transaction_hash, log_index, address
  FROM `{dataset}.logs`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
    AND address IN UNNEST(@log_addresses)
),
lending_logs AS (
  SELECT block_number, transaction_hash,
         ARRAY_AGG(STRUCT(log_index, address) ORDER BY log_index) AS logs
  FROM month_logs
  GROUP BY block_number, transaction_hash
),
txs AS (
  SELECT block_number, transaction_hash, transaction_index, from_address, to_address, input, value, gas,
         max_fee_per_gas, max_priority_fee_per_gas, transaction_type
  FROM `{dataset}.transactions`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
),
touched AS (
  SELECT COALESCE(l.block_number, t.block_number) AS block_number,
         COALESCE(l.transaction_hash, t.transaction_hash) AS transaction_hash,
         t.transaction_hash IS NOT NULL AS in_transactions,
         t.transaction_index, t.from_address, t.to_address, t.input, t.value, t.gas, t.max_fee_per_gas,
         t.max_priority_fee_per_gas, t.transaction_type, l.logs
  FROM lending_logs AS l
  FULL OUTER JOIN txs AS t
    ON t.block_number = l.block_number AND t.transaction_hash = l.transaction_hash
  WHERE l.transaction_hash IS NOT NULL OR t.to_address IN UNNEST(@call_addresses)
),
receipts AS (
  SELECT block_number, transaction_hash, status, gas_used, effective_gas_price
  FROM `{dataset}.receipts`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
),
blocks AS (
  SELECT block_number, block_timestamp, base_fee_per_gas
  FROM `{dataset}.blocks`
  WHERE block_timestamp >= @start AND block_timestamp < @stop
    AND block_number BETWEEN @first_block AND @last_block
)
SELECT
  k.block_number,
  k.transaction_hash,
  k.transaction_index,
  k.from_address,
  k.to_address,
  IF(LENGTH(k.input) >= 10, LOWER(SUBSTR(k.input, 1, 10)), NULL) AS selector,
  CAST(k.value AS STRING) AS value,
  CAST(k.gas AS STRING) AS gas,
  CAST(k.max_fee_per_gas AS STRING) AS max_fee_per_gas,
  CAST(k.max_priority_fee_per_gas AS STRING) AS max_priority_fee_per_gas,
  CAST(k.transaction_type AS STRING) AS transaction_type,
  k.in_transactions,
  r.transaction_hash IS NOT NULL AS in_receipts,
  CAST(r.status AS STRING) AS status,
  CAST(r.gas_used AS STRING) AS gas_used,
  CAST(r.effective_gas_price AS STRING) AS effective_gas_price,
  b.block_timestamp,
  CAST(b.base_fee_per_gas AS STRING) AS base_fee_per_gas,
  k.logs AS lending_logs,
  COUNT(*) OVER (PARTITION BY k.block_number, k.transaction_hash) AS copies
FROM touched AS k
LEFT JOIN receipts AS r
  ON r.block_number = k.block_number AND r.transaction_hash = k.transaction_hash
LEFT JOIN blocks AS b
  ON b.block_number = k.block_number
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (PARTITION BY k.block_number, k.transaction_hash) = 1
ORDER BY k.block_number, k.transaction_index
"""


def query_sql(dataset: str) -> str:
    return SQL.replace("{dataset}", dataset)


# ---------------------------------------------------------------------------- the month's contracts

@dataclass(frozen=True)
class MonthPlan:
    """A month's blocks, the lending contracts whose logs and calls it covers, and the stored logs of each."""

    month: str
    first_block: int
    last_block: int
    start_unix: int
    stop_unix: int
    market_of: dict[str, str]            # lending contract -> market (the shared configurator is not one)
    configurators: frozenset[str]        # shared Compound v3 configurators
    sources: tuple[tuple[str, Path], ...]  # (market, stored log file)
    comets: frozenset[str] = frozenset()   # the study's Compound v3 markets (whose configurator events it keeps)

    @property
    def log_addresses(self) -> list[str]:
        return sorted(set(self.market_of) | self.configurators)

    @property
    def call_addresses(self) -> list[str]:
        return sorted(set(self.market_of) - self.configurators)

    def query_params(self) -> dict[str, Any]:
        return {"start": from_unix(self.start_unix), "stop": from_unix(self.stop_unix),
                "first_block": self.first_block, "last_block": self.last_block,
                "log_addresses": self.log_addresses, "call_addresses": self.call_addresses}

    def query_key(self, dataset: str) -> dict[str, Any]:
        """What the stored answer of a month's query depends on."""
        return {"month": self.month, "dataset": dataset, "sql_sha256": sha256_text(query_sql(dataset)),
                "first_block": self.first_block, "last_block": self.last_block,
                "log_addresses_sha256": sha256_text(",".join(self.log_addresses)),
                "call_addresses_sha256": sha256_text(",".join(self.call_addresses))}


def plan_month(settings, store, registry, comets, hour_index, month: str, *,
               require_sources: bool = True) -> MonthPlan | None:
    """The month's plan, or None before the first lending contract. A protocol counts from the month its logs
    start (`ch1runs logs` from `history_start`, `comet-logs` from `comet_history_start`): Aave Core's contracts
    were deployed in December 2022, but its logs are stored from January 2023. Stops if a market's stored logs
    for the month are missing or were fetched for other blocks or addresses (unless `require_sources` is false,
    as for `bq-probe`)."""
    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
    if rng is None:
        return None
    first, last = rng
    lo = max(to_unix(month_start(month)), hour_index.first_unix)
    hi = min(to_unix(next_month_start(month)), hour_index.last_unix)
    market_of: dict[str, str] = {}
    configurators: set[str] = set()
    comet_addresses: set[str] = set()
    sources: list[tuple[str, Path]] = []
    stale: list[str] = []
    if registry is not None and month >= settings.history_start.strftime("%Y-%m"):
        for market in registry.markets():
            if market not in settings.markets:
                continue
            addresses = registry.addresses_for(market, up_to_block=last)
            if not addresses:
                continue
            registry.require_coverage(market, last)
            path = store.partition(LOGS_TABLE, market=market, month=month)
            want = {"from_block": first, "to_block": last,
                    "addresses_sha256": sha256_text(",".join(sorted(addresses)))}
            if require_sources and not store.is_complete(path, want):
                stale.append(f"{market} (`ch1runs logs`)")
            sources.append((market, path))
            for a in addresses:
                market_of.setdefault(a, market)
    comet_from = (settings.comet_history_start or settings.index_start).strftime("%Y-%m")
    if comets is not None and month >= comet_from:
        for market in comets.markets():
            row = comets.market(market)
            if market not in settings.comets or row is None or row["deploy_block"] > last:
                continue
            comets.require_coverage(market, last)
            path = store.partition(COMET_LOGS, market=market, month=month)
            want = {"from_block": first, "to_block": last, "comet": row["comet"], "configurator": row["configurator"]}
            if require_sources and not store.is_complete(path, want):
                stale.append(f"{market} (`ch1runs comet-logs`)")
            sources.append((market, path))
            market_of.setdefault(row["comet"], market)
            comet_addresses.add(row["comet"])
            configurators.add(row["configurator"])
    if stale:
        raise SystemExit(f"{month}: the stored logs of {', '.join(stale)} are missing or were fetched for other blocks "
                         "or addresses; run those commands first")
    if not market_of:
        return None
    for c in configurators:
        market_of.pop(c, None)
    return MonthPlan(month, first, last, lo, hi, market_of, frozenset(configurators), tuple(sources),
                     frozenset(comet_addresses))


def _stored_digest(store, plan: MonthPlan) -> str:
    return sha256_text(";".join(f"{m}:{store.manifest(p).get('sha256')}" for m, p in plan.sources))


def _stored_logs(store, plan: MonthPlan) -> dict[int, tuple[str, str, frozenset[str]]]:
    """The month's stored lending logs: key -> (transaction hash, address, markets). Strings and sets are shared
    between logs, so that a busy month (over a million logs) stays small in memory."""
    out: dict[int, tuple[str, str, frozenset[str]]] = {}
    strings: dict[str, str] = {}
    sets: dict[frozenset[str], frozenset[str]] = {}
    for market, path in plan.sources:
        if not path.is_file():
            continue
        t = store.read(path, columns=["block_number", "log_index", "transaction_hash", "address"])
        for b, i, h, a in zip(*(t.column(c).to_pylist() for c in t.column_names), strict=True):
            k = b * KEY + i
            had = out.get(k)
            markets = frozenset((market,)) if had is None else had[2] | {market}
            out[k] = (strings.setdefault(h, h), strings.setdefault(a, a), sets.setdefault(markets, markets))
    return out


# ---------------------------------------------------------------------------- rows

WHOLE_NUMBER = re.compile(r"^-?[0-9]+$")


def _num(value: Any, what: str) -> int | None:
    """A whole number from BigQuery's text (or the endpoint's hex). Anything else stops the build: a decimal
    point or an exponent ("1e+18") means a type that rounds, and a rounded number would pass unseen."""
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    if text in ("true", "false"):
        return int(text == "true")
    if text.startswith("0x"):
        return int(text, 16)
    if not WHOLE_NUMBER.match(text):
        raise SystemExit(f"BigQuery gave {what} = {value!r}, not written as a whole number: a column of a type that "
                         "rounds? Check `ch1runs bq-probe`")
    return int(text)


def _bq_row(r: dict[str, Any]) -> dict[str, Any]:
    kind = _num(r["transaction_type"], "transaction_type")
    legacy = kind in (0, 1)  # no fee caps before EIP-1559's transaction type 2
    return {
        "block_number": r["block_number"],
        "block_timestamp": int(r["block_timestamp"].timestamp()),
        "transaction_index": _num(r["transaction_index"], "transaction_index"),
        "transaction_hash": r["transaction_hash"].lower(),
        "from_address": r["from_address"].lower(),
        "to_address": r["to_address"].lower() if r["to_address"] else None,
        "selector": r["selector"].lower() if r["selector"] else None,
        "value_wei": _num(r["value"], "value"),
        "gas_limit": _num(r["gas"], "gas"),
        "max_fee_per_gas": None if legacy else _num(r["max_fee_per_gas"], "max_fee_per_gas"),
        "max_priority_fee_per_gas": None if legacy else _num(r["max_priority_fee_per_gas"], "max_priority_fee_per_gas"),
        "effective_gas_price": _num(r["effective_gas_price"], "effective_gas_price"),
        "base_fee_per_gas": _num(r["base_fee_per_gas"], "base_fee_per_gas"),
        "gas_used": _num(r["gas_used"], "gas_used"),
        "status": _num(r["status"], "status"),
        "transaction_type": kind,
    }


def _complete(r: dict[str, Any]) -> bool:
    """BigQuery's row has its transaction, receipt and block, every field R13 needs, and no second copy."""
    if not (r["in_transactions"] and r["in_receipts"]) or (r.get("copies") or 1) != 1:
        return False
    if any(r[c] is None for c in ANSWERED):
        return False
    kind = _num(r["transaction_type"], "transaction_type")
    return kind in (0, 1) or (r["max_fee_per_gas"] is not None and r["max_priority_fee_per_gas"] is not None)


def _rpc_row(got: dict[str, Any]) -> dict[str, Any]:
    tx, receipt, block = got["tx"], got["receipt"], got["block"]
    kind = int(tx.get("type") or "0x0", 16)
    legacy = kind in (0, 1)
    base = int(block["baseFeePerGas"], 16)
    max_fee = None if legacy else int(tx["maxFeePerGas"], 16)
    priority = None if legacy else int(tx["maxPriorityFeePerGas"], 16)
    if receipt.get("effectiveGasPrice"):
        effective = int(receipt["effectiveGasPrice"], 16)
    else:  # endpoints that leave it out of receipts: EIP-1559's rule
        effective = int(tx["gasPrice"], 16) if legacy else min(max_fee, base + priority)
    data = tx.get("input") or tx.get("data") or "0x"
    return {
        "block_number": int(tx["blockNumber"], 16),
        "block_timestamp": int(block["timestamp"], 16),
        "transaction_index": int(tx["transactionIndex"], 16),
        "transaction_hash": tx["hash"].lower(),
        "from_address": tx["from"].lower(),
        "to_address": tx["to"].lower() if tx.get("to") else None,
        "selector": data[:10].lower() if len(data) >= 10 else None,
        "value_wei": int(tx["value"], 16),
        "gas_limit": int(tx["gas"], 16),
        "max_fee_per_gas": max_fee,
        "max_priority_fee_per_gas": priority,
        "effective_gas_price": effective,
        "base_fee_per_gas": base,
        "gas_used": int(receipt["gasUsed"], 16),
        "status": int(receipt["status"], 16),
        "transaction_type": kind,
    }


def _receipt_logs(receipt: dict[str, Any], addresses: set[str], plan: MonthPlan | None = None) -> dict[int, str]:
    """The receipt's logs emitted by `addresses`. With `plan`, the configurator's are kept only when they are
    about one of the study's markets (their first indexed argument), as chunk 4 keeps them."""
    out = {}
    for item in receipt.get("logs") or []:
        address = item["address"].lower()
        if address not in addresses:
            continue
        if plan is not None and address in plan.configurators:
            topics = [t.lower() for t in item.get("topics") or []]
            if len(topics) < 2 or "0x" + topics[1][-40:] not in plan.comets or int(topics[1][2:26] or "0", 16):
                continue
        out[int(item["logIndex"], 16)] = address
    return out


def fetch_transactions(client, hashes: list[str]) -> dict[str, dict[str, Any]]:
    """Each transaction, its receipt and its block's header, from the endpoint (in JSON-RPC batches)."""
    if not hashes:
        return {}
    answers = client.batch([(method, [h]) for h in hashes
                            for method in ("eth_getTransactionByHash", "eth_getTransactionReceipt")])
    got = {h: {"tx": answers[2 * i], "receipt": answers[2 * i + 1]} for i, h in enumerate(hashes)}
    numbers = sorted({int(g["tx"]["blockNumber"], 16) for g in got.values()})
    headers = dict(zip(numbers, client.batch([("eth_getBlockByNumber", [to_hex(n), False]) for n in numbers]),
                       strict=True))
    for g in got.values():
        g["block"] = headers[int(g["tx"]["blockNumber"], 16)]
    return got


def _sample(month: str, hashes: list[str], k: int = SAMPLE) -> list[str]:
    """`k` transactions chosen by the hash of month and transaction: the same ones on every run."""
    return sorted(hashes, key=lambda h: hashlib.sha256(f"{month}:{h}".encode()).hexdigest())[:k]


def _disagreements(ours: dict[str, Any], theirs: dict[str, Any], our_logs: dict[int, str],
                   their_logs: dict[int, str]) -> list[str]:
    """Fields on which BigQuery's row and the endpoint's differ, and lending logs BigQuery has that the receipt
    lacks. Logs BigQuery lacks are not counted here: they are counted against the stored logs, day by day."""
    out = [f"{f}: BigQuery {ours[f]!r}, endpoint {theirs[f]!r}" for f in FIELDS if ours[f] != theirs[f]]
    phantom = sorted(set(our_logs.items()) - set(their_logs.items()))
    if phantom:
        out.append(f"lending logs in BigQuery but not in the receipt: {phantom}")
    return out


def _table(rows: list[dict[str, Any]]) -> pa.Table:
    wei = ("value_wei", "max_fee_per_gas", "max_priority_fee_per_gas", "effective_gas_price", "base_fee_per_gas")
    for r in rows:
        for f in wei:
            if r[f] is not None:
                r[f] = Decimal(r[f])
    return pa.Table.from_pylist(rows, schema=R13_SCHEMA)


# ---------------------------------------------------------------------------- R13

def build_r13_month(settings, store, client, hour_index, plan: MonthPlan, *, force: bool = False) -> dict[str, Any]:
    """R13 for one month, from the stored answer of its query and the stored logs (see the module's notes)."""
    month = plan.month
    src = store.partition(SOURCE, month=month)
    src_manifest = store.manifest(src)
    if not src_manifest:
        raise SystemExit(f"{month}: BigQuery's answer is not stored yet; run `ch1runs tx-meta` without --dry-run")
    path = store.partition(R13, month=month)
    expect = {"month": month, "first_block": plan.first_block, "last_block": plan.last_block,
              "query_sha256": src_manifest["sha256"], "stored_logs_sha256": _stored_digest(store, plan),
              "rules": RULES, "sample": SAMPLE}
    if not force and store.is_complete(path, expect):
        return {"month": month, "status": "skipped (complete)"}

    stored = _stored_logs(store, plan)
    lending, configurators = set(plan.log_addresses), plan.configurators
    answer: dict[str, dict[str, Any]] = {}
    bq_logs: dict[int, tuple[str, str]] = {}
    strings: dict[str, str] = {}
    for r in store.read(src).to_pylist():
        h = r["transaction_hash"].lower()
        if h in answer:
            raise SystemExit(f"{month}: BigQuery's answer holds transaction {h} twice")
        if not plan.first_block <= r["block_number"] <= plan.last_block:
            raise SystemExit(f"{month}: BigQuery's answer holds block {r['block_number']}, outside the month")
        for item in r["lending_logs"] or []:
            k = r["block_number"] * KEY + item["log_index"]
            if k in bq_logs:
                raise SystemExit(f"{month}: BigQuery's answer holds log {item['log_index']} of block "
                                 f"{r['block_number']} twice, with different contents")
            a = item["address"].lower()
            bq_logs[k] = (h, strings.setdefault(a, a))
        answer[h] = r

    # Transactions to read from the endpoint: those BigQuery lacks (or lacks part of), a sample of the others,
    # and those in which it has a configurator log the stored logs lack (whose topics say which market).
    stored_txs = {h for h, _a, _m in stored.values()}
    fill = sorted((stored_txs - set(answer)) | {h for h, r in answer.items() if not _complete(r)})
    limit = max(FILL_MIN, int(FILL_SHARE * max(len(answer), len(stored_txs))))
    if len(fill) > limit:
        raise SystemExit(f"{month}: BigQuery lacks {len(fill)} of the month's transactions (or their receipt, block or "
                         f"a field, or holds them twice), more than {limit}; check the dataset with `ch1runs bq-probe` "
                         "before reading them from the endpoint")
    fill_set = set(fill)
    pool = [h for h in answer if h not in fill_set]
    sample = _sample(month, pool)
    unmatched = {k for k, (_h, a) in bq_logs.items() if a in configurators and k not in stored}
    config_txs = sorted({bq_logs[k][0] for k in unmatched})
    got = fetch_transactions(client, list(dict.fromkeys(fill + sample + config_txs)))

    bq_by_tx: dict[str, dict[int, str]] = defaultdict(dict)
    for k, (h, a) in bq_logs.items():
        bq_by_tx[h][k % KEY] = a
    problems = []
    for h in sample:
        theirs = got[h]
        problems += [f"{h} {p}" for p in _disagreements(_bq_row(answer[h]), _rpc_row(theirs), bq_by_tx.get(h, {}),
                                                        _receipt_logs(theirs["receipt"], lending))]
    if problems:
        raise SystemExit(f"{month}: BigQuery and the endpoint disagree on {len(problems)} fields of the sampled "
                         f"transactions (nothing written):\n  " + "\n  ".join(problems[:LISTED]))

    # The receipts read are a third copy of the logs. Their configurator logs about the study's markets are kept;
    # BigQuery's other configurator logs are other markets' events, and are dropped.
    from_receipts: dict[int, tuple[str, str]] = {}
    for h in got:
        block = int(got[h]["tx"]["blockNumber"], 16)
        for i, a in _receipt_logs(got[h]["receipt"], lending, plan).items():
            from_receipts[block * KEY + i] = (h, a)
    others = unmatched - set(from_receipts)
    compared = {k: v for k, v in bq_logs.items() if k not in others}
    missing_in_bigquery = sorted(set(stored) - set(bq_logs))
    missing_in_stored = sorted((set(compared) | set(from_receipts)) - set(stored))

    # Each transaction's lending logs: the three copies together, less the configurator's other events.
    logs_by_tx: dict[str, dict[int, str]] = defaultdict(dict)
    for copy in (compared, from_receipts):
        for k, (h, a) in copy.items():
            logs_by_tx[h][k % KEY] = a
    for k, (h, a, _m) in stored.items():
        logs_by_tx[h][k % KEY] = a

    rows = [{**_bq_row(r), "source": "bigquery"} for h, r in answer.items() if h not in fill_set]
    rows += [{**_rpc_row(got[h]), "source": "rpc"} for h in fill]
    out, dropped = [], 0
    for row in rows:
        h, block = row["transaction_hash"], row["block_number"]
        own = logs_by_tx.get(h, {})
        target = row["to_address"]
        if not own and target not in plan.market_of:
            dropped += 1  # only the configurator's events about another market
            continue
        markets = set()
        for i, a in own.items():
            hit = stored.get(block * KEY + i)
            markets |= set(hit[2]) if hit else ({plan.market_of[a]} if a in plan.market_of else set())
        if target in plan.market_of:
            markets.add(plan.market_of[target])
        row["lending_logs"] = [{"log_index": i, "address": own[i]} for i in sorted(own)]
        row["markets"] = sorted(markets)
        out.append(row)
    out.sort(key=lambda r: (r["block_number"], r["transaction_index"]))

    # Daily counts: the stored logs against BigQuery's (the design's check).
    days_stored = _per_day(hour_index, list(stored))
    days_bq = _per_day(hour_index, list(compared))
    beyond, differences = [], []
    for day in sorted(set(days_stored) | set(days_bq)):
        a, b = days_stored.get(day, 0), days_bq.get(day, 0)
        if a != b:
            differences.append({"day": day, "stored": a, "bigquery": b})
            if abs(a - b) > TOLERANCE * max(a, b):
                beyond.append(day)

    def named(keys: list[int]) -> list[dict[str, Any]]:
        def where(k: int) -> tuple[str, str]:
            for copy in (stored, compared, from_receipts):
                if k in copy:
                    return copy[k][0], copy[k][1]
            return "", ""
        return [{"block": k // KEY, "log_index": k % KEY, "transaction_hash": where(k)[0], "address": where(k)[1]}
                for k in keys[:LISTED]]

    table = _table(out)
    stats = {
        "transactions": table.num_rows,
        "from_bigquery": sum(r["source"] == "bigquery" for r in out),
        "from_endpoint": sum(r["source"] == "rpc" for r in out),
        "failed": sum(r["status"] == 0 for r in out),
        "without_lending_logs": sum(not r["lending_logs"] for r in out),
        "other_markets_configurator": dropped,
        "configurator_receipts_read": len(config_txs),
        "logs_stored": len(stored),
        "logs_bigquery": len(compared),
        "missing_in_bigquery": {"count": len(missing_in_bigquery), "first": named(missing_in_bigquery)},
        "missing_in_stored_logs": {"count": len(missing_in_stored), "first": named(missing_in_stored)},
        "days": len(set(days_stored) | set(days_bq)),
        "days_beyond_tolerance": beyond,
        "day_differences": differences[:62],
        "sample_pool": len(pool),
        "sampled": sample,
        "rpc_host": getattr(client, "host", None),
    }
    store.write(table, path, name="R13_tx_meta", params={**expect, **stats},
                inputs=[src, *(p for _m, p in plan.sources if p.is_file())])
    level = logging.WARNING if (missing_in_stored or beyond) else logging.INFO
    log.log(level, "R13 %s: %d transactions (%d from the endpoint, %d failed); logs: %d stored, %d in BigQuery, "
                   "%d missing from the stored logs, %d from BigQuery; %d sampled and agreeing",
            month, table.num_rows, stats["from_endpoint"], stats["failed"], len(stored), len(compared),
            len(missing_in_stored), len(missing_in_bigquery), len(sample))
    return {"month": month, "status": "built", "transactions": table.num_rows,
            "from_endpoint": stats["from_endpoint"], "missing_in_stored_logs": len(missing_in_stored),
            "missing_in_bigquery": len(missing_in_bigquery)}


def _per_day(hour_index, keys: list[int]) -> dict[str, int]:
    if not keys:
        return {}
    hours = hour_index.hour_of(np.asarray(keys, dtype=np.int64) // KEY)
    days = Counter((hours // 86_400).tolist())
    return {iso(int(d) * 86_400)[:10]: n for d, n in days.items()}


# ---------------------------------------------------------------------------- the command

def _job_path(store, month: str) -> Path:
    return store.partition(SOURCE, month=month).with_name(JOB_FILE)


def _save_job(store, plan: MonthPlan, dataset: str, job: Job, estimate: int, project: str | None = None) -> None:
    """Keep a finished job's id (and the project it ran in) beside the month's answer until its rows are stored
    (written atomically)."""
    path = _job_path(store, plan.month)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"query_key": plan.query_key(dataset), "job": job.as_dict(), "project": project,
                               "estimate_bytes": estimate}, indent=2))
    os.replace(tmp, path)


def _saved_job(store, plan: MonthPlan, dataset: str) -> dict[str, Any] | None:
    """The month's saved job, if it ran the query the month needs now; a job of an older query does not count."""
    path = _job_path(store, plan.month)
    if not path.is_file():
        return None
    try:
        saved = json.loads(path.read_text())
        job_id = saved["job"]["job_id"]
    except (ValueError, KeyError, TypeError):
        log.warning("%s is unreadable; ignoring it (the month's query will run again)", path)
        return None
    return saved if job_id and saved.get("query_key") == plan.query_key(dataset) else None


def _store_answer(store, plan: MonthPlan, dataset: str, table: pa.Table, job: Job, estimate: int | None,
                  budget: Budget, **extra: Any) -> None:
    store.write(table, store.partition(SOURCE, month=plan.month), name="source_bigquery_tx_meta",
                params={**plan.query_key(dataset), "estimate_bytes": estimate, "job": job.as_dict(),
                        "usd_at_list_price": budget.usd(job.bytes_billed), "n_log_addresses": len(plan.log_addresses),
                        **extra})
    _job_path(store, plan.month).unlink(missing_ok=True)


def _recover(store, runner, plan: MonthPlan, dataset: str, budget: Budget, saved: dict[str, Any]) -> bool:
    """Store the rows of a job that ran for this month but whose rows were never stored (the download failed, or
    the run was stopped). Fetching them costs nothing; BigQuery keeps them for about a day, after which the month
    is queried again. Any other failure stops the run (`BigQueryRunner.recover`)."""
    got = runner.recover(saved["job"]["job_id"], saved.get("project"))
    if got is None:
        log.warning("R13 %s: BigQuery no longer has the rows of job %s; the month is queried again", plan.month,
                    saved["job"]["job_id"])
        return False
    table, job = got
    _store_answer(store, plan, dataset, table, job, saved.get("estimate_bytes"), budget, recovered=True)
    log.info("R13 %s: stored the rows of BigQuery job %s, which had run before (no new query)", plan.month,
             job.job_id)
    return True


def build_tx_meta(settings, store, runner, client, hour_index, registry, comets, months: list[str], *,
                  force: bool = False, requery: bool = False, dry_run: bool = False,
                  max_usd: float | None = None, max_gib: float | None = None) -> dict[str, Any]:
    """R13 for `months`: dry-run each month's query, check the total against the budget, then query and build.

    A month whose query answer is stored (for the same SQL, dataset, blocks and contracts) is not queried
    again unless `requery`; `force` rebuilds R13 from the stored answers (free). A month whose last job ran but
    whose rows were not stored has them fetched from that job first, free (not with `requery`).

    With `max_gib`, months are queried oldest first only while this run's estimates add up to no more than that
    many GiB (a free tier's TiB, say); the rest are left, and a later run, in this project or another (the
    stored answers do not depend on which project paid), queries them."""
    cfg = settings.bigquery
    if cfg is None:
        raise SystemExit("config/study.yaml has no `bigquery:` section")
    budget = Budget(cfg, settings.reports_dir, "tx-meta", max_usd)
    sql = query_sql(cfg.dataset)
    plans = [p for m in months if (p := plan_month(settings, store, registry, comets, hour_index, m)) is not None]
    pending = [p for p in plans if requery or not store.is_complete(store.partition(SOURCE, month=p.month),
                                                                    p.query_key(cfg.dataset))]
    saved = {} if requery else {p.month: job for p in pending if (job := _saved_job(store, p, cfg.dataset))}
    if dry_run:
        to_query = [p for p in pending if p.month not in saved]
    else:
        to_query = [p for p in pending if p.month not in saved
                    or not _recover(store, runner, p, cfg.dataset, budget, saved[p.month])]
    estimates: dict[str, int] = {}
    for p in to_query:
        estimates[p.month] = runner.dry_run(sql, p.query_params())
        budget.check_query(f"R13 {p.month}", estimates[p.month])
    left: list[str] = []  # months beyond this run's GiB, for a later run
    if max_gib is not None:
        allowed, used = int(max_gib * GIB), 0
        for i, p in enumerate(to_query):
            if used + estimates[p.month] > allowed:
                left = [q.month for q in to_query[i:]]
                break
            used += estimates[p.month]
        estimates = {m: e for m, e in estimates.items() if m not in left}
    total = sum(estimates.values())
    summary: dict[str, Any] = {"months": len(plans), "months_to_query": len(estimates), "gib_to_scan": gib(total),
                               "usd_at_list_price": budget.usd(total),
                               "note": "list price before the free TiB a month; dry runs cost nothing"}
    if max_gib is not None:
        summary["max_gib"] = max_gib
        summary["months_left_for_a_later_run"] = (f"{len(left)}: {left[0]} to {left[-1]}" if left else 0)
        if left:
            log.info("R13: %d months fit in %g GiB this run; %d (%s to %s) are left for a later run", len(estimates),
                     max_gib, len(left), left[0], left[-1])
    if dry_run:
        summary["gib_by_month"] = {m: gib(b) for m, b in estimates.items()}
        if saved:  # fetched free from the jobs that ran, unless BigQuery no longer has their rows
            summary["finished_jobs_to_fetch_first"] = sorted(saved)
        return summary
    budget.check_total(estimates)
    built = []
    for p in plans:
        if p.month in left:
            continue  # not queried in this run
        if p.month in estimates:
            estimate = estimates[p.month]

            def finished(job: Job, p=p, estimate=estimate) -> None:
                # Kept before the rows are downloaded: BigQuery bills the job whether or not they arrive.
                _save_job(store, p, cfg.dataset, job, estimate, cfg.project)
                budget.record(f"R13 {p.month}", job, dataset=cfg.dataset, estimate_bytes=estimate,
                              sql_sha256=sha256_text(sql))

            def cancelled(job: Job, p=p, estimate=estimate) -> None:
                budget.record(f"R13 {p.month} (cancelled)", job, dataset=cfg.dataset, estimate_bytes=estimate,
                              sql_sha256=sha256_text(sql))

            table, job = runner.run(sql, p.query_params(), max_bytes_billed=budget.cap(estimate),
                                    labels={"pipeline": "ch1runs", "table": "r13", "month": p.month},
                                    on_done=finished, on_cancel=cancelled)
            _store_answer(store, p, cfg.dataset, table, job, estimate, budget)
        built.append(build_r13_month(settings, store, client, hour_index, p,
                                     force=force or p.month in estimates or p.month in saved))
    summary["built"] = [b for b in built if b["status"] != "skipped (complete)"] or "all months already complete"
    return summary


# ---------------------------------------------------------------------------- bq-probe

PROBE_BLOCK = 17_000_000                    # mid-April 2023
PROBE_MONTH = ("2023-04-01", "2023-05-01")  # the partition it is in
# A month's filter on block_timestamp must cut a table's scan to at most this share of the whole: Ethereum has
# over a hundred months, so a pruned month scans about 1%; without pruning it scans all of it.
PRUNED_SHARE = 0.25


def _month_bounds() -> dict[str, dt.datetime]:
    start, stop = (dt.datetime.fromisoformat(d).replace(tzinfo=dt.UTC) for d in PROBE_MONTH)
    return {"start": start, "stop": stop}


def _pruning(runner, table: str) -> dict[str, Any]:
    """What a month's filter on block_timestamp saves, from two dry runs (free): one column of the whole table,
    and of one month. Tested rather than read from the metadata, which a view does not carry."""
    sql = f"SELECT block_number FROM `{table}`"
    whole = runner.dry_run(sql, {})
    month = runner.dry_run(sql + " WHERE block_timestamp >= @start AND block_timestamp < @stop", _month_bounds())
    return {"whole_bytes": whole, "month_bytes": month,
            "pruned": bool(whole) and month <= PRUNED_SHARE * whole}


def describe_dataset(settings, runner) -> dict[str, Any]:
    """The four tables the query reads: kind, columns, partitioning, clustering, size; the columns it lacks,
    those of a type that would round whole numbers, and tables a month's filter on block_timestamp does not prune
    (tested with dry runs: the dataset's tables are views, whose partitioning the metadata does not show)."""
    dataset = settings.bigquery.dataset
    present = set(runner.tables(dataset))
    out: dict[str, Any] = {"dataset": dataset, "tables": {}, "missing": {}, "rounding": {}, "unpartitioned": []}
    for name in TABLES:
        if name not in present:
            out["missing"][name] = ["(the whole table)"]
            continue
        info = runner.describe(f"{dataset}.{name}")
        out["tables"][name] = info
        types = {c["name"]: str(c["type"]).upper() for c in info["columns"]}
        lacking = [c for c in REQUIRED[name] if c not in types]
        if lacking:
            out["missing"][name] = lacking
        rounding = [f"{c} ({types[c]})" for c in WHOLE[name] if c in types and types[c] not in EXACT_TYPES]
        if rounding:
            out["rounding"][name] = rounding
        if "block_number" in types and "block_timestamp" in types:
            info["pruning"] = _pruning(runner, f"{dataset}.{name}")
            if not info["pruning"]["pruned"]:
                out["unpartitioned"].append(name)
    return out


def _dataset_ok(described: dict[str, Any]) -> bool:
    return not (described["missing"] or described["rounding"] or described["unpartitioned"])


def probe_markdown(ok: bool, report: dict[str, Any]) -> str:
    """reports/bigquery/probe.md: one PASS or FAIL line a step, then each table's columns."""
    d = report["dataset"]
    lines = ["# BigQuery probe (`ch1runs bq-probe`)", "", f"Overall: **{'PASS' if ok else 'FAIL'}**", "",
             f"PASS  credentials: project {report['project']}, jobs in {report['location']} ({report['library']})"]
    found = [t for t in TABLES if t in d["tables"]]
    lines.append(f"{'PASS' if len(found) == len(TABLES) else 'FAIL'}  tables in {d['dataset']}: "
                 f"{', '.join(found) or 'none'}")
    def pruned(t: str) -> str:
        p = d["tables"][t].get("pruning")
        return f"{t} {gib(p['month_bytes'])} of {gib(p['whole_bytes']):,} GiB" if p else f"{t} not tested"

    views = [t for t in found if str(d["tables"][t].get("kind") or "").upper() == "VIEW"]
    note = (f" ({', '.join(views)} {'is a view' if len(views) == 1 else 'are views'}, whose partitioning BigQuery "
            "does not show, hence dry runs)") if views else ""
    lines.append(f"{'FAIL' if d['unpartitioned'] else 'PASS'}  a month's filter on block_timestamp keeps the scan to "
                 f"that month (two dry runs a table, one month against the whole){note}: "
                 f"{'; '.join(pruned(t) for t in found) or 'none'}")
    if d["missing"]:
        lacking = "; ".join(f"{t} lacks {', '.join(c)}" for t, c in d["missing"].items())
        lines.append(f"FAIL  columns R13 reads: {lacking}")
    else:
        lines.append("PASS  columns R13 reads: all present")
    if d["rounding"]:
        rounding = "; ".join(f"{t}: {', '.join(c)}" for t, c in d["rounding"].items())
        lines.append(f"FAIL  whole numbers in exact types: {rounding} would round")
    else:
        lines.append("PASS  whole numbers in exact types (integer, numeric or text)")
    dry = report.get("dry_run")
    if isinstance(dry, dict):
        lines.append(f"PASS  dry run of R13's query for {dry['month']}: {dry['gib']} GiB, about "
                     f"${dry['usd_at_list_price']} at list price ({dry['lending_contracts']} lending contracts); "
                     "`ch1runs tx-meta --dry-run` estimates every month")
    elif dry:
        lines.append(f"INFO  dry run: {dry}")
    q = report.get("query")
    if q:
        agrees = q.get("endpoint_agrees")
        verdict = "PASS" if q["rows"] == 1 and agrees is not False else "FAIL"
        note = ("the endpoint agrees on its time and base fee" if agrees else
                "the endpoint DISAGREES on its time or base fee" if agrees is False else "no endpoint to compare with")
        lines.append(f"{verdict}  a tiny query (block {q['block']:,}): {q['rows']} row, {q['bytes_billed']:,} bytes "
                     f"billed; {note}")
    for name in found:
        t = d["tables"][name]
        if str(t.get("kind") or "").upper() == "VIEW":
            about = "A view: BigQuery reports no rows, size, partitioning or clustering for it"
        else:
            about = (f"{t['rows'] or 0:,} rows, {gib(t['bytes'] or 0):,} GiB; partitioning {t['partitioning']}; "
                     f"clustering {', '.join(t['clustering']) or 'none'}")
        p = t.get("pruning")
        if p:
            about += (f". One column scans {gib(p['whole_bytes']):,} GiB over the whole table and "
                      f"{gib(p['month_bytes'])} GiB for {PROBE_MONTH[0][:7]}")
        lines += ["", f"## {name}", "", about, "",
                  "| column | type | mode | read by R13 |", "| --- | --- | --- | --- |"]
        lines += [f"| {c['name']} | {c['type']} | {c['mode']} | {'yes' if c['name'] in REQUIRED[name] else ''} |"
                  for c in t["columns"]]
    return "\n".join(lines) + "\n"


def probe(settings, store, runner, client, hour_index, registry, comets, month: str) -> tuple[bool, dict[str, Any]]:
    """`ch1runs bq-probe`: credentials, the dataset's tables and columns and a dry run of one month's R13 query
    (all free), then one tiny query (billed at BigQuery's minimum, 10 MB a table) whose answer the endpoint
    checks. Needs the hour index and the registries (to know the month's blocks and contracts)."""
    cfg = settings.bigquery
    report: dict[str, Any] = {"project": cfg.project, "location": cfg.location, "library": runner.library}
    described = describe_dataset(settings, runner)
    report["dataset"] = described
    ok = _dataset_ok(described)
    if not described["missing"]:
        plan = plan_month(settings, store, registry, comets, hour_index, month, require_sources=False)
        if plan is None:
            report["dry_run"] = f"{month}: no lending contract yet"
        else:
            estimate = runner.dry_run(query_sql(cfg.dataset), plan.query_params())
            report["dry_run"] = {"month": month, "gib": gib(estimate),
                                 "usd_at_list_price": usd(estimate, cfg.price_usd_per_tib),
                                 "lending_contracts": len(plan.log_addresses)}
    if "blocks" not in described["tables"]:
        return False, report
    budget = Budget(cfg, settings.reports_dir, "bq-probe")
    tiny = (f"SELECT block_number, block_timestamp, CAST(base_fee_per_gas AS STRING) AS base_fee_per_gas "
            f"FROM `{cfg.dataset}.blocks` WHERE block_timestamp >= @start AND block_timestamp < @stop "
            "AND block_number = @block")
    params = {**_month_bounds(), "block": PROBE_BLOCK}
    table, job = runner.run(tiny, params, max_bytes_billed=budget.cap(runner.dry_run(tiny, params)),
                            labels={"pipeline": "ch1runs", "table": "probe"},
                            on_done=lambda j: budget.record("bq-probe", j, dataset=cfg.dataset))
    rows = table.to_pylist()
    found: dict[str, Any] = {"block": PROBE_BLOCK, "rows": len(rows), "bytes_billed": job.bytes_billed}
    if len(rows) == 1:
        found["timestamp"] = iso(int(rows[0]["block_timestamp"].timestamp()))
        found["base_fee_per_gas"] = _num(rows[0]["base_fee_per_gas"], "base_fee_per_gas")
        if client is not None:
            header = client.batch([("eth_getBlockByNumber", [to_hex(PROBE_BLOCK), False])])[0]
            found["endpoint_agrees"] = (found["timestamp"] == iso(int(header["timestamp"], 16))
                                        and found["base_fee_per_gas"] == int(header["baseFeePerGas"], 16))
            ok &= found["endpoint_agrees"]
    report["query"] = found
    return ok and len(rows) == 1, report
