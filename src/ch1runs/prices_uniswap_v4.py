"""Chunk 5: Uniswap v4 pools, R11's Uniswap v4 table (added in 0.3.3).

Uniswap v4 keeps every pool in one contract, the PoolManager: a pool is an id, not an address, and the
PoolManager holds the tokens of all its pools together, so a pool's balances cannot be read as R11 reads a
Uniswap v3 pool's. They are rebuilt from the pool's liquidity positions instead.

* Discovery (`ch1runs uniswap-v4-sources`): every pool initialised in the PoolManager (its Initialize events)
  with an asset and one of the asset's reference tokens (config/prices.yaml), and no hook. v4's ether pools hold
  native ether (address 0 in v4) rather than WETH, so ether in either form counts as the reference WETH or ETH,
  whichever the asset lists; the candidate names what the pool holds (ETH for native ether, priced as WETH).
  A hook can take or add tokens in a swap or a change of
  liquidity, or hold the pool's liquidity elsewhere, so a hooked pool's holdings need not be its positions;
  such pools are counted, not read. Every change of liquidity of the candidates' pools (ModifyLiquidity events)
  is stored with them. Candidates are kept by the rule of `price-sources`: at some sampled block, at least
  `keep_share` of the value of the asset's deepest pool on any venue (R11's pools, Balancer's and these).
* Hourly reads (`ch1runs uniswap-v4-prices`), at B(T), through Uniswap's StateView lens: the pool's sqrt price,
  tick and LP fee (getSlot0) and its in-range liquidity (getLiquidity). The price is the pool's marginal price,
  as for Uniswap v3. The depths are what the pool's positions hold at that price: the liquidity of every price
  range, summed from the ModifyLiquidity events up to B(T), turned into amounts of the two tokens with
  Uniswap's own integer maths (TickMath, SqrtPriceMath, rounded down). Uncollected fees are not liquidity and
  are left out; a v3 pool's balance includes them, a small difference. The ranges that contain the current
  tick must add up to the pool's own in-range liquidity: where they do not, the events are incomplete, and the
  depths are left empty with the read marked failed ('positions'). The search also checks every range, in
  range or not, against the pool's ticks at the end of the index (its whole tick bitmap, and each initialised
  tick's liquidityGross and liquidityNet), and stops if they differ.

Every pool found for an asset with hours declared without a market (`no_market`) is kept, whatever its share,
so that `qa prices` can judge each of them in every such hour.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import cache
from typing import Any

import pyarrow as pa
from eth_abi import decode as abi_decode
from eth_utils import keccak

from ch1runs.abi import encode_call
from ch1runs.logs import SCHEMA as LOG_SCHEMA
from ch1runs.logs import LogFetcher, merge_tables, month_block_range
from ch1runs.multicall import Call
from ch1runs.prices_balancer import BALANCER_FILE, BalancerPriceReader, balancer_reading
from ch1runs.prices_onchain import (
    ASSETS_FILE,
    CHOICE_LAG_SECONDS,
    NATIVE,
    POOLS_FILE,
    Q96,
    R11_SCHEMA,
    HourlyRounds,
    _int,
    _ok,
    _read,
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
    uniswap_price,
    update_month,
)
from ch1runs.storage import sha256_file, sha256_text
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import (
    ZERO_ADDRESS,
    chunked,
    iso,
    iter_months,
    midnight_utc,
    month_key,
    month_start,
    next_month_start,
    to_unix,
)

log = logging.getLogger("ch1runs.prices")

R11_UNISWAP_V4 = "raw/R11_uniswap_v4_prices"
V4_POOLS_FILE = ("registry", "uniswap_v4_pools.parquet")
V4_LIQUIDITY_FILE = ("registry", "uniswap_v4_liquidity.parquet")
V4_LOGS = "source/uniswap_v4_logs"  # the PoolManager's logs the search read, a month a file (0.4.2)
VENUE = "uniswap_v4"
# The PoolManager's events (v4-core, src/interfaces/IPoolManager.sol)
INITIALIZE = "0x" + keccak(text="Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").hex()
MODIFY_LIQUIDITY = "0x" + keccak(text="ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)").hex()
TOPICS_PER_FILTER = 100     # values in one topic position of an eth_getLogs filter (pool ids, tokens)
V4_GRACE_BLOCKS = 216_000   # about 30 days: by then the PoolManager had pools of ether, dollars and bitcoin
POSITIONS_FAILED = "positions"

V4_POOL_SCHEMA = pa.schema([
    ("pool", pa.string()), ("venue", pa.string()), ("asset", pa.string()), ("asset_key", pa.string()),
    ("ref", pa.string()), ("ref_key", pa.string()), ("currency0", pa.string()), ("currency1", pa.string()),
    ("fee", pa.int32()), ("tick_spacing", pa.int32()), ("hooks", pa.string()), ("asset_decimals", pa.int32()),
    ("ref_decimals", pa.int32()), ("initialized_block", pa.int64()), ("deploy_block", pa.int64()),
    ("liquidity_events", pa.int64()), ("max_share", pa.float64()), ("kept", pa.bool_()),
])
V4_LIQUIDITY_SCHEMA = pa.schema([
    ("pool", pa.string()), ("block_number", pa.int64()), ("log_index", pa.int32()), ("tick_lower", pa.int32()),
    ("tick_upper", pa.int32()), ("liquidity_delta", pa.string()),
])
CANDIDATE_FIELDS = ("venue", "currency0", "currency1", "fee", "tick_spacing", "hooks", "asset_decimals",
                    "ref_decimals", "deploy_block")


# ---------------------------------------------------------------------------- Uniswap's integer maths

MAX_TICK = 887272
# TickMath.getSqrtPriceAtTick (v4-core, src/libraries/TickMath.sol): 2^128 / sqrt(1.0001)^(2^i), in Q128.128,
# for bit i of |tick|; bit 0 first, then bits 1 to 19.
_TICK_BIT0 = 0xfffcb933bd6fad37aa2d162d1a594001
_TICK_BITS = (
    0xfff97272373d413259a46990580e213a, 0xfff2e50f5f656932ef12357cf3c7fdcc, 0xffe5caca7e10e4e61c3624eaa0941cd0,
    0xffcb9843d60f6159c9db58835c926644, 0xff973b41fa98c081472e6896dfb254c0, 0xff2ea16466c96a3843ec78b326b52861,
    0xfe5dee046a99a2a811c461f1969c3053, 0xfcbe86c7900a88aedcffc83b479aa3a4, 0xf987a7253ac413176f2b074cf7815e54,
    0xf3392b0822b70005940c7a398e4b70f3, 0xe7159475a2c29b7443b29c7fa6e889d9, 0xd097f3bdfd2022b8845ad8f792aa5825,
    0xa9f746462d870fdf8a65dc1f90e061e5, 0x70d869a156d2a1b890bb3df62baf32f7, 0x31be135f97d08fd981231505542fcfa6,
    0x9aa508b5b7a84e1c677de54f3e99bc9, 0x5d6af8dedb81196699c329225ee604, 0x2216e584f5fa1ea926041bedfe98,
    0x48a170391f7dc42444e8fa2,
)


@cache
def sqrt_price_at_tick(tick: int) -> int:
    """sqrt(1.0001^tick) in Q64.96, exactly as Uniswap's TickMath.getSqrtPriceAtTick computes it."""
    a = abs(tick)
    if a > MAX_TICK:
        raise ValueError(f"tick {tick} is outside Uniswap's range")
    price = _TICK_BIT0 if a & 1 else 1 << 128
    for i, ratio in enumerate(_TICK_BITS, start=1):
        if (a >> i) & 1:
            price = (price * ratio) >> 128
    if tick > 0:
        price = ((1 << 256) - 1) // price
    return (price + (1 << 32) - 1) >> 32  # Q128.128 to Q64.96, rounded up


