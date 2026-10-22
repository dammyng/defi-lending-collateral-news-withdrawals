"""Chunk 4: Compound v3 (Comet) registry, event logs (R06) and hourly state (R07).

Each Compound v3 market is one contract (a proxy) that holds the base asset, which is lent, and
collateral, which is never lent. Its events and the shared configurator's events about it are
fetched together, month by month, and decoded:

* R06_comet_logs: one row per market event (base supply, withdrawal and transfer; collateral
  supply, withdrawal and transfer; absorptions, collateral purchases, reserve withdrawals, pauses);
* R06_comet_config_logs: configuration changes, one row per changed parameter, from the
  configurator (including `SetConfiguration`, compared field by field) and the proxy's upgrades.

Configurator events record what governance set; a change takes effect when the market is upgraded
to a new implementation (`Upgraded` on the market, usually in the same transaction). R07 therefore
reads the live parameters every hour:

* R07_comet_hourly_state: market x hour, read at B(T): `totalsBasic` (indexes, principal totals,
  pause flags), total supply and borrow, utilisation, supply and borrow rates at that utilisation,
  reserves, the base asset held by the market (its spare cash), the rate curve and the base price;
* R07_comet_collateral_hourly: market x collateral x hour: listing parameters, total collateral
  supplied and its price.

Amounts and indexes are exact decimal strings. Comet scales: indexes 1e15, rates per second and
factors 1e18, prices 1e8 in the market's unit of account (US dollars in the stablecoin markets, the base
asset in the WETH and wstETH markets).
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ch1runs.abi import DecodeError, decode_log, decode_return, encode_call, parse_event, selector
from ch1runs.decode import _COMMON, _Rows
from ch1runs.events_aave import PROXY
from ch1runs.events_comet import ASSET_CONFIG_FIELDS, CONFIGURATION_FIELDS
from ch1runs.events_comet import REGISTRY as EVENTS
from ch1runs.logs import LogFetcher, merge_tables, month_block_range
from ch1runs.multicall import Call, run_multicall, run_multicalls
from ch1runs.registry import _decode_symbol, find_deploy_block, token_metadata
from ch1runs.rpc import ExecutionReverted, RpcError
from ch1runs.storage import sha256_text
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import MERGE_BLOCK, iso, midnight_utc, month_start, next_month_start, snake, to_unix

log = logging.getLogger("ch1runs.comet")

LOGS_TABLE = "source/comet_logs"
R06 = "raw/R06_comet_logs"
R06_CONFIG = "raw/R06_comet_config_logs"
R07 = "raw/R07_comet_hourly_state"
R07_COLLATERAL = "raw/R07_comet_collateral_hourly"
MARKETS_FILE = ("registry", "comet_markets.parquet")
ASSETS_FILE = ("registry", "comet_assets.parquet")

PROXY_NAMES = {parse_event(d).name for d in PROXY}
ASSET_INFO = "(uint8,address,address,uint64,uint64,uint64,uint64,uint128)"
PAUSE_FLAGS = ("supply_paused", "transfer_paused", "withdraw_paused", "absorb_paused", "buy_paused")


def topic_address(address: str) -> str:
    """An address as an indexed topic (left-padded to 32 bytes)."""
    return "0x" + "0" * 24 + address.lower()[2:]


def _code(client, address: str, block: int) -> bool:
    return client.get_code(address, block) not in (None, "", "0x")


def _call(client, to: str, signature: str, block: int, *args: Any) -> bytes | None:
    try:
        out = client.eth_call(to, "0x" + encode_call(signature, *args).hex(), block)
    except RpcError:
        return None
    return bytes.fromhex(out[2:]) if out and len(out) > 2 else None


def _word_address(data: bytes | None) -> str | None:
    return "0x" + data[12:32].hex() if data and len(data) >= 32 else None


def _word_uint(data: bytes | None, i: int = 0) -> int | None:
    return int.from_bytes(data[32 * i : 32 * (i + 1)], "big") if data and len(data) >= 32 * (i + 1) else None


def _s(x: int | None) -> str | None:
    return None if x is None else str(x)


def _json_deep(values: dict[str, Any]) -> str:
    """JSON of decoded arguments with every integer (however nested) as a string, so none loses precision."""
    def conv(v):
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, int):
            return str(v)
        if isinstance(v, (list, tuple)):
            return [conv(x) for x in v]
        return v
    return json.dumps({k: conv(v) for k, v in values.items()}, sort_keys=True)


# ---------------------------------------------------------------------------- registry

MARKET_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("label", pa.string()),
    pa.field("design_role", pa.string()), pa.field("comet", pa.string(), nullable=False),
    pa.field("symbol", pa.string()), pa.field("configurator", pa.string(), nullable=False),
    pa.field("base_token", pa.string(), nullable=False), pa.field("base_symbol", pa.string()),
    pa.field("base_decimals", pa.int32()), pa.field("base_scale", pa.string()),
    pa.field("deploy_block", pa.int64(), nullable=False), pa.field("end_block", pa.int64(), nullable=False),
])

ASSET_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("offset", pa.int32()),
    pa.field("asset", pa.string(), nullable=False), pa.field("symbol", pa.string()), pa.field("decimals", pa.int32()),
    pa.field("price_feed", pa.string()), pa.field("scale", pa.string()),
    pa.field("borrow_collateral_factor", pa.string()), pa.field("liquidate_collateral_factor", pa.string()),
    pa.field("liquidation_factor", pa.string()), pa.field("supply_cap", pa.string()),
])


def decode_asset_info(data: bytes) -> dict[str, Any]:
    (t,) = decode_return([ASSET_INFO], data)
    return {"offset": t[0], "asset": t[1], "price_feed": t[2], "scale": t[3], "borrow_collateral_factor": t[4],
            "liquidate_collateral_factor": t[5], "liquidation_factor": t[6], "supply_cap": t[7]}


def build_comet_market(settings, client, end_block: int, key: str, *, verify: bool = True) -> dict[str, Any]:
    c = settings.comet(key)
    if not _code(client, c.comet, end_block):
        log.info("%s: not deployed by block %d (end of the hour index); nothing to register", key, end_block)
        return {"market": None, "assets": []}
    retry = f"Check the endpoint and rerun `ch1runs comet-registry --market {key}`."
    base = _word_address(_call(client, c.comet, "baseToken()", end_block))
    if base is None:
        raise SystemExit(f"{key}: could not read baseToken() at block {end_block}. {retry}")
    if verify and base != c.base_token:
        raise SystemExit(f"{key}: config/markets.yaml gives base token {c.base_token}, the market reports {base} "
                         f"at block {end_block}. Check the Compound deployment files and fix the config.")
    if c.deploy_block:
        deploy = int(c.deploy_block)
    else:
        try:
            deploy = find_deploy_block(client, c.comet, end_block)
        except RpcError as exc:
            raise SystemExit(f"{key}: could not find the deployment block ({exc}); set deploy_block in "
                             "config/markets.yaml") from exc
    n_assets = _word_uint(_call(client, c.comet, "numAssets()", end_block))
    if n_assets is None:
        raise SystemExit(f"{key}: could not read numAssets() at block {end_block}. {retry}")
    mc = settings.rpc.multicall
    calls = [Call(c.comet, encode_call("getAssetInfo(uint8)", i), i) for i in range(n_assets)]
    calls += [Call(c.comet, encode_call("symbol()"), "symbol"), Call(c.comet, encode_call("baseScale()"), "scale")]
    infos, symbol, scale, failed = [], None, None, []
    for res in run_multicall(client, mc.address, calls, end_block, mc.max_calls_per_multicall):
        if res.key == "symbol":
            symbol = _decode_symbol(res.data) if res.success else None
        elif res.key == "scale":
            scale = _word_uint(res.data) if res.success else None
        elif res.success and len(res.data) >= 8 * 32:
            infos.append(decode_asset_info(res.data))
        else:
            failed.append(res.key)
    if failed:  # an incomplete list would silently leave collateral out of R07 for every month
        raise SystemExit(f"{key}: getAssetInfo failed for asset(s) {failed} of {n_assets} at block {end_block}. "
                         f"{retry}")
    meta = token_metadata(client, mc.address, sorted({base} | {i["asset"] for i in infos}), end_block,
                          mc.max_calls_per_multicall)
    market = {
        "market": key, "label": c.label, "design_role": c.design_role, "comet": c.comet, "symbol": symbol,
        "configurator": c.configurator, "base_token": base or c.base_token,
        "base_symbol": meta.get(base, {}).get("symbol"), "base_decimals": meta.get(base, {}).get("decimals"),
        "base_scale": _s(scale), "deploy_block": deploy, "end_block": end_block,
    }
    big = ("scale", "borrow_collateral_factor", "liquidate_collateral_factor", "liquidation_factor", "supply_cap")
    assets = []
    for info in infos:
        row = {"market": key, **{k: (_s(v) if k in big else v) for k, v in info.items()}}
        row["symbol"] = meta.get(info["asset"], {}).get("symbol")
        row["decimals"] = meta.get(info["asset"], {}).get("decimals")
        assets.append(row)
    log.info("comet registry %s: deployed at block %d; base %s; %d collateral assets",
             key, deploy, market["base_symbol"], len(assets))
    return {"market": market, "assets": assets}


def build_comet_registry(settings, client, store, hour_index, markets: list[str], *, verify: bool = True) -> dict:
    end_block = hour_index.block_before(hour_index.last_unix)
    rows, assets, summary = [], [], {}
    for key in markets:
        out = build_comet_market(settings, client, end_block, key, verify=verify)
        if out["market"]:
            rows.append(out["market"])
            assets.extend(out["assets"])
        summary[key] = {"deploy_block": out["market"]["deploy_block"] if out["market"] else None,
                        "collateral_assets": len(out["assets"])}
    mpath, apath = store.file(*MARKETS_FILE), store.file(*ASSETS_FILE)
    keep = set(markets)
    if mpath.is_file():
        rows = [r for r in store.read(mpath).to_pylist() if r["market"] not in keep] + rows
    if apath.is_file():
        assets = [r for r in store.read(apath).to_pylist() if r["market"] not in keep] + assets
    params = {"markets": sorted(r["market"] for r in rows), "end_block": end_block, "rpc_host": client.host}
    store.write(pa.Table.from_pylist(rows, schema=MARKET_SCHEMA), mpath, name="registry_comet_markets", params=params)
    store.write(pa.Table.from_pylist(assets, schema=ASSET_SCHEMA), apath, name="registry_comet_assets", params=params)
    return summary


class CometRegistry:
    def __init__(self, markets: list[dict], assets: list[dict]):
        self._markets = {r["market"]: r for r in markets}
        self._assets = assets

    @classmethod
    def from_store(cls, store) -> CometRegistry:
        m, a = store.file(*MARKETS_FILE), store.file(*ASSETS_FILE)
        if not (m.is_file() and a.is_file()):
            raise SystemExit("Compound v3 registry missing: run `ch1runs comet-registry` first (chunk 4).")
        return cls(store.read(m).to_pylist(), store.read(a).to_pylist())

    def markets(self) -> list[str]:
        return sorted(self._markets)

    def market(self, key: str) -> dict | None:
        return self._markets.get(key)

    def assets(self, key: str) -> list[dict]:
        return sorted((r for r in self._assets if r["market"] == key), key=lambda r: r["offset"])

    def require_coverage(self, key: str, block: int) -> None:
        row = self._markets.get(key)
        if row is not None and block > row["end_block"]:
            raise SystemExit(f"the Compound v3 registry for {key} ends at block {row['end_block']}, before block "
                             f"{block}: rebuild it with `ch1runs comet-registry` after extending the hour index.")


# ---------------------------------------------------------------------------- logs

AGREEMENT_READS = 4


def _agreed(fetch, first: pa.Table, what: str) -> pa.Table:
    """Read again with `fetch` until two consecutive answers are identical (at most AGREEMENT_READS reads)."""
    previous = first
    for _ in range(AGREEMENT_READS - 1):
        current = fetch()
        if current.equals(previous):
            return current
        log.warning("%s: two reads of the same blocks before the Merge differ (%d and %d logs); reading again",
                    what, previous.num_rows, current.num_rows)
        previous = current
    raise SystemExit(f"{what}: the endpoint keeps giving different logs for the same blocks before the Merge, "
                     "a sign that some of its servers dropped old history (EIP-4444). Use an endpoint that keeps "
                     "full history, then rerun `ch1runs comet-logs`.")


def extract_comet_month(settings, client, store, registry: CometRegistry, hour_index, market: str, month: str,
                        *, force: bool = False) -> dict[str, Any]:
    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
    if rng is None:
        return {"market": market, "month": month, "status": "outside hour index"}
    from_block, to_block = rng
    row = registry.market(market)
    if row is None or row["deploy_block"] > to_block:
        return {"market": market, "month": month, "status": "market not deployed yet"}
    registry.require_coverage(market, to_block)
    path = store.partition(LOGS_TABLE, market=market, month=month)
    expect = {"from_block": from_block, "to_block": to_block, "comet": row["comet"],
              "configurator": row["configurator"]}
    if not force and store.is_complete(path, expect):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    fetcher = LogFetcher(client, settings.rpc.logs)

    def fetch(addresses, topics=None):
        table = fetcher.fetch_table(addresses, from_block, to_block, topics)
        if from_block < MERGE_BLOCK:
            # Before the Merge a server that dropped old history may answer an empty list instead of an error,
            # and a load-balanced endpoint mixes servers; so the range is read again until two answers agree.
            table = _agreed(lambda: LogFetcher(client, settings.rpc.logs).fetch_table(
                addresses, from_block, to_block, topics), table, f"{market} {month}")
        return table

    own = fetch([row["comet"]])
    deploy = row["deploy_block"]
    if from_block <= deploy <= to_block and deploy not in set(own.column("block_number").to_pylist()):
        # The proxy's constructor logs Upgraded and AdminChanged, so the deployment block always has logs.
        message = (f"{market}: the endpoint returned no log for the market's deployment block {deploy}. "
                   "It may have dropped old history (EIP-4444)")
        if deploy < MERGE_BLOCK:
            raise SystemExit(message + "; Compound v3 USDC launched before the Merge, so use an endpoint that "
                                       "keeps full history, then rerun `ch1runs comet-logs`.")
        log.warning("%s; check this month on a block explorer.", message)
    # The configurator is shared by every market: keep the events whose first indexed argument is this one.
    config = fetch([row["configurator"]], [None, topic_address(row["comet"])])
    table = merge_tables([own, config])
    store.write(table, path, name="source_comet_logs",
                params={**expect, "market": market, "month": month, "requests": fetcher.requests,
                        "rpc_host": client.host},
                inputs=[store.file(*MARKETS_FILE), store.partition(R01, month=month)])
    log.info("comet logs %s %s: %d market logs, %d configurator logs, blocks %d..%d (%d requests)",
             market, month, own.num_rows, config.num_rows, from_block, to_block, fetcher.requests)
    return {"market": market, "month": month, "status": "built", "logs": table.num_rows}


# ---------------------------------------------------------------------------- decode (R06)

R06_FIELDS = [
    ("from_address", pa.string()), ("to_address", pa.string()), ("asset", pa.string()), ("amount", pa.string()),
    ("absorber", pa.string()), ("borrower", pa.string()), ("buyer", pa.string()), ("base_paid_out", pa.string()),
    ("collateral_absorbed", pa.string()), ("usd_value", pa.string()), ("base_amount", pa.string()),
    ("collateral_amount", pa.string()), ("owner", pa.string()), ("spender", pa.string()),
    *[(name, pa.bool_()) for name in PAUSE_FLAGS], ("args_json", pa.string()),
]
R06_CONFIG_FIELDS = [
    ("contract_role", pa.string()), ("asset", pa.string()), ("parameter", pa.string()),
    ("old_value", pa.string()), ("new_value", pa.string()), ("args_json", pa.string()),
]
R06_SCHEMA = pa.schema(_COMMON + [pa.field(n, t) for n, t in R06_FIELDS])
R06_CONFIG_SCHEMA = pa.schema(_COMMON + [pa.field(n, t) for n, t in R06_CONFIG_FIELDS])

_RENAME = {"from": "from_address", "src": "from_address", "dst": "to_address", "to": "to_address"}


def _market_row(base: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    row = dict(base)
    for k, v in values.items():
        row[_RENAME.get(k, snake(k))] = v
    row["args_json"] = _json_deep(values)
    return row


def _struct(values: list, fields: tuple[str, ...]) -> dict[str, Any]:
    return dict(zip(fields, values, strict=True))


def _asset_diff(old: dict | None, new: dict | None) -> list[tuple[str, str, Any, Any]]:
    """(asset, parameter, old, new) for every AssetConfig field that differs; a missing side is None."""
    asset = (new or old)["asset"]
    out = []
    for f in ASSET_CONFIG_FIELDS[1:]:
        a, b = (old or {}).get(f), (new or {}).get(f)
        if a != b:
            out.append((asset, f, a, b))
    return out


def _configuration_diff(old: list, new: list) -> list[tuple[str | None, str, Any, Any]]:
    o, n = _struct(old, CONFIGURATION_FIELDS), _struct(new, CONFIGURATION_FIELDS)
    out: list[tuple[str | None, str, Any, Any]] = [
        (None, f, o[f], n[f]) for f in CONFIGURATION_FIELDS[:-1] if o[f] != n[f]]
    old_assets = {a[0]: _struct(a, ASSET_CONFIG_FIELDS) for a in o["asset_configs"]}
    new_assets = {a[0]: _struct(a, ASSET_CONFIG_FIELDS) for a in n["asset_configs"]}
    for asset in sorted(set(old_assets) | set(new_assets)):
        out.extend(_asset_diff(old_assets.get(asset), new_assets.get(asset)))
    return out


def comet_config_rows(base: dict[str, Any], role: str, name: str, values: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per changed parameter. Parameter names are the Solidity names in snake_case
    (SetBorrowKink -> borrow_kink; UpdateAssetSupplyCap -> supply_cap, with the asset)."""
    shared = {**base, "contract_role": role, "args_json": _json_deep(values)}
    rest = {k: v for k, v in values.items() if k != "cometProxy"}
    changes: list[tuple[str | None, str | None, Any, Any]]
    if name == "SetConfiguration":
        changes = list(_configuration_diff(rest["oldConfiguration"], rest["newConfiguration"]))
    elif name == "UpdateAsset":
        changes = list(_asset_diff(_struct(rest["oldAssetConfig"], ASSET_CONFIG_FIELDS),
                                   _struct(rest["newAssetConfig"], ASSET_CONFIG_FIELDS)))
    elif name == "AddAsset":
        changes = list(_asset_diff(None, _struct(rest["assetConfig"], ASSET_CONFIG_FIELDS)))
    elif name == "CometDeployed":
        changes = [(None, "new_comet", None, rest["newComet"])]
    elif name == "Upgraded":
        changes = [(None, "implementation", None, rest["implementation"])]
    elif name == "AdminChanged":
        changes = [(None, "admin", rest["previousAdmin"], rest["newAdmin"])]
    elif name == "Initialized":
        changes = [(None, "initialized_version", None, rest["version"])]
    else:  # Set<Parameter>(cometProxy, old, new) and UpdateAsset<Parameter>(cometProxy, asset, old, new)
        asset = rest.pop("asset", None)
        param = name
        for prefix in ("UpdateAsset", "Set"):
            if name.startswith(prefix):
                param = name[len(prefix):]
                break
        pair = list(rest.values())
        changes = [(asset, snake(param), pair[0] if len(pair) > 1 else None, pair[-1] if pair else None)]
    if not changes:  # e.g. SetConfiguration with nothing changed
        changes = [(None, None, None, None)]
    return [{**shared, "asset": a, "parameter": p, "old_value": _plain(o), "new_value": _plain(n)}
            for a, p, o, n in changes]


