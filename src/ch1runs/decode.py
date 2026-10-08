"""Chunk 2: decode raw logs into R02 (pool events), R03 (token events) and R04
(configuration, rate and upgrade events).

Routing: pool events go to R02; aToken and debt-token events to R03, except
events named Upgraded, AdminChanged or Initialized (proxy upgrades and token
initialisation), which go to R04 with every other configuration, oracle and
rate event, whichever contract emits them.

Rules:
* Integers are stored exactly, as decimal strings (uint256 does not fit int64).
* Addresses are lower-case hex.
* Every row keeps its full decoded arguments in `args_json`, so nothing the
  event said is lost by the column layout.
* Logs whose topic is unknown for their contract role are counted, not dropped:
  they stay in data/source/logs and appear in the QA report.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ch1runs.abi import DecodeError, decode_log, parse_event
from ch1runs.events_aave import CONFIG_ROLES, PROXY, TOKEN_ROLES
from ch1runs.events_aave import REGISTRY as EVENTS
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.logs import month_block_range
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import bytes32_text, snake

log = logging.getLogger("ch1runs.decode")

R02 = "raw/R02_lending_pool_logs"
R03 = "raw/R03_lending_token_logs"
R04 = "raw/R04_lending_config_logs"

PROXY_NAMES = {parse_event(d).name for d in PROXY}

_TS = pa.timestamp("s", tz="UTC")
_COMMON = [
    pa.field("market", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("contract", pa.string(), nullable=False),
    pa.field("event", pa.string(), nullable=False),
]

# R02: one row per pool event. Columns are the snake_case names of event
# parameters; 'asset' (FlashLoan, IsolationModeTotalDebtUpdated) is stored as
# 'reserve', and DeficitCreated also fills 'reserve' with its debt asset.
R02_FIELDS = [
    ("reserve", pa.string()), ("user", pa.string()), ("on_behalf_of", pa.string()), ("to_address", pa.string()),
    ("repayer", pa.string()), ("amount", pa.string()), ("interest_rate_mode", pa.int16()),
    ("borrow_rate", pa.string()), ("referral_code", pa.int32()), ("use_a_tokens", pa.bool_()),
    ("liquidity_rate", pa.string()), ("stable_borrow_rate", pa.string()), ("variable_borrow_rate", pa.string()),
    ("liquidity_index", pa.string()), ("variable_borrow_index", pa.string()),
    ("collateral_asset", pa.string()), ("debt_asset", pa.string()), ("debt_to_cover", pa.string()),
    ("liquidated_collateral_amount", pa.string()), ("liquidator", pa.string()), ("receive_a_token", pa.bool_()),
    ("category_id", pa.int16()), ("target", pa.string()), ("initiator", pa.string()), ("premium", pa.string()),
    ("amount_minted", pa.string()), ("total_debt", pa.string()), ("amount_created", pa.string()),
    ("amount_covered", pa.string()), ("caller", pa.string()), ("backer", pa.string()), ("fee", pa.string()),
    ("position_manager", pa.string()), ("args_json", pa.string()),
]

# R03: one row per aToken / debt-token event.
R03_FIELDS = [
    ("token_type", pa.string()), ("reserve", pa.string()), ("from_address", pa.string()), ("to_address", pa.string()),
    ("caller", pa.string()), ("on_behalf_of", pa.string()), ("target", pa.string()), ("owner", pa.string()),
    ("spender", pa.string()), ("user", pa.string()), ("value", pa.string()), ("balance_increase", pa.string()),
    ("index", pa.string()), ("amount", pa.string()), ("current_balance", pa.string()), ("new_rate", pa.string()),
    ("avg_stable_rate", pa.string()), ("new_total_supply", pa.string()), ("from_user", pa.string()),
    ("to_user", pa.string()), ("args_json", pa.string()),
]

# R04: long format, one row per changed parameter.
R04_FIELDS = [
    ("contract_role", pa.string()), ("asset", pa.string()), ("category_id", pa.int16()),
    ("parameter", pa.string()), ("old_value", pa.string()), ("new_value", pa.string()), ("args_json", pa.string()),
]


def _schema(fields: list[tuple[str, pa.DataType]]) -> pa.Schema:
    return pa.schema(_COMMON + [pa.field(n, t) for n, t in fields])


R02_SCHEMA, R03_SCHEMA, R04_SCHEMA = _schema(R02_FIELDS), _schema(R03_FIELDS), _schema(R04_FIELDS)

_RENAME = {"from": "from_address", "to": "to_address", "asset": "reserve", "positionManager": "position_manager"}
_INT_TYPES = (pa.int16(), pa.int32(), pa.int64())


def _cell(value: Any, typ: pa.DataType) -> Any:
    """Convert a decoded value to the column type (big ints become strings)."""
    if value is None:
        return None
    if typ == pa.string():
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)
    if typ in _INT_TYPES:
        return int(value)
    if typ == pa.bool_():
        return bool(value)
    return value


def _json(values: dict[str, Any]) -> str:
    return json.dumps({k: (str(v) if isinstance(v, int) and not isinstance(v, bool) else v)
                       for k, v in values.items()}, sort_keys=True)


class _Rows:
    """Column builder that turns every 100,000 rows into an Arrow batch, so months with
    millions of token events do not sit in memory as Python objects."""

    FLUSH = 100_000

    def __init__(self, schema: pa.Schema):
        self.schema = schema
        self.batches: list[pa.RecordBatch] = []
        self.count = 0
        self._reset()

    def _reset(self) -> None:
        self.cols: dict[str, list] = {f.name: [] for f in self.schema}

    def add(self, row: dict[str, Any]) -> None:
        for f in self.schema:
            value = row.get(f.name)
            self.cols[f.name].append(value if f.name == "hour_utc" else _cell(value, f.type))
        self.count += 1
        if len(self.cols["market"]) >= self.FLUSH:
            self._flush()

    def _flush(self) -> None:
        if self.cols["market"]:
            self.batches.append(pa.RecordBatch.from_arrays(
                [pa.array(self.cols[f.name], f.type) for f in self.schema], schema=self.schema))
            self._reset()

    def __len__(self) -> int:
        return self.count

    def table(self) -> pa.Table:
        self._flush()
        return pa.Table.from_batches(self.batches, schema=self.schema) if self.batches else self.schema.empty_table()


def _pool_row(base: dict[str, Any], name: str, values: dict[str, Any]) -> dict[str, Any]:
    row = dict(base)
    for k, v in values.items():
        row[_RENAME.get(k, snake(k))] = v
    if name == "DeficitCreated":
        row["reserve"] = values.get("debtAsset")
    row["args_json"] = _json(values)
    return row


def _token_row(base: dict[str, Any], values: dict[str, Any], info) -> dict[str, Any]:
    row = dict(base)
    row["token_type"] = info.role
    row["reserve"] = info.reserve
    for k, v in values.items():
        col = {"from": "from_address", "to": "to_address"}.get(k, snake(k))
        if col == "reserve":  # never overwrite the token's own reserve
            continue
        row[col] = v
    row["args_json"] = _json(values)
    return row


def _config_rows(base: dict[str, Any], role: str, name: str, values: dict[str, Any]) -> list[dict[str, Any]]:
    """Explode an event into one row per parameter; old*/new* pairs share a row."""
    shared = dict(base)
    shared["contract_role"] = role
    shared["args_json"] = _json(values)
    rest = dict(values)
    for key in ("asset", "reserve"):
        if key in rest:
            shared["asset"] = rest.pop(key)
    if "categoryId" in rest:
        shared["category_id"] = rest.pop("categoryId")
    if "id" in rest and isinstance(rest["id"], str):
        rest["id"] = bytes32_text(rest["id"])
    rows, used = [], set()
    for key in list(rest):
        if key.startswith("old") and len(key) > 3:
            suffix = key[3:]
            new_key = "new" + suffix
            if new_key in rest:
                rows.append({**shared, "parameter": snake(suffix), "old_value": rest[key], "new_value": rest[new_key]})
                used |= {key, new_key}
    for key, value in rest.items():
        if key not in used:
            rows.append({**shared, "parameter": snake(key), "old_value": None, "new_value": value})
    if not rows:
        rows.append({**shared, "parameter": None, "old_value": None, "new_value": None})
    return rows


def decode_market_month(
    settings, store, registry, hour_index, market: str, month: str, *, force: bool = False
) -> dict[str, Any]:
    src = store.partition(LOGS_TABLE, market=market, month=month)
    if not store.is_complete(src):
        first = registry.first_block(market)
        rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
        if rng is None:
            return {"market": market, "month": month, "status": "outside hour index"}
        if first is None or rng[1] < first:
            return {"market": market, "month": month, "status": "market not deployed yet"}
        return {"market": market, "month": month, "status": "no source logs (run `ch1runs logs`)"}
    src_sha = store.manifest(src).get("sha256")
    outputs = {name: store.partition(name, market=market, month=month) for name in (R02, R03, R04)}
    expect = {"source_sha256": src_sha}
    if not force and all(store.is_complete(p, expect) for p in outputs.values()):
        return {"market": market, "month": month, "status": "skipped (complete)"}

    roles = registry.roles(market)
    pool_rows, token_rows, config_rows = _Rows(R02_SCHEMA), _Rows(R03_SCHEMA), _Rows(R04_SCHEMA)
    unknown: Counter = Counter()
    errors: Counter = Counter()
    pf = pq.ParquetFile(src)
    for batch in pf.iter_batches(batch_size=200_000):
        cols = batch.to_pydict()
        hours = hour_index.hour_of(np.asarray(cols["block_number"], dtype=np.int64)) if batch.num_rows else []
        for i in range(batch.num_rows):
            address = cols["address"][i]
            info = roles.get(address)
            topics = [cols["topic0"][i], cols["topic1"][i], cols["topic2"][i], cols["topic3"][i]]
            n_topics = sum(t is not None for t in topics)
            role = info.role if info else "unknown"
            spec = EVENTS.lookup(role, topics[0], n_topics) if info else None
            if spec is None:
                unknown[(address, role, topics[0])] += 1
                continue
            try:
                values = decode_log(spec, topics, cols["data"][i])
            except DecodeError:
                errors[(address, role, spec.name)] += 1
                continue
            base = {
                "market": market,
                "block_number": cols["block_number"][i],
                "hour_utc": int(hours[i]),
                "transaction_hash": cols["transaction_hash"][i],
                "transaction_index": cols["transaction_index"][i],
                "log_index": cols["log_index"][i],
                "contract": address,
                "event": spec.name,
            }
            if spec.name in PROXY_NAMES or role in CONFIG_ROLES:
                for row in _config_rows(base, role, spec.name, values):
                    config_rows.add(row)
            elif role in TOKEN_ROLES:
                token_rows.add(_token_row(base, values, info))
            else:  # pool
                pool_rows.add(_pool_row(base, spec.name, values))

    params = {**expect, "market": market, "month": month,
              "unknown_logs": sum(unknown.values()), "decode_errors": sum(errors.values())}
    inputs = [src, store.partition(R01, month=month), store.file("registry", "market_addresses.parquet")]
    for name, rows in ((R02, pool_rows), (R03, token_rows), (R04, config_rows)):
        store.write(rows.table(), outputs[name], name=name.split("/")[-1], params=params, inputs=inputs)
    qa = {
        "unknown": [{"address": a, "role": r, "topic0": t, "count": c} for (a, r, t), c in unknown.most_common()],
        "errors": [{"address": a, "role": r, "event": e, "count": c} for (a, r, e), c in errors.most_common()],
    }
    qa_path = settings.reports_dir / "qa" / "decode" / market / f"{month}.json"
    qa_path.parent.mkdir(parents=True, exist_ok=True)
    qa_path.write_text(json.dumps(qa, indent=2))
    log.info("decode %s %s: R02 %d, R03 %d, R04 %d rows; %d unknown, %d errors",
             market, month, len(pool_rows), len(token_rows), len(config_rows),
             sum(unknown.values()), sum(errors.values()))
    return {"market": market, "month": month, "status": "built", "R02": len(pool_rows), "R03": len(token_rows),
            "R04": len(config_rows), "unknown": sum(unknown.values()), "errors": sum(errors.values())}
