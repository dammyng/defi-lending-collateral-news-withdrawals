"""Chunk 6: Morpho Blue borrows, repayments and liquidations (R19), for the pure-supplier check.

Morpho Blue is one contract that holds every market; a market is a loan token, a collateral token, an
oracle, an interest-rate model and a liquidation LTV, and its id is their hash. A borrower's debt in a
market is held as borrow shares: Borrow adds the shares it mints to `onBehalf`, Repay takes the shares it
burns from `onBehalf`, and Liquidate takes the repaid shares, and any bad-debt shares written off, from
`borrower` (morpho-org/morpho-blue, src/Morpho.sol). Nothing else moves them, and they are whole numbers, so
the events give every position exactly, with no index: interest raises what a share is worth, not the
number of shares.

* source/morpho_logs/month=…: Morpho Blue's CreateMarket, Borrow, Repay and Liquidate logs, as returned
  (filtered on topic0, so the far busier AccrueInterest, Supply and Withdraw logs are not read);
* R19_morpho_borrows/month=…: one row per Borrow, Repay or Liquidate, with the change it makes to the
  borrower's borrow shares (`borrow_shares_change`, signed);
* R19_morpho_markets/month=…: one row per market created in the month, with its parameters;
* R19_morpho_reads/month=…: at the month's last boundary B(T), the totals of every market created by then
  (`market(id)`) and the positions (`position(id, user)`) of a sample of the month's borrowers, read
  on-chain for the check (`qa morpho`) that the events add up to the contract's own figures.

Amounts and shares are exact decimal strings; assets are in the loan token's units, shares in Morpho's
(10^6 virtual shares to a unit of assets at a market's start).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from typing import Any

import numpy as np
import pyarrow as pa

from ch1runs.abi import DecodeError, EventRegistry, decode_log, decode_return, encode_call
from ch1runs.logs import extract_filtered_month, month_block_range
from ch1runs.multicall import Call, run_multicall
from ch1runs.registry import find_deploy_block
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import iter_months, month_key, next_month_start, to_unix

log = logging.getLogger("ch1runs.morpho")

SOURCE = "source/morpho_logs"
R19 = "raw/R19_morpho_borrows"
R19_MARKETS = "raw/R19_morpho_markets"
R19_READS = "raw/R19_morpho_reads"
SAMPLE = 25  # positions read at each month's end

# morpho-org/morpho-blue, main branch, src/libraries/EventsLib.sol (read 22 Oct 2026). Morpho Blue is immutable.
DECLARATIONS = [
    "CreateMarket(Id indexed id, MarketParams marketParams)",
    "Borrow(Id indexed id, address caller, address indexed onBehalf, address indexed receiver, uint256 assets, uint256 shares)",  # noqa: E501
    "Repay(Id indexed id, address indexed caller, address indexed onBehalf, uint256 assets, uint256 shares)",
    "Liquidate(Id indexed id, address indexed caller, address indexed borrower, uint256 repaidAssets, uint256 repaidShares, uint256 seizedAssets, uint256 badDebtAssets, uint256 badDebtShares)",  # noqa: E501
]
EVENTS = EventRegistry({"morpho": DECLARATIONS})
TOPICS = [[s.topic0 for s in EVENTS.specs("morpho")]]

_TS = pa.timestamp("s", tz="UTC")
R19_SCHEMA = pa.schema([
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("event", pa.string(), nullable=False),
    pa.field("market_id", pa.string(), nullable=False),
    pa.field("borrower", pa.string(), nullable=False),
    pa.field("caller", pa.string()),
    pa.field("receiver", pa.string()),
    pa.field("assets", pa.string()),
    pa.field("shares", pa.string()),
    pa.field("seized_assets", pa.string()),
    pa.field("bad_debt_assets", pa.string()),
    pa.field("bad_debt_shares", pa.string()),
    pa.field("borrow_shares_change", pa.string(), nullable=False),
    pa.field("args_json", pa.string()),
])
R19_MARKETS_SCHEMA = pa.schema([
    pa.field("market_id", pa.string(), nullable=False),
    pa.field("loan_token", pa.string()),
    pa.field("collateral_token", pa.string()),
    pa.field("oracle", pa.string()),
    pa.field("irm", pa.string()),
    pa.field("lltv", pa.string()),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("log_index", pa.int32(), nullable=False),
])
R19_READS_SCHEMA = pa.schema([
    pa.field("snapshot_utc", _TS, nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("kind", pa.string(), nullable=False),
    pa.field("market_id", pa.string(), nullable=False),
    pa.field("borrower", pa.string()),
    pa.field("total_supply_assets", pa.string()),
    pa.field("total_supply_shares", pa.string()),
    pa.field("total_borrow_assets", pa.string()),
    pa.field("total_borrow_shares", pa.string()),
    pa.field("last_update", pa.int64()),
    pa.field("fee", pa.string()),
    pa.field("supply_shares", pa.string()),
    pa.field("borrow_shares", pa.string()),
    pa.field("collateral", pa.string()),
    pa.field("read_ok", pa.bool_(), nullable=False),
])

_MARKET_READ = ["uint128"] * 6       # totalSupplyAssets, totalSupplyShares, totalBorrowAssets, totalBorrowShares,
#                                      lastUpdate, fee
_POSITION_READ = ["uint256", "uint128", "uint128"]  # supplyShares, borrowShares, collateral


def _s(x: int | None) -> str | None:
    return None if x is None else str(int(x))


def _json(values: dict[str, Any]) -> str:
    def conv(v):
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, int):
            return str(v)
        if isinstance(v, (list, tuple)):
            return [conv(x) for x in v]
        return v
    return json.dumps({k: conv(v) for k, v in values.items()}, sort_keys=True)


def _table(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


# ---------------------------------------------------------------------------- months

def deploy_block(settings, client, hour_index) -> int:
    """Morpho Blue's deployment block: from config/sources.yaml, else found by searching eth_getCode."""
    cfg = settings.morpho
    if cfg is None:
        raise SystemExit("config/sources.yaml has no `morpho_blue:` section")
    if cfg.deploy_block is not None:
        return int(cfg.deploy_block)
    return find_deploy_block(client, cfg.address, hour_index.block_before(hour_index.last_unix))