def _plain(value: Any) -> Any:
    """Lists (an asset list) become JSON text; everything else is kept for the column converter."""
    if isinstance(value, (list, tuple)):
        return json.dumps(value, default=str)
    return value


def decode_comet_month(settings, store, registry: CometRegistry, hour_index, market: str, month: str,
                       *, force: bool = False) -> dict[str, Any]:
    src = store.partition(LOGS_TABLE, market=market, month=month)
    if not store.is_complete(src):
        row = registry.market(market)
        rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
        if rng is None:
            return {"market": market, "month": month, "status": "outside hour index"}
        if row is None or rng[1] < row["deploy_block"]:
            return {"market": market, "month": month, "status": "market not deployed yet"}
        return {"market": market, "month": month, "status": "no source logs (run `ch1runs comet-logs`)"}
    src_sha = store.manifest(src).get("sha256")
    outputs = {R06: store.partition(R06, market=market, month=month),
               R06_CONFIG: store.partition(R06_CONFIG, market=market, month=month)}
    expect = {"source_sha256": src_sha}
    if not force and all(store.is_complete(p, expect) for p in outputs.values()):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    row = registry.market(market)
    roles = {row["comet"]: "comet", row["configurator"]: "configurator"}
    events, config = _Rows(R06_SCHEMA), _Rows(R06_CONFIG_SCHEMA)
    unknown: Counter = Counter()
    errors: Counter = Counter()
    for batch in pq.ParquetFile(src).iter_batches(batch_size=200_000):
        cols = batch.to_pydict()
        hours = hour_index.hour_of(np.asarray(cols["block_number"], dtype=np.int64)) if batch.num_rows else []
        for i in range(batch.num_rows):
            address = cols["address"][i]
            role = roles.get(address, "unknown")
            topics = [cols["topic0"][i], cols["topic1"][i], cols["topic2"][i], cols["topic3"][i]]
            spec = EVENTS.lookup(role, topics[0], sum(t is not None for t in topics))
            if spec is None:
                unknown[(address, role, topics[0])] += 1
                continue
            try:
                values = decode_log(spec, topics, cols["data"][i])
            except DecodeError:
                errors[(address, role, spec.name)] += 1
                continue
            if role == "configurator" and values.get("cometProxy") != row["comet"]:
                unknown[(address, "configurator (other market)", topics[0])] += 1  # cannot happen with the filter
                continue
            base = {"market": market, "block_number": cols["block_number"][i], "hour_utc": int(hours[i]),
                    "transaction_hash": cols["transaction_hash"][i], "transaction_index": cols["transaction_index"][i],
                    "log_index": cols["log_index"][i], "contract": address, "event": spec.name}
            if role == "configurator" or spec.name in PROXY_NAMES:
                for r in comet_config_rows(base, role, spec.name, values):
                    config.add(r)
            else:
                events.add(_market_row(base, values))
    params = {**expect, "market": market, "month": month, "unknown_logs": sum(unknown.values()),
              "decode_errors": sum(errors.values())}
    inputs = [src, store.partition(R01, month=month), store.file(*MARKETS_FILE)]
    store.write(events.table(), outputs[R06], name="R06_comet_logs", params=params, inputs=inputs)
    store.write(config.table(), outputs[R06_CONFIG], name="R06_comet_config_logs", params=params, inputs=inputs)
    qa = {"unknown": [{"address": a, "role": r, "topic0": t, "count": c} for (a, r, t), c in unknown.most_common()],
          "errors": [{"address": a, "role": r, "event": e, "count": c} for (a, r, e), c in errors.most_common()]}
    qa_path = settings.reports_dir / "qa" / "decode_comet" / market / f"{month}.json"
    qa_path.parent.mkdir(parents=True, exist_ok=True)
    qa_path.write_text(json.dumps(qa, indent=2))
    log.info("comet decode %s %s: R06 %d events, %d configuration rows; %d unknown, %d errors",
             market, month, len(events), len(config), sum(unknown.values()), sum(errors.values()))
    return {"market": market, "month": month, "status": "built", "events": len(events), "config": len(config),
            "unknown": sum(unknown.values()), "errors": sum(errors.values())}


