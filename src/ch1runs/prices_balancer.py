"""Chunk 5: Balancer pools, R11's Balancer table (added in 0.3.2).

Balancer v2 and v3 pools are DEX price sources like R11's Uniswap v3 and Curve pools. They are read into a
table of their own, so that adding them left R11's months as they were; `prices_usd` chooses among the pools
of every venue by one rule.

* Discovery (`ch1runs balancer-sources`): every v2 pool, from the v2 Vault's TokensRegistered events, and
  every v3 pool, from the v3 Vault's PoolRegistered events. A pool that holds an asset and one of its
  reference tokens (config/prices.yaml) is a candidate for that pair. A reference held as an ERC-4626 wrapper
  (Aave's waEthWETH in a v3 boosted pool) counts, valued at the wrapper's exchange rate; a token the study
  prices as an asset in its own right (sUSDe, pufETH) is never taken for a wrapper. Candidates are kept by
  the rule of `price-sources`: at some sampled block, at least `keep_share` of the value of the asset's
  deepest pool on any venue.
* Hourly reads (`ch1runs balancer-prices`), at B(T): the pool's balances of both tokens, its swap fee and the
  wrapper's rate; then what a small amount of the asset buys of the reference, from Balancer's own query
  (v2: BalancerQueries.querySwap; v3: the Router's querySwapSingleTokenExactIn, which the Vault answers only
  in a static call, from the zero address), so every pool type is priced by its own maths. A v3 query runs
  its swap without reverting, so later reads in the same multicall see it: the pool's state is read first.

Like Curve's get_dy, the quote is net of the pool's swap fee, which R11 records in `fee` (millionths, the
unit of Uniswap's fee tiers; for v3, the static fee, which a pool with a dynamic-fee hook does not charge).
A quote the pool itself refuses with an error (paused, drained below the amount) is named in `failed_reads`
as 'price:reverted': the pool's state, not a failed read. A revert without an error, or one that refuses the
call itself (not a static call, queries disabled), is a failed read like any other.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

import pyarrow as pa
from eth_abi import decode as abi_decode
from eth_utils import keccak

from ch1runs.abi import encode_call, selector
from ch1runs.logs import LogFetcher
from ch1runs.multicall import Call, run_multicall
from ch1runs.prices_onchain import (
    ASSETS_FILE,
    CHOICE_LAG_SECONDS,
    NATIVE,
    POOLS_FILE,
    QUOTE_UNITS,
    R11_SCHEMA,
    HourlyRounds,
    _address,
    _ok,
    _read_pools,
    _read_with_rereads,
    _ref_address_decimals,
    _sample_blocks,
    _sources_diff,
    _table,
    _uint,
    candidate_id,
    declared_assets,
    deploy_blocks,
    pool_values,
    two_sided_value,
    update_month,
)
from ch1runs.registry import token_metadata
from ch1runs.storage import sha256_file, sha256_text
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import ZERO_ADDRESS, iso, midnight_utc, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.prices")

R11_BALANCER = "raw/R11_balancer_prices"
BALANCER_FILE = ("registry", "balancer_pools.parquet")

TOKENS_REGISTERED = "0x" + keccak(text="TokensRegistered(bytes32,address[],address[])").hex()
# The v3 Vault's event, as deployed (VaultExtension's ABI in balancer-deployments, v3/tasks/20241204-v3-vault):
# pool and factory indexed; then the token configs, swap fee, pause window end, role accounts, hooks config and
# liquidity management.
POOL_REGISTERED_DATA = ["(address,uint8,address,bool)[]", "uint256", "uint32", "(address,address,address)",
                        "(bool,bool,bool,bool,bool,bool,bool,bool,bool,bool,address)", "(bool,bool,bool,bool)"]
POOL_REGISTERED = "0x" + keccak(text="PoolRegistered(address,address," + ",".join(POOL_REGISTERED_DATA) + ")").hex()
QUERY_V2 = "querySwap((bytes32,uint8,address,address,uint256,bytes),(address,bool,address,bool))"
QUERY_V3 = "querySwapSingleTokenExactIn(address,address,address,uint256,address,bytes)"
GIVEN_IN = 0
REVERTED_SUFFIX = ":reverted"
# Errors that refuse the call itself, not the swap: v3 answers queries only in a static call, and Balancer can
# switch them off. A quote refused with one of these is a failed read.
CALL_REFUSED = {selector(e) for e in ("NotStaticCall()", "QueriesDisabled()", "QueriesDisabledPermanently()")}
FEE_UNIT = 10**12  # Balancer's fees are fractions with 18 decimals; R11's `fee` is in millionths
V2, V3 = "balancer_v2", "balancer_v3"
V3_GRACE_BLOCKS = 216_000  # about 30 days: by then the v3 Vault had pools

BALANCER_POOL_SCHEMA = pa.schema([
    ("pool", pa.string()), ("venue", pa.string()), ("pool_id", pa.string()), ("asset", pa.string()),
    ("asset_key", pa.string()), ("ref", pa.string()), ("ref_key", pa.string()), ("ref_token", pa.string()),
    ("wrapper", pa.string()), ("asset_decimals", pa.int32()), ("ref_decimals", pa.int32()),
    ("ref_token_decimals", pa.int32()), ("quote_amount", pa.string()), ("pool_tokens", pa.string()),
    ("registered_block", pa.int64()), ("deploy_block", pa.int64()), ("max_share", pa.float64()),
    ("kept", pa.bool_()),
])
CANDIDATE_FIELDS = ("venue", "pool_id", "ref_token", "wrapper", "asset_decimals", "ref_decimals",
                    "ref_token_decimals", "quote_amount", "deploy_block")
# R11's columns, and the token the pool actually holds for the reference with the rate that turns it into the
# reference (the wrapper's exchange rate; empty when the pool holds the reference itself).
BALANCER_SCHEMA = pa.schema([*R11_SCHEMA, ("ref_token", pa.string()), ("ref_rate", pa.float64())])


# ---------------------------------------------------------------------------- reads of one candidate

def _balances(venue: str, data: bytes | None) -> dict[str, int] | None:
    """Raw balance of each token of a pool, from the Vault (v2 getPoolTokens, v3 getPoolTokenInfo)."""
    if data is None:
        return None
    try:
        if venue == V2:
            tokens, balances, _last_change = abi_decode(["address[]", "uint256[]", "uint256"], data)
        else:
            tokens, _info, balances, _live = abi_decode(
                ["address[]", "(uint8,address,bool)[]", "uint256[]", "uint256[]"], data)
    except Exception:
        return None
    if len(tokens) != len(balances):
        return None
    return {t.lower(): int(b) for t, b in zip(tokens, balances, strict=True)}


def refused_by_pool(res) -> bool:
    """The pool's own refusal of a quote: a revert with an error (4 bytes or more) other than one refusing the
    call itself. A revert without data, after it was sent alone, is not one: it is a failed read."""
    return res is not None and not res.success and len(res.data) >= 4 and res.data[:4] not in CALL_REFUSED


def balancer_reading(c: dict, got: dict) -> dict[str, Any]:
    """Price (reference per asset), both balances in token units, the swap fee and the wrapper's rate of one
    candidate, from the results of its reads; and the reads that failed ('price:reverted': the pool refused)."""
    out: dict[str, Any] = {"price": None, "raw": None, "depth_asset": None, "depth_ref": None, "fee": None,
                           "rate": None, "failed": []}
    rate: float | None = 1.0
    if c["wrapper"]:
        res = got.get(("wrapper", c["wrapper"]))
        assets = _uint(_ok(res))
        rate = assets / 10.0 ** c["ref_decimals"] if assets else None
        out["rate"] = rate
        if rate is None and res is not None:
            out["failed"].append("wrapper")
    res = got.get(("price", candidate_id(c)))
    amount_out = _uint(_ok(res))
    if amount_out is None:
        if res is not None:
            out["failed"].append("price" + (REVERTED_SUFFIX if refused_by_pool(res) else ""))
    elif amount_out > 0:
        out["raw"] = str(amount_out)
        if rate is not None:
            out["price"] = (amount_out / 10.0 ** c["ref_token_decimals"] * rate
                            / (int(c["quote_amount"]) / 10.0 ** c["asset_decimals"]))
    res = got.get(("balances", c["pool"]))
    held = _balances(c["venue"], _ok(res))
    if held is None:
        if res is not None:
            out["failed"].append("balances")
    else:
        if c["asset"] in held:
            out["depth_asset"] = held[c["asset"]] / 10.0 ** c["asset_decimals"]
        if c["ref_token"] in held and rate is not None:
            out["depth_ref"] = held[c["ref_token"]] / 10.0 ** c["ref_token_decimals"] * rate
    res = got.get(("fee", c["pool"]))
    fee = _uint(_ok(res))
    if fee is not None:
        out["fee"] = round(fee / FEE_UNIT)
    elif res is not None:
        out["failed"].append("fee")
    return out


def failure_counts(failed_reads: list[str | None]) -> tuple[int, int]:
    """(rows with a failed read, rows whose quote the pool refused) among rows' `failed_reads`."""
    reasons = [set((f or "").split(",")) - {""} for f in failed_reads]
    return (sum(1 for x in reasons if any(not f.endswith(REVERTED_SUFFIX) for f in x)),
            sum(1 for x in reasons if any(f.endswith(REVERTED_SUFFIX) for f in x)))