def morpho_months(settings, hour_index, deploy: int, first: str | None = None, last: str | None = None) -> list[str]:
    """The months from Morpho Blue's deployment to the end of the extraction window."""
    if deploy > hour_index.block_before(hour_index.last_unix):
        return []
    start = month_key(int(hour_index.hour_of([max(deploy, int(hour_index.blocks[0]) + 1)])[0]))
    months = [m for m in iter_months(settings.index_start, settings.extraction_end) if m >= start]
    return [m for m in months if (not first or m >= first) and (not last or m <= last)]


def month_end(hour_index, month: str) -> int:
    """The boundary that closes `month` (the index's last boundary, for a month it does not cover in full)."""
    return min(to_unix(next_month_start(month)), hour_index.last_unix)


# ---------------------------------------------------------------------------- logs and decoding

def extract_morpho_month(settings, client, store, hour_index, month: str, deploy: int, *,
                         force: bool = False) -> dict[str, Any]:
    out = extract_filtered_month(settings, client, store, hour_index, SOURCE, month, [settings.morpho.address],
                                 TOPICS, name="source_morpho_logs", start_block=deploy, force=force)
    return {"step": "logs", **out}


def _borrow_row(base: dict[str, Any], name: str, v: dict[str, Any]) -> dict[str, Any]:
    row = dict(base)
    if name == "Liquidate":
        row.update(borrower=v["borrower"], caller=v["caller"], assets=_s(v["repaidAssets"]),
                   shares=_s(v["repaidShares"]), seized_assets=_s(v["seizedAssets"]),
                   bad_debt_assets=_s(v["badDebtAssets"]), bad_debt_shares=_s(v["badDebtShares"]),
                   borrow_shares_change=str(-(v["repaidShares"] + v["badDebtShares"])))
    else:
        sign = 1 if name == "Borrow" else -1
        row.update(borrower=v["onBehalf"], caller=v["caller"], receiver=v.get("receiver"), assets=_s(v["assets"]),
                   shares=_s(v["shares"]), borrow_shares_change=str(sign * v["shares"]))
    row["args_json"] = _json(v)
    return row