# ---------------------------------------------------------------------------- hourly state (R07)

_RATE_PARAMS = ("supply_kink", "supply_per_second_interest_rate_slope_low",
                "supply_per_second_interest_rate_slope_high", "supply_per_second_interest_rate_base",
                "borrow_kink", "borrow_per_second_interest_rate_slope_low",
                "borrow_per_second_interest_rate_slope_high", "borrow_per_second_interest_rate_base")
_GETTER = {p: "".join(w.capitalize() if i else w for i, w in enumerate(p.split("_"))) + "()" for p in _RATE_PARAMS}
_ROUND1 = {"ts": "totalSupply()", "tbw": "totalBorrow()", "u": "getUtilization()", "res": "getReserves()",
           "tr": "targetReserves()", "feed": "baseTokenPriceFeed()", "n": "numAssets()"}
# Reads that every Comet answers from its first block; `qa comet` requires them once a market has opened.
CORE_READS = frozenset({"tb", "ts", "tbw", "u", "res", "bal"})
REREADS = 3
# A price read that the chain itself refused is named in `failed_reads` with this suffix (`bp:reverted`,
# `ap:reverted`): `getPrice` reverts when the price feed reverts or reports a price of zero or less, and a
# feed can stop answering on-chain (a stale feed, a wound-down asset). That is the chain's answer for the
# hour, not a gap in the extraction. Only the price reads are treated this way: they are the only reads that
# reach outside the market's own storage.
REVERTED = ":reverted"
PRICE_READS = {"bp": "base_price", "ap": "price"}
_ERRORS = {selector(s): s for s in ("BadPrice()", "BadAsset()")}

