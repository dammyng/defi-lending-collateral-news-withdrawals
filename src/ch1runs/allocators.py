"""Chunk 12: the allocators' own flows and idle cash (R20), for the paper's cash-hoarding analysis (decided on 27
October 2026, docs/decisions.md, second table: the analogue of Morris, Shim and Shin (2017) for discretionary
allocators, ERC-4626 vaults that hold a position in a study pool).

Tables:

* raw/R20_vaults.parquet: the vaults: R15's wallets of type `vault` (asset() and totalAssets() answer) with a
  balance change in a study pool (D1), each with its asset (R15's probe), the asset's decimals, and the first and last
  hours of its study-pool events;
* source/vault_logs/month=...: their ERC-4626 Deposit and Withdraw logs, as returned (filtered on topic0);
* raw/R20_vault_flows/month=...: those logs decoded, one row per event: the vault, `kind` (deposit or redemption),
  the assets (in the asset's units) and shares, and the accounts named;
* raw/R20_vault_cash/month=...: each vault's idle cash, its balance of its own asset, and its totalAssets(), at the
  end of each day (the last block before 00:00 UTC of the next), from 31 days before its first study-pool event (or
  the start of the hourly state) to the end of the data.

The Spark Liquidity Layer, a single allocator with no ERC-4626 depositors, is described apart, from D1. Which vaults
are wrappers whose only asset is one aToken, left out of the analysis by the decision, is the analysis's to say from
these tables (their idle cash nil and one study pool's balance making up their total assets), not this module's.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.abi import DecodeError, EventRegistry, decode_log, decode_return, encode_call
from ch1runs.labels import R15, R15_INTERFACES
from ch1runs.logs import extract_filtered_month, month_block_range
from ch1runs.multicall import Call, run_multicalls
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import iter_months, month_start, next_month_start, to_unix, unix_seconds

log = logging.getLogger("ch1runs.allocators")

VAULTS = ("raw", "R20_vaults.parquet")
SOURCE = "source/vault_logs"
FLOWS = "raw/R20_vault_flows"
CASH = "raw/R20_vault_cash"
D1 = "derived/D1_ledger"
LEAD_DAYS = 31                      # cash is read from a month before the vault's first study-pool event
DAY = 86_400
RULES = 1
DECLARATIONS = {"erc4626": [
    "Deposit(address indexed sender, address indexed owner, uint256 assets, uint256 shares)",
    "Withdraw(address indexed sender, address indexed receiver, address indexed owner, uint256 assets, "
    "uint256 shares)"]}
EVENTS = EventRegistry(DECLARATIONS)
KIND = {"Deposit": "deposit", "Withdraw": "redemption"}
TOPICS = [sorted(s.topic0 for s in EVENTS.specs("erc4626"))]

_TS = pa.timestamp("s", tz="UTC")
VAULTS_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False), pa.field("asset", pa.string(), nullable=False),
    pa.field("asset_decimals", pa.int32()), pa.field("detail", pa.string()),
    pa.field("first_event_block", pa.int64()), pa.field("first_event_utc", _TS),
    pa.field("last_event_block", pa.int64()), pa.field("last_event_utc", _TS),
    pa.field("events", pa.int64()), pa.field("pools", pa.int32()), pa.field("reads_from_utc", _TS)])
FLOWS_SCHEMA = pa.schema([
    pa.field("vault", pa.string(), nullable=False), pa.field("block_number", pa.int64(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False), pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("log_index", pa.int32(), nullable=False), pa.field("event", pa.string(), nullable=False),
    pa.field("kind", pa.string(), nullable=False), pa.field("assets", pa.string(), nullable=False),
    pa.field("shares", pa.string(), nullable=False), pa.field("sender", pa.string()),
    pa.field("owner", pa.string()), pa.field("receiver", pa.string())])
CASH_SCHEMA = pa.schema([
    pa.field("vault", pa.string(), nullable=False), pa.field("asset", pa.string(), nullable=False),
    pa.field("day_utc", _TS, nullable=False), pa.field("snapshot_utc", _TS, nullable=False),
    pa.field("block_number", pa.int64(), nullable=False), pa.field("cash", pa.string()),
    pa.field("total_assets", pa.string()), pa.field("cash_ok", pa.bool_(), nullable=False),
    pa.field("total_ok", pa.bool_(), nullable=False)])


def _table(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


# ---------------------------------------------------------------------------------------------- the vaults


def candidates(store) -> list[dict[str, Any]]:
    """R15's vaults (type `vault` in any stretch, with an asset from the probes) that have events in D1: each with
    its asset, label detail, first and last study-pool events and how many pools they touch."""
    labels = store.read(store.partition(R15), columns=["address", "type", "detail"]).to_pylist()
    vault_detail = {}
    for r in labels:
        if r["type"] == "vault":
            vault_detail[r["address"].lower()] = r["detail"]
    probes = store.read(store.partition(R15_INTERFACES), columns=["address", "block_number", "vault_asset"])
    asset: dict[str, tuple[int, str]] = {}
    for a, b, v in zip(*(probes.column(c).to_pylist() for c in ("address", "block_number", "vault_asset")),
                       strict=True):
        a = a.lower()
        if v and a in vault_detail and (a not in asset or b > asset[a][0]):
            asset[a] = (b, v.lower())
    wanted = pa.array(sorted(asset))
    first: dict[str, list] = {}
    pools: dict[str, set] = defaultdict(set)
    for path in store.files(D1):
        t = store.read(path, columns=["market", "reserve", "owner", "block_number", "hour_utc"])
        t = t.filter(pc.is_in(pc.utf8_lower(t["owner"]), value_set=wanted))
        if not t.num_rows:
            continue
        hours = unix_seconds(t.column("hour_utc"))
        for m, r, o, b, h in zip(t.column("market").to_pylist(), t.column("reserve").to_pylist(),
                                 t.column("owner").to_pylist(), t.column("block_number").to_pylist(), hours.tolist(),
                                 strict=True):
            o = o.lower()
            pools[o].add(f"{m}|{r.lower()}")
            f = first.setdefault(o, [b, h, b, h, 0])
            if b < f[0]:
                f[0], f[1] = b, h
            if b > f[2]:
                f[2], f[3] = b, h
            f[4] += 1
    return [{"address": a, "asset": asset[a][1], "detail": vault_detail[a], "first_event_block": f[0],
             "first_event_utc": f[1], "last_event_block": f[2], "last_event_utc": f[3], "events": f[4],
             "pools": len(pools[a])} for a, f in sorted(first.items())]


def build_vault_list(settings, client, store, hour_index, *, force: bool = False,
                     vaults: list[dict] | None = None) -> dict[str, Any]:
    """R20_vaults: the candidates (or `vaults`, for tests), with the asset's decimals read once at the last block of
    the hour index and the day their cash reads start."""
    path = store.file(*VAULTS)
    rows = vaults if vaults is not None else candidates(store)
    expect = {"rules": RULES, "vaults": len(rows),
              "addresses": json.dumps(sorted(r["address"] for r in rows)), "lead_days": LEAD_DAYS}
    if not force and store.is_complete(path, expect):
        return {"step": "vaults", "status": "skipped (complete)", "vaults": len(rows)}
    assets = sorted({r["asset"] for r in rows})
    block = hour_index.block_before(hour_index.last_unix)
    res = run_multicalls(client, settings.rpc.multicall.address,
                         [(block, [Call(a, encode_call("decimals()"), a) for a in assets])],
                         settings.rpc.multicall.max_calls_per_multicall)[0]
    decimals = {r.key: decode_return(["uint8"], r.data)[0] for r in res if r.success and len(r.data) == 32}
    start = to_unix(dt.datetime.combine(settings.state_start, dt.time(), dt.UTC))
    out = []
    for r in rows:
        first_day = (int(r["first_event_utc"]) // DAY) * DAY
        out.append({**r, "asset_decimals": decimals.get(r["asset"]),
                    "reads_from_utc": max(start, first_day - LEAD_DAYS * DAY)})
    inputs = [store.partition(R15), store.partition(R15_INTERFACES)] if vaults is None else []
    store.write(_table(out, VAULTS_SCHEMA), path, name="R20_vaults",
                params={**expect, "assets": len(assets), "decimals_missing": len(assets) - len(decimals)},
                inputs=inputs)
    log.info("R20 vaults: %d, %d assets (%d without decimals)", len(out), len(assets), len(assets) - len(decimals))
    return {"step": "vaults", "status": "built", "vaults": len(out), "assets": len(assets)}


def read_vaults(store) -> list[dict[str, Any]]:
    path = store.file(*VAULTS)
    if not path.is_file():
        raise SystemExit("R20_vaults missing: run `ch1runs vault-flows` (it builds the list first)")
    t = store.read(path)
    rows = t.to_pylist()
    for r, f, s in zip(rows, unix_seconds(t.column("first_event_utc")).tolist(),
                       unix_seconds(t.column("reads_from_utc")).tolist(), strict=True):
        r["first_event_utc"], r["reads_from_utc"] = int(f), int(s)
    return rows


# ---------------------------------------------------------------------------------------------- flows


def vault_months(settings, first: str | None = None, last: str | None = None) -> list[str]:
    """The months of the hourly state (`extraction.state_start`) to the end of the data."""
    months = iter_months(settings.state_start, settings.extraction_end)
    return [m for m in months if (not first or m >= first) and (not last or m <= last)]


def extract_logs_month(settings, client, store, hour_index, month: str, vaults: list[dict], *,
                       force: bool = False) -> dict:
    out = extract_filtered_month(settings, client, store, hour_index, SOURCE, month, [v["address"] for v in vaults],
                                 TOPICS, name="source_vault_logs", force=force, inputs=[store.file(*VAULTS)])
    return {"step": "logs", **out}


def decode_flows_month(settings, store, hour_index, month: str, *, force: bool = False) -> dict[str, Any]:
    src = store.partition(SOURCE, month=month)
    if not store.is_complete(src):
        return {"step": "decode", "month": month, "status": "no source logs (run `ch1runs vault-flows`)"}
    out = store.partition(FLOWS, month=month)
    expect = {"source_sha256": store.manifest(src).get("sha256"), "rules": RULES}
    if not force and store.is_complete(out, expect):
        return {"step": "decode", "month": month, "status": "skipped (complete)"}
    tab = store.read(src)
    c = tab.to_pydict()
    hours = hour_index.hour_of(np.asarray(c["block_number"], dtype=np.int64)) if tab.num_rows else []
    rows, unknown, errors = [], Counter(), Counter()
    for i in range(tab.num_rows):
        topics_ = [c["topic0"][i], c["topic1"][i], c["topic2"][i], c["topic3"][i]]
        spec = EVENTS.lookup("erc4626", topics_[0], sum(t is not None for t in topics_))
        if spec is None:
            unknown[(c["address"][i], topics_[0])] += 1
            continue
        try:
            v = decode_log(spec, topics_, c["data"][i])
        except DecodeError:
            errors[(c["address"][i], spec.name)] += 1
            continue
        rows.append({"vault": c["address"][i], "block_number": c["block_number"][i], "hour_utc": int(hours[i]),
                     "transaction_hash": c["transaction_hash"][i], "log_index": c["log_index"][i],
                     "event": spec.name, "kind": KIND[spec.name], "assets": str(v["assets"]),
                     "shares": str(v["shares"]), "sender": v.get("sender"), "owner": v.get("owner"),
                     "receiver": v.get("receiver")})
    counts = Counter(r["kind"] for r in rows)
    params = {**expect, "month": month, "unknown_logs": sum(unknown.values()), "decode_errors": sum(errors.values()),
              "events": dict(sorted(counts.items()))}
    store.write(_table(rows, FLOWS_SCHEMA), out, name="R20_vault_flows", params=params,
                inputs=[src, store.partition(R01, month=month)])
    return {"step": "decode", "month": month, "status": "built", "events": len(rows),
            "unknown": sum(unknown.values()), "errors": sum(errors.values())}


# ---------------------------------------------------------------------------------------------- idle cash


def day_ends(hour_index, month: str, first_unix: int, stop_unix: int) -> list[tuple[int, int]]:
    """(the day's start, the boundary that ends it) for the days of `month` that end within the hour index and in
    [first_unix, stop_unix)."""
    lo = max(to_unix(month_start(month)), first_unix)
    hi = min(to_unix(next_month_start(month)), stop_unix)
    out = []
    for d in range((lo + DAY - 1) // DAY * DAY, hi, DAY):
        end = d + DAY
        if hour_index.first_unix < end <= hour_index.last_unix:
            out.append((d, end))
    return out


def read_cash_month(settings, client, store, hour_index, month: str, vaults: list[dict], *,
                    force: bool = False) -> dict[str, Any]:
    """Each vault's balance of its asset and its totalAssets() at the end of each day of `month`, from its
    `reads_from_utc`."""
    start = to_unix(dt.datetime.combine(settings.state_start, dt.time(), dt.UTC))
    stop = to_unix(dt.datetime.combine(settings.extraction_end, dt.time(), dt.UTC))
    days = day_ends(hour_index, month, start, stop)
    if not days:
        return {"step": "cash", "month": month, "status": "no day in the hour index"}
    path = store.partition(CASH, month=month)
    blocks = [hour_index.block_before(end) for _d, end in days]
    live = [v for v in vaults if v["reads_from_utc"] < days[-1][1]]
    expect = {"rules": RULES, "blocks": blocks, "vaults": json.dumps(sorted(v["address"] for v in live))}
    if not force and store.is_complete(path, expect):
        return {"step": "cash", "month": month, "status": "skipped (complete)"}
    jobs, meta = [], []
    for (d, end), block in zip(days, blocks, strict=True):
        calls = []
        for v in live:
            if v["reads_from_utc"] <= d:
                calls.append(Call(v["asset"], encode_call("balanceOf(address)", v["address"]), (v["address"], "cash")))
                calls.append(Call(v["address"], encode_call("totalAssets()"), (v["address"], "total")))
        jobs.append((block, calls))
        meta.append((d, end, block))
    results = run_multicalls(client, settings.rpc.multicall.address, jobs,
                             settings.rpc.multicall.max_calls_per_multicall)
    asset_of = {v["address"]: v["asset"] for v in live}
    rows = []
    for (d, end, block), res in zip(meta, results, strict=True):
        got: dict[str, dict] = {}
        for r in res:
            vault, what = r.key
            ok = r.success and len(r.data) == 32
            g = got.setdefault(vault, {"cash": None, "total_assets": None, "cash_ok": False, "total_ok": False})
            if what == "cash":
                g["cash"], g["cash_ok"] = (str(decode_return(["uint256"], r.data)[0]) if ok else None), ok
            else:
                g["total_assets"], g["total_ok"] = (str(decode_return(["uint256"], r.data)[0]) if ok else None), ok
        for vault, g in sorted(got.items()):
            rows.append({"vault": vault, "asset": asset_of[vault], "day_utc": d, "snapshot_utc": end,
                         "block_number": block, **g})
    failed = sum(not (r["cash_ok"] and r["total_ok"]) for r in rows)
    store.write(_table(rows, CASH_SCHEMA), path, name="R20_vault_cash",
                params={**expect, "month": month, "vault_days": len(rows), "failed": failed, "rpc_host": client.host},
                inputs=[store.file(*VAULTS), store.partition(R01, month=month)])
    log.info("R20 cash %s: %d vault-days, %d failed", month, len(rows), failed)
    return {"step": "cash", "month": month, "status": "built", "vault_days": len(rows), "failed": failed}


def build_allocators(settings, client, store, hour_index, months: list[str], *, force: bool = False,
                     vaults: list[dict] | None = None) -> list[dict]:
    """The vault list, then month by month the logs, the decoded flows and the daily cash."""
    out = [build_vault_list(settings, client, store, hour_index, force=force, vaults=vaults)]
    rows = read_vaults(store)
    for month in months:
        if month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix) is None:
            out.append({"month": month, "status": "outside hour index"})
            continue
        out.append(extract_logs_month(settings, client, store, hour_index, month, rows, force=force))
        out.append(decode_flows_month(settings, store, hour_index, month, force=force))
        out.append(read_cash_month(settings, client, store, hour_index, month, rows, force=force))
    return out