def decode_morpho_month(settings, store, hour_index, month: str, *, force: bool = False) -> dict[str, Any]:
    """R19 and the month's new markets, from the stored logs."""
    src = store.partition(SOURCE, month=month)
    if not store.is_complete(src):
        return {"step": "decode", "month": month, "status": "no source logs (run `ch1runs morpho-borrows`)"}
    outputs = {R19: store.partition(R19, month=month), R19_MARKETS: store.partition(R19_MARKETS, month=month)}
    expect = {"source_sha256": store.manifest(src).get("sha256")}
    if not force and all(store.is_complete(p, expect) for p in outputs.values()):
        return {"step": "decode", "month": month, "status": "skipped (complete)"}
    address = settings.morpho.address
    tab = store.read(src)
    c = tab.to_pydict()
    hours = hour_index.hour_of(np.asarray(c["block_number"], dtype=np.int64)) if tab.num_rows else []
    rows, markets = [], []
    unknown: Counter = Counter()
    errors: Counter = Counter()
    for i in range(tab.num_rows):
        topics = [c["topic0"][i], c["topic1"][i], c["topic2"][i], c["topic3"][i]]
        spec = EVENTS.lookup("morpho", topics[0], sum(t is not None for t in topics))
        if spec is None or c["address"][i] != address:
            unknown[(c["address"][i], topics[0])] += 1
            continue
        try:
            values = decode_log(spec, topics, c["data"][i])
        except DecodeError:
            errors[spec.name] += 1
            continue
        base = {"block_number": c["block_number"][i], "hour_utc": int(hours[i]),
                "transaction_hash": c["transaction_hash"][i], "transaction_index": c["transaction_index"][i],
                "log_index": c["log_index"][i], "event": spec.name, "market_id": values["id"]}
        if spec.name == "CreateMarket":
            loan, collateral, oracle, irm, lltv = values["marketParams"]
            markets.append({**base, "loan_token": loan, "collateral_token": collateral, "oracle": oracle, "irm": irm,
                            "lltv": _s(lltv)})
        else:
            rows.append(_borrow_row(base, spec.name, values))
    params = {**expect, "month": month, "unknown_logs": sum(unknown.values()), "decode_errors": sum(errors.values()),
              "events": dict(Counter(r["event"] for r in rows)), "markets_created": len(markets)}
    inputs = [src, store.partition(R01, month=month)]
    store.write(_table(rows, R19_SCHEMA), outputs[R19], name="R19_morpho_borrows", params=params, inputs=inputs)
    store.write(_table(markets, R19_MARKETS_SCHEMA), outputs[R19_MARKETS], name="R19_morpho_markets", params=params,
                inputs=inputs)
    log.info("morpho decode %s: %d borrow events, %d markets created; %d unknown, %d errors", month, len(rows),
             len(markets), sum(unknown.values()), sum(errors.values()))
    return {"step": "decode", "month": month, "status": "built", "events": len(rows), "markets": len(markets),
            "unknown": sum(unknown.values()), "errors": sum(errors.values())}


# ---------------------------------------------------------------------------- reads at the month's end

def sample_pairs(rows: list[dict[str, Any]], month: str, n: int = SAMPLE) -> list[tuple[str, str]]:
    """Up to n (market, borrower) pairs active in the month, the same whoever runs it: those whose hash of the
    month, market and borrower is smallest."""
    pairs = sorted({(r["market_id"], r["borrower"]) for r in rows})
    return sorted(pairs, key=lambda p: hashlib.sha256(f"{month}|{p[0]}|{p[1]}".encode()).hexdigest())[:n]