R07_FIELDS: list[tuple[str, pa.DataType]] = [
    ("market", pa.string()), ("snapshot_utc", pa.timestamp("s", tz="UTC")), ("block_number", pa.int64()),
    ("comet", pa.string()), ("base_token", pa.string()),
    ("base_supply_index", pa.string()), ("base_borrow_index", pa.string()), ("tracking_supply_index", pa.string()),
    ("tracking_borrow_index", pa.string()), ("total_supply_base", pa.string()), ("total_borrow_base", pa.string()),
    ("last_accrual_time", pa.int64()), ("pause_flags", pa.int32()), *[(f, pa.bool_()) for f in PAUSE_FLAGS],
    ("total_supply", pa.string()), ("total_borrow", pa.string()), ("utilization", pa.string()),
    ("supply_rate", pa.string()), ("borrow_rate", pa.string()), ("reserves", pa.string()),
    ("base_balance", pa.string()), ("target_reserves", pa.string()),
    *[(p, pa.string()) for p in _RATE_PARAMS],
    ("base_price_feed", pa.string()), ("base_price", pa.string()), ("num_assets", pa.int32()),
    ("failed_reads", pa.string()),
]
R07_SCHEMA = pa.schema([pa.field(n, t) for n, t in R07_FIELDS])
R07C_FIELDS: list[tuple[str, pa.DataType]] = [
    ("market", pa.string()), ("snapshot_utc", pa.timestamp("s", tz="UTC")), ("block_number", pa.int64()),
    ("asset", pa.string()), ("symbol", pa.string()), ("listed", pa.bool_()), ("offset", pa.int32()),
    ("price_feed", pa.string()), ("scale", pa.string()), ("borrow_collateral_factor", pa.string()),
    ("liquidate_collateral_factor", pa.string()), ("liquidation_factor", pa.string()), ("supply_cap", pa.string()),
    ("total_supply_asset", pa.string()), ("price", pa.string()), ("failed_reads", pa.string()),
]
R07C_SCHEMA = pa.schema([pa.field(n, t) for n, t in R07C_FIELDS])


