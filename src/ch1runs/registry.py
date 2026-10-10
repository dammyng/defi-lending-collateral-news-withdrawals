"""Chunk 2: market and reserve registry, rebuilt from the chain.

For each market the registry starts from the PoolAddressesProvider in
config/markets.yaml and reads everything else on-chain:

1. checks that the provider still points to the pool, configurator and oracle in the config;
2. finds the provider's deployment block (binary search on eth_getCode);
3. reads every provider and configurator log from deployment to the end of the window;
4. lists each reserve from `ReserveInitialized` (its aToken and debt tokens), its
   drop date, its interest-rate strategies, and the market's oracles over time;
5. reads token symbols and decimals.

Outputs: data/registry/market_addresses.parquet and data/registry/reserves.parquet,
plus the provider and configurator logs in data/source/registry_logs/.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import pyarrow as pa

from ch1runs.abi import decode_log, encode_call
from ch1runs.events_aave import REGISTRY as EVENTS
from ch1runs.logs import LogFetcher, logs_table
from ch1runs.multicall import Call, run_multicall
from ch1runs.rpc import RpcError
from ch1runs.util import ZERO_ADDRESS, bytes32_text, midnight_utc, to_unix

log = logging.getLogger("ch1runs.registry")

ADDRESS_SCHEMA = pa.schema(
    [
        pa.field("market", pa.string(), nullable=False),
        pa.field("role", pa.string(), nullable=False),
        pa.field("address", pa.string(), nullable=False),
        pa.field("reserve", pa.string()),
        pa.field("valid_from_block", pa.int64(), nullable=False),
        pa.field("source", pa.string(), nullable=False),
    ]
)

RESERVE_SCHEMA = pa.schema(
    [
        pa.field("market", pa.string(), nullable=False),
        pa.field("reserve", pa.string(), nullable=False),
        pa.field("symbol", pa.string()),
        pa.field("decimals", pa.int32()),
        pa.field("a_token", pa.string(), nullable=False),
        pa.field("a_token_symbol", pa.string()),
        pa.field("variable_debt_token", pa.string()),
        pa.field("stable_debt_token", pa.string()),
        pa.field("initial_rate_strategy", pa.string()),
        pa.field("listed_block", pa.int64(), nullable=False),
        pa.field("listed_tx", pa.string()),
        pa.field("dropped_block", pa.int64()),
    ]
)


# ---------------------------------------------------------------------------- on-chain reads

def _call_address(client, to: str, signature: str, block: int) -> str | None:
    try:
        out = client.eth_call(to, "0x" + encode_call(signature).hex(), block)
    except RpcError:
        return None
    if not out or len(out) < 66:
        return None
    return "0x" + out[-40:].lower()


def find_deploy_block(client, address: str, head: int) -> int:
    """First block at which `address` has code (binary search; needs an archive node)."""
    if client.get_code(address, head) in (None, "0x", ""):
        raise RpcError(f"{address} has no code at the head block")
    lo, hi = 0, head
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if client.get_code(address, mid) in (None, "0x", ""):
            lo = mid
        else:
            hi = mid
    return hi


def _deployed_from(client, address: str, end_block: int, *, fallback: int) -> int | None:
    """Deployment block of `address`; `fallback` if the search fails; None if it has no code by `end_block`."""
    try:
        if client.get_code(address, end_block) in (None, "0x", ""):
            return None
        return find_deploy_block(client, address, end_block)
    except RpcError:
        return fallback


def _decode_symbol(data: bytes) -> str | None:
    if not data:
        return None
    try:
        from eth_abi import decode as abi_decode

        return abi_decode(["string"], data)[0]
    except Exception:
        raw = data[:32].rstrip(b"\x00")  # bytes32 symbols (MKR and others)
        try:
            return raw.decode("utf-8") or None
        except UnicodeDecodeError:
            return None


def token_metadata(client, multicall_address: str, tokens: list[str], block: int, max_calls: int) -> dict[str, dict]:
    calls = []
    for t in tokens:
        calls.append(Call(t, encode_call("symbol()"), (t, "symbol")))
        calls.append(Call(t, encode_call("decimals()"), (t, "decimals")))
    meta: dict[str, dict] = defaultdict(dict)
    for res in run_multicall(client, multicall_address, calls, block, max_calls):
        token, what = res.key
        if not res.success:
            continue
        if what == "symbol":
            meta[token]["symbol"] = _decode_symbol(res.data)
        elif len(res.data) >= 32:
            meta[token]["decimals"] = int.from_bytes(res.data[:32], "big")
    return meta


# ---------------------------------------------------------------------------- build

def build_market_registry(
    settings, client, store, hour_index, market_key: str, *, verify: bool = True
) -> dict[str, Any]:
    m = settings.market(market_key)
    end_block = hour_index.block_before(hour_index.last_unix)
    # The index may start earlier (Compound v3 needs 2022); Aave-family logs start at history_start.
    history_unix = max(hour_index.first_unix, to_unix(midnight_utc(settings.history_start)))
    history_block = hour_index.block_before(history_unix)

    if client.get_code(m.pool_addresses_provider, end_block) in (None, "0x", ""):
        log.info("%s: not deployed by block %d (end of the hour index); nothing to register", market_key, end_block)
        return {"market": market_key, "deploy_block": None, "first_listing_block": None, "end_block": end_block,
                "addresses": [], "reserves": []}

    if verify:
        # The pool and configurator are proxies fixed for a market's life: a mismatch means a wrong config.
        found = {
            "pool": _call_address(client, m.pool_addresses_provider, "getPool()", end_block),
            "pool_configurator": _call_address(client, m.pool_addresses_provider, "getPoolConfigurator()", end_block),
        }
        expected = {"pool": m.pool, "pool_configurator": m.pool_configurator}
        bad = {k: (expected[k], v) for k, v in found.items() if v != expected[k]}
        if bad:
            raise SystemExit(
                f"{market_key}: config/markets.yaml disagrees with the provider at block {end_block}: {bad}. "
                "Check the address book and update the config (or rerun with --no-verify)."
            )
        # The oracle can be replaced by governance; the registry follows it through events.
        oracle_now = _call_address(client, m.pool_addresses_provider, "getPriceOracle()", end_block)
        if oracle_now != m.oracle:
            log.warning("%s: the provider's oracle at block %d is %s, the config lists %s (oracles change; "
                        "both are registered)", market_key, end_block, oracle_now, m.oracle)

    if m.deploy_block:
        deploy = int(m.deploy_block)
    else:
        try:
            deploy = find_deploy_block(client, m.pool_addresses_provider, end_block)
        except RpcError as exc:
            deploy = settings.registry_scan_fallback_block
            log.warning("%s: deployment search failed (%s); scanning from block %d", market_key, exc, deploy)

    # Provider and configurator logs from deployment to the end of the window.
    fetcher = LogFetcher(client, settings.rpc.logs)
    roots = {m.pool_addresses_provider: "provider", m.pool_configurator: "configurator"}
    rows = fetcher.fetch(list(roots), deploy, end_block)
    store.write(
        logs_table(rows),
        store.partition("source/registry_logs", market=market_key),
        name="source_registry_logs",
        params={"market": market_key, "from_block": deploy, "to_block": end_block, "rpc_host": client.host},
    )

    reserves: dict[str, dict[str, Any]] = {}
    strategies: dict[str, int] = {}
    oracles: dict[str, int] = {}
    found_by: dict[str, str] = {}  # address -> how it was discovered (the `source` column)
    for r in rows:
        role = roots[r["address"]]
        topics = [r["topic0"], r["topic1"], r["topic2"], r["topic3"]]
        spec = EVENTS.lookup(role, r["topic0"], sum(t is not None for t in topics))
        if spec is None:
            continue
        v = decode_log(spec, topics, r["data"])
        b = r["block_number"]
        if spec.name == "ReserveInitialized":
            reserves[v["asset"]] = {
                "reserve": v["asset"],
                "a_token": v["aToken"],
                "variable_debt_token": v["variableDebtToken"],
                "stable_debt_token": v["stableDebtToken"],
                "initial_rate_strategy": v["interestRateStrategyAddress"],
                "listed_block": b,
                "listed_tx": r["transaction_hash"],
                "dropped_block": None,
            }
            strategies.setdefault(v["interestRateStrategyAddress"], b)
            found_by.setdefault(v["interestRateStrategyAddress"], "event:ReserveInitialized")
        elif spec.name == "ReserveDropped" and v["asset"] in reserves:
            reserves[v["asset"]]["dropped_block"] = b
        elif spec.name == "ReserveInterestRateStrategyChanged":
            strategies.setdefault(v["newStrategy"], b)
            found_by.setdefault(v["newStrategy"], "event:ReserveInterestRateStrategyChanged")
        elif spec.name == "ReserveInterestRateDataChanged":
            strategies.setdefault(v["strategy"], b)
            found_by.setdefault(v["strategy"], "event:ReserveInterestRateDataChanged")
        elif spec.name == "PriceOracleUpdated" or (
            spec.name == "AddressSet" and bytes32_text(v["id"]) == "PRICE_ORACLE"
        ):
            oracles.setdefault(v["newAddress"], b)
            found_by.setdefault(v["newAddress"], f"event:{spec.name}")
    if m.oracle not in oracles:  # configured oracle set without an event: start at its own deployment
        start = _deployed_from(client, m.oracle, end_block, fallback=deploy)
        if start is not None:
            oracles[m.oracle] = start
            found_by[m.oracle] = "config"

    # Users can only hold positions in listed reserves, so the first listing (not the
    # provider's deployment, which can come weeks earlier) is what history_start must precede.
    first_listing = min((r["listed_block"] for r in reserves.values()), default=None)
    if first_listing is not None and first_listing <= history_block:
        log.warning(
            "%s listed its first reserve at block %d, before history_start (block %d). Move history_start "
            "earlier in config/study.yaml, or balances rebuilt in chunk 7 will miss early events.",
            market_key, first_listing, history_block,
        )

    mc = settings.rpc.multicall
    # Cross-check: the strategy each reserve uses at the end of the window. Any strategy that no
    # configurator event announced gets its own deployment block as start, so that rebuilding the
    # registry for a longer window does not change the address sets of months already extracted.
    current = run_multicall(
        client, mc.address,
        [Call(m.pool, encode_call("getReserveData(address)", a), a) for a in sorted(reserves)],
        end_block, mc.max_calls_per_multicall,
    )
    for res in current:
        if res.success and len(res.data) >= 12 * 32:
            strategy = "0x" + res.data[11 * 32 + 12 : 12 * 32].hex()
            if strategy in strategies or strategy == ZERO_ADDRESS:
                continue
            start = _deployed_from(client, strategy, end_block, fallback=deploy)
            if start is not None:
                strategies[strategy] = start
                found_by[strategy] = "call:getReserveData"
                log.warning("%s: strategy %s was not announced by any configurator event; logs from block %d",
                            market_key, strategy, start)

    tokens = sorted({res["reserve"] for res in reserves.values()} | {res["a_token"] for res in reserves.values()})
    meta = token_metadata(client, mc.address, tokens, end_block, mc.max_calls_per_multicall)

    address_rows = [
        dict(market=market_key, role="provider", address=m.pool_addresses_provider, reserve=None,
             valid_from_block=deploy, source="config"),
        dict(market=market_key, role="pool", address=m.pool, reserve=None, valid_from_block=deploy, source="config"),
        dict(market=market_key, role="configurator", address=m.pool_configurator, reserve=None,
             valid_from_block=deploy, source="config"),
    ]
    for addr, b in sorted(oracles.items()):
        address_rows.append(dict(market=market_key, role="oracle", address=addr, reserve=None, valid_from_block=b,
                                 source=found_by.get(addr, "config")))
    for addr, b in sorted(strategies.items()):
        if addr != ZERO_ADDRESS:
            address_rows.append(dict(market=market_key, role="rate_strategy", address=addr, reserve=None,
                                     valid_from_block=b, source=found_by.get(addr, "event:configurator")))
    reserve_rows = []
    for res in sorted(reserves.values(), key=lambda x: (x["listed_block"], x["reserve"])):
        for role, col in (("atoken", "a_token"), ("vdebt", "variable_debt_token"), ("sdebt", "stable_debt_token")):
            if res[col] and res[col] != ZERO_ADDRESS:
                address_rows.append(dict(market=market_key, role=role, address=res[col], reserve=res["reserve"],
                                         valid_from_block=res["listed_block"], source="event:ReserveInitialized"))
        reserve_rows.append({
            "market": market_key,
            **res,
            "symbol": meta.get(res["reserve"], {}).get("symbol"),
            "decimals": meta.get(res["reserve"], {}).get("decimals"),
            "a_token_symbol": meta.get(res["a_token"], {}).get("symbol"),
        })
    log.info("registry %s: deployed at block %d; %d reserves, %d strategies, %d oracles",
             market_key, deploy, len(reserve_rows), len(strategies), len(oracles))
    return {"market": market_key, "deploy_block": deploy, "first_listing_block": first_listing,
            "end_block": end_block, "addresses": address_rows, "reserves": reserve_rows}


def build_registry(settings, client, store, hour_index, markets: list[str], *, verify: bool = True) -> dict[str, Any]:
    """Build (or rebuild) the registry for `markets`, keeping other markets' rows."""
    addresses, reserves, summary, end_blocks = [], [], {}, {}
    for key in markets:
        out = build_market_registry(settings, client, store, hour_index, key, verify=verify)
        addresses.extend(out["addresses"])
        reserves.extend(out["reserves"])
        end_blocks[key] = out["end_block"]
        summary[key] = {"deploy_block": out["deploy_block"], "first_listing_block": out["first_listing_block"],
                        "reserves": len(out["reserves"])}
    addr_path = store.file("registry", "market_addresses.parquet")
    res_path = store.file("registry", "reserves.parquet")
    keep = set(markets)
    if addr_path.is_file():
        prev = store.read(addr_path).to_pylist()
        addresses = [r for r in prev if r["market"] not in keep] + addresses
        previous_ends = store.manifest(addr_path).get("params", {}).get("end_blocks", {})
        end_blocks = {**{k: v for k, v in previous_ends.items() if k not in keep}, **end_blocks}
    if res_path.is_file():
        prev = store.read(res_path).to_pylist()
        reserves = [r for r in prev if r["market"] not in keep] + reserves
    # end_blocks: the last block each market's registry covers; later steps refuse to go beyond it.
    params = {"markets": sorted(set(end_blocks)), "end_blocks": end_blocks, "rpc_host": client.host}
    inputs = [p for k in markets if (p := store.partition("source/registry_logs", market=k)).is_file()]
    store.write(pa.Table.from_pylist(addresses, schema=ADDRESS_SCHEMA), addr_path, name="registry_market_addresses",
                params=params, inputs=inputs)
    store.write(pa.Table.from_pylist(reserves, schema=RESERVE_SCHEMA), res_path, name="registry_reserves",
                params=params, inputs=inputs)
    return summary


