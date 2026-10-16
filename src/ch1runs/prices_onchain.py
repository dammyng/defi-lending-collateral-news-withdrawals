"""Chunk 5: on-chain prices (R11).

Assets with no exchange market (staking tokens, BTC wrappers, most stablecoins, Pendle principal tokens)
are priced on-chain, every hour at block B(T), like R05 and R07:

* DEX pools: Uniswap v3 pools (marginal price from `slot0`) and Curve pools (`get_dy` for a small amount),
  found on-chain for each asset against its reference tokens (config/prices.yaml), with both of each
  pool's balances. A pool that holds several of the configured tokens is one candidate for each (asset,
  reference) pair it can quote, read separately. R11 keeps these reads as they are; which pool sets an
  asset's price each hour is decided from them in `prices_usd` (a pool must hold both of its tokens and
  at least $10,000; the one deepest a day earlier wins). Balancer pools are read into a table of their
  own, R11's Balancer table (`prices_balancer`), as are Uniswap v4's (`prices_uniswap_v4`), and compete
  under the same rule.
* Exchange rates: a call on the token (stEthPerToken, getRate, convertToAssets, ...) or the ratio that
  Aave's price adapter uses (`aave_adapter`).
* Pendle principal tokens: each token's market is found on-chain; the price is the PT's value in the
  market's asset from the implied rate after the last swap: exp(-lnImpliedRate x time to expiry / year).
* Chainlink: every answer (AnswerUpdated) of a few core feeds, from all of their aggregators.

Discovery (`ch1runs price-sources`) writes four registry files; `ch1runs onchain-prices` reads every
hour; `ch1runs chainlink-logs` fetches the answers.
"""

from __future__ import annotations

import copy
import logging
import math
from collections import defaultdict
from typing import Any

import pyarrow as pa
from eth_abi import decode as abi_decode
from eth_utils import keccak

from ch1runs.abi import encode_call
from ch1runs.logs import LogFetcher, month_block_range
from ch1runs.multicall import Call, Result, run_multicall, run_multicalls
from ch1runs.registry import _decode_symbol, token_metadata
from ch1runs.rpc import ExecutionReverted, RpcError
from ch1runs.storage import sha256_file, sha256_text
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import ZERO_ADDRESS, iso, iter_months, midnight_utc, month_start, next_month_start, to_hex, to_unix

log = logging.getLogger("ch1runs.prices")

R11 = "raw/R11_onchain_prices"
R11_CHAINLINK = "raw/R11_chainlink_answers"
ASSETS_FILE = ("registry", "price_assets.parquet")
POOLS_FILE = ("registry", "price_pools.parquet")
PENDLE_FILE = ("registry", "pendle_markets.parquet")
CHAINLINK_FILE = ("registry", "chainlink_aggregators.parquet")
SOURCE_FILES = (ASSETS_FILE, POOLS_FILE, PENDLE_FILE, CHAINLINK_FILE)

NATIVE = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"  # native ether, as Curve names it
Q96 = 2**96
YEAR_SECONDS = 365 * 86400  # Pendle's year
TRANSFER_TOPIC = "0x" + keccak(text="Transfer(address,address,uint256)").hex()
ANSWER_UPDATED = "0x" + keccak(text="AnswerUpdated(int256,uint256,uint256)").hex()
# Amount of an asset priced in a Curve pool, by class, in units of the asset.
QUOTE_UNITS = {"staking": 0.1, "btc_wrapper": 0.001, "stable": 100.0, "yield": 100.0, "pegged": 100.0,
               "other": 1.0, "exchange": 1.0, "pt": 100.0}
CURVE_DY = ("get_dy(int128,int128,uint256)", "get_dy(uint256,uint256,uint256)")
CURVE_DY_UNDERLYING = ("get_dy_underlying(int128,int128,uint256)",)
REREADS = 3
# An hour is read again when at least this share of its reads came back without data: the request failed
# as a whole. Fewer such reads are each sent again on their own, where a revert shows as a revert.
DROPPED_SHARE_FOR_REREAD = 0.5
# Hourly reads go in smaller bundles than R05's: Curve's get_dy costs far more gas than a storage read.
CALLS_PER_MULTICALL = 60
CHOICE_LAG_SECONDS = 86400  # pools are ranked on their depth this long before the hour (prices_usd)
# A pool quotes a market price only if it holds both of its tokens: each side at least this share of the pool's
# value, at its own price. A Uniswap v3 pool left at the edge of its price range, or emptied, holds next to
# nothing on one side (10^-30 of its value, or none) and quotes a price no trade could get; one that sellers
# have drained still holds a little (0.07% in rsETH's pools after April 2026) and its price is a real one.
TWO_SIDED_SHARE = 1e-4
# A read that reverted without data (a drained pool, a feed that is not a ratio adapter) is taken to revert
# again for about a day before it is sent alone once more.
REVERT_RECHECK_BLOCKS = 7200
REVERTED = b"\x00"  # marks a sub-call settled as a revert, so it no longer looks dropped
PENDLE_SCAN_BLOCKS = 216_000  # about 30 days: a market is created and seeded soon after its PT


# ---------------------------------------------------------------------------- small helpers

def _uint(data: bytes | None, i: int = 0) -> int | None:
    return int.from_bytes(data[32 * i : 32 * (i + 1)], "big") if data and len(data) >= 32 * (i + 1) else None


def _int(data: bytes | None, i: int = 0) -> int | None:
    return int.from_bytes(data[32 * i : 32 * (i + 1)], "big", signed=True) if data and len(data) >= 32 * (i + 1) \
        else None


def _address(data: bytes | None, i: int = 0) -> str | None:
    word = data[32 * i : 32 * (i + 1)] if data and len(data) >= 32 * (i + 1) else None
    return "0x" + word[12:].hex() if word else None


def _ok(res) -> bytes | None:
    return res.data if res is not None and res.success and len(res.data) >= 32 else None


def _dropped(success: bool, data: bytes) -> bool:
    """A sub-call that did not complete (no return data), as opposed to a contract's own revert."""
    return len(data) == 0 or (success and len(data) < 32)


def _reverted(res) -> bool:
    """The contract's own revert: failed, with return data (or settled as a revert)."""
    return res is not None and not res.success and len(res.data) > 0


def uniswap_price(sqrt_price_x96: int, asset_is_token0: bool, dec_asset: int, dec_ref: int) -> float:
    """Reference tokens per asset at the pool's current (marginal) price."""
    raw = (sqrt_price_x96 / Q96) ** 2  # token1 per token0, in raw units
    per_asset = raw if asset_is_token0 else 1.0 / raw
    return per_asset * 10.0 ** (dec_asset - dec_ref)


def curve_price(dx: int, dy: int, dec_asset: int, dec_ref: int) -> float:
    return (dy / 10.0**dec_ref) / (dx / 10.0**dec_asset)


def pt_price(ln_implied_rate: int, expiry: int, at: int) -> float:
    """PT value in its market's asset: exp(-ln(1 + implied rate) x years to expiry); 1 at and after expiry."""
    if at >= expiry:
        return 1.0
    return math.exp(-(ln_implied_rate / 1e18) * (expiry - at) / YEAR_SECONDS)


def candidate_id(c: dict) -> str:
    """One pool can quote several (asset, reference) pairs; each is its own candidate."""
    return f"{c['pool']}|{c['asset']}|{c['ref_key']}"