def decode_totals_basic(data: bytes) -> dict[str, int]:
    """TotalsBasic: four uint64 indexes, two uint104 principal totals, uint40 lastAccrualTime, uint8 pauseFlags."""
    if len(data) < 8 * 32:
        raise ValueError(f"totalsBasic returned {len(data)} bytes")
    w = [int.from_bytes(data[32 * i : 32 * (i + 1)], "big") for i in range(8)]
    return {"base_supply_index": w[0], "base_borrow_index": w[1], "tracking_supply_index": w[2],
            "tracking_borrow_index": w[3], "total_supply_base": w[4], "total_borrow_base": w[5],
            "last_accrual_time": w[6], "pause_flags": w[7]}


def _int256(data: bytes) -> int | None:
    return int.from_bytes(data[:32], "big", signed=True) if len(data) >= 32 else None


class CometStateReader:
    """Reads R07 rows for every registered Compound v3 market at many blocks (two rounds of Multicall3)."""

    def __init__(self, settings, client, registry: CometRegistry, markets: list[str] | None = None):
        self.client, self.mc = client, settings.rpc.multicall
        keys = [k for k in (markets or registry.markets()) if registry.market(k)]
        self.markets = [registry.market(k) for k in keys]
        self.assets = {k: registry.assets(k) for k in keys}

    def _round1(self, block: int) -> list[Call]:
        calls = []
        for m in self.markets:
            if m["deploy_block"] > block:
                continue
            k, c = m["market"], m["comet"]
            calls.append(Call(c, encode_call("totalsBasic()"), ("tb", k, None)))
            for key, sig in _ROUND1.items():
                calls.append(Call(c, encode_call(sig), (key, k, None)))
            calls.append(Call(m["base_token"], encode_call("balanceOf(address)", c), ("bal", k, None)))
            for p, sig in _GETTER.items():
                calls.append(Call(c, encode_call(sig), (p, k, None)))
            for a in self.assets[k]:
                calls.append(Call(c, encode_call("getAssetInfoByAddress(address)", a["asset"]), ("ai", k, a["asset"])))
                calls.append(Call(c, encode_call("totalsCollateral(address)", a["asset"]), ("tc", k, a["asset"])))
        return calls

    def read(self, boundaries: list[tuple[int, int]]) -> tuple[list[dict], list[dict]]:
        """R07 and R07C rows for [(boundary_unix, block), ...].

        A sub-call that fails with return data is the contract's answer (`getAssetInfoByAddress` reverts with
        `BadAsset` for an asset not listed yet; a price read that reverts is named `bp:reverted` or
        `ap:reverted`). One that fails or answers without data is a request that did not complete: it is
        named in `failed_reads`, and the row is marked so the hour is read again.
        """
        jobs1 = [(block, self._round1(block)) for _t, block in boundaries]
        results1 = run_multicalls(self.client, self.mc.address, jobs1, self.mc.max_calls_per_multicall)
        parsed: list[dict[str, dict]] = []
        jobs2 = []
        for (_t, block), res in zip(boundaries, results1, strict=True):
            per: dict[str, dict] = {}
            for item in res:
                key, k, asset = item.key
                p = per.setdefault(k, {"failed": [], "retry": False, "assets": {}})
                if asset is not None:
                    p["assets"].setdefault(asset, {})[key] = (item.success, item.data)
                elif item.success and len(item.data) >= 32:
                    p[key] = item.data
                else:
                    p["failed"].append(key)
                    p["retry"] |= _dropped(item.success, item.data)
            calls = []
            for k, p in per.items():
                comet = next(m["comet"] for m in self.markets if m["market"] == k)
                if "u" in p:
                    u = _word_uint(p["u"])
                    calls.append(Call(comet, encode_call("getSupplyRate(uint256)", u), ("sr", k, None)))
                    calls.append(Call(comet, encode_call("getBorrowRate(uint256)", u), ("br", k, None)))
                if "feed" in p:
                    calls.append(Call(comet, encode_call("getPrice(address)", _word_address(p["feed"])),
                                      ("bp", k, None)))
                for asset, got in p["assets"].items():
                    info = _asset_info(got.get("ai"))
                    if isinstance(info, dict):
                        calls.append(Call(comet, encode_call("getPrice(address)", info["price_feed"]),
                                          ("ap", k, asset)))
            parsed.append(per)
            jobs2.append((block, calls))
        results2 = run_multicalls(self.client, self.mc.address, jobs2, self.mc.max_calls_per_multicall)

        rows, collateral = [], []
        for (t, block), per, res in zip(boundaries, parsed, results2, strict=True):
            got2 = {item.key: (item.success, item.data) for item in res}
            for m in self.markets:
                k = m["market"]
                if k not in per:
                    continue
                p = per[k]
                failed, retry = list(p["failed"]), p["retry"]
                tb: dict[str, int] = {}
                if "tb" in p:
                    try:
                        tb = decode_totals_basic(p["tb"])
                    except ValueError:
                        failed.append("tb")
                        retry = True
                second: dict[str, int | None] = {}
                revert = None
                for key in ("sr", "br", "bp"):
                    second[key] = None
                    if (key, k, None) in got2:
                        ok, data = got2[(key, k, None)]
                        if ok and len(data) >= 32:
                            second[key] = _word_uint(data)
                        elif key in PRICE_READS and _reverted(ok, data):
                            failed.append(key + REVERTED)
                            revert = describe_revert(data)
                        else:
                            failed.append(key)
                            retry |= _dropped(ok, data)
                flags = tb.get("pause_flags")
                rows.append({
                    "market": k, "snapshot_utc": t, "block_number": block, "comet": m["comet"],
                    "base_token": m["base_token"],
                    **{f: _s(tb.get(f)) for f in ("base_supply_index", "base_borrow_index", "tracking_supply_index",
                                                  "tracking_borrow_index", "total_supply_base", "total_borrow_base")},
                    "last_accrual_time": tb.get("last_accrual_time"), "pause_flags": flags,
                    **{f: (None if flags is None else bool(flags >> i & 1)) for i, f in enumerate(PAUSE_FLAGS)},
                    "total_supply": _s(_word_uint(p.get("ts"))), "total_borrow": _s(_word_uint(p.get("tbw"))),
                    "utilization": _s(_word_uint(p.get("u"))),
                    "supply_rate": _s(second["sr"]), "borrow_rate": _s(second["br"]),
                    "reserves": _s(_int256(p["res"])) if "res" in p else None,
                    "base_balance": _s(_word_uint(p.get("bal"))), "target_reserves": _s(_word_uint(p.get("tr"))),
                    **{q: _s(_word_uint(p.get(q))) for q in _RATE_PARAMS},
                    "base_price_feed": _word_address(p.get("feed")),
                    "base_price": _s(second["bp"]),
                    "num_assets": _word_uint(p.get("n")),
                    "failed_reads": ",".join(sorted(set(failed))) or None,
                    "_retry": retry, "_revert": revert,
                })
                symbols = {a["asset"]: a["symbol"] for a in self.assets[k]}
                for asset, got in p["assets"].items():
                    collateral_row = _collateral_row(k, t, block, asset, symbols.get(asset), got,
                                                     got2.get(("ap", k, asset)))
                    if collateral_row is not None:
                        collateral.append(collateral_row)
        return rows, collateral

    def settle_prices(self, rows: list[dict], collateral: list[dict]) -> None:
        """Price reads that did not complete are sent once more, each on its own rather than through
        Multicall3, where a revert without data looks like a request that did not complete.

        A node that answers "execution reverted" settles the read as the chain's answer (`bp:reverted`,
        `ap:reverted`); a value fills the row. Either way, a row with nothing else missing no longer needs
        its hour read again. Any other error leaves the read as it was, for the re-reads and then `qa comet`.
        Rows are changed in place.
        """
        comets = {m["market"]: m["comet"] for m in self.markets}
        todo = [(r, "bp", r["comet"], r["base_price_feed"]) for r in rows]
        todo += [(r, "ap", comets[r["market"]], r["price_feed"]) for r in collateral]
        for row, key, comet, feed in todo:
            tokens = row["failed_reads"].split(",") if row["failed_reads"] else []
            if key not in tokens or feed is None:
                continue
            try:
                out = self.client.eth_call(comet, "0x" + encode_call("getPrice(address)", feed).hex(),
                                           row["block_number"])
            except ExecutionReverted as exc:
                tokens[tokens.index(key)] = key + REVERTED
                row["_revert"] = describe_revert(exc.data)
            except RpcError as exc:
                log.warning("comet state: %s price read at block %d failed again on its own: %s",
                            row["market"], row["block_number"], exc)
                continue
            else:
                value = _word_uint(bytes.fromhex(out[2:])) if out and len(out) >= 66 else None
                if value is None:
                    continue
                row[PRICE_READS[key]] = str(value)
                tokens.remove(key)
            row["failed_reads"] = ",".join(tokens) or None
            if all(t.endswith(REVERTED) for t in tokens):
                row["_retry"] = False