def _counts(failed_reads: list[str | None]) -> dict[str, int]:
    failed, refused = failure_counts(failed_reads)
    return {"failed_rows": failed, "reverted_rows": refused}


# ---------------------------------------------------------------------------- the hourly reader

class BalancerPriceReader(HourlyRounds):
    """Reads the Balancer candidates at many blocks: once per pool its balances and swap fee, once per wrapper
    its rate, and then each candidate's quote."""

    label = "balancer prices"

    def __init__(self, settings, client, candidates: list[dict], found: list[dict] | None = None):
        """`candidates`: the pools to read; `found`: every candidate of the registry, kept or not (what a stored
        month may hold), by default the same."""
        if settings.prices is None or settings.prices.balancer is None:
            raise SystemExit("config/prices.yaml has no dex.balancer section")
        self.settings, self.client = settings, client
        self.mc = settings.rpc.multicall
        self.cfg = settings.prices.balancer
        self.cands = candidates
        self.all_pools = {candidate_id(c): c for c in (candidates if found is None else found)}
        self._reverting: dict[Any, int] = {}

    @property
    def pools(self) -> list[dict]:
        return self.cands

    @classmethod
    def from_store(cls, settings, client, store) -> BalancerPriceReader:
        path = store.file(*BALANCER_FILE)
        if not path.is_file():
            raise SystemExit("Balancer pools missing: run `ch1runs balancer-sources` first")
        found = store.read(path).to_pylist()
        return cls(settings, client, [r for r in found if r["kept"]], found)

    def only_pools(self, pools: list[dict]) -> BalancerPriceReader:
        """A reader of these candidates alone."""
        return BalancerPriceReader(self.settings, self.client, list(pools), list(self.all_pools.values()))

    def sources_key(self, last_block: int, pools: list[dict] | None = None) -> str:
        """Everything read in a month whose last block is `last_block` (with `pools` in place of the kept ones, if
        given): the month is rebuilt, or updated, only if it changes."""
        parts = [f"{candidate_id(c)}|" + "|".join(str(c[f]) for f in CANDIDATE_FIELDS)
                 for c in (self.cands if pools is None else pools) if c["deploy_block"] <= last_block]
        parts.append(f"contracts|{self.cfg.v2_vault}|{self.cfg.v2_queries}|{self.cfg.v3_vault}|{self.cfg.v3_router}")
        return sha256_text("\n".join(sorted(parts)) + f"\nlag={CHOICE_LAG_SECONDS}")

    def _quote(self, c: dict) -> Call:
        amount = int(c["quote_amount"])
        if c["venue"] == V2:
            data = encode_call(QUERY_V2, (bytes.fromhex(c["pool_id"][2:]), GIVEN_IN, c["asset"], c["ref_token"], amount,
                                          b""), (ZERO_ADDRESS, False, ZERO_ADDRESS, False))
            return Call(self.cfg.v2_queries, data, ("price", candidate_id(c)))
        data = encode_call(QUERY_V3, c["pool"], c["asset"], c["ref_token"], amount, ZERO_ADDRESS, b"")
        return Call(self.cfg.v3_router, data, ("price", candidate_id(c)))

    def _pool_reads(self, c: dict) -> list[Call]:
        if c["venue"] == V2:
            return [Call(self.cfg.v2_vault, encode_call("getPoolTokens(bytes32)", bytes.fromhex(c["pool_id"][2:])),
                         ("balances", c["pool"])),
                    Call(c["pool"], encode_call("getSwapFeePercentage()"), ("fee", c["pool"]))]
        return [Call(self.cfg.v3_vault, encode_call("getPoolTokenInfo(address)", c["pool"]), ("balances", c["pool"])),
                Call(self.cfg.v3_vault, encode_call("getStaticSwapFeePercentage(address)", c["pool"]),
                     ("fee", c["pool"]))]

    def _calls(self, block: int) -> list[Call]:
        """The state reads first, then the quotes: a v3 query leaves its swap in the Vault's storage for the rest
        of the call, so a balance read after it would include the quote's amount."""
        state: list[Call] = []
        quotes: list[Call] = []
        pools: set[str] = set()
        wrappers: set[str] = set()
        for c in self.cands:
            if c["deploy_block"] > block:
                continue
            if c["pool"] not in pools:
                pools.add(c["pool"])
                state += self._pool_reads(c)
            if c["wrapper"] and c["wrapper"] not in wrappers:
                wrappers.add(c["wrapper"])
                state.append(Call(c["wrapper"], encode_call("convertToAssets(uint256)", 10 ** c["ref_token_decimals"]),
                                  ("wrapper", c["wrapper"])))
            quotes.append(self._quote(c))
        return state + quotes

    def results(self, blocks: list[int], *, whole_hours: bool = True) -> list[tuple[dict, bool]]:
        """Per block: the results by key, and whether the block's reads failed as a whole."""
        return self._round([(b, self._calls(b)) for b in blocks], whole_hours=whole_hours)

    def read(self, boundaries: list[tuple[int, int]]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for (t, block), (got, whole) in zip(boundaries, self.results([b for _t, b in boundaries]), strict=True):
            for c in self.cands:
                if c["deploy_block"] > block:
                    continue
                r = balancer_reading(c, got)
                rows.append({"snapshot_utc": t, "block_number": block, "asset": c["asset"], "asset_key": c["asset_key"],
                             "kind": "pool", "venue": c["venue"], "source": c["pool"], "ref": c["ref"],
                             "ref_key": c["ref_key"], "fee": r["fee"], "value": r["price"], "raw": r["raw"],
                             "depth_asset": r["depth_asset"], "depth_ref": r["depth_ref"],
                             "failed_reads": ",".join(r["failed"]) or None, "ref_token": c["ref_token"],
                             "ref_rate": r["rate"] if c["wrapper"] else None, "_retry": whole})
        return rows


# ---------------------------------------------------------------------------- discovery

def _v2_pools(fetcher: LogFetcher, vault: str, first: int, last: int) -> dict[str, dict]:
    """Every v2 pool with the tokens it registered (a pool's own token, in composable pools, left out)."""
    out: dict[str, dict] = {}
    for row in fetcher.fetch([vault], first, last, [TOKENS_REGISTERED]):
        pool_id = row["topic1"]
        pool = "0x" + pool_id[2:42]
        try:
            tokens, _managers = abi_decode(["address[]", "address[]"], bytes.fromhex(row["data"][2:]))
        except Exception:
            log.warning("balancer sources: v2 pool %s registered tokens in an unexpected form", pool)
            continue
        p = out.setdefault(pool, {"venue": V2, "pool": pool, "pool_id": pool_id, "tokens": [],
                                  "registered": row["block_number"]})
        for t in (x.lower() for x in tokens):
            if t != pool and t not in p["tokens"]:
                p["tokens"].append(t)
    return out


def _v3_pools(fetcher: LogFetcher, vault: str, first: int, last: int) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in fetcher.fetch([vault], first, last, [POOL_REGISTERED]):
        pool = "0x" + row["topic1"][-40:]
        try:
            configs = abi_decode(POOL_REGISTERED_DATA, bytes.fromhex(row["data"][2:]))[0]
        except Exception:
            log.warning("balancer sources: v3 pool %s registered in an unexpected form", pool)
            continue
        out[pool] = {"venue": V3, "pool": pool, "pool_id": None, "tokens": [c[0].lower() for c in configs],
                     "registered": row["block_number"]}
    return out


def _wrappers(settings, client, pools: dict[str, dict], refs_of: dict[str, list[tuple[str, str]]],
              universe: set[str], block: int) -> dict[str, str]:
    """ERC-4626 wrappers of reference tokens, among the tokens of pools that hold an asset without one of its
    references: wrapper -> the reference it wraps (`asset()`). The study's own assets are left out: a staking
    or savings token is priced as an asset, not as its redemption value."""
    mc = settings.rpc.multicall
    refs = {r for pairs in refs_of.values() for _k, r in pairs}
    probe: set[str] = set()
    for pool in pools.values():
        held = set(pool["tokens"])
        if any(r not in held for a in held & set(refs_of) for _k, r in refs_of[a]):
            probe |= held - refs - universe - set(pools)
    calls = [Call(t, encode_call("asset()"), t) for t in sorted(probe)]
    out = {}
    # most of these tokens have no asset(): their reads fail inside the multicall and are not sent again
    for res in run_multicall(client, mc.address, calls, block, mc.max_calls_per_multicall):
        underlying = _address(_ok(res))
        if underlying in refs:
            out[res.key] = underlying
    return out


def _candidates(settings, pools: dict[str, dict], assets: dict[str, dict], refs_of: dict[str, list[tuple[str, str]]],
                wrappers: dict[str, str], decimals: dict[str, int], births: dict[str, int]) -> list[dict]:
    """One candidate per (pool, asset, reference): the reference held itself, else through a wrapper."""
    p, cfg = settings.prices, settings.prices.balancer
    out = []
    for pool in sorted(pools.values(), key=lambda x: (x["registered"], x["pool"])):
        held = pool["tokens"]
        for asset in held:
            if asset not in refs_of:
                continue
            a = assets[asset]
            for ref_key, ref in refs_of[asset]:
                if ref in held:
                    token, wrapper = ref, None
                else:
                    wrapper = next((t for t in held if wrappers.get(t) == ref and t != asset), None)
                    if wrapper is None:
                        continue
                    token = wrapper
                _ref, ref_dec = _ref_address_decimals(p, ref_key, decimals)
                if ref_dec is None or decimals.get(token) is None:
                    continue
                contract = cfg.v2_queries if pool["venue"] == V2 else cfg.v3_router
                out.append({
                    "pool": pool["pool"], "venue": pool["venue"], "pool_id": pool["pool_id"], "asset": asset,
                    "asset_key": a["key"], "ref": ref, "ref_key": ref_key, "ref_token": token, "wrapper": wrapper,
                    "asset_decimals": a["decimals"], "ref_decimals": ref_dec, "ref_token_decimals": decimals[token],
                    "quote_amount": str(int(QUOTE_UNITS.get(a["class"] or "other", 1.0) * 10 ** a["decimals"])),
                    "pool_tokens": ",".join(held), "registered_block": pool["registered"],
                    "deploy_block": max(pool["registered"], births[contract]),
                })
    return out


def build_balancer_sources(settings, client, store, hour_index, *, force: bool = False,
                           dry_run: bool = False) -> dict[str, Any]:
    """Find the Balancer pools that can price an asset, and keep those deep enough at some sampled block. With
    `dry_run`, only report how the pools kept would change and the months to read again, and write nothing."""
    p = settings.prices
    if p is None or p.balancer is None:
        raise SystemExit("config/prices.yaml has no dex.balancer section")
    cfg, mc = p.balancer, settings.rpc.multicall
    for f in (ASSETS_FILE, POOLS_FILE):
        if not store.file(*f).is_file():
            raise SystemExit("price sources missing: run `ch1runs price-sources` first (Balancer pools are kept "
                             "against the pools it found)")
    config_sha = sha256_file(settings.config_dir / "prices.yaml")
    if store.manifest(store.file(*ASSETS_FILE)).get("params", {}).get("config_sha256") != config_sha:
        raise SystemExit("config/prices.yaml has changed since `ch1runs price-sources` last ran: run it first")
    end_block = hour_index.block_before(hour_index.last_unix)
    start_t = max(to_unix(midnight_utc(p.start)) - CHOICE_LAG_SECONDS, hour_index.first_unix)
    pools_path = store.file(*POOLS_FILE)
    expect = {"end_block": end_block, "start_block": hour_index.block_before(start_t), "config_sha256": config_sha,
              "price_pools_sha256": store.manifest(pools_path).get("sha256")}
    path = store.file(*BALANCER_FILE)
    if not force and not dry_run and store.is_complete(path, expect):
        return {"status": "skipped (complete)"}

    # -- the venues whose contracts exist by the end of the index (v3 from December 2024)
    contracts = {k: a for k, a in (("v2_vault", cfg.v2_vault), ("v2_queries", cfg.v2_queries),
                                   ("v3_vault", cfg.v3_vault), ("v3_router", cfg.v3_router)) if a}
    births = deploy_blocks(client, list(contracts.values()), 0, end_block)
    venues = {V2: ("v2_vault", "v2_queries"), V3: ("v3_vault", "v3_router")}
    skipped = {}
    for venue, names in venues.items():
        absent = [n for n in names if births.get(contracts.get(n, "")) is None]
        if absent:
            skipped[venue] = ("not configured" if any(n not in contracts for n in names)
                              else f"no code at block {end_block}: {', '.join(absent)}")
            log.info("balancer sources: %s left out (%s)", venue, skipped[venue])

    # -- the pools, from the Vaults' events
    fetcher = LogFetcher(client, settings.rpc.logs)
    pools: dict[str, dict] = {}
    found = {V2: 0, V3: 0}
    if V2 not in skipped:
        pools.update(_v2_pools(fetcher, cfg.v2_vault, births[cfg.v2_vault], end_block))
        found[V2] = len(pools)
        if not found[V2]:
            raise SystemExit(f"balancer sources: no v2 pool registered up to block {end_block}; the v2 Vault has had "
                             "pools since 2021, so its events were not read as expected (check config/prices.yaml)")
    if V3 not in skipped:
        v3 = _v3_pools(fetcher, cfg.v3_vault, births[cfg.v3_vault], end_block)
        pools.update(v3)
        found[V3] = len(v3)
        if not v3 and end_block - births[cfg.v3_vault] > V3_GRACE_BLOCKS:
            raise SystemExit(f"balancer sources: no v3 pool registered up to block {end_block}; the v3 Vault had pools "
                             "within weeks of its launch, so its events were not read as expected")

    # -- assets and their references
    asset_rows = store.read(store.file(*ASSETS_FILE)).to_pylist()
    assets = {r["asset"]: r for r in asset_rows if r["refs"] and r["decimals"] is not None}
    decimals = {r["asset"]: r["decimals"] for r in asset_rows if r["decimals"] is not None}
    for address, dec in p.references.values():
        decimals[address] = dec
    # native ether is not a Balancer token (pools hold WETH), and nothing quotes itself
    refs_of = {a: [(k, p.address_of(k)) for k in r["refs"].split(",") if p.address_of(k) not in (NATIVE, a)]
               for a, r in assets.items()}
    own = {r["asset"] for r in asset_rows} | {a.address for a in p.assets.values()}  # the study's assets
    wrappers = _wrappers(settings, client, pools, refs_of, own, end_block)
    unknown = sorted(set(wrappers) - set(decimals))
    if unknown:
        meta = token_metadata(client, mc.address, unknown, end_block, mc.max_calls_per_multicall)
        decimals.update({t: m["decimals"] for t, m in meta.items() if m.get("decimals") is not None})
    cands = _candidates(settings, pools, assets, refs_of, wrappers, decimals, births)

    # -- keep: at some sampled block, a share of the value of the asset's deepest pool on any venue
    samples = _sample_blocks(settings, hour_index)
    blocks = [b for _t, b in samples]
    others = [r for r in store.read(pools_path).to_pylist() if r["kept"]]
    reader = BalancerPriceReader(settings, client, cands)
    best: dict[str, float] = defaultdict(float)
    quoted: dict[str, set] = {V2: set(), V3: set()}
    held_both: dict[str, set] = {V2: set(), V3: set()}
    unanswered: dict[str, set] = {V2: set(), V3: set()}  # held both tokens; the quote failed, not by the pool
    for block, readings, (got, _whole) in zip(blocks, _read_pools(settings, client, others, blocks),
                                              reader.results(blocks, whole_hours=False), strict=True):
        values = pool_values(readings)  # Uniswap and Curve: pools that do not hold both tokens count for nothing
        mine = {}
        for c in cands:
            if c["deploy_block"] > block:
                continue
            r = balancer_reading(c, got)
            if r["price"]:
                quoted[c["venue"]].add(candidate_id(c))
            if r["depth_asset"] and r["depth_ref"]:
                held_both[c["venue"]].add(candidate_id(c))
                if "price" in r["failed"]:  # not 'price:reverted', the pool's own refusal
                    unanswered[c["venue"]].add(candidate_id(c))
            v = two_sided_value(r["price"], r["depth_asset"], r["depth_ref"], False)
            if v is not None:
                mine[candidate_id(c)] = v
        deepest: dict[str, float] = defaultdict(float)
        for x in others:
            deepest[x["asset"]] = max(deepest[x["asset"]], values.get(candidate_id(x), 0.0))
        for c in cands:
            deepest[c["asset"]] = max(deepest[c["asset"]], mine.get(candidate_id(c), 0.0))
        for c in cands:
            v, top = mine.get(candidate_id(c), 0.0), deepest[c["asset"]]
            if top > 0:
                best[candidate_id(c)] = max(best[candidate_id(c)], v / top)
    declared = declared_assets(p)  # their every pool is kept (qa prices judges each in every hour)
    for c in cands:
        c["max_share"] = best.get(candidate_id(c), 0.0)
        c["kept"] = c["max_share"] >= p.keep_share or c["asset"] in declared
    for venue, what in ((V2, "BalancerQueries.querySwap"), (V3, "the v3 Router's querySwapSingleTokenExactIn")):
        # every quote failed, and not because the pools refused it (paused, beyond their limits)
        if unanswered[venue] and not quoted[venue]:
            raise SystemExit(f"balancer sources: {len(unanswered[venue])} {venue} candidates hold both of their tokens "
                             f"at a sampled block, but {what} answered for none of them and no pool refused, so none "
                             "could be priced. A v3 query runs only in a static call from the zero address: check "
                             "that the endpoint honours eth_call's `from`, or leave v3 out (remove v3_vault and "
                             "v3_router from config/prices.yaml)")
    if dry_run:
        out = _sources_diff(settings, store, hour_index, cands, BALANCER_FILE, CANDIDATE_FIELDS)
        log.info("balancer sources (dry run): %s", out)
        return out

    kept = [c for c in cands if c["kept"]]
    params = {**expect, "start": str(p.start), "samples": [iso(t) for t, _b in samples], "rpc_host": client.host,
              "contracts": contracts, "contract_blocks": {k: births.get(a) for k, a in contracts.items()},
              "venues_left_out": skipped, "v2_pools": found[V2], "v3_pools": found[V3],
              "wrappers": dict(sorted(wrappers.items()))}
    store.write(_table(cands, BALANCER_POOL_SCHEMA), path, name="balancer_pools", params=params,
                inputs=[store.file(*ASSETS_FILE), pools_path])
    by_asset: dict[str, int] = defaultdict(int)
    for c in kept:
        by_asset[c["asset_key"]] += 1
    summary = {
        "v2_pools": found[V2], "v3_pools": found[V3], "venues_left_out": skipped, "candidates": len(cands),
        "kept": len(kept), "kept_v2": sum(c["venue"] == V2 for c in kept),
        "kept_v3": sum(c["venue"] == V3 for c in kept), "kept_through_a_wrapper": sum(bool(c["wrapper"]) for c in kept),
        "assets_with_balancer_pools": dict(sorted(by_asset.items())),
        # at some sampled block: candidates whose pool held both tokens, and candidates that were quoted (far
        # fewer quoted than held would point at a refusal of the queries themselves)
        "candidates_holding_both_tokens": {V2: len(held_both[V2]), V3: len(held_both[V3])},
        "candidates_quoting": {V2: len(quoted[V2]), V3: len(quoted[V3])},
    }
    log.info("balancer sources: %s", summary)
    return summary


# ---------------------------------------------------------------------------- hourly reads

def build_balancer_month(settings, client, store, hour_index, month: str, *, force: bool = False,
                         reader: BalancerPriceReader | None = None) -> dict[str, Any]:
    start = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.prices.start)), hour_index.first_unix)
    stop = min(to_unix(next_month_start(month)), hour_index.last_unix + 1)
    boundaries = hour_index.boundaries(start, stop)
    if not boundaries:
        return {"month": month, "status": "outside window"}
    pairs = [(t, hour_index.block_before(t)) for t in boundaries]
    reader = reader or BalancerPriceReader.from_store(settings, client, store)
    path = store.partition(R11_BALANCER, month=month)
    expect = {"first_boundary": pairs[0][0], "last_boundary": pairs[-1][0], "n_boundaries": len(pairs),
              "sources_sha256": reader.sources_key(pairs[-1][1])}
    if not force and store.is_complete(path, expect):
        return {"month": month, "status": "skipped (complete)"}
    inputs = [store.file(*BALANCER_FILE), store.partition(R01, month=month)]
    if not force:
        updated = update_month(store, path, reader, pairs, expect, BALANCER_SCHEMA, "R11_balancer_prices", month,
                               inputs, _counts)
        if updated is not None:
            return updated
    rows: list[dict[str, Any]] = []
    step = max(1, settings.rpc.multicall.hours_per_batch)
    for i in range(0, len(pairs), step):
        rows += _read_with_rereads(reader, pairs[i : i + step])
    failed, refused = failure_counts([r["failed_reads"] for r in rows])
    params = {**expect, "month": month, "rows": len(rows), "failed_rows": failed, "reverted_rows": refused,
              "rpc_host": client.host}
    store.write(_table(rows, BALANCER_SCHEMA), path, name="R11_balancer_prices", params=params, inputs=inputs)
    log.info("balancer prices %s: %d rows, %d with a failed read, %d with a quote the pool refused, %d boundaries",
             month, len(rows), failed, refused, len(pairs))
    return {"month": month, "status": "built", "rows": len(rows), "failed_rows": failed, "reverted_rows": refused}