# ---------------------------------------------------------------------------- read

@dataclass
class AddressInfo:
    role: str
    reserve: str | None
    valid_from_block: int


class Registry:
    def __init__(self, addresses: list[dict], reserves: list[dict], end_blocks: dict[str, int] | None = None):
        self._addresses = addresses
        self._reserves = reserves
        self.end_blocks = dict(end_blocks or {})  # market -> last block the registry covers

    @classmethod
    def from_store(cls, store) -> Registry:
        a = store.file("registry", "market_addresses.parquet")
        r = store.file("registry", "reserves.parquet")
        if not (a.is_file() and r.is_file()):
            raise SystemExit("registry missing: run `ch1runs registry` first (chunk 2).")
        ends = store.manifest(a).get("params", {}).get("end_blocks", {})
        return cls(store.read(a).to_pylist(), store.read(r).to_pylist(), ends)

    def require_coverage(self, market: str, block: int) -> None:
        """Stop if `block` lies after the end of the registry: reserves listed later would be missed."""
        end = self.end_blocks.get(market)
        if end is not None and block > end:
            raise SystemExit(f"the registry for {market} ends at block {end}, before block {block}: "
                             "rebuild it with `ch1runs registry` after extending the hour index.")

    def markets(self) -> list[str]:
        return sorted({r["market"] for r in self._addresses})

    def roles(self, market: str) -> dict[str, AddressInfo]:
        """address -> role. An address listed twice keeps its earliest row."""
        out: dict[str, AddressInfo] = {}
        for r in sorted(self._addresses, key=lambda x: x["valid_from_block"]):
            if r["market"] == market and r["address"] not in out:
                out[r["address"]] = AddressInfo(r["role"], r["reserve"], r["valid_from_block"])
        return out

    def addresses_for(self, market: str, up_to_block: int) -> list[str]:
        return sorted({r["address"] for r in self._addresses
                       if r["market"] == market and r["valid_from_block"] <= up_to_block})

    def reserves(self, market: str) -> list[dict]:
        return [r for r in self._reserves if r["market"] == market]

    def active_reserves(self, market: str, block: int) -> list[dict]:
        return [r for r in self.reserves(market)
                if r["listed_block"] <= block and (r["dropped_block"] is None or r["dropped_block"] > block)]

    def first_block(self, market: str) -> int | None:
        blocks = [r["valid_from_block"] for r in self._addresses if r["market"] == market]
        return min(blocks) if blocks else None