def _dropped(success: bool, data: bytes) -> bool:
    """True for a sub-call that did not complete (no return data), as opposed to a contract's own revert."""
    return len(data) == 0 or (success and len(data) < 32)


def _reverted(success: bool, data: bytes) -> bool:
    """True for a sub-call that the contract reverted with data (a custom error or a reason)."""
    return not success and len(data) > 0


def describe_revert(data: bytes | str | None) -> str | None:
    """Revert data in a few words: a known custom error, the reason of Error(string), a Panic code, or the
    selector."""
    if isinstance(data, str):
        try:
            data = bytes.fromhex(data[2:] if data.startswith("0x") else data)
        except ValueError:
            return data[:80] or None
    if not isinstance(data, bytes) or not data:
        return None
    head = data[:4]
    if head in _ERRORS:
        return _ERRORS[head]
    try:
        if head == selector("Error(string)"):
            return f'Error("{decode_return(["string"], data[4:])[0][:80]}")'
        if head == selector("Panic(uint256)"):
            return f"Panic(0x{decode_return(['uint256'], data[4:])[0]:x})"
    except Exception:  # malformed revert data: fall back to the selector
        pass
    return "0x" + head.hex() + (f" (+{len(data) - 4} bytes)" if len(data) > 4 else "")


def _asset_info(result: tuple[bool, bytes] | None) -> dict | str | None:
    """getAssetInfoByAddress: the decoded AssetInfo; 'not listed' for a revert with data (BadAsset); None for a
    request that did not complete."""
    if result is None:
        return None
    ok, data = result
    if ok and len(data) >= 8 * 32:
        return decode_asset_info(data)
    if not ok and len(data) >= 4:
        return "not listed"
    return None