def amount0(sqrt_a: int, sqrt_b: int, liquidity: int) -> int:
    """Token 0 that `liquidity` holds between two sqrt prices (SqrtPriceMath.getAmount0Delta, rounded down)."""
    return (liquidity * Q96 * (sqrt_b - sqrt_a) // sqrt_b) // sqrt_a


def amount1(sqrt_a: int, sqrt_b: int, liquidity: int) -> int:
    """Token 1 that `liquidity` holds between two sqrt prices (SqrtPriceMath.getAmount1Delta, rounded down)."""
    return liquidity * (sqrt_b - sqrt_a) // Q96


def position_amounts(ranges: dict[tuple[int, int], int], sqrt_price: int) -> tuple[int, int]:
    """Tokens 0 and 1 that positions hold at a pool's sqrt price: each range's liquidity, as token 0 above the
    price, token 1 below it, and both within it (as Pool.modifyLiquidity would pay them out)."""
    held0 = held1 = 0
    for (lower, upper), liquidity in ranges.items():
        if liquidity <= 0:
            continue
        sqrt_a, sqrt_b = sqrt_price_at_tick(lower), sqrt_price_at_tick(upper)
        if sqrt_price <= sqrt_a:
            held0 += amount0(sqrt_a, sqrt_b, liquidity)
        elif sqrt_price < sqrt_b:
            held0 += amount0(sqrt_price, sqrt_b, liquidity)
            held1 += amount1(sqrt_a, sqrt_price, liquidity)
        else:
            held1 += amount1(sqrt_a, sqrt_b, liquidity)
    return held0, held1


class Positions:
    """A pool's liquidity by price range at any block, from its ModifyLiquidity events in order: (block, log
    index, lower tick, upper tick, liquidity delta). Asked for later and later blocks it moves forward; asked for
    an earlier block it starts again from the first event."""

    def __init__(self, events: list[tuple[int, int, int, int, int]], digests: list[str] | None = None):
        self.events = events
        self.blocks = [e[0] for e in events]
        if digests is None:  # a running hash of the events, to name what a month was read with
            h, digests = hashlib.sha256(), []
            for e in events:
                h.update((":".join(str(x) for x in e) + ";").encode())
                digests.append(h.hexdigest())
        self.digests = digests
        self._next, self._block = 0, -1
        self.ranges: dict[tuple[int, int], int] = {}

    def fresh(self) -> Positions:
        return Positions(self.events, self.digests)

    def at(self, block: int) -> dict[tuple[int, int], int]:
        """Liquidity by (lower, upper) tick at the end of `block`; use it before asking for another block."""
        if block < self._block:
            self._next, self.ranges = 0, {}
        while self._next < len(self.events) and self.events[self._next][0] <= block:
            _b, _i, lower, upper, delta = self.events[self._next]
            left = self.ranges.get((lower, upper), 0) + delta
            if left:
                self.ranges[(lower, upper)] = left
            else:
                self.ranges.pop((lower, upper), None)
            self._next += 1
        self._block = block
        return self.ranges

    def digest(self, block: int) -> str:
        """The number of events up to `block` and their running hash."""
        n = bisect_right(self.blocks, block)
        return f"{n}:{self.digests[n - 1]}" if n else "0"


def tick_words(spacing: int) -> range:
    """The words of a pool's tick bitmap (compressed tick >> 8, as TickBitmap.position) that can hold one of its
    ticks."""
    top = MAX_TICK // spacing
    return range((-top) >> 8, (top >> 8) + 1)


def ticks_held(ranges: dict[tuple[int, int], int]) -> dict[int, tuple[int, int]]:
    """liquidityGross and liquidityNet of every tick that positions use (Pool.updateTick): both ends count in
    gross; net gains at the lower end and loses at the upper."""
    gross: dict[int, int] = defaultdict(int)
    net: dict[int, int] = defaultdict(int)
    for (lower, upper), liquidity in ranges.items():
        gross[lower] += liquidity
        gross[upper] += liquidity
        net[lower] += liquidity
        net[upper] -= liquidity
    return {t: (g, net[t]) for t, g in gross.items() if g}


def _events_table(events: dict[str, list[tuple[int, int, int, int, int]]]) -> pa.Table:
    rows = [{"pool": pool, "block_number": b, "log_index": i, "tick_lower": lo, "tick_upper": hi,
             "liquidity_delta": str(d)} for pool in sorted(events) for b, i, lo, hi, d in events[pool]]
    return _table(rows, V4_LIQUIDITY_SCHEMA)


def events_from_table(table: pa.Table) -> dict[str, list[tuple[int, int, int, int, int]]]:
    out: dict[str, list] = defaultdict(list)
    cols = [table.column(c).to_pylist() for c in V4_LIQUIDITY_SCHEMA.names]
    for pool, b, i, lo, hi, d in zip(*cols, strict=True):
        out[pool].append((b, i, lo, hi, int(d)))
    for events in out.values():
        events.sort()
    return dict(out)


# ---------------------------------------------------------------------------- reads of one candidate

def v4_reading(c: dict, got: dict, ranges: dict[tuple[int, int], int] | None) -> dict[str, Any]:
    """Price (reference per asset: the pool's marginal price), both depths in token units (what the positions hold
    at that price), the LP fee in millionths, and what failed: a read ('price', 'liquidity') or the positions
    rebuilt from the events, which must add up to the pool's in-range liquidity ('positions')."""
    out: dict[str, Any] = {"price": None, "raw": None, "depth_asset": None, "depth_ref": None, "fee": None,
                           "failed": []}
    res = got.get(("slot0", c["pool"]))
    data = _ok(res)
    sqrt_p = _uint(data) if data is not None and len(data) >= 128 else None
    if not sqrt_p:
        if res is not None:
            out["failed"].append("price")
        return out
    tick, asset_is_0 = _int(data, 1), c["asset"] == c["currency0"]
    out.update(price=uniswap_price(sqrt_p, asset_is_0, c["asset_decimals"], c["ref_decimals"]), raw=str(sqrt_p),
               fee=_uint(data, 3))
    res = got.get(("liquidity", c["pool"]))
    in_range = _uint(_ok(res))
    if in_range is None and res is not None:
        out["failed"].append("liquidity")  # the depths stand, unchecked
    if ranges is None or any(v < 0 for v in ranges.values()) or (
            in_range is not None and in_range != sum(v for (lo, hi), v in ranges.items() if lo <= tick < hi)):
        out["failed"].append(POSITIONS_FAILED)
        return out
    held0, held1 = position_amounts(ranges, sqrt_p)
    held_asset, held_ref = (held0, held1) if asset_is_0 else (held1, held0)
    out["depth_asset"] = held_asset / 10.0 ** c["asset_decimals"]
    out["depth_ref"] = held_ref / 10.0 ** c["ref_decimals"]
    return out


# ---------------------------------------------------------------------------- the hourly reader

class UniswapV4PriceReader(HourlyRounds):
    """Reads the Uniswap v4 candidates at many blocks: each pool's slot0 and in-range liquidity through StateView,
    and its positions at that block from the stored events."""

    label = "uniswap v4 prices"

    def __init__(self, settings, client, candidates: list[dict], found: list[dict] | None = None,
                 events: dict[str, list[tuple[int, int, int, int, int]]] | None = None, events_end: int | None = None):
        """`candidates`: the pools to read; `found`: every candidate of the registry, kept or not (what a stored
        month may hold), by default the same; `events`: the pools' ModifyLiquidity events, by pool, read up to
        block `events_end`."""
        if settings.prices is None or settings.prices.uniswap_v4 is None:
            raise SystemExit("config/prices.yaml has no dex.uniswap_v4 section")
        self.settings, self.client = settings, client
        self.mc = settings.rpc.multicall
        self.cfg = settings.prices.uniswap_v4
        self.cands = candidates
        self.all_pools = {candidate_id(c): c for c in (candidates if found is None else found)}
        self.positions = {pool: Positions(evs) for pool, evs in (events or {}).items()}
        self.events_end = events_end
        self._reverting: dict[Any, int] = {}

    @property
    def pools(self) -> list[dict]:
        return self.cands

    @classmethod
    def from_store(cls, settings, client, store) -> UniswapV4PriceReader:
        path, events_path = store.file(*V4_POOLS_FILE), store.file(*V4_LIQUIDITY_FILE)
        if not (path.is_file() and events_path.is_file()):
            raise SystemExit("Uniswap v4 pools missing: run `ch1runs uniswap-v4-sources` first")
        found = store.read(path).to_pylist()
        end = store.manifest(events_path).get("params", {}).get("end_block")
        return cls(settings, client, [r for r in found if r["kept"]], found, events_from_table(store.read(events_path)),
                   end)

    def only_pools(self, pools: list[dict]) -> UniswapV4PriceReader:
        """A reader of these candidates alone."""
        sub = copy.copy(self)
        sub.cands = list(pools)
        sub.positions = {pool: p.fresh() for pool, p in self.positions.items()}
        sub._reverting = {}
        return sub

    def ranges_at(self, pool: str, block: int) -> dict[tuple[int, int], int]:
        p = self.positions.get(pool)
        return p.at(block) if p is not None else {}  # a pool whose liquidity never changed holds none

    def sources_key(self, last_block: int, pools: list[dict] | None = None) -> str:
        """Everything read in a month whose last block is `last_block` (with `pools` in place of the kept ones, if
        given), the pools' events up to that block included: the month is rebuilt, or updated, only if it
        changes."""
        parts = []
        for c in (self.cands if pools is None else pools):
            if c["deploy_block"] > last_block:
                continue
            p = self.positions.get(c["pool"])
            parts.append(f"{candidate_id(c)}|" + "|".join(str(c[f]) for f in CANDIDATE_FIELDS)
                         + f"|events={p.digest(last_block) if p else '0'}")
        parts.append(f"contracts|{self.cfg.pool_manager}|{self.cfg.state_view}")
        return sha256_text("\n".join(sorted(parts)) + f"\nlag={CHOICE_LAG_SECONDS}")

    def _calls(self, block: int) -> list[Call]:
        calls: list[Call] = []
        seen: set[str] = set()
        for c in self.cands:
            if c["deploy_block"] > block or c["pool"] in seen:
                continue
            seen.add(c["pool"])
            pool_id = bytes.fromhex(c["pool"][2:])
            calls += [Call(self.cfg.state_view, encode_call("getSlot0(bytes32)", pool_id), ("slot0", c["pool"])),
                      Call(self.cfg.state_view, encode_call("getLiquidity(bytes32)", pool_id),
                           ("liquidity", c["pool"]))]
        return calls

    def results(self, blocks: list[int], *, whole_hours: bool = True) -> list[tuple[dict, bool]]:
        """Per block: the results by key, and whether the block's reads failed as a whole."""
        return self._round([(b, self._calls(b)) for b in blocks], whole_hours=whole_hours)

    def read(self, boundaries: list[tuple[int, int]]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for (t, block), (got, whole) in zip(boundaries, self.results([b for _t, b in boundaries]), strict=True):
            for c in self.cands:
                if c["deploy_block"] > block:
                    continue
                r = v4_reading(c, got, self.ranges_at(c["pool"], block))
                rows.append({"snapshot_utc": t, "block_number": block, "asset": c["asset"], "asset_key": c["asset_key"],
                             "kind": "pool", "venue": VENUE, "source": c["pool"], "ref": c["ref"],
                             "ref_key": c["ref_key"], "fee": r["fee"], "value": r["price"], "raw": r["raw"],
                             "depth_asset": r["depth_asset"], "depth_ref": r["depth_ref"],
                             "failed_reads": ",".join(r["failed"]) or None, "_retry": whole})
        return rows


# ---------------------------------------------------------------------------- discovery

def _topic(address: str) -> str:
    return "0x" + "0" * 24 + address[2:]


def currency(token: str) -> str:
    """v4's name for a token: native ether (Curve's 0xeee...e in config/prices.yaml) is address 0."""
    return ZERO_ADDRESS if token == NATIVE else token


def _initialize_filters(tokens: set[str], first: int) -> list[tuple[int, list]]:
    """eth_getLogs filters (first block, topics) for every pool initialised with both currencies among `tokens`."""
    currency0 = sorted(_topic(t) for t in tokens)
    currency1 = sorted(_topic(t) for t in tokens if t != ZERO_ADDRESS)  # address 0 sorts first: never currency1
    return [(first, [INITIALIZE, None, c0, c1]) for c0 in chunked(currency0, TOPICS_PER_FILTER)
            for c1 in chunked(currency1, TOPICS_PER_FILTER)]


def _v4_pools(rows: list[dict]) -> dict[str, dict]:
    """The pools of these Initialize logs, by id."""
    out: dict[str, dict] = {}
    for row in rows:
        try:
            fee, spacing, hooks, _sqrt_price, _tick = abi_decode(["uint24", "int24", "address", "uint160", "int24"],
                                                                 bytes.fromhex(row["data"][2:]))
        except Exception:
            log.warning("uniswap v4 sources: pool %s was initialised in an unexpected form", row["topic1"])
            continue
        out[row["topic1"]] = {"pool": row["topic1"], "currency0": "0x" + row["topic2"][-40:],
                              "currency1": "0x" + row["topic3"][-40:], "fee": int(fee), "tick_spacing": int(spacing),
                              "hooks": hooks.lower(), "initialized_block": row["block_number"]}
    return out


def _ether(prices) -> tuple[set[str], dict[str, tuple[str, str]]]:
    """Ether's two forms as v4 currencies (address 0 and WETH), and the reference each stands for: (key, address)
    of the configured reference that names it (ETH for native ether, WETH for WETH)."""
    names = {}
    for key, (address, _dec) in prices.references.items():
        if address in (NATIVE, ZERO_ADDRESS):
            names.setdefault(ZERO_ADDRESS, (key, address))
        elif key == "WETH":
            names.setdefault(address, (key, address))
    return set(names), names


def _candidates(settings, pools: dict[str, dict], assets: dict[str, dict], refs_of: dict[str, list[tuple[str, str]]],
                decimals: dict[str, int], first_read: int) -> tuple[list[dict], Counter]:
    """One candidate per (pool without a hook, asset): the pool's other token must be one of the asset's
    references, ether in either form standing for the other (v4's ether pools hold native ether, which the
    reference WETH names in config/prices.yaml as much as ETH does). The hooked pools left out, by asset."""
    p = settings.prices
    ether, names = _ether(p)
    out: list[dict] = []
    hooked: Counter = Counter()
    for pool in sorted(pools.values(), key=lambda x: (x["initialized_block"], x["pool"])):
        held = (pool["currency0"], pool["currency1"])
        for asset in held:
            if asset not in refs_of:  # address 0, native ether, is never an asset here
                continue
            other = held[1] if asset == held[0] else held[0]
            hit = next(((k, r) for k, r in refs_of[asset]
                        if currency(r) == other or (currency(r) in ether and other in ether)), None)
            if hit is None:
                continue
            if pool["hooks"] != ZERO_ADDRESS:
                hooked[assets[asset]["key"]] += 1
                continue
            ref_key, ref = names.get(other, hit) if other in ether else hit  # named by what the pool holds
            _ref, ref_dec = _ref_address_decimals(p, ref_key, decimals)
            if ref_dec is None:
                continue
            a = assets[asset]
            out.append({**pool, "venue": VENUE, "asset": asset, "asset_key": a["key"], "ref": ref, "ref_key": ref_key,
                        "asset_decimals": a["decimals"], "ref_decimals": ref_dec,
                        "deploy_block": max(pool["initialized_block"], first_read)})
    return out, hooked


def _ticks_disagree(settings, client, cfg, cands: list[dict], reader: UniswapV4PriceReader, block: int
                    ) -> dict[str, str]:
    """Each pool whose initialised ticks at `block` differ from those of its rebuilt positions, with the first
    difference. The pool's ticks are read through StateView: every word of its tick bitmap, then each tick's
    liquidityGross and liquidityNet. The hourly check sees only the ranges around the current tick; this one
    sees every range, so an event missing for a range out of range is caught too."""
    mc = settings.rpc.multicall
    spacing = {c["pool"]: c["tick_spacing"] for c in cands if c["initialized_block"] <= block}
    expected: dict[str, dict[int, tuple[int, int]]] = {}
    calls: list[Call] = []
    for pool, ts in sorted(spacing.items()):
        expected[pool] = ticks_held(reader.ranges_at(pool, block))
        pool_id = bytes.fromhex(pool[2:])
        calls += [Call(cfg.state_view, encode_call("getTickBitmap(bytes32,int16)", pool_id, w), ("word", pool, w))
                  for w in tick_words(ts)]
        calls += [Call(cfg.state_view, encode_call("getTickLiquidity(bytes32,int24)", pool_id, t), ("tick", pool, t))
                  for t in sorted(expected[pool])]
    got = {r.key: r for r in _read(client, mc.address, calls, block, mc.max_calls_per_multicall)}
    out: dict[str, str] = {}
    for pool, ticks in expected.items():
        ts, found, unread = spacing[pool], set(), 0
        for w in tick_words(ts):
            word = _uint(_ok(got.get(("word", pool, w))))
            if word is None:
                unread += 1
                continue
            while word:
                bit = (word & -word).bit_length() - 1  # the lowest bit set
                found.add((w * 256 + bit) * ts)
                word &= word - 1
        if unread:
            out[pool] = f"{unread} words of its tick bitmap could not be read"
        elif found != set(ticks):
            t = min(found ^ set(ticks))
            out[pool] = (f"tick {t} is initialised in the pool but used by no rebuilt position" if t in found
                         else f"tick {t} is used by a rebuilt position but not initialised in the pool")
        else:
            for t, held in sorted(ticks.items()):
                data = _ok(got.get(("tick", pool, t)))
                have = (_uint(data, 0), _int(data, 1)) if data is not None and len(data) >= 64 else None
                if have != held:
                    out[pool] = (f"tick {t} has liquidityGross and liquidityNet {have} in the pool, {held} in the "
                                 "rebuilt positions")
                    break
    return out


def _liquidity_filters(pools: dict[str, dict]) -> list[tuple[int, list]]:
    """eth_getLogs filters (first block, topics) for every change of liquidity of these pools, a hundred to a
    filter, each from the first block at which one of its pools existed."""
    return [(min(pools[i]["initialized_block"] for i in group), [MODIFY_LIQUIDITY, group])
            for group in chunked(sorted(pools), TOPICS_PER_FILTER)]


def _liquidity_events(rows: list[dict]) -> dict[str, list[tuple[int, int, int, int, int]]]:
    """Every change of liquidity in these logs, by pool, in order: (block, log index, lower tick, upper tick, delta)."""
    out: dict[str, list] = defaultdict(list)
    for row in rows:
        lower, upper, delta, _salt = abi_decode(["int24", "int24", "int256", "bytes32"], bytes.fromhex(row["data"][2:]))
        out[row["topic1"]].append((row["block_number"], row["log_index"], int(lower), int(upper), int(delta)))
    return dict(out)


def _month_chunks(hour_index, first: int, last: int) -> list[tuple[str, int, int]]:
    """Blocks `first` to `last` cut into the months of the hour index: (month, first block, last block); blocks
    before the index form one piece of their own ('before-index')."""
    index_first = hour_index.block_before(hour_index.first_unix) + 1
    out = []
    if first < index_first:
        out.append(("before-index", first, min(last, index_first - 1)))
    lo = max(first, index_first)
    if lo <= last:
        months = iter_months(month_start(month_key(int(hour_index.hour_of([lo])[0]))).date(),
                             month_start(month_key(int(hour_index.hour_of([last])[0]))).date())
        for month in months:
            rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
            if rng is not None and max(rng[0], lo) <= min(rng[1], last):
                out.append((month, max(rng[0], lo), min(rng[1], last)))
    return out


def _monthly_logs(settings, client, store, hour_index, kind: str, label: str, manager: str,
                  filters: list[tuple[int, list]], last: int, *, force: bool = False) -> pa.Table:
    """The PoolManager's logs matching `filters` ((first block, topics) each) up to block `last`, read a month at a
    time and stored in source/uniswap_v4_logs/kind=…/month=…/ as each month is complete. A run stopped part way, for
    whatever reason (Ctrl-C, a lost connection, the endpoint's daily allowance used up), reads only the months not
    stored when it runs again; `force` reads every month again. A month is read again when its blocks, the contract
    or the filters differ from those it was read with."""
    if not filters:
        return LOG_SCHEMA.empty_table()
    key = sha256_text(json.dumps(filters))
    fetcher = LogFetcher(client, settings.rpc.logs, label=f"uniswap v4 {label}")
    tables, kept, read = [], 0, 0
    for month, lo, hi in _month_chunks(hour_index, min(f for f, _t in filters), last):
        path = store.partition(V4_LOGS, kind=kind, month=month)
        expect = {"from_block": lo, "to_block": hi, "address": manager, "filters_sha256": key}
        if not force and store.is_complete(path, expect):
            tables.append(store.read(path).select(LOG_SCHEMA.names).cast(LOG_SCHEMA))
            kept += 1
            continue
        before = fetcher.requests
        table = merge_tables([fetcher.fetch_table([manager], max(lo, f), hi, topics) for f, topics in filters
                              if f <= hi])
        store.write(table, path, name="source_uniswap_v4_logs",
                    params={**expect, "kind": kind, "month": month, "requests": fetcher.requests - before,
                            "rpc_host": client.host})
        log.info("uniswap v4 %s, %s: %d logs, blocks %d to %d (%d requests)", label, month, table.num_rows, lo, hi,
                 fetcher.requests - before)
        tables.append(table)
        read += 1
    if kept:
        log.info("uniswap v4 %s: %d months taken from earlier runs, %d read now", label, kept, read)
    return merge_tables(tables)


def _stored_search(store, end_block: int, config_sha: str) -> dict[str, Any] | None:
    """The pools found and their changes of liquidity from the last search, if it covered the same window with the
    same config and the same assets (so the same pools, read from the chain up to the same block); else None. The
    pools kept are decided again from them (they depend on R11's and Balancer's pools, which may have changed)."""
    path, events_path = store.file(*V4_POOLS_FILE), store.file(*V4_LIQUIDITY_FILE)
    if not (path.is_file() and events_path.is_file()):
        return None
    pools_man, events_man = store.manifest(path), store.manifest(events_path)
    params = pools_man.get("params", {})
    assets = store.relative(store.file(*ASSETS_FILE))
    read_with = {i["path"]: i["sha256"] for i in events_man.get("inputs", [])}
    built_from = {i["path"]: i["sha256"] for i in pools_man.get("inputs", [])}
    if (params.get("end_block") != end_block or events_man.get("params", {}).get("end_block") != end_block
            or params.get("config_sha256") != config_sha
            or read_with.get(assets) != store.manifest(store.file(*ASSETS_FILE)).get("sha256")
            or built_from.get(store.relative(events_path)) != events_man.get("sha256")):
        return None
    contracts = params.get("contracts") or {}
    blocks = params.get("contract_blocks") or {}
    keep_fields = {"max_share", "kept", "liquidity_events"}
    return {"pools_found": int(params.get("pools_found") or 0),
            "cands": [{k: v for k, v in r.items() if k not in keep_fields} for r in store.read(path).to_pylist()],
            "hooked": Counter(params.get("hooked_candidates_left_out") or {}),
            "events": events_from_table(store.read(events_path)),
            "births": {contracts[k]: b for k, b in blocks.items() if k in contracts},
            "left_out": params.get("venue_left_out"), "created_utc": pools_man.get("created_utc")}


def build_uniswap_v4_sources(settings, client, store, hour_index, *, force: bool = False,
                             dry_run: bool = False) -> dict[str, Any]:
    """Find the Uniswap v4 pools without a hook that can price an asset, store their changes of liquidity, and keep
    those deep enough at some sampled block. With `dry_run`, only report how the pools kept would change and the
    months to read again, and write no registry file (it compares the pools kept, not their changes of liquidity,
    which for blocks already read change only if an earlier search missed some); the PoolManager's logs it reads are
    kept in source/uniswap_v4_logs/ all the same, a month a file, so that no later run reads them again."""
    p = settings.prices
    if p is None or p.uniswap_v4 is None:
        raise SystemExit("config/prices.yaml has no dex.uniswap_v4 section")
    cfg = p.uniswap_v4
    for f in (ASSETS_FILE, POOLS_FILE):
        if not store.file(*f).is_file():
            raise SystemExit("price sources missing: run `ch1runs price-sources` first (Uniswap v4 pools are kept "
                             "against the pools it found)")
    config_sha = sha256_file(settings.config_dir / "prices.yaml")
    if store.manifest(store.file(*ASSETS_FILE)).get("params", {}).get("config_sha256") != config_sha:
        raise SystemExit("config/prices.yaml has changed since `ch1runs price-sources` last ran: run it first")
    balancer = p.balancer is not None
    if balancer and not store.file(*BALANCER_FILE).is_file():
        raise SystemExit("Balancer pools missing: run `ch1runs balancer-sources` first (Uniswap v4 pools are kept "
                         "against the deepest pool of any venue, Balancer's included)")
    if balancer:  # Balancer's search must be the one made from this config and these pools (0.4.1)
        found_with = store.manifest(store.file(*BALANCER_FILE)).get("params", {})
        if found_with.get("config_sha256") != config_sha or \
                found_with.get("price_pools_sha256") != store.manifest(store.file(*POOLS_FILE)).get("sha256"):
            raise SystemExit("Balancer's pools were found before `ch1runs price-sources` last ran, or with another "
                             "config/prices.yaml: run `ch1runs balancer-sources` (then `balancer-prices`) first")
    end_block = hour_index.block_before(hour_index.last_unix)
    start_t = max(to_unix(midnight_utc(p.start)) - CHOICE_LAG_SECONDS, hour_index.first_unix)
    pools_path = store.file(*POOLS_FILE)
    expect = {"end_block": end_block, "start_block": hour_index.block_before(start_t), "config_sha256": config_sha,
              "price_pools_sha256": store.manifest(pools_path).get("sha256"),
              "balancer_pools_sha256": store.manifest(store.file(*BALANCER_FILE)).get("sha256") if balancer else None}
    path, events_path = store.file(*V4_POOLS_FILE), store.file(*V4_LIQUIDITY_FILE)
    if not force and not dry_run and store.is_complete(events_path, expect) and store.is_complete(path, expect):
        return {"status": "skipped (complete)"}

    # -- the contracts: none before January 2025, so a window that ends earlier has no v4 pool
    contracts = {"pool_manager": cfg.pool_manager, "state_view": cfg.state_view}
    stored = None if force else _stored_search(store, end_block, config_sha)
    pools_found = 0
    cands: list[dict] = []
    hooked: Counter = Counter()
    events: dict[str, list] = {}
    if stored is not None:
        # Only what decides the pools kept has changed (R11's or Balancer's pools): the pools found and their changes
        # of liquidity, read from the chain up to the same block and checked then, are taken from the last search.
        pools_found, cands, hooked, events = (stored["pools_found"], stored["cands"], stored["hooked"],
                                              stored["events"])
        births, left_out = stored["births"], stored["left_out"]
        log.info("uniswap v4 sources: reusing the %d candidates and %d changes of liquidity found on %s (same window, "
                 "config and assets); deciding again which to keep", len(cands), sum(len(e) for e in events.values()),
                 stored["created_utc"])
    else:
        births = deploy_blocks(client, list(contracts.values()), 0, end_block)
        absent = [k for k, a in contracts.items() if births.get(a) is None]
        left_out = f"no code at block {end_block}: {', '.join(absent)}" if absent else None
        if left_out:
            log.info("uniswap v4 sources: no v4 pool in the window (%s)", left_out)
        else:
            asset_rows = store.read(store.file(*ASSETS_FILE)).to_pylist()
            assets = {r["asset"]: r for r in asset_rows if r["refs"] and r["decimals"] is not None}
            decimals = {r["asset"]: r["decimals"] for r in asset_rows if r["decimals"] is not None}
            for address, dec in p.references.values():
                decimals[address] = dec
            refs_of = {a: [(k, p.address_of(k)) for k in r["refs"].split(",") if p.address_of(k) != a]
                       for a, r in assets.items()}
            tokens = set(assets) | {currency(ref) for pairs in refs_of.values() for _k, ref in pairs}
            ether, _names = _ether(p)
            if tokens & ether:  # either form of ether stands for the other
                tokens |= ether
            manager_birth = births[cfg.pool_manager]
            log.info("uniswap v4 sources: reading the PoolManager's Initialize events, blocks %d to %d, a month at a "
                     "time (this and the next step can take hours on a hosted endpoint; each month read is kept, so "
                     "a run stopped part way carries on where it stopped)", manager_birth, end_block)
            initialised = _monthly_logs(settings, client, store, hour_index, "initialize", "pools (Initialize)",
                                        cfg.pool_manager, _initialize_filters(tokens, manager_birth), end_block,
                                        force=force)
            pools = _v4_pools(initialised.to_pylist())
            pools_found = len(pools)
            if not pools and end_block - manager_birth > V4_GRACE_BLOCKS:
                raise SystemExit(f"uniswap v4 sources: no pool of these tokens initialised up to block {end_block}; "
                                 "the PoolManager had pools of ether, dollars and bitcoin within weeks of its launch, "
                                 "so its events were not read as expected (check config/prices.yaml)")
            cands, hooked = _candidates(settings, pools, assets, refs_of, decimals, births[cfg.state_view])
            log.info("uniswap v4 sources: %d pools found, %d candidates without a hook; reading their changes of "
                     "liquidity (ModifyLiquidity)", pools_found, len(cands))
            changes = _monthly_logs(settings, client, store, hour_index, "modify_liquidity",
                                    "changes of liquidity (ModifyLiquidity)", cfg.pool_manager,
                                    _liquidity_filters({c["pool"]: c for c in cands}), end_block, force=force)
            # only the columns decoded become Python rows (memory: every change of every candidate, at once)
            events = _liquidity_events(changes.select(["block_number", "log_index", "topic1", "data"]).to_pylist())
            del changes

    # -- keep: at some sampled block, a share of the value of the asset's deepest pool on any venue
    samples = _sample_blocks(settings, hour_index)
    blocks = [b for _t, b in samples]
    others = [r for r in store.read(pools_path).to_pylist() if r["kept"]]
    reader = UniswapV4PriceReader(settings, client, cands, events=events, events_end=end_block)
    bal = BalancerPriceReader.from_store(settings, client, store) if balancer and cands else None
    bal_got = bal.results(blocks, whole_hours=False) if bal else [({}, False)] * len(blocks)
    own = reader.results(blocks, whole_hours=False) if cands else [({}, False)] * len(blocks)
    others_read = _read_pools(settings, client, others, blocks) if cands else [[] for _b in blocks]
    best: dict[str, float] = defaultdict(float)
    priced: set[str] = set()
    unmatched: dict[str, int] = {}  # candidate -> first sampled block at which its positions did not add up
    for block, readings, (got_b, _w), (got, _w2) in zip(blocks, others_read, bal_got, own, strict=True):
        values = pool_values(readings)  # Uniswap v3 and Curve: pools that do not hold both tokens count for nothing
        deepest: dict[str, float] = defaultdict(float)
        for x in others:
            deepest[x["asset"]] = max(deepest[x["asset"]], values.get(candidate_id(x), 0.0))
        for c in (bal.pools if bal else []):
            if c["deploy_block"] <= block:
                r = balancer_reading(c, got_b)
                v = two_sided_value(r["price"], r["depth_asset"], r["depth_ref"], False)
                if v is not None:
                    deepest[c["asset"]] = max(deepest[c["asset"]], v)
        mine = {}
        for c in cands:
            if c["deploy_block"] > block:
                continue
            cid = candidate_id(c)
            r = v4_reading(c, got, reader.ranges_at(c["pool"], block))
            if r["price"]:
                priced.add(cid)
            if POSITIONS_FAILED in r["failed"]:
                unmatched.setdefault(cid, block)
            v = two_sided_value(r["price"], r["depth_asset"], r["depth_ref"], False)
            if v is not None:
                mine[cid] = v
                deepest[c["asset"]] = max(deepest[c["asset"]], v)
        for cid, v in mine.items():
            top = deepest[reader.all_pools[cid]["asset"]]
            if top > 0:
                best[cid] = max(best[cid], v / top)
    declared = declared_assets(p)  # their every pool is kept (qa prices judges each in every hour)
    for c in cands:
        c["max_share"] = best.get(candidate_id(c), 0.0)
        c["kept"] = c["max_share"] >= p.keep_share or c["asset"] in declared
        c["liquidity_events"] = len(events.get(c["pool"], ()))
    if unmatched:
        first = ", ".join(f"{reader.all_pools[cid]['asset_key']} {cid.split('|')[0]} at block {b}"
                          for cid, b in list(unmatched.items())[:3])
        raise SystemExit(f"uniswap v4 sources: for {len(unmatched)} candidates the positions rebuilt from the "
                         f"ModifyLiquidity events do not add up to the pool's own in-range liquidity (first: {first}), "
                         "so the events were not read completely. Run `ch1runs uniswap-v4-sources --force`; if it "
                         "persists, the endpoint's eth_getLogs answers are incomplete")
    # every range, in range or not, against the pool's own ticks at the end of the index (reused events passed it
    # when they were read, at the same block)
    disagree = _ticks_disagree(settings, client, cfg, cands, reader, end_block) if cands and stored is None else {}
    if disagree:
        first = "; ".join(f"{pool}: {what}" for pool, what in list(disagree.items())[:2])
        raise SystemExit(f"uniswap v4 sources: the positions rebuilt from the ModifyLiquidity events do not match the "
                         f"ticks of {len(disagree)} pools at block {end_block} (first: {first}), so the events were "
                         "not read completely. Run `ch1runs uniswap-v4-sources --force`; if it persists, the "
                         "endpoint's eth_getLogs answers are incomplete")
    live = [c for c in cands if c["deploy_block"] <= blocks[-1] and events.get(c["pool"])] if blocks else []
    if live and not priced:
        raise SystemExit(f"uniswap v4 sources: {len(live)} candidates have liquidity by the last sampled block, but "
                         "StateView's getSlot0 answered for none of them (check state_view in config/prices.yaml)")
    if dry_run:
        out = _sources_diff(settings, store, hour_index, cands, V4_POOLS_FILE, CANDIDATE_FIELDS)
        log.info("uniswap v4 sources (dry run): %s", out)
        return out

    kept = [c for c in cands if c["kept"]]
    params = {**expect, "start": str(p.start), "samples": [iso(t) for t, _b in samples], "rpc_host": client.host,
              "contracts": contracts, "contract_blocks": {k: births.get(a) for k, a in contracts.items()},
              "venue_left_out": left_out, "pools_found": pools_found,
              "hooked_candidates_left_out": dict(sorted(hooked.items())),
              "search_reused_from": stored["created_utc"] if stored is not None else None}
    inputs = [store.file(*ASSETS_FILE), pools_path] + ([store.file(*BALANCER_FILE)] if balancer else [])
    store.write(_events_table(events), events_path, name="uniswap_v4_liquidity", params=params, inputs=inputs)
    store.write(_table(cands, V4_POOL_SCHEMA), path, name="uniswap_v4_pools", params=params,
                inputs=[*inputs, events_path])
    by_asset: dict[str, int] = defaultdict(int)
    for c in kept:
        by_asset[c["asset_key"]] += 1
    summary = {
        "venue_left_out": left_out, "pools_found": pools_found, "candidates": len(cands), "kept": len(kept),
        "assets_with_v4_pools": dict(sorted(by_asset.items())),
        # pools of an asset and its reference with a hook: not read (their holdings need not be their positions)
        "hooked_candidates_left_out": dict(sorted(hooked.items())),
        "liquidity_events": sum(len(e) for e in events.values()), "candidates_priced": len(priced),
        "search_reused": stored is not None,
    }
    log.info("uniswap v4 sources: %s", summary)
    return summary


# ---------------------------------------------------------------------------- hourly reads

def _counts(failed_reads: list[str | None]) -> dict[str, int]:
    return {"failed_rows": sum(1 for f in failed_reads if f)}


def build_uniswap_v4_month(settings, client, store, hour_index, month: str, *, force: bool = False,
                           reader: UniswapV4PriceReader | None = None) -> dict[str, Any]:
    start = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.prices.start)), hour_index.first_unix)
    stop = min(to_unix(next_month_start(month)), hour_index.last_unix + 1)
    boundaries = hour_index.boundaries(start, stop)
    if not boundaries:
        return {"month": month, "status": "outside window"}
    pairs = [(t, hour_index.block_before(t)) for t in boundaries]
    reader = reader or UniswapV4PriceReader.from_store(settings, client, store)
    if reader.events_end is None or pairs[-1][1] > reader.events_end:
        raise SystemExit(f"uniswap v4 prices {month}: the stored changes of liquidity end at block "
                         f"{reader.events_end}, before the month's last hour (block {pairs[-1][1]}): run "
                         "`ch1runs uniswap-v4-sources` first")
    path = store.partition(R11_UNISWAP_V4, month=month)
    expect = {"first_boundary": pairs[0][0], "last_boundary": pairs[-1][0], "n_boundaries": len(pairs),
              "sources_sha256": reader.sources_key(pairs[-1][1])}
    if not force and store.is_complete(path, expect):
        return {"month": month, "status": "skipped (complete)"}
    inputs = [store.file(*V4_POOLS_FILE), store.file(*V4_LIQUIDITY_FILE), store.partition(R01, month=month)]
    if not force:
        updated = update_month(store, path, reader, pairs, expect, R11_SCHEMA, "R11_uniswap_v4_prices", month,
                               inputs, _counts)
        if updated is not None:
            return updated
    rows: list[dict[str, Any]] = []
    step = max(1, settings.rpc.multicall.hours_per_batch)
    for i in range(0, len(pairs), step):
        rows += _read_with_rereads(reader, pairs[i : i + step])
    failed = sum(1 for r in rows if r["failed_reads"])
    params = {**expect, "month": month, "rows": len(rows), "failed_rows": failed, "rpc_host": client.host}
    store.write(_table(rows, R11_SCHEMA), path, name="R11_uniswap_v4_prices", params=params, inputs=inputs)
    log.info("uniswap v4 prices %s: %d rows, %d with a failed read, %d boundaries", month, len(rows), failed,
             len(pairs))
    return {"month": month, "status": "built", "rows": len(rows), "failed_rows": failed}
