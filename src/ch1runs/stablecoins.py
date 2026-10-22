"""Chunk 6: USDC and USDT issuance (the issuance part of R12), for the net-issuance control in the stablecoin
pools (design, equation (1)).

* USDC (Circle's FiatToken) logs Mint(minter, to, amount) and Burn(burner, amount) (circlefin/stablecoin-evm,
  contracts/v1/FiatTokenV1.sol); nothing else changes its total supply.
* USDT (Tether's TetherToken) logs Issue(amount) and Redeem(amount), which credit and debit its owner and log
  no Transfer, and DestroyedBlackFunds(user, balance), which removes a blacklisted holder's balance (the source
  verified on Etherscan); nothing else changes its total supply.

Tables:

* source/stablecoin_logs/month=…: those logs of both tokens, as returned (filtered on topic0);
* R12_stablecoin_supply/month=…: one row per event: the token, `kind` (mint, burn, or destroyed for
  DestroyedBlackFunds), the amount in the token's units (both have 6 decimals) and the account named;
* R12_stablecoin_total_supply/month=…: each token's totalSupply() at the month's first and last boundaries,
  read on-chain for the check (`qa issuance`) that the events account for every change in it.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

import numpy as np
import pyarrow as pa

from ch1runs.abi import DecodeError, EventRegistry, decode_log, decode_return, encode_call
from ch1runs.logs import extract_filtered_month, month_block_range
from ch1runs.multicall import Call, run_multicall
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import iter_months, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.stablecoins")

SOURCE = "source/stablecoin_logs"
R12_SUPPLY = "raw/R12_stablecoin_supply"
R12_TOTAL = "raw/R12_stablecoin_total_supply"

DECLARATIONS = {
    "fiat_token": ["Mint(address indexed minter, address indexed to, uint256 amount)",
                   "Burn(address indexed burner, uint256 amount)"],
    "tether": ["Issue(uint amount)", "Redeem(uint amount)",
               "DestroyedBlackFunds(address _blackListedUser, uint _balance)"],
}
EVENTS = EventRegistry(DECLARATIONS)
KIND = {"Mint": "mint", "Issue": "mint", "Burn": "burn", "Redeem": "burn", "DestroyedBlackFunds": "destroyed"}
SIGN = {"mint": 1, "burn": -1, "destroyed": -1}  # each kind's effect on the total supply

_TS = pa.timestamp("s", tz="UTC")
R12_SUPPLY_SCHEMA = pa.schema([
    pa.field("token", pa.string(), nullable=False),
    pa.field("contract", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("event", pa.string(), nullable=False),
    pa.field("kind", pa.string(), nullable=False),
    pa.field("amount", pa.string(), nullable=False),
    pa.field("account", pa.string()),
    pa.field("minter", pa.string()),
    pa.field("args_json", pa.string()),
])
R12_TOTAL_SCHEMA = pa.schema([
    pa.field("token", pa.string(), nullable=False),
    pa.field("contract", pa.string(), nullable=False),
    pa.field("snapshot_utc", _TS, nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("total_supply", pa.string()),
    pa.field("read_ok", pa.bool_(), nullable=False),
])


def _table(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


def _tokens(settings) -> dict[str, Any]:
    if not settings.issuance:
        raise SystemExit("config/sources.yaml has no `stablecoin_issuance:` section")
    return {t.address: t for t in settings.issuance}


def topics(settings) -> list[list[str]]:
    standards = sorted({t.standard for t in settings.issuance})
    return [sorted(s.topic0 for st in standards for s in EVENTS.specs(st))]


def issuance_months(settings, first: str | None = None, last: str | None = None) -> list[str]:
    """The months from the start of the event history (`extraction.history_start`) to the window's end."""
    months = iter_months(settings.history_start, settings.extraction_end)
    return [m for m in months if (not first or m >= first) and (not last or m <= last)]


def month_bounds(hour_index, month: str) -> tuple[int, int]:
    """The boundaries that open and close `month`, clipped to the hour index."""
    return (max(to_unix(month_start(month)), hour_index.first_unix),
            min(to_unix(next_month_start(month)), hour_index.last_unix))


def extract_issuance_month(settings, client, store, hour_index, month: str, *, force: bool = False) -> dict:
    out = extract_filtered_month(settings, client, store, hour_index, SOURCE, month, list(_tokens(settings)),
                                 topics(settings), name="source_stablecoin_logs", force=force)
    return {"step": "logs", **out}


def _row(base: dict[str, Any], name: str, v: dict[str, Any]) -> dict[str, Any]:
    row = {**base, "kind": KIND[name]}
    if name == "Mint":
        row.update(amount=str(v["amount"]), account=v["to"], minter=v["minter"])
    elif name == "Burn":
        row.update(amount=str(v["amount"]), account=v["burner"])
    elif name == "DestroyedBlackFunds":
        row.update(amount=str(v["_balance"]), account=v["_blackListedUser"])
    else:  # Issue, Redeem: the owner's balance moves, and the event names no account
        row.update(amount=str(v["amount"]))
    row["args_json"] = json.dumps({k: str(x) if isinstance(x, int) else x for k, x in v.items()}, sort_keys=True)
    return row