def _collateral_row(market: str, t: int, block: int, asset: str, symbol: str | None, got: dict,
                    price: tuple[bool, bytes] | None) -> dict | None:
    info = _asset_info(got.get("ai"))
    ok, data = got.get("tc", (False, b""))
    total = _word_uint(data) if ok and len(data) >= 32 else None
    failed = [] if total is not None else ["tc"]
    if info is None:
        failed.append("ai")
    if info == "not listed" and total == 0:
        return None  # not listed (yet) and nothing supplied
    listed = isinstance(info, dict)
    value = revert = None
    if listed and price is not None:
        if price[0] and len(price[1]) >= 32:
            value = _word_uint(price[1])
        elif _reverted(*price):
            failed.append("ap" + REVERTED)
            revert = describe_revert(price[1])
        else:
            failed.append("ap")
    retry = info is None or total is None or (listed and price is not None and value is None
                                               and _dropped(*price))
    big = ("scale", "borrow_collateral_factor", "liquidate_collateral_factor", "liquidation_factor", "supply_cap")
    return {
        "market": market, "snapshot_utc": t, "block_number": block, "asset": asset, "symbol": symbol,
        "listed": listed if info is not None else None,
        "offset": info["offset"] if listed else None, "price_feed": info["price_feed"] if listed else None,
        **{f: (_s(info[f]) if listed else None) for f in big},
        "total_supply_asset": _s(total), "price": _s(value),
        "failed_reads": ",".join(failed) or None, "_retry": retry, "_revert": revert,
    }