def _markets_by(store, block: int) -> list[str]:
    tab = store.read_all(R19_MARKETS, columns=["market_id", "block_number"])
    if tab is None:
        return []
    return sorted(m for m, b in zip(tab["market_id"].to_pylist(), tab["block_number"].to_pylist(), strict=True)
                  if b <= block)


def read_morpho_month(settings, client, store, hour_index, month: str, *, force: bool = False) -> dict[str, Any]:
    """Every market's totals, and the sampled positions, at the month's last boundary."""
    r19 = store.partition(R19, month=month)
    if not store.is_complete(r19):
        return {"step": "reads", "month": month, "status": "not decoded"}
    t = month_end(hour_index, month)
    block = hour_index.block_before(t)
    markets = _markets_by(store, block)
    rows = store.read(r19, columns=["market_id", "borrower"]).to_pylist()
    pairs = sample_pairs(rows, month)
    path = store.partition(R19_READS, month=month)
    expect = {"block": block, "r19_sha256": store.manifest(r19).get("sha256"),
              "markets_sha256": hashlib.sha256(",".join(markets).encode()).hexdigest(),
              "pairs": [list(p) for p in pairs]}
    if not force and store.is_complete(path, expect):
        return {"step": "reads", "month": month, "status": "skipped (complete)"}
    address, max_calls = settings.morpho.address, settings.rpc.multicall.max_calls_per_multicall
    calls = [Call(address, encode_call("market(bytes32)", bytes.fromhex(m[2:])), ("market", m, None))
             for m in markets]
    calls += [Call(address, encode_call("position(bytes32,address)", bytes.fromhex(m[2:]), b), ("position", m, b))
              for m, b in pairs]
    results = run_multicall(client, settings.rpc.multicall.address, calls, block, max_calls) if calls else []
    out = []
    for res in results:
        kind, market, borrower = res.key
        row: dict[str, Any] = {"snapshot_utc": t, "block_number": block, "kind": kind, "market_id": market,
                               "borrower": borrower, "read_ok": False}
        types = _MARKET_READ if kind == "market" else _POSITION_READ
        if res.success and len(res.data) == 32 * len(types):
            values = decode_return(types, res.data)
            if kind == "market":
                row.update(total_supply_assets=_s(values[0]), total_supply_shares=_s(values[1]),
                           total_borrow_assets=_s(values[2]), total_borrow_shares=_s(values[3]),
                           last_update=int(values[4]), fee=_s(values[5]))
            else:
                row.update(supply_shares=_s(values[0]), borrow_shares=_s(values[1]), collateral=_s(values[2]))
            row["read_ok"] = True
        out.append(row)
    failed = sum(not r["read_ok"] for r in out)
    store.write(_table(out, R19_READS_SCHEMA), path, name="R19_morpho_reads",
                params={**expect, "month": month, "snapshot_utc": t, "markets": len(markets), "failed": failed},
                inputs=[r19, *store.files(R19_MARKETS), store.partition(R01, month=month)])
    log.info("morpho reads %s: %d markets and %d positions at block %d (%d failed)", month, len(markets),
             len(pairs), block, failed)
    return {"step": "reads", "month": month, "status": "built", "markets": len(markets), "positions": len(pairs),
            "failed": failed}


def build_morpho(settings, client, store, hour_index, months: list[str], deploy: int, *,
                 force: bool = False) -> list[dict[str, Any]]:
    """Logs, R19 and the month-end reads, month by month in order (a month's reads need every market created
    by then, so the months before it must be decoded first)."""
    out = []
    for month in months:
        out.append(extract_morpho_month(settings, client, store, hour_index, month, deploy, force=force))
        out.append(decode_morpho_month(settings, store, hour_index, month, force=force))
        out.append(read_morpho_month(settings, client, store, hour_index, month, force=force))
    return out


def missing_months(store, settings, hour_index, deploy: int) -> list[str]:
    """Months from the deployment whose R19 is missing (a later month's reads need the markets of all of them)."""
    return [m for m in morpho_months(settings, hour_index, deploy)
            if month_block_range(hour_index, m, hour_index.first_unix, hour_index.last_unix)
            and not store.is_complete(store.partition(R19, month=m))]