def decode_issuance_month(settings, store, hour_index, month: str, *, force: bool = False) -> dict[str, Any]:
    src = store.partition(SOURCE, month=month)
    if not store.is_complete(src):
        return {"step": "decode", "month": month, "status": "no source logs (run `ch1runs stablecoin-supply`)"}
    out = store.partition(R12_SUPPLY, month=month)
    expect = {"source_sha256": store.manifest(src).get("sha256")}
    if not force and store.is_complete(out, expect):
        return {"step": "decode", "month": month, "status": "skipped (complete)"}
    tokens = _tokens(settings)
    tab = store.read(src)
    c = tab.to_pydict()
    hours = hour_index.hour_of(np.asarray(c["block_number"], dtype=np.int64)) if tab.num_rows else []
    rows = []
    unknown: Counter = Counter()
    errors: Counter = Counter()
    for i in range(tab.num_rows):
        token = tokens.get(c["address"][i])
        topics_ = [c["topic0"][i], c["topic1"][i], c["topic2"][i], c["topic3"][i]]
        spec = EVENTS.lookup(token.standard, topics_[0], sum(t is not None for t in topics_)) if token else None
        if spec is None:
            unknown[(c["address"][i], topics_[0])] += 1
            continue
        try:
            values = decode_log(spec, topics_, c["data"][i])
        except DecodeError:
            errors[(token.key, spec.name)] += 1
            continue
        base = {"token": token.key, "contract": token.address, "block_number": c["block_number"][i],
                "hour_utc": int(hours[i]), "transaction_hash": c["transaction_hash"][i],
                "transaction_index": c["transaction_index"][i], "log_index": c["log_index"][i], "event": spec.name}
        rows.append(_row(base, spec.name, values))
    counts = Counter((r["token"], r["event"]) for r in rows)
    params = {**expect, "month": month, "unknown_logs": sum(unknown.values()), "decode_errors": sum(errors.values()),
              "events": {f"{t} {e}": n for (t, e), n in sorted(counts.items())}}
    store.write(_table(rows, R12_SUPPLY_SCHEMA), out, name="R12_stablecoin_supply", params=params,
                inputs=[src, store.partition(R01, month=month)])
    log.info("stablecoin decode %s: %d events; %d unknown, %d errors", month, len(rows), sum(unknown.values()),
             sum(errors.values()))
    return {"step": "decode", "month": month, "status": "built", "events": len(rows),
            "unknown": sum(unknown.values()), "errors": sum(errors.values())}


def read_total_supply_month(settings, client, store, hour_index, month: str, *, force: bool = False) -> dict:
    """Each token's totalSupply() at the boundaries that open and close the month."""
    if month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix) is None:
        return {"step": "reads", "month": month, "status": "outside hour index"}
    tokens = _tokens(settings)
    bounds = month_bounds(hour_index, month)
    blocks = [hour_index.block_before(t) for t in bounds]
    path = store.partition(R12_TOTAL, month=month)
    expect = {"blocks": blocks, "tokens": sorted(tokens)}
    if not force and store.is_complete(path, expect):
        return {"step": "reads", "month": month, "status": "skipped (complete)"}
    rows = []
    for t, block in zip(bounds, blocks, strict=True):
        calls = [Call(a, encode_call("totalSupply()"), a) for a in sorted(tokens)]
        for res in run_multicall(client, settings.rpc.multicall.address, calls, block,
                                 settings.rpc.multicall.max_calls_per_multicall):
            ok = res.success and len(res.data) == 32
            rows.append({"token": tokens[res.key].key, "contract": res.key, "snapshot_utc": t, "block_number": block,
                         "total_supply": str(decode_return(["uint256"], res.data)[0]) if ok else None,
                         "read_ok": ok})
    failed = sum(not r["read_ok"] for r in rows)
    store.write(_table(rows, R12_TOTAL_SCHEMA), path, name="R12_stablecoin_total_supply",
                params={**expect, "month": month, "failed": failed}, inputs=[store.partition(R01, month=month)])
    return {"step": "reads", "month": month, "status": "built", "failed": failed}


def build_issuance(settings, client, store, hour_index, months: list[str], *, force: bool = False) -> list[dict]:
    out = []
    for month in months:
        out.append(extract_issuance_month(settings, client, store, hour_index, month, force=force))
        out.append(decode_issuance_month(settings, store, hour_index, month, force=force))
        out.append(read_total_supply_month(settings, client, store, hour_index, month, force=force))
    return out