def _table(rows: list[dict], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


def _retry_hours(*tables: list[dict]) -> set[int]:
    """Hours in which some read did not complete (see CometStateReader.read)."""
    return {int(r["snapshot_utc"]) for rows in tables for r in rows if r.get("_retry")}


def _hour_market(row: dict) -> tuple[int, str]:
    return int(row["snapshot_utc"]), row["market"]


def _read_with_rereads(reader: CometStateReader, pairs: list[tuple[int, int]]) -> tuple[list[dict], list[dict]]:
    """Read `pairs`; settle price reads without an answer one by one (CometStateReader.settle_prices), which
    costs one call where re-reading the hour costs a bundle; then read again (up to REREADS times) any hour
    in which a read still did not complete."""
    rows, collateral = reader.read(pairs)
    reader.settle_prices(rows, collateral)
    for attempt in range(1, REREADS + 1):
        bad = _retry_hours(rows, collateral)
        if not bad:
            break
        log.warning("comet state: re-reading %d hour(s) with incomplete reads (attempt %d of %d), first %s",
                    len(bad), attempt, REREADS, iso(min(bad)))
        fresh, fresh_c = reader.read([(t, b) for t, b in pairs if t in bad])
        reader.settle_prices(fresh, fresh_c)
        # sorted() is stable, so market order within an hour and asset order within a market are kept
        rows = sorted([r for r in rows if int(r["snapshot_utc"]) not in bad] + fresh, key=_hour_market)
        collateral = sorted([r for r in collateral if int(r["snapshot_utc"]) not in bad] + fresh_c, key=_hour_market)
    return rows, collateral


def reverted_reads(rows: list[dict], collateral: list[dict]) -> list[dict]:
    """Price reads the chain refused, by market, asset and read: hours, first and last hour, and what the
    revert said (for the manifest and the log)."""
    out: dict[tuple, dict] = {}
    for r, asset, symbol in [(r, r["base_token"], None) for r in rows] + [(r, r["asset"], r["symbol"])
                                                                          for r in collateral]:
        for token in (r["failed_reads"] or "").split(","):
            if not token.endswith(REVERTED):
                continue
            t = int(r["snapshot_utc"])
            item = out.setdefault((r["market"], asset, token), {
                "market": r["market"], "asset": asset, "symbol": symbol, "read": token, "hours": 0,
                "first": t, "last": t, "revert": None})
            item["hours"] += 1
            item["first"], item["last"] = min(item["first"], t), max(item["last"], t)
            item["revert"] = item["revert"] or r.get("_revert")
    return [{**v, "first": iso(v["first"]), "last": iso(v["last"])} for _k, v in sorted(out.items())]


def build_comet_state_month(settings, client, store, registry: CometRegistry, hour_index, month: str,
                            *, force: bool = False, reader: CometStateReader | None = None) -> dict[str, Any]:
    start = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.comet_state_from)))
    stop = min(to_unix(next_month_start(month)), hour_index.last_unix + 1)
    boundaries = hour_index.boundaries(start, stop)
    if not boundaries:
        return {"month": month, "status": "outside window"}
    pairs = [(t, hour_index.block_before(t)) for t in boundaries]
    deployed = [registry.market(k) for k in registry.markets()]
    first = min((m["deploy_block"] for m in deployed), default=None)
    pairs = [(t, b) for t, b in pairs if first is not None and b >= first]
    if not pairs:
        return {"month": month, "status": "no market deployed yet"}
    for m in deployed:
        registry.require_coverage(m["market"], pairs[-1][1])
    paths = {R07: store.partition(R07, month=month), R07_COLLATERAL: store.partition(R07_COLLATERAL, month=month)}
    # Keyed on the markets only: collateral listed after these months has no rows in them, so a registry
    # rebuilt for a longer window (with new collateral) keeps the months already read.
    markets_key = ",".join(f"{m['market']}:{m['comet']}" for m in deployed)
    expect = {"first_boundary": pairs[0][0], "last_boundary": pairs[-1][0], "n_boundaries": len(pairs),
              "markets_sha256": sha256_text(markets_key)}
    if not force and all(store.is_complete(p, expect) for p in paths.values()):
        return {"month": month, "status": "skipped (complete)"}
    reader = reader or CometStateReader(settings, client, registry)
    rows, collateral = [], []
    step = max(1, settings.rpc.multicall.hours_per_batch)
    for i in range(0, len(pairs), step):
        r, c = _read_with_rereads(reader, pairs[i : i + step])
        rows.extend(r)
        collateral.extend(c)
    reverted = reverted_reads(rows, collateral)
    for item in reverted:
        log.info("comet state %s: %s %s: getPrice reverted on-chain in %d hour(s), %s to %s (%s); recorded as %s",
                 month, item["market"], item["symbol"] or "base asset", item["hours"], item["first"], item["last"],
                 item["revert"] or "no revert data", item["read"])
    params = {**expect, "month": month, "markets": [m["market"] for m in deployed], "rpc_host": client.host,
              "reverted_reads": reverted}
    inputs = [store.file(*MARKETS_FILE), store.file(*ASSETS_FILE), store.partition(R01, month=month)]
    store.write(_table(rows, R07_SCHEMA), paths[R07], name="R07_comet_hourly_state", params=params, inputs=inputs)
    store.write(_table(collateral, R07C_SCHEMA), paths[R07_COLLATERAL], name="R07_comet_collateral_hourly",
                params=params, inputs=inputs)
    log.info("comet state %s: %d market-hours, %d collateral rows, %d boundaries", month, len(rows),
             len(collateral), len(pairs))
    return {"month": month, "status": "built", "rows": len(rows), "collateral_rows": len(collateral)}