def settle_dropped(client, calls: dict[Any, Call], results: list[Result], block: int) -> list[Result]:
    """Send again, one by one, the sub-calls that came back without data. A node's "execution reverted" is
    kept as a revert (a one-byte marker, so it no longer looks dropped); an answer replaces the empty one."""
    out = []
    for res in results:
        if _dropped(res.success, res.data) and res.key in calls:
            call = calls[res.key]
            try:
                raw = client.eth_call(call.target, "0x" + call.data.hex(), block)
                res = Result(res.key, True, bytes.fromhex(raw[2:]) if raw and len(raw) > 2 else b"")
            except ExecutionReverted:
                res = Result(res.key, False, REVERTED)
            except RpcError:
                pass
        out.append(res)
    return out


def _read(client, mc_address: str, calls: list[Call], block: int, size: int) -> list[Result]:
    """Multicall3 reads at one block; sub-calls that came back without data are sent again on their own."""
    return settle_dropped(client, {c.key: c for c in calls}, run_multicall(client, mc_address, calls, block, size),
                          block)


def deploy_blocks(client, addresses: list[str], lo: int, hi: int) -> dict[str, int | None]:
    """First block in [lo, hi] at which each address has code: lo if it already had code then, None if it has
    none at hi. Binary search for all addresses at once, one JSON-RPC batch a round."""
    def codes(pairs: list[tuple[str, int]]) -> list[bool]:
        if not pairs:
            return []
        if hasattr(client, "batch"):
            answers = client.batch([("eth_getCode", [a, to_hex(b)]) for a, b in pairs])
        else:
            answers = [client.get_code(a, b) for a, b in pairs]
        return [ans not in (None, "", "0x") for ans in answers]

    addresses = sorted(set(addresses))
    out: dict[str, int | None] = {}
    at_hi = codes([(a, hi) for a in addresses])
    live = [a for a, has in zip(addresses, at_hi, strict=True) if has]
    out.update({a: None for a, has in zip(addresses, at_hi, strict=True) if not has})
    at_lo = codes([(a, lo) for a in live])
    out.update({a: lo for a, has in zip(live, at_lo, strict=True) if has})
    bounds = {a: [lo, hi] for a, has in zip(live, at_lo, strict=True) if not has}
    while bounds:
        pending = [(a, (l_ + h_) // 2) for a, (l_, h_) in bounds.items() if h_ - l_ > 1]
        for (a, mid), has in zip(pending, codes(pending), strict=True):
            bounds[a][1 if has else 0] = mid
        for a in [a for a, (l_, h_) in bounds.items() if h_ - l_ <= 1]:
            out[a] = bounds.pop(a)[1]
    return out


# ---------------------------------------------------------------------------- the asset universe

def price_universe(settings, store) -> list[dict[str, Any]]:
    """Every asset the lending registries name (Aave and SparkLend reserves, Compound v3 collateral and base
    assets), with its configured class: 'pt' for Pendle principal tokens, None if config/prices.yaml lacks it."""
    rows: dict[str, dict[str, Any]] = {}

    def add(address: str, symbol: str | None, decimals: int | None, market: str) -> None:
        r = rows.setdefault(address.lower(), {"asset": address.lower(), "symbol": symbol, "decimals": decimals,
                                              "markets": set()})
        r["markets"].add(market)

    reserves = store.file("registry", "reserves.parquet")
    if reserves.is_file():
        for r in store.read(reserves).to_pylist():
            add(r["reserve"], r["symbol"], r["decimals"], r["market"])
    comet_assets, comet_markets = store.file("registry", "comet_assets.parquet"), \
        store.file("registry", "comet_markets.parquet")
    if comet_assets.is_file():
        for r in store.read(comet_assets).to_pylist():
            add(r["asset"], r["symbol"], r["decimals"], r["market"])
    if comet_markets.is_file():
        for r in store.read(comet_markets).to_pylist():
            if r.get("base_token") and r.get("deploy_block") is not None:
                add(r["base_token"], r.get("base_symbol"), r.get("base_decimals"), r["market"])
    if not rows:
        raise SystemExit("no lending registry found: run chunks 2 and 4 first")
    out = []
    for r in sorted(rows.values(), key=lambda x: (x["symbol"] or "", x["asset"])):
        cfg = settings.prices.asset_at(r["asset"])
        cls = cfg.cls if cfg else ("pt" if (r["symbol"] or "").startswith("PT-") else None)
        out.append({**r, "markets": ",".join(sorted(r["markets"])),
                    "key": cfg.key if cfg else (r["symbol"] or r["asset"]), "class": cls})
    return out


# ---------------------------------------------------------------------------- pools

def _pool_calls(pool: dict, mc_address: str) -> list[Call]:
    """The price read(s) and the two balance reads of one candidate."""
    cid = candidate_id(pool)
    if pool["venue"] == "uniswap_v3":
        calls = [Call(pool["pool"], encode_call("slot0()"), ("price", cid, None))]
    else:
        sigs = [pool["dy_call"]] if pool.get("dy_call") else (CURVE_DY_UNDERLYING if pool["underlying"] else CURVE_DY)
        calls = [Call(pool["pool"], encode_call(sig, pool["i"], pool["j"], int(pool["quote_amount"])),
                      ("price", cid, sig)) for sig in sigs]
    calls.append(Call(pool["asset"], encode_call("balanceOf(address)", pool["pool"]), ("asset_bal", cid, None)))
    if pool["underlying"]:
        pass  # a metapool holds the base pool's LP token, not the reference: its asset side stands for both
    elif pool["ref"] == NATIVE:
        calls.append(Call(mc_address, encode_call("getEthBalance(address)", pool["pool"]), ("ref_bal", cid, None)))
    else:
        calls.append(Call(pool["ref"], encode_call("balanceOf(address)", pool["pool"]), ("ref_bal", cid, None)))
    return calls


def _pool_reading(pool: dict, got: dict) -> dict[str, Any]:
    """Price (reference tokens per asset), the two balances in token units, and what failed."""
    out: dict[str, Any] = {"price": None, "raw": None, "depth_ref": None, "depth_asset": None, "failed": [],
                           "dy_call": None}
    if pool["venue"] == "uniswap_v3":
        res = got.get(("price", None))
        sqrt_p = _uint(_ok(res))
        if sqrt_p:
            out["price"] = uniswap_price(sqrt_p, pool["asset"] < pool["ref"], pool["asset_decimals"],
                                         pool["ref_decimals"])
            out["raw"] = str(sqrt_p)
        elif res is not None:
            out["failed"].append("price")
    else:
        answered = [(sig, res) for (what, sig), res in got.items() if what == "price"]
        for sig, res in answered:
            dy = _uint(_ok(res))
            if dy:
                out["price"] = curve_price(int(pool["quote_amount"]), dy, pool["asset_decimals"], pool["ref_decimals"])
                out["raw"], out["dy_call"] = str(dy), sig
                break
        else:
            if answered:
                out["failed"].append("price")
    for what, key, dec in (("asset_bal", "depth_asset", pool["asset_decimals"]),
                           ("ref_bal", "depth_ref", pool["ref_decimals"])):
        res = got.get((what, None))
        bal = _uint(_ok(res))
        if bal is not None:
            out[key] = bal / 10.0**dec
        elif res is not None:
            out["failed"].append(what)
    return out


def two_sided_value(price: float | None, depth_asset: float | None, depth_ref: float | None,
                    underlying: bool) -> float | None:
    """A pool's value in units of its asset, at its own price; None if it does not hold both of its tokens
    (each side at least TWO_SIDED_SHARE of the whole) or has no price. A metapool holds the base pool's LP
    token rather than the reference, so its asset side counts twice."""
    if not price or price <= 0 or depth_asset is None or depth_asset <= 0:
        return None
    if underlying:
        return 2.0 * depth_asset
    if depth_ref is None:
        return None
    side_asset, side_ref = depth_asset * price, depth_ref  # both in units of the reference token
    total = side_asset + side_ref
    if not total > 0 or min(side_asset, side_ref) < TWO_SIDED_SHARE * total:
        return None
    return total / price


def pool_values(readings: list[tuple[dict, dict]]) -> dict[str, float]:
    """Two-sided value of each candidate that holds both of its tokens, in units of its asset at its own
    price (see two_sided_value). `readings` holds (pool, reading) pairs."""
    out = {}
    for pool, r in readings:
        v = two_sided_value(r["price"], r["depth_asset"], r["depth_ref"], bool(pool["underlying"]))
        if v is not None:
            out[candidate_id(pool)] = v
    return out


def _read_pools(settings, client, pools: list[dict], blocks: list[int]) -> list[list[tuple[dict, dict]]]:
    """For each block: (pool, reading) for the candidates deployed by then."""
    mc = settings.rpc.multicall
    jobs, calls_at = [], []
    for b in blocks:
        calls = [c for pool in pools if (pool.get("deploy_block") or 0) <= b for c in _pool_calls(pool, mc.address)]
        jobs.append((b, calls))
        calls_at.append({c.key: c for c in calls})
    out = []
    by_cid = {candidate_id(p): p for p in pools}
    for (b, _calls), calls, res in zip(jobs, calls_at, run_multicalls(client, mc.address, jobs, CALLS_PER_MULTICALL),
                                       strict=True):
        got: dict[str, dict] = defaultdict(dict)
        for item in settle_dropped(client, calls, res, b):
            what, cid, sig = item.key
            got[cid][(what, sig)] = item
        out.append([(by_cid[cid], _pool_reading(by_cid[cid], g)) for cid, g in got.items()])
    return out


def _uniswap_candidates(settings, client, universe: list[dict], decimals: dict[str, int], block: int) -> list[dict]:
    p, mc = settings.prices, settings.rpc.multicall
    calls = []
    for a in universe:
        cfg = p.asset_at(a["asset"])
        for ref_key in (cfg.refs if cfg else ()):
            ref, _ = _ref_address_decimals(p, ref_key, decimals)
            if ref == NATIVE or ref == a["asset"]:
                continue
            for fee in p.uniswap_v3_fees:
                calls.append(Call(p.uniswap_v3_factory, encode_call("getPool(address,address,uint24)", a["asset"], ref,
                                                                    fee), (a["asset"], ref_key, fee)))
    out = []
    for res in _read(client, mc.address, calls, block, 50):
        pool = _address(_ok(res))
        if pool and pool != ZERO_ADDRESS:
            asset, ref_key, fee = res.key
            out.append({"pool": pool, "venue": "uniswap_v3", "asset": asset, "ref_key": ref_key, "fee": fee,
                        "i": None, "j": None, "underlying": False})
    return out


def _curve_candidates(settings, client, universe: list[dict], decimals: dict[str, int], block: int) -> list[dict]:
    p, mc = settings.prices, settings.rpc.multicall
    if not p.curve_metaregistry:
        return []
    calls = []
    for a in universe:
        cfg = p.asset_at(a["asset"])
        for ref_key in (cfg.refs if cfg else ()):
            ref, _ = _ref_address_decimals(p, ref_key, decimals)
            if ref == a["asset"]:
                continue
            calls.append(Call(p.curve_metaregistry, encode_call("find_pools_for_coins(address,address)", a["asset"],
                                                                ref), (a["asset"], ref_key, ref)))
    found = []
    # find_pools_for_coins walks every Curve registry: a few calls a bundle keep it under the gas cap
    for res in _read(client, mc.address, calls, block, 5):
        data = _ok(res)
        if data is None:
            if _dropped(res.success, res.data):
                log.warning("price sources: Curve MetaRegistry gave no answer for %s against %s", *res.key[:2])
            continue
        try:
            (pools,) = abi_decode(["address[]"], data)
        except Exception:
            log.warning("price sources: Curve MetaRegistry answered find_pools_for_coins in an unexpected form")
            continue
        asset, ref_key, ref = res.key
        found += [(pool.lower(), asset, ref_key, ref) for pool in pools]
    calls = [Call(p.curve_metaregistry, encode_call("get_coin_indices(address,address,address)", pool, asset, ref),
                  (pool, asset, ref_key)) for pool, asset, ref_key, ref in found]
    out = []
    for res in _read(client, mc.address, calls, block, 20):
        data = _ok(res)
        if data is None or len(data) < 96:
            continue
        pool, asset, ref_key = res.key
        out.append({"pool": pool, "venue": "curve", "asset": asset, "ref_key": ref_key, "fee": None,
                    "i": _int(data, 0), "j": _int(data, 1), "underlying": bool(_uint(data, 2))})
    return out


def _learn_curve_calls(settings, client, pools: list[dict], block: int) -> None:
    """Which Curve function prices each candidate, asked once at `block`; a pool that answers none there (one
    drained or retired by then) is asked again at every sample hour."""
    mc = settings.rpc.multicall
    todo = [x for x in pools
            if x["venue"] == "curve" and not x.get("dy_call") and (x.get("deploy_block") or 0) <= block]
    calls = [c for x in todo for c in _pool_calls(x, mc.address) if c.key[0] == "price"]
    answered = {r.key for r in _read(client, mc.address, calls, block, CALLS_PER_MULTICALL) if _uint(_ok(r))}
    for x in todo:
        sigs = CURVE_DY_UNDERLYING if x["underlying"] else CURVE_DY
        x["dy_call"] = next((sig for sig in sigs if ("price", candidate_id(x), sig) in answered), None)


def _ref_address_decimals(prices, key: str, decimals: dict[str, int]) -> tuple[str, int | None]:
    address = prices.address_of(key)
    if key in prices.references:
        return address, prices.references[key][1]
    return address, decimals.get(address)


def declared_assets(prices) -> set[str]:
    """Addresses of the assets with hours declared without a market (`no_market`). Every pool found for them
    that can be read is kept, whatever its share, so that `qa prices` judges each of them in every such hour
    rather than only those deep enough at the quarterly samples."""
    return {prices.assets[n.asset].address for n in prices.no_market if n.asset in prices.assets}


def _sample_blocks(settings, hour_index) -> list[tuple[int, int]]:
    p = settings.prices
    first = max(to_unix(midnight_utc(p.start)), hour_index.first_unix)
    months = iter_months(p.start, settings.extraction_end)[:: max(1, p.sample_every_months)]
    times = sorted({max(first, to_unix(month_start(m))) for m in months} | {hour_index.last_unix})
    return [(t, hour_index.block_before(t)) for t in times if hour_index.first_unix <= t <= hour_index.last_unix]


# ---------------------------------------------------------------------------- Pendle and Chainlink

def _find_pendle_market(settings, client, pt: str, pt_deploy: int, end_block: int) -> str | None:
    """The Pendle market of a principal token: among the first addresses to receive the PT, the contract whose
    readTokens() names it."""
    fetcher = LogFetcher(client, settings.rpc.logs)
    mc = settings.rpc.multicall
    seen: set[str] = set()
    cur = pt_deploy
    stop = min(end_block, pt_deploy + PENDLE_SCAN_BLOCKS)
    while cur <= stop:
        hi = min(stop, cur + 20_000 - 1)
        fresh = []
        for row in fetcher.fetch([pt], cur, hi, [TRANSFER_TOPIC]):
            to = "0x" + (row["topic2"] or "0x" + "0" * 64)[-40:]
            if to not in seen and to != ZERO_ADDRESS:
                seen.add(to)
                fresh.append(to)
        if fresh:
            calls = [Call(a, encode_call("readTokens()"), a) for a in fresh]
            for res in run_multicall(client, mc.address, calls, end_block, mc.max_calls_per_multicall):
                data = _ok(res)
                if data is not None and len(data) >= 96 and _address(data, 1) == pt:
                    return res.key
        cur = hi + 1
    return None


def _chainlink_rows(settings, client, end_block: int) -> list[dict]:
    p, mc = settings.prices, settings.rpc.multicall
    calls = [Call(f.proxy, encode_call(sig), (f.key, sig)) for f in p.chainlink
             for sig in ("description()", "decimals()", "phaseId()")]
    got = {r.key: r for r in _read(client, mc.address, calls, end_block, mc.max_calls_per_multicall)}
    rows = []
    for f in p.chainlink:
        desc = _decode_symbol(_ok(got.get((f.key, "description()"))) or b"")
        if not desc or _uint(_ok(got.get((f.key, "phaseId()")))) is None:
            raise SystemExit(f"Chainlink {f.key} at {f.proxy}: description() or phaseId() could not be read at block "
                             f"{end_block}; run `ch1runs price-sources` again")
        if desc.replace(" ", "").lower() != f.description.replace(" ", "").lower():
            raise SystemExit(f"config/prices.yaml: Chainlink {f.key} at {f.proxy} describes itself as {desc!r}, not "
                             f"{f.description!r}")
        phases = _uint(_ok(got.get((f.key, "phaseId()")))) or 0
        dec = _uint(_ok(got.get((f.key, "decimals()"))))
        phase_calls = [Call(f.proxy, encode_call("phaseAggregators(uint16)", i), i) for i in range(1, phases + 1)]
        for res in _read(client, mc.address, phase_calls, end_block, mc.max_calls_per_multicall):
            agg = _address(_ok(res))
            if agg and agg != ZERO_ADDRESS:
                rows.append({"feed": f.key, "proxy": f.proxy, "description": desc, "decimals": dec,
                             "phase": res.key, "aggregator": agg})
    return rows


# ---------------------------------------------------------------------------- discovery

ASSET_SCHEMA = pa.schema([
    ("asset", pa.string()), ("key", pa.string()), ("symbol", pa.string()), ("decimals", pa.int32()),
    ("class", pa.string()), ("markets", pa.string()), ("refs", pa.string()), ("binance", pa.string()),
    ("coinbase", pa.string()), ("rate_mode", pa.string()), ("rate_call", pa.string()),
    ("rate_decimals", pa.int32()), ("underlying", pa.string()), ("peg", pa.string()),
    ("deploy_block", pa.int64()),
])
POOL_SCHEMA = pa.schema([
    ("pool", pa.string()), ("venue", pa.string()), ("asset", pa.string()), ("asset_key", pa.string()),
    ("ref", pa.string()), ("ref_key", pa.string()), ("fee", pa.int32()), ("i", pa.int32()), ("j", pa.int32()),
    ("underlying", pa.bool_()), ("dy_call", pa.string()), ("asset_decimals", pa.int32()),
    ("ref_decimals", pa.int32()), ("quote_amount", pa.string()), ("deploy_block", pa.int64()),
    ("max_share", pa.float64()), ("kept", pa.bool_()),
])
PENDLE_SCHEMA = pa.schema([
    ("pt", pa.string()), ("pt_key", pa.string()), ("market", pa.string()), ("sy", pa.string()),
    ("asset", pa.string()), ("asset_key", pa.string()), ("asset_decimals", pa.int32()), ("expiry", pa.int64()),
    ("pt_deploy_block", pa.int64()), ("deploy_block", pa.int64()), ("note", pa.string()),
])
CHAINLINK_SCHEMA = pa.schema([
    ("feed", pa.string()), ("proxy", pa.string()), ("description", pa.string()), ("decimals", pa.int32()),
    ("phase", pa.int32()), ("aggregator", pa.string()),
])


def _table(rows: list[dict], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


POOL_FIELDS = ("venue", "fee", "i", "j", "underlying", "dy_call", "quote_amount", "deploy_block")


def _sources_diff(settings, store, hour_index, pools: list[dict], registry: tuple[str, str] = POOLS_FILE,
                  fields: tuple[str, ...] = POOL_FIELDS) -> dict[str, Any]:
    """How the pools a new search keeps differ from those stored in `registry`, and what that costs. A month
    whose only change is pools added or dropped is updated in place: the dropped pools' rows are removed and
    only the added pools are read (`update_month`). A pool read before whose description changed (a Curve
    function, a deploy block) makes the months from its first one be read again in full."""
    path = store.file(*registry)
    old = {candidate_id(r): r for r in store.read(path).to_pylist() if r["kept"]} if path.is_file() else {}
    found = {candidate_id(x): x for x in pools}
    new = {c: x for c, x in found.items() if x["kept"]}
    added, dropped = sorted(set(new) - set(old)), sorted(set(old) - set(new))
    changed = sorted(c for c in old if c in found and any(old[c].get(f) != found[c].get(f) for f in fields))

    def month_of(block: int) -> str:
        return iso(int(hour_index.hour_of([max(block, hour_index.block_before(hour_index.first_unix) + 1)])[0]))[:7]

    def label(x: dict) -> str:
        return f"{x['asset_key']} {x['venue']} {x['pool']} against {x['ref_key']} (from {month_of(x['deploy_block'])})"

    months = iter_months(settings.prices.start, settings.extraction_end)

    def months_from(first: str | None) -> int:
        return sum(1 for m in months if first and m >= first)

    first = min((month_of(x["deploy_block"]) for x in [new[c] for c in added] + [old[c] for c in dropped + changed]),
                default=None)
    # months that cannot be updated in place: a pool read before whose description changed, or one the search no
    # longer finds at all (the month's key cannot be rebuilt without it)
    full = [min(old[c]["deploy_block"], found[c]["deploy_block"]) for c in changed] + \
        [old[c]["deploy_block"] for c in dropped if c not in found]
    first_full = min((month_of(b) for b in full), default=None)
    return {"dry_run": True, "pools_kept_now": len(old), "pools_kept_after": len(new),
            "would_add": [label(new[c]) for c in added], "would_drop": [label(old[c]) for c in dropped],
            "would_change": [label(found[c]) for c in changed],
            "months_updated": months_from(first), "from_month": first,
            "months_read_in_full": months_from(first_full),
            "pool_months_to_read": sum(months_from(month_of(new[c]["deploy_block"])) for c in added)}


def build_price_sources(settings, client, store, hour_index, *, force: bool = False,
                        dry_run: bool = False) -> dict[str, Any]:
    """Find every price source R11 reads: pools, rate getters, Pendle markets and Chainlink aggregators. With
    `dry_run`, only report how the pools kept would change, and write nothing."""
    p = settings.prices
    if p is None:
        raise SystemExit("config/prices.yaml is missing")
    mc = settings.rpc.multicall
    end_block = hour_index.block_before(hour_index.last_unix)
    # Sources are dated from the day before the first price hour: that day's reads set the first day's choice.
    start_t = max(to_unix(midnight_utc(p.start)) - CHOICE_LAG_SECONDS, hour_index.first_unix)
    start_block = hour_index.block_before(start_t)
    registries = [store.file("registry", "reserves.parquet"), store.file("registry", "comet_assets.parquet"),
                  store.file("registry", "comet_markets.parquet")]
    expect = {"end_block": end_block, "start_block": start_block,
              "config_sha256": sha256_file(settings.config_dir / "prices.yaml"),
              "registries_sha256": sha256_text(",".join(store.manifest(r).get("sha256", "") for r in registries))}
    paths = [store.file(*f) for f in SOURCE_FILES]
    if not force and not dry_run and all(store.is_complete(path, expect) for path in paths):
        return {"status": "skipped (complete)"}
    universe = price_universe(settings, store)
    unconfigured = [u["symbol"] or u["asset"] for u in universe if u["class"] is None]
    if unconfigured:
        log.warning("price sources: %d registry assets have no entry in config/prices.yaml (priced by the oracle "
                    "only): %s", len(unconfigured), ", ".join(unconfigured))
    tokens = sorted({u["asset"] for u in universe} | {a for a, _d in p.references.values() if a != NATIVE})
    meta = token_metadata(client, mc.address, tokens, end_block, mc.max_calls_per_multicall)
    decimals = {t: m["decimals"] for t, m in meta.items() if m.get("decimals") is not None}
    for u in universe:
        decimals.setdefault(u["asset"], u["decimals"])
    for key, (address, dec) in p.references.items():
        if address in decimals and decimals[address] != dec:
            raise SystemExit(f"config/prices.yaml: reference {key} has {decimals[address]} decimals on-chain, "
                             f"not {dec}")
        decimals[address] = dec

    # -- Chainlink first: cheap, and a proxy that is not the configured feed stops the search before the rest
    chain_rows = _chainlink_rows(settings, client, end_block)

    # -- candidates and the blocks from which they exist (within the price window)
    cands = _uniswap_candidates(settings, client, universe, decimals, end_block)
    cands += _curve_candidates(settings, client, universe, decimals, end_block)
    rate_tokens = [u["asset"] for u in universe if (c := p.asset_at(u["asset"])) and c.rate and c.rate.mode == "call"]
    pts = [u for u in universe if u["class"] == "pt"]
    births = deploy_blocks(client, [c["pool"] for c in cands] + rate_tokens, start_block, end_block)
    pt_births = deploy_blocks(client, [u["asset"] for u in pts], 0, end_block)  # the market follows the PT

    # -- assets
    asset_rows = []
    for u in universe:
        cfg = p.asset_at(u["asset"])
        onchain = (meta.get(u["asset"]) or {}).get("symbol")
        if cfg and onchain and onchain != cfg.key:
            log.warning("price sources: %s is called %r on-chain", cfg.key, onchain)
        rate = cfg.rate if cfg else None
        if rate and rate.mode == "call" and rate.call.endswith("(uint256)") and decimals.get(u["asset"]) is None:
            log.warning("price sources: %s has no decimals on-chain, so its exchange rate cannot be read", u["key"])
        asset_rows.append({
            "asset": u["asset"], "key": u["key"], "symbol": onchain or u["symbol"],
            "decimals": decimals.get(u["asset"]), "class": u["class"], "markets": u["markets"],
            "refs": ",".join(cfg.refs) if cfg else None, "binance": cfg.binance if cfg else None,
            "coinbase": cfg.coinbase if cfg else None, "rate_mode": rate.mode if rate else None,
            "rate_call": rate.call if rate else None, "rate_decimals": rate.decimals if rate else None,
            "underlying": cfg.underlying if cfg else None, "peg": cfg.peg if cfg else None,
            "deploy_block": births.get(u["asset"]) if rate and rate.mode == "call" else None,
        })

    # -- pools: one candidate per (pool, asset, reference)
    pools: list[dict] = []
    seen: set[str] = set()
    for c in cands:
        ref, ref_dec = _ref_address_decimals(p, c["ref_key"], decimals)
        a_dec = decimals.get(c["asset"])
        if a_dec is None or ref_dec is None or births.get(c["pool"]) is None:
            continue
        cfg = p.asset_at(c["asset"])
        cand = {**c, "ref": ref, "asset_key": cfg.key if cfg else c["asset"], "asset_decimals": a_dec,
                "ref_decimals": ref_dec, "quote_amount": str(int(QUOTE_UNITS.get(cfg.cls if cfg else "other", 1.0)
                                                                  * 10**a_dec)),
                "deploy_block": births[c["pool"]]}
        if candidate_id(cand) not in seen:
            seen.add(candidate_id(cand))
            pools.append(cand)
    _learn_curve_calls(settings, client, pools, end_block)
    samples = _sample_blocks(settings, hour_index)
    best: dict[str, float] = defaultdict(float)  # candidate -> largest share of its asset's deepest candidate
    for readings in _read_pools(settings, client, pools, [b for _t, b in samples]):
        for pool, r in readings:
            if r["dy_call"]:
                pool["dy_call"] = r["dy_call"]
        values = pool_values(readings)  # pools that do not hold both tokens count for nothing
        deepest: dict[str, float] = defaultdict(float)
        for pool, _r in readings:
            deepest[pool["asset"]] = max(deepest[pool["asset"]], values.get(candidate_id(pool), 0.0))
        for pool, _r in readings:
            v, top = values.get(candidate_id(pool), 0.0), deepest[pool["asset"]]
            if top > 0:
                best[candidate_id(pool)] = max(best[candidate_id(pool)], v / top)
    declared = declared_assets(p)
    for pool in pools:
        pool["max_share"] = best.get(candidate_id(pool), 0.0)
        priced = pool["venue"] == "uniswap_v3" or bool(pool.get("dy_call"))
        pool["kept"] = (pool["max_share"] >= p.keep_share or pool["asset"] in declared) and priced
    if dry_run:
        out = _sources_diff(settings, store, hour_index, pools)
        log.info("price sources (dry run): %s", out)
        return out

    # -- Pendle markets
    calls = [Call(u["asset"], encode_call(sig), (u["asset"], sig)) for u in pts for sig in ("SY()", "expiry()")]
    got = {r.key: _ok(r) for r in _read(client, mc.address, calls, end_block, mc.max_calls_per_multicall)}
    calls = [Call(_address(got[(u["asset"], "SY()")]), encode_call("assetInfo()"), u["asset"]) for u in pts
             if got.get((u["asset"], "SY()"))]
    info = {r.key: _ok(r) for r in _read(client, mc.address, calls, end_block, mc.max_calls_per_multicall)}
    markets = {}
    for u in pts:
        pt_deploy = pt_births.get(u["asset"])
        markets[u["asset"]] = _find_pendle_market(settings, client, u["asset"], pt_deploy, end_block) \
            if pt_deploy is not None else None
    market_births = deploy_blocks(client, [m for m in markets.values() if m], start_block, end_block)
    pendle_rows, pt_unread = [], []
    for u in pts:
        pt, market = u["asset"], markets[u["asset"]]
        a_info = info.get(pt)
        asset, expiry = _address(a_info, 1), _uint(got.get((pt, "expiry()")))
        cfg = p.asset_at(asset) if asset else None
        note = None
        if market is None:
            note = "no market found among the first recipients of the PT"
            log.warning("price sources: no Pendle market found for %s; it has no market price", u["symbol"])
        elif asset is None or expiry is None:  # R11 does not read such a market
            note = "the SY's asset or the expiry could not be read: run `ch1runs price-sources --force`"
            pt_unread.append(u["symbol"] or pt)
            log.warning("price sources: %s: %s", u["symbol"], note)
        pendle_rows.append({
            "pt": pt, "pt_key": u["symbol"] or pt, "market": market, "sy": _address(got.get((pt, "SY()"))),
            "asset": asset, "asset_key": cfg.key if cfg else None, "asset_decimals": _uint(a_info, 2),
            "expiry": expiry, "pt_deploy_block": pt_births.get(pt),
            "deploy_block": market_births.get(market) if market else None, "note": note,
        })

    params = {**expect, "start": str(p.start), "samples": [iso(t) for t, _b in samples], "rpc_host": client.host}
    inputs = [r for r in registries if r.is_file()]
    store.write(_table(asset_rows, ASSET_SCHEMA), paths[0], name="price_assets", params=params, inputs=inputs)
    store.write(_table(pools, POOL_SCHEMA), paths[1], name="price_pools", params=params, inputs=inputs)
    store.write(_table(pendle_rows, PENDLE_SCHEMA), paths[2], name="pendle_markets", params=params, inputs=inputs)
    store.write(_table(chain_rows, CHAINLINK_SCHEMA), paths[3], name="chainlink_aggregators", params=params,
                inputs=inputs)
    kept = [x for x in pools if x["kept"]]
    summary = {
        "assets": len(asset_rows), "unconfigured": unconfigured, "pool_candidates": len(pools),
        "pools_kept": len(kept), "assets_with_pools": len({x["asset"] for x in kept}),
        "assets_without_pools": sorted(a["key"] for a in asset_rows if a["refs"]
                                       and a["asset"] not in {x["asset"] for x in kept}),
        "pendle_markets": sum(1 for r in pendle_rows if r["market"]), "principal_tokens": len(pendle_rows),
        "pt_without_market": sorted(r["pt_key"] for r in pendle_rows if not r["market"]),
        "pt_unread": sorted(pt_unread),
        # a PT is priced in its market's asset; an asset missing from config/prices.yaml leaves it unpriced
        "pt_assets_not_configured": sorted({f"{r['pt_key']} ({r['asset']})" for r in pendle_rows
                                            if r["market"] and not r["asset_key"]}),
        "chainlink_aggregators": len(chain_rows),
    }
    log.info("price sources: %s", summary)
    return summary


# ---------------------------------------------------------------------------- hourly reads

R11_SCHEMA = pa.schema([
    ("snapshot_utc", pa.timestamp("s", tz="UTC")), ("block_number", pa.int64()), ("asset", pa.string()),
    ("asset_key", pa.string()), ("kind", pa.string()), ("venue", pa.string()), ("source", pa.string()),
    ("ref", pa.string()), ("ref_key", pa.string()), ("fee", pa.int32()), ("value", pa.float64()),
    ("raw", pa.string()), ("depth_asset", pa.float64()), ("depth_ref", pa.float64()), ("failed_reads", pa.string()),
])
# Columns that versions up to 0.3.0 wrote into R11 (a read-time ranking of pools), removed in 0.3.1.
RANKING_COLUMNS = ("value_asset", "chosen")


class HourlyRounds:
    """Rounds of Multicall3 reads at many blocks, shared by the hourly readers (R11, its Balancer and v4 tables).
    A subclass sets `client`, `mc` and `_reverting` (read -> block at which it last reverted without data)."""

    calls_per_multicall = CALLS_PER_MULTICALL

    def _settle(self, calls: list[Call], res: list[Result], block: int) -> list[Result]:
        """Settle the reads that came back without data. One that reverted at a block less than a day away is
        taken to revert again, rather than sent alone every hour (a drained pool, a feed that is no adapter)."""
        known = {k for k, b in self._reverting.items() if abs(block - b) < REVERT_RECHECK_BLOCKS}
        ask = [r for r in res if _dropped(r.success, r.data) and r.key not in known]
        settled = {r.key: r for r in settle_dropped(self.client, {c.key: c for c in calls}, ask, block)}
        out = []
        for r in res:
            if r.key in settled:
                r = settled[r.key]
                if not r.success and r.data == REVERTED:
                    self._reverting[r.key] = block
                elif not _dropped(r.success, r.data):
                    self._reverting.pop(r.key, None)
            elif r.key in known and _dropped(r.success, r.data):
                r = Result(r.key, False, REVERTED)
            out.append(r)
        return out

    def _round(self, jobs: list[tuple[int, list[Call]]], *, whole_hours: bool = True) -> list[tuple[dict, bool]]:
        """Run one round; per block, the results by key (dropped reads settled) and whether the block's reads
        failed as a whole (then nothing is settled: the hour is read again)."""
        out = []
        results = run_multicalls(self.client, self.mc.address, jobs, self.calls_per_multicall)
        for (block, calls), res in zip(jobs, results, strict=True):
            dropped = sum(_dropped(r.success, r.data) for r in res)
            whole = whole_hours and bool(res) and dropped >= DROPPED_SHARE_FOR_REREAD * len(res)
            if dropped and not whole:
                res = self._settle(calls, res, block)
            out.append(({r.key: r for r in res}, whole))
        return out


class OnchainPriceReader(HourlyRounds):
    """Reads every price source at many blocks with Multicall3. Aave's ratio adapters are read on the source
    that Aave's oracle named at the last hour read; a second, small round reads them where it has changed."""

    def __init__(self, settings, client, store):
        for f in SOURCE_FILES[:3]:
            if not store.file(*f).is_file():
                raise SystemExit("price sources missing: run `ch1runs price-sources` first")
        self.settings, self.client = settings, client
        self.mc = settings.rpc.multicall
        self.assets = store.read(store.file(*ASSETS_FILE)).to_pylist()
        found = store.read(store.file(*POOLS_FILE)).to_pylist()
        self.all_pools = {candidate_id(r): r for r in found}  # kept or not: what a stored month may hold
        self.pools = [r for r in found if r["kept"]]
        self.markets = [r for r in store.read(store.file(*PENDLE_FILE)).to_pylist()
                        if r["market"] and r["deploy_block"] is not None and r["expiry"] is not None]
        self.rates = [a for a in self.assets if a["rate_mode"] == "call" and a["deploy_block"] is not None
                      and (a["decimals"] is not None or not a["rate_call"].endswith("(uint256)"))]
        self.adapters = [a for a in self.assets if a["rate_mode"] == "aave_adapter"]
        self.aave_oracle = settings.prices.aave_oracle
        self._sources: dict[str, str] = {}    # adapter asset -> its source in Aave's oracle at the last hour read
        self._reverting: dict[Any, int] = {}  # read -> block at which it last reverted without data

    def sources_key(self, last_block: int, pools: list[dict] | None = None) -> str:
        """Everything read in a month whose last block is `last_block` (with `pools` in place of the kept ones, if
        given): the month is rebuilt, or updated, only if it changes."""
        pools = self.pools if pools is None else pools
        parts = [f"pool|{candidate_id(p)}|{p['venue']}|{p['fee']}|{p['i']}|{p['j']}|{p['underlying']}|{p['dy_call']}|"
                 f"{p['quote_amount']}|{p['deploy_block']}" for p in pools if p["deploy_block"] <= last_block]
        parts += [f"rate|{a['asset']}|{a['rate_call']}|{a['rate_decimals']}|{a['deploy_block']}" for a in self.rates
                  if a["deploy_block"] <= last_block]
        parts += [f"adapter|{a['asset']}|{self.aave_oracle}" for a in self.adapters]
        parts += [f"pendle|{m['pt']}|{m['market']}|{m['asset_key']}|{m['expiry']}|{m['deploy_block']}"
                  for m in self.markets if m["deploy_block"] <= last_block]
        return sha256_text("\n".join(sorted(parts)) + f"\nlag={CHOICE_LAG_SECONDS}")

    def only_pools(self, pools: list[dict]) -> OnchainPriceReader:
        """A reader of these pools alone: no rates, adapters or markets."""
        sub = copy.copy(self)
        sub.pools, sub.rates, sub.adapters, sub.markets = list(pools), [], [], []
        sub._sources, sub._reverting = {}, {}
        return sub

    def _rate_call(self, a: dict) -> Call:
        sig = a["rate_call"]
        args = (10 ** a["decimals"],) if sig.endswith("(uint256)") else ()
        return Call(a["asset"], encode_call(sig, *args), ("rate", a["asset"]))

    @staticmethod
    def _ratio_calls(a: dict, src: str) -> list[Call]:
        return [Call(src, encode_call("getRatio()"), ("ratio", a["asset"], src)),
                Call(src, encode_call("RATIO_DECIMALS()"), ("ratio_decimals", a["asset"], src))]

    def read(self, boundaries: list[tuple[int, int]]) -> list[dict[str, Any]]:
        jobs = []
        for _t, block in boundaries:
            calls = [c for pool in self.pools if pool["deploy_block"] <= block
                     for c in _pool_calls(pool, self.mc.address)]
            calls += [self._rate_call(a) for a in self.rates if a["deploy_block"] <= block]
            if self.aave_oracle:
                for a in self.adapters:
                    calls.append(Call(self.aave_oracle, encode_call("getSourceOfAsset(address)", a["asset"]),
                                      ("source", a["asset"])))
                    if a["asset"] in self._sources:
                        calls += self._ratio_calls(a, self._sources[a["asset"]])
            calls += [Call(m["market"], encode_call("_storage()"), ("pendle", m["market"])) for m in self.markets
                      if m["deploy_block"] <= block]
            jobs.append((block, calls))
        first = self._round(jobs)
        # an adapter whose source is not the one guessed: its ratio in a second round
        jobs2 = []
        for (_t, block), (got, _whole) in zip(boundaries, first, strict=True):
            calls = []
            for a in self.adapters:
                src = _address(_ok(got.get(("source", a["asset"]))))
                if src and src != ZERO_ADDRESS and ("ratio", a["asset"], src) not in got:
                    calls += self._ratio_calls(a, src)
            jobs2.append((block, calls))
        if any(calls for _b, calls in jobs2):
            for (got, _w), (got2, _w2) in zip(first, self._round(jobs2, whole_hours=False), strict=True):
                got.update(got2)
        rows: list[dict[str, Any]] = []
        for (t, block), (got, whole) in zip(boundaries, first, strict=True):
            for a in self.adapters:  # the guess for the hours that follow
                src = _address(_ok(got.get(("source", a["asset"]))))
                if src and src != ZERO_ADDRESS:
                    self._sources[a["asset"]] = src
                elif src == ZERO_ADDRESS:
                    self._sources.pop(a["asset"], None)
            for row in self._rows(t, block, got):
                row["_retry"] = whole
                rows.append(row)
        return rows

    def _rows(self, t: int, block: int, got: dict) -> list[dict[str, Any]]:
        base = {"snapshot_utc": t, "block_number": block}
        per: dict[str, dict] = defaultdict(dict)
        for key, item in got.items():
            if key[0] in ("price", "asset_bal", "ref_bal"):
                what, cid, sig = key
                per[cid][(what, sig)] = item
        readings = [(pool, _pool_reading(pool, per[candidate_id(pool)])) for pool in self.pools
                    if candidate_id(pool) in per]
        rows: list[dict[str, Any]] = []
        for pool, r in readings:
            rows.append({**base, "asset": pool["asset"], "asset_key": pool["asset_key"], "kind": "pool",
                         "venue": pool["venue"], "source": pool["pool"], "ref": pool["ref"],
                         "ref_key": pool["ref_key"], "fee": pool["fee"], "value": r["price"], "raw": r["raw"],
                         "depth_asset": r["depth_asset"], "depth_ref": r["depth_ref"],
                         "failed_reads": ",".join(r["failed"]) or None})
        for a in self.rates:
            item = got.get(("rate", a["asset"]))
            if item is None:
                continue
            value = _uint(_ok(item))
            rows.append({**base, "asset": a["asset"], "asset_key": a["key"], "kind": "rate", "venue": "token",
                         "source": a["asset"], "ref": None, "ref_key": a["underlying"] or "ETH",
                         "value": None if value is None else value / 10.0 ** a["rate_decimals"],
                         "raw": None if value is None else str(value),
                         "failed_reads": None if value is not None else "rate"})
        for a in self.adapters:
            src = _address(_ok(got.get(("source", a["asset"]))))
            if src is None or src == ZERO_ADDRESS:
                continue  # the asset has no source in Aave's oracle at this block
            ratio, scale = got.get(("ratio", a["asset"], src)), got.get(("ratio_decimals", a["asset"], src))
            if _reverted(ratio) or _reverted(scale):
                continue  # a plain price feed, not a ratio adapter: no exchange rate this hour
            value, places = _int(_ok(ratio)), _uint(_ok(scale))
            ok = value is not None and places is not None
            # the ratio's unit is the adapter's base asset, ETH-like for most and wstETH for some: not labelled
            rows.append({**base, "asset": a["asset"], "asset_key": a["key"], "kind": "rate", "venue": "aave_adapter",
                         "source": src, "ref": None, "ref_key": a["underlying"],
                         "value": value / 10.0**places if ok else None, "raw": None if value is None else str(value),
                         "failed_reads": None if ok else "ratio"})
        for m in self.markets:
            item = got.get(("pendle", m["market"]))
            if item is None:
                continue
            ln_rate = _uint(_ok(item), 2)
            # A market without liquidity yet has an implied rate of 0: no price, rather than a PT worth 1.
            value = pt_price(ln_rate, m["expiry"], t) if ln_rate else None
            rows.append({**base, "asset": m["pt"], "asset_key": m["pt_key"], "kind": "pt", "venue": "pendle",
                         "source": m["market"], "ref": m["asset"], "ref_key": m["asset_key"], "value": value,
                         "raw": None if ln_rate is None else str(ln_rate),
                         "failed_reads": None if ln_rate is not None else "pendle"})
        return rows


def _read_with_rereads(reader, pairs: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """`reader.read(pairs)`, with the hours whose reads failed as a whole read again (any hourly reader)."""
    rows = reader.read(pairs)
    for attempt in range(1, REREADS + 1):
        bad = {int(r["snapshot_utc"]) for r in rows if r.get("_retry")}
        if not bad:
            break
        log.warning("%s: re-reading %d hour(s) whose reads failed as a whole (attempt %d of %d), first %s",
                    getattr(reader, "label", "onchain prices"), len(bad), attempt, REREADS, iso(min(bad)))
        fresh = reader.read([(t, b) for t, b in pairs if t in bad])
        rows = sorted([r for r in rows if int(r["snapshot_utc"]) not in bad] + fresh,
                      key=lambda r: int(r["snapshot_utc"]))
    return rows


def _strip_ranking(store, path) -> bool:
    """Rewrite a month written by 0.3.0 without its read-time ranking columns (no new reads). True if rewritten."""
    manifest = store.manifest(path)
    names = manifest.get("columns", [])
    if not any(c in names for c in RANKING_COLUMNS):
        return False
    table = store.read(path).drop_columns([c for c in RANKING_COLUMNS if c in names])
    params = {**manifest.get("params", {}), "ranking_removed": "0.3.1"}
    params.pop("context_hours", None)
    inputs = [store.root / i["path"] for i in manifest.get("inputs", []) if (store.root / i["path"]).is_file()]
    store.write(table, path, name="R11_onchain_prices", params=params, inputs=inputs)
    return True


def _pool_ids(table: pa.Table) -> list[str | None]:
    """The candidate of each row of an R11 table (None for a row that is not a pool's)."""
    cols = [table.column(c).to_pylist() for c in ("kind", "source", "asset", "ref_key")]
    return [f"{s}|{a}|{r}" if k == "pool" else None for k, s, a, r in zip(*cols, strict=True)]


def update_month(store, path, reader, pairs: list[tuple[int, int]], expect: dict[str, Any], schema: pa.Schema,
                 name: str, month: str, inputs: list, count) -> dict[str, Any] | None:
    """Bring a month up to date without reading it again when only its pools changed: remove the rows of pools no
    longer kept, and read only the pools added. The month's other sources (and the description of every pool in
    it) must be those it was read with: its sources key, rebuilt from the pools in its rows, must equal the one
    stored. None when that does not hold; the month is then read in full. `count` turns the rows' `failed_reads`
    into the manifest's counts."""
    manifest = store.manifest(path)
    params = manifest.get("params", {})
    names = [f.name for f in schema]
    if not path.is_file() or any(params.get(k) != expect[k] for k in ("first_boundary", "last_boundary",
                                                                      "n_boundaries")) \
            or any(n not in manifest.get("columns", []) for n in names):
        return None
    last_block = pairs[-1][1]
    old = store.read(path, columns=names)
    ids = _pool_ids(old)
    stored = {i for i in ids if i}
    if any(i not in reader.all_pools for i in stored) or \
            reader.sources_key(last_block, [reader.all_pools[i] for i in stored]) != params.get("sources_sha256"):
        return None
    now = {candidate_id(p): p for p in reader.pools if p["deploy_block"] <= last_block}
    added, dropped = sorted(set(now) - stored), sorted(stored - set(now))
    rows: list[dict[str, Any]] = []
    if added:
        sub = reader.only_pools([now[i] for i in added])
        step = max(1, reader.settings.rpc.multicall.hours_per_batch)
        for k in range(0, len(pairs), step):
            rows += _read_with_rereads(sub, pairs[k : k + step])
    gone = set(dropped)
    table = pa.concat_tables([old.filter(pa.array([i not in gone for i in ids], pa.bool_())).cast(schema),
                              _table(rows, schema)])
    table = table.sort_by([(c, "ascending") for c in ("snapshot_utc", "kind", "source", "asset", "ref_key")])
    counts = count(table.column("failed_reads").to_pylist())
    out = {**expect, "month": month, "rows": table.num_rows, **counts, "rpc_host": reader.client.host,
           "updated": {"from_sources_sha256": params.get("sources_sha256"), "pools_added": added,
                       "pools_dropped": dropped}}
    store.write(table, path, name=name, params=out, inputs=inputs)
    log.info("%s %s: updated in place, %d pools read, %d pools' rows removed", name, month, len(added), len(dropped))
    return {"month": month, "status": f"updated ({len(added)} pools read, {len(dropped)} removed)",
            "rows": table.num_rows, **counts}


def build_onchain_month(settings, client, store, hour_index, month: str, *, force: bool = False,
                        reader: OnchainPriceReader | None = None) -> dict[str, Any]:
    start = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.prices.start)), hour_index.first_unix)
    stop = min(to_unix(next_month_start(month)), hour_index.last_unix + 1)
    boundaries = hour_index.boundaries(start, stop)
    if not boundaries:
        return {"month": month, "status": "outside window"}
    pairs = [(t, hour_index.block_before(t)) for t in boundaries]
    reader = reader or OnchainPriceReader(settings, client, store)
    path = store.partition(R11, month=month)
    expect = {"first_boundary": pairs[0][0], "last_boundary": pairs[-1][0], "n_boundaries": len(pairs),
              "sources_sha256": reader.sources_key(pairs[-1][1])}
    if not force and store.is_complete(path, expect):
        if _strip_ranking(store, path):
            return {"month": month, "status": "rewritten without the ranking columns (no new reads)"}
        return {"month": month, "status": "skipped (complete)"}
    inputs = [store.file(*f) for f in SOURCE_FILES[:3]] + [store.partition(R01, month=month)]
    if not force:
        updated = update_month(store, path, reader, pairs, expect, R11_SCHEMA, "R11_onchain_prices", month, inputs,
                               lambda failed: {"failed_rows": sum(1 for f in failed if f)})
        if updated is not None:
            return updated
    rows: list[dict[str, Any]] = []
    step = max(1, settings.rpc.multicall.hours_per_batch)
    for i in range(0, len(pairs), step):
        rows += _read_with_rereads(reader, pairs[i : i + step])
    failed = sum(1 for r in rows if r["failed_reads"])
    params = {**expect, "month": month, "rows": len(rows), "failed_rows": failed, "rpc_host": client.host}
    store.write(_table(rows, R11_SCHEMA), path, name="R11_onchain_prices", params=params, inputs=inputs)
    log.info("onchain prices %s: %d rows, %d with a failed read, %d boundaries", month, len(rows), failed, len(pairs))
    return {"month": month, "status": "built", "rows": len(rows), "failed_rows": failed}


# ---------------------------------------------------------------------------- Chainlink answers

CHAINLINK_ROW_SCHEMA = pa.schema([
    ("feed", pa.string()), ("aggregator", pa.string()), ("block_number", pa.int64()),
    ("hour_utc", pa.timestamp("s", tz="UTC")), ("transaction_hash", pa.string()), ("log_index", pa.int32()),
    ("round_id", pa.string()), ("answer", pa.string()), ("answer_value", pa.float64()), ("updated_at", pa.int64()),
])


def build_chainlink_month(settings, client, store, hour_index, feed: str, month: str, *, force: bool = False
                          ) -> dict[str, Any]:
    path = store.file(*CHAINLINK_FILE)
    if not path.is_file():
        raise SystemExit("Chainlink aggregators missing: run `ch1runs price-sources` first")
    aggs = [r for r in store.read(path).to_pylist() if r["feed"] == feed]
    if not aggs:
        return {"feed": feed, "month": month, "status": "no aggregators"}
    first = max(to_unix(midnight_utc(settings.prices.start)), hour_index.first_unix)
    rng = month_block_range(hour_index, month, first, hour_index.last_unix)
    if rng is None:
        return {"feed": feed, "month": month, "status": "outside window"}
    from_block, to_block = rng
    out = store.partition(R11_CHAINLINK, feed=feed, month=month)
    addresses = sorted({r["aggregator"] for r in aggs})
    expect = {"from_block": from_block, "to_block": to_block, "aggregators_sha256": sha256_text(",".join(addresses))}
    if not force and store.is_complete(out, expect):
        return {"feed": feed, "month": month, "status": "skipped (complete)"}
    fetcher = LogFetcher(client, settings.rpc.logs)
    logs = fetcher.fetch(addresses, from_block, to_block, [ANSWER_UPDATED])
    decimals = aggs[0]["decimals"] or 0
    hours = hour_index.hour_of([r["block_number"] for r in logs]) if logs else []
    rows = []
    for row, hour in zip(logs, hours, strict=True):
        answer = int(row["topic1"], 16)
        if answer >= 2**255:
            answer -= 2**256
        rows.append({"feed": feed, "aggregator": row["address"], "block_number": row["block_number"],
                     "hour_utc": int(hour), "transaction_hash": row["transaction_hash"], "log_index": row["log_index"],
                     "round_id": str(int(row["topic2"], 16)), "answer": str(answer),
                     "answer_value": answer / 10.0**decimals,
                     "updated_at": int(row["data"][2:66], 16) if row["data"] and len(row["data"]) >= 66 else None})
    params = {**expect, "feed": feed, "month": month, "answers": len(rows), "requests": fetcher.requests,
              "rpc_host": client.host}
    store.write(_table(rows, CHAINLINK_ROW_SCHEMA), out, name="R11_chainlink_answers", params=params,
                inputs=[path, store.partition(R01, month=month)])
    log.info("chainlink %s %s: %d answers from %d aggregators", feed, month, len(rows), len(addresses))
    return {"feed": feed, "month": month, "status": "built", "answers": len(rows)}
