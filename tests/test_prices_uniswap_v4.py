"""Chunk 5, Uniswap v4 pools (R11's Uniswap v4 table, 0.3.3), and hours declared without a market, in the simulated
world of `price_world`."""

import dataclasses
import datetime as dt
import json
import math
import random

import numpy as np
import pytest
from eth_abi import encode

from ch1runs import qa
from ch1runs.abi import selector
from ch1runs.config import NoMarket, _load_prices
from ch1runs.multicall import Result
from ch1runs.prices_balancer import build_balancer_month, build_balancer_sources
from ch1runs.prices_onchain import NATIVE, build_onchain_month, build_price_sources, candidate_id
from ch1runs.prices_uniswap_v4 import (
    INITIALIZE,
    MODIFY_LIQUIDITY,
    R11_UNISWAP_V4,
    V4_LIQUIDITY_FILE,
    V4_LOGS,
    V4_POOLS_FILE,
    Positions,
    amount0,
    amount1,
    build_uniswap_v4_month,
    build_uniswap_v4_sources,
    position_amounts,
    sqrt_price_at_tick,
    tick_words,
    ticks_held,
    v4_reading,
)
from ch1runs.prices_usd import UsdPrices
from ch1runs.rpc import AllowanceExhausted
from ch1runs.util import to_unix

from conftest import raw_log, utc, word
from price_world import (
    CBBTC,
    ETH0,
    MIN_SQRT_RATIO,
    PT,
    RSETH,
    UNI_CB,
    V4_CB,
    V4_MANAGER,
    V4_RS,
    V4_RS_EMPTY,
    V4_RS_HOOKED,
    V4_STATE_VIEW,
    V4_USDC,
    V4_WST,
    V4_XYZ,
    WETH,
    WSTETH,
    make_world,
    priced_world,
    sqrt_x96,
    tick_at,
    v4_sqrt_price,
    write_oracle,
)

ETH = 2001.0 * 0.9995  # WETH's dollar price in the world: Binance ETHUSDT through Coinbase USDT-USD
GET_LIQUIDITY = selector("getLiquidity(bytes32)")


def boundaries(hidx) -> np.ndarray:
    return np.array(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1), dtype=np.int64)


def sourced(settings, store):
    """The world with R11's and Balancer's pools found: what Uniswap v4's search needs first."""
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    build_balancer_sources(s, client, store, hidx)
    return s, client, hidx


def ranges_at(changes, pool: str, block: int) -> dict:
    out: dict = {}
    for p, b, lo, hi, d in changes:
        if p == pool and b <= block:
            out[(lo, hi)] = out.get((lo, hi), 0) + d
    return {k: v for k, v in out.items() if v}


def float_amounts(ranges: dict, sqrt_price: int) -> tuple[float, float]:
    """What the positions hold, in floating point from 1.0001^(tick/2): an independent check of the integer maths."""
    sp = sqrt_price / 2**96
    held0 = held1 = 0.0
    for (lo, hi), liquidity in ranges.items():
        sa, sb = 1.0001 ** (lo / 2), 1.0001 ** (hi / 2)
        if sp <= sa:
            held0 += liquidity * (1 / sa - 1 / sb)
        elif sp < sb:
            held0 += liquidity * (1 / sp - 1 / sb)
            held1 += liquidity * (sp - sa)
        else:
            held1 += liquidity * (sb - sa)
    return held0, held1


def test_the_events_and_the_tick_maths_are_uniswaps():
    # keccak of the PoolManager's events (v4-core, IPoolManager.sol); Initialize's matches the logs of the ezETH/ETH
    # pool initialised at block 24,940,179
    assert INITIALIZE == "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"
    assert MODIFY_LIQUIDITY == "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
    # TickMath's ends and middle (MIN_SQRT_PRICE, MAX_SQRT_PRICE, 2^96), then every bit against the formula
    assert sqrt_price_at_tick(-887272) == MIN_SQRT_RATIO == 4295128739
    assert sqrt_price_at_tick(887272) == 1461446703485210103287273052203988822378723970342
    assert sqrt_price_at_tick(0) == 2**96
    rng = random.Random(3)
    for tick in [rng.randint(-887272, 887272) for _ in range(2000)] + list(range(-70, 70)):
        assert sqrt_price_at_tick(tick) / 2**96 == pytest.approx(1.0001 ** (tick / 2), rel=1e-9)
    with pytest.raises(ValueError):
        sqrt_price_at_tick(887273)
    # SqrtPriceMath, rounded down: one unit of liquidity over a whole doubling of the sqrt price
    assert amount1(2**96, 2**97, 10**18) == 10**18 and amount0(2**96, 2**97, 10**18) == 10**18 // 2
    assert amount0(2**96, 2**96 + 1, 1) == 0  # less than one unit of the token: none


def test_positions_hold_token0_above_the_price_token1_below_and_both_within():
    ranges = {(-600, -100): 10**21, (-50, 50): 3 * 10**21, (100, 900): 2 * 10**21}
    at = sqrt_x96(1.0)
    held0, held1 = position_amounts(ranges, at)
    f0, f1 = float_amounts(ranges, at)
    assert held0 == pytest.approx(f0, rel=1e-12) and held1 == pytest.approx(f1, rel=1e-12)
    # the range above holds only token 0, the one below only token 1
    assert position_amounts({(100, 900): 10**21}, at)[1] == 0 and position_amounts({(-600, -100): 10**21}, at)[0] == 0
    # at a range's edge the two formulas meet: just inside it, the range holds what it held just outside
    edge = sqrt_price_at_tick(100)
    outside, inside = position_amounts({(100, 900): 10**21}, edge), position_amounts({(100, 900): 10**21}, edge + 1)
    assert outside[1] == inside[1] == 0 and abs(outside[0] - inside[0]) <= 1
    # removed and empty ranges hold nothing
    assert position_amounts({(-50, 50): 0}, at) == (0, 0)


def test_ticks_and_bitmap_words_follow_uniswaps_layout():
    # liquidityGross counts a range at both ends; liquidityNet adds at the lower end and takes at the upper
    assert ticks_held({(-60, 60): 5, (0, 60): 3, (60, 120): 0}) == {-60: (5, 5), 0: (3, 3), 60: (8, -8)}
    assert len(tick_words(1)) == 6932 and len(tick_words(60)) == 116 and len(tick_words(200)) == 36
    assert tick_words(60)[0] == (-(887272 // 60)) >> 8 == -58  # an arithmetic shift, as TickBitmap.position


def test_a_price_exactly_at_a_tick_after_a_fall_leaves_the_range_above_out_of_range():
    """A swap down that ends exactly on tick n leaves the pool's tick at n - 1 and its price at n's: a range that
    starts at n is above the price (token 0 only, outside the in-range liquidity), one that ends at n below it."""
    n, token = 600, "0x" + "11" * 20
    ranges = {(n, n + 60): 7 * 10**20, (n - 60, n): 3 * 10**20}
    pool = {"pool": "p", "asset": token, "currency0": token, "asset_decimals": 18, "ref_decimals": 18}
    at = sqrt_price_at_tick(n)

    def got(tick: int, in_range: int) -> dict:
        return {("slot0", "p"): Result(("slot0", "p"), True, encode(["uint160", "int24", "uint24", "uint24"],
                                                                    [at, tick, 0, 500])),
                ("liquidity", "p"): Result(("liquidity", "p"), True, encode(["uint128"], [in_range]))}

    r = v4_reading(pool, got(n - 1, 3 * 10**20), ranges)
    assert r["failed"] == [] and r["fee"] == 500 and r["price"] == pytest.approx(1.0001**n, rel=1e-9)
    assert r["depth_asset"] * 1e18 == pytest.approx(amount0(at, sqrt_price_at_tick(n + 60), 7 * 10**20), rel=1e-15)
    assert r["depth_ref"] * 1e18 == pytest.approx(amount1(sqrt_price_at_tick(n - 60), at, 3 * 10**20), rel=1e-15)
    # at the same price after a rise the tick is n: the range above is the one in range
    assert v4_reading(pool, got(n, 7 * 10**20), ranges)["failed"] == []
    assert v4_reading(pool, got(n - 1, 7 * 10**20), ranges)["failed"] == ["positions"]


def test_positions_follow_the_events_forward_and_start_again_for_an_earlier_block():
    events = [(10, 0, -100, 100, 5), (12, 0, -100, 100, -2), (12, 1, 0, 60, 7), (15, 3, 0, 60, -7)]
    p = Positions(events)
    assert p.at(9) == {} and p.at(11) == {(-100, 100): 5}
    assert p.at(12) == {(-100, 100): 3, (0, 60): 7} and p.at(20) == {(-100, 100): 3}  # a range taken out to zero
    assert p.at(11) == {(-100, 100): 5}  # earlier again: rebuilt from the first event
    assert p.digest(9) == "0" and p.digest(12).startswith("3:") and p.digest(12) != p.digest(15)
    assert Positions(events[:3]).digest(12) == p.digest(12) == p.fresh().digest(13)


def test_v4_sources_find_hookless_pools_with_their_liquidity_and_keep_them_by_the_rule(settings, store):
    s, client, hidx = make_world(settings, store)
    with pytest.raises(SystemExit, match="price-sources"):
        build_uniswap_v4_sources(s, client, store, hidx)
    build_price_sources(s, client, store, hidx)
    with pytest.raises(SystemExit, match="balancer-sources"):
        build_uniswap_v4_sources(s, client, store, hidx)  # kept against Balancer's pools too
    build_balancer_sources(s, client, store, hidx)
    summary = build_uniswap_v4_sources(s, client, store, hidx)
    # six pools of the study's tokens (XYZ's is not even fetched); four candidates without a hook
    assert (summary["pools_found"], summary["candidates"], summary["kept"]) == (6, 4, 2)
    assert summary["hooked_candidates_left_out"] == {"rsETH": 1}
    assert summary["assets_with_v4_pools"] == {"rsETH": 1, "wstETH": 1}
    pools = {candidate_id(r): r for r in store.read(store.file(*V4_POOLS_FILE)).to_pylist()}
    assert set(pools) == {f"{V4_RS}|{RSETH}|ETH", f"{V4_RS_EMPTY}|{RSETH}|ETH", f"{V4_CB}|{CBBTC}|ETH",
                          f"{V4_WST}|{WSTETH}|WETH"}
    assert not any(V4_RS_HOOKED in c or V4_USDC in c or V4_XYZ in c for c in pools)
    rs = pools[f"{V4_RS}|{RSETH}|ETH"]  # native ether: the reference ETH, priced as WETH
    assert (rs["currency0"], rs["currency1"], rs["ref"], rs["fee"], rs["tick_spacing"], rs["hooks"]) == \
        (ETH0, RSETH, NATIVE, 500, 10, ETH0)
    assert rs["kept"] and rs["liquidity_events"] == 6 and 0.05 < rs["max_share"] < 1
    # cbBTC lists WETH, not ETH: native ether stands for it; the pool is too small to keep
    cb = pools[f"{V4_CB}|{CBBTC}|ETH"]
    assert cb["ref"] == NATIVE and not cb["kept"] and 0 < cb["max_share"] < 0.05
    empty = pools[f"{V4_RS_EMPTY}|{RSETH}|ETH"]
    assert empty["liquidity_events"] == 0 and empty["max_share"] == 0 and not empty["kept"]
    wst = pools[f"{V4_WST}|{WSTETH}|WETH"]  # the WETH token itself; initialised at noon on 1 January
    assert wst["kept"] and (wst["ref"], wst["currency0"], wst["currency1"]) == (WETH, WSTETH, WETH)
    assert wst["deploy_block"] == wst["initialized_block"] > hidx.block_before(hidx.first_unix)
    # its share of wstETH's deepest pool, Curve's (30,000 wstETH and 50,000 ETH at 1.169)
    held0, held1 = float_amounts({(1000, 2000): 10**23}, v4_sqrt_price(V4_WST))
    assert wst["max_share"] == pytest.approx((held0 + held1 / 1.1695) / 1e18 / (30_000 + 50_000 / 1.169), rel=1e-6)
    events = store.read(store.file(*V4_LIQUIDITY_FILE)).to_pylist()
    assert {e["pool"] for e in events} == {V4_RS, V4_CB, V4_WST}  # the candidates' pools only
    assert [int(e["liquidity_delta"]) for e in events if e["pool"] == V4_RS][-1] == -(10**22)
    params = store.manifest(store.file(*V4_POOLS_FILE))["params"]
    assert params["contracts"] == {"pool_manager": V4_MANAGER, "state_view": V4_STATE_VIEW}
    assert params["venue_left_out"] is None and params["hooked_candidates_left_out"] == {"rsETH": 1}
    assert build_uniswap_v4_sources(s, client, store, hidx) == {"status": "skipped (complete)"}
    # an asset with hours declared without a market has every pool kept, whatever its share
    declared = dataclasses.replace(s, prices=dataclasses.replace(s.prices, no_market=(
        NoMarket("cbBTC", dt.datetime(2024, 1, 2, tzinfo=dt.UTC), dt.datetime(2024, 1, 3, tzinfo=dt.UTC), "test"),)))
    build_uniswap_v4_sources(declared, client, store, hidx, force=True)
    pools = {candidate_id(r): r for r in store.read(store.file(*V4_POOLS_FILE)).to_pylist()}
    cb = pools[f"{V4_CB}|{CBBTC}|ETH"]
    assert cb["kept"] and cb["max_share"] < 0.05 and not pools[f"{V4_RS_EMPTY}|{RSETH}|ETH"]["kept"]


def test_v4_prices_read_the_price_and_what_the_positions_hold(settings, store):
    s, client, hidx = sourced(settings, store)
    build_uniswap_v4_sources(s, client, store, hidx)
    out = build_uniswap_v4_month(s, client, store, hidx, "2024-01")
    rows = store.read(store.partition(R11_UNISWAP_V4, month="2024-01")).to_pylist()
    times = boundaries(hidx)
    noon = to_unix(utc(2024, 1, 1, 12))
    rs = [r for r in rows if r["source"] == V4_RS]
    wst = [r for r in rows if r["source"] == V4_WST]
    assert out["status"] == "built" and out["failed_rows"] == 0 and len(rows) == len(rs) + len(wst)
    assert len(rs) == len(times) and len(wst) == int((times > noon).sum())  # from its first hour
    first = rs[0]
    assert first["value"] == pytest.approx(1.037) and (first["fee"], first["ref_key"], first["venue"]) == \
        (500, "ETH", "uniswap_v4")
    assert first["raw"] == str(v4_sqrt_price(V4_RS)) and first["failed_reads"] is None
    # depths: the four ranges at the price, rsETH being token 1 and ether token 0
    for r in (first, rs[-1]):
        held0, held1 = float_amounts(ranges_at(client.v4_changes, V4_RS, r["block_number"]), v4_sqrt_price(V4_RS))
        assert r["depth_asset"] == pytest.approx(held1 / 1e18, rel=1e-9)
        assert r["depth_ref"] == pytest.approx(held0 / 1e18, rel=1e-9)
    assert rs[-1]["depth_asset"] < first["depth_asset"]  # half of the wide range taken out at 12:00 on 2 January
    assert wst[0]["value"] == pytest.approx(1.1695) and wst[0]["ref_key"] == "WETH" and wst[0]["fee"] == 100
    params = store.manifest(store.partition(R11_UNISWAP_V4, month="2024-01"))["params"]
    assert params["rows"] == len(rows) and params["failed_rows"] == 0
    assert build_uniswap_v4_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)"


def test_positions_that_do_not_add_up_are_caught(settings, store):
    s, client, hidx = sourced(settings, store)
    changes = [x for x in client.logs if x["topics"][0] == MODIFY_LIQUIDITY and x["topics"][1] == V4_RS]
    # a change of liquidity the endpoint left out, in range: the in-range liquidity differs, the search stops
    client.logs.remove(changes[0])
    with pytest.raises(SystemExit, match="do not add up"):
        build_uniswap_v4_sources(s, client, store, hidx)
    client.logs.append(changes[0])
    # the months read are kept, gap and all: only --force, which the message names, reads them again
    with pytest.raises(SystemExit, match=r"do not add up.*--force"):
        build_uniswap_v4_sources(s, client, store, hidx)
    # one out of range (above the price) leaves the in-range liquidity alone, but not the pool's ticks
    client.logs.remove(changes[2])
    with pytest.raises(SystemExit, match="do not match the ticks"):
        build_uniswap_v4_sources(s, client, store, hidx, force=True)
    client.logs.append(changes[2])
    build_uniswap_v4_sources(s, client, store, hidx, force=True)
    # the pool's own liquidity differs for three hours: those rows keep their price but lose their depths
    chain = client.chain
    real = client.contracts[(V4_STATE_VIEW, GET_LIQUIDITY)]
    odd = (to_unix(utc(2024, 1, 2, 6)), to_unix(utc(2024, 1, 2, 9)))

    def liquidity(args, block):
        out = real(args, block)
        if "0x" + args[:32].hex() == V4_RS and odd[0] <= chain.timestamp(block) < odd[1]:
            return encode(["uint128"], [int.from_bytes(out, "big") + 1])
        return out

    client.register(V4_STATE_VIEW, GET_LIQUIDITY, liquidity)
    out = build_uniswap_v4_month(s, client, store, hidx, "2024-01")
    rows = store.read(store.partition(R11_UNISWAP_V4, month="2024-01")).to_pylist()
    broken = [r for r in rows if r["failed_reads"]]
    assert out["failed_rows"] == 3 and len(broken) == 3
    assert all(r["failed_reads"] == "positions" and r["value"] == pytest.approx(1.037) and r["depth_asset"] is None
               for r in broken)


def test_a_v4_month_whose_pools_changed_is_updated_in_place(settings, store):
    s, client, hidx = sourced(settings, store)
    build_uniswap_v4_sources(s, client, store, hidx)
    build_uniswap_v4_month(s, client, store, hidx, "2024-01")
    # cbBTC's pool gets far more liquidity before the window: deep enough to keep
    cb = tick_at(v4_sqrt_price(V4_CB)) // 60 * 60
    block = client.chain.first + 60
    client.v4_changes.append((V4_CB, block, cb - 600, cb + 600, 10**18))
    client.logs.append(raw_log(block, 0, V4_MANAGER, [MODIFY_LIQUIDITY, V4_CB, "0x" + word("0x" + "b7" * 20)],
                               "0x" + encode(["int24", "int24", "int256", "bytes32"],
                                             [cb - 600, cb + 600, 10**18, b"\x00" * 32]).hex()))
    # the events of blocks already searched changed (the last search missed one): only --force reads them again
    with pytest.raises(SystemExit, match="do not add up"):
        build_uniswap_v4_sources(s, client, store, hidx, dry_run=True)  # the stored events no longer fit the pool
    dry = build_uniswap_v4_sources(s, client, store, hidx, dry_run=True, force=True)
    assert len(dry["would_add"]) == 1 and V4_CB in dry["would_add"][0] and dry["months_read_in_full"] == 0
    build_uniswap_v4_sources(s, client, store, hidx, force=True)
    read = []
    real = client._dispatch

    def spy(target, data, block):
        if target.lower() == V4_STATE_VIEW:
            read.append("0x" + data[4:36].hex())
        return real(target, data, block)

    client._dispatch = spy
    out = build_uniswap_v4_month(s, client, store, hidx, "2024-01")
    assert out["status"] == "updated (1 pools read, 0 removed)"
    assert read and set(read) == {V4_CB}  # the added pool's reads alone
    rows = store.read(store.partition(R11_UNISWAP_V4, month="2024-01")).to_pylist()
    assert {r["source"] for r in rows} == {V4_RS, V4_WST, V4_CB}
    assert build_uniswap_v4_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)"


def test_a_window_before_uniswap_v4_has_no_v4_pools(settings, store):
    s, client, hidx = priced_world(settings, store)
    for contract in (V4_MANAGER, V4_STATE_VIEW):
        client.code_from[contract] = client.chain.head + 1  # deployed after the index ends
    summary = build_uniswap_v4_sources(s, client, store, hidx, force=True)
    assert summary["candidates"] == 0 and "no code" in summary["venue_left_out"]
    out = build_uniswap_v4_month(s, client, store, hidx, "2024-01")
    assert out["status"] == "built" and out["rows"] == 0
    assert qa.qa_prices(s, store, hidx)


def test_v4_pools_take_part_in_the_dollar_prices(settings, store):
    s, _client, hidx = priced_world(settings, store)
    usd = UsdPrices(s, store, boundaries(hidx))
    price, method = usd.usd("rsETH")
    cands, chosen, quote = usd.dex_detail("rsETH")
    v4 = [c["source"] for c in cands].index(V4_RS)
    assert cands[v4]["ref"] == "ETH" and np.nanmax(quote[v4]) == pytest.approx(1.037 * ETH)
    assert all(m == "dex" for m in method) and price[0] == pytest.approx(1.035 * ETH)  # Balancer's pool is deeper
    assert v4 not in set(chosen.tolist())
    largest = usd.largest_pool_usd("rsETH")
    assert largest[0] == pytest.approx((8_000 * 1.035 + 9_000) * ETH)  # Balancer's composable pool
    assert not usd.unassessed("rsETH").any()
    report_ok = qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    checks = {c["check"]: c for c in report["checks"]}
    assert report_ok and checks["R11's Uniswap v4 table has every month"]["pass"]


def test_a_pool_charging_more_than_one_percent_sets_no_price(settings, store):
    """With the other rsETH pools set aside, the v4 pool (0.05%) sets rsETH's price; were it to charge 40%, it
    would set none and would not count as a pool holding both tokens, so the hours could be confirmed without a
    market."""
    s, _client, hidx = priced_world(settings, store)

    def prices(fee=None):
        usd = UsdPrices(s, store, boundaries(hidx))
        for c in usd._pools["rsETH"]:
            if c["source"] != V4_RS:
                c["price"][:] = np.nan
            elif fee is not None:
                c["fee"][:] = fee
        price, _method = usd.usd("rsETH")
        return usd, price

    usd, price = prices()
    cands, chosen, _quote = usd.dex_detail("rsETH")
    v4 = [c["source"] for c in cands].index(V4_RS)
    assert set(chosen.tolist()) == {v4} and price[0] == pytest.approx(1.037 * ETH)
    assert np.all(cands[v4]["fee"] == 500) and not np.isnan(usd.largest_pool_usd("rsETH")).all()
    usd, price = prices(fee=400_000)
    _cands, chosen, quote = usd.dex_detail("rsETH")
    assert np.isnan(price).all() and set(chosen.tolist()) == {-1} and np.isnan(quote).all()
    assert np.isnan(usd.largest_pool_usd("rsETH")).all() and not usd.unassessed("rsETH").any()


def test_hours_declared_without_a_market_are_confirmed_only_where_every_pool_was_judged(settings, store):
    """cbBTC's Uniswap v3 pool goes dead at 18:00 on 1 January and the coverage check fails. Declared without a market,
    the hours are not confirmed while a pool found for cbBTC (a small v4 pool against ether) is not kept. Searched
    again, every pool of cbBTC is kept, and the v4 pool, unread until then, sets cbBTC's price after 18:00. With its
    liquidity taken out at 17:00, the hours after 18:00 are confirmed; when the dead pool's reads fail in three of
    them, those three are not."""
    s, client, hidx = priced_world(settings, store)
    slot0 = ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"]
    chain = client.chain
    dead_from = to_unix(utc(2024, 1, 1, 18))
    broken = (to_unix(utc(2024, 1, 2, 6)), to_unix(utc(2024, 1, 2, 9)))

    def uni_cb(fail: bool):
        def answer(args, block):
            t = chain.timestamp(block)
            if fail and broken[0] <= t < broken[1]:
                raise RuntimeError("no answer")
            return encode(slot0, [MIN_SQRT_RATIO + 1 if t >= dead_from else sqrt_x96(1 / 0.999), 0, 0, 1, 1, 0, True])
        return answer

    client.register(UNI_CB, selector("slot0()"), uni_cb(False))
    build_onchain_month(s, client, store, hidx, "2024-01", force=True)
    write_oracle(store, hidx, {WSTETH: (ETH * 1.15, 1_000_000), RSETH: (ETH * 1.04, 10_000), WETH: (ETH, 5_000_000),
                               PT: (0.95, 100_000_000), CBBTC: (42_000.0, 1_000)})

    def run(settings_):
        ok = qa.qa_prices(settings_, store, hidx)
        report = json.loads((settings_.reports_dir / "qa" / "chunk5_prices.json").read_text())
        coverage = next(c for c in report["checks"] if c["check"].startswith("those assets have a market price"))
        declared = next(c for c in report["checks"] if c["check"].startswith("hours declared without a market"))
        key = next(k for k in report["tables"] if k.startswith("Hours declared without a market"))
        spans = next(v for k, v in report["tables"].items() if k.startswith("Material hours without a market price"))
        run.spans = [r for r in spans if r["asset"] == "cbBTC"]
        return ok, coverage, declared, report["tables"][key]

    def search_and_read(settings_):
        build_price_sources(settings_, client, store, hidx, force=True)
        build_onchain_month(settings_, client, store, hidx, "2024-01")
        build_balancer_sources(settings_, client, store, hidx, force=True)
        build_balancer_month(settings_, client, store, hidx, "2024-01")
        build_uniswap_v4_sources(settings_, client, store, hidx, force=True)
        build_uniswap_v4_month(settings_, client, store, hidx, "2024-01")

    ok, coverage, check, rows = run(s)
    assert not ok and not coverage["pass"] and coverage["detail"].startswith("cbBTC (")
    assert check["pass"] and check["detail"] == "none declared" and not rows
    times = boundaries(hidx)
    (span,) = run.spans  # the evidence for a declaration: one span, no pool holding both tokens in it
    assert (span["hours"], span["largest_pool_usd"], span["hours_a_pool_was_not_judged"]) == \
        (int((times > dead_from).sum()), "none", 0)
    unpriced = int(((times > dead_from) & (times < to_unix(utc(2024, 1, 3)))).sum())  # within the span
    declared = dataclasses.replace(s, prices=dataclasses.replace(s.prices, no_market=(
        NoMarket("cbBTC", dt.datetime(2024, 1, 1, tzinfo=dt.UTC), dt.datetime(2024, 1, 3, tzinfo=dt.UTC),
                 "its only pool went dead"),)))
    # declared, but the v4 pool found for cbBTC is not kept, so not read: nothing can be confirmed
    ok, coverage, check, rows = run(declared)
    assert not ok and not check["pass"] and "1 of the pools found for it are not kept" in check["detail"]
    assert rows[0]["confirmed_without_market"] == 0 and rows[0]["not_confirmed"] == unpriced
    # searched again with the declaration: every pool of cbBTC is kept, and the v4 pool prices it after 18:00
    search_and_read(declared)
    assert next(r for r in store.read(store.file(*V4_POOLS_FILE)).to_pylist() if r["pool"] == V4_CB)["kept"]
    ok, coverage, check, rows = run(declared)
    assert ok and rows[0]["priced"] == rows[0]["material_hours"] and rows[0]["confirmed_without_market"] == 0
    # the v4 pool's liquidity taken out at 17:00: the hours after 18:00 have no market, and are confirmed
    at = next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= to_unix(utc(2024, 1, 1, 17)))
    (lo, hi, liquidity), = [(lo, hi, d) for p, _b, lo, hi, d in client.v4_changes if p == V4_CB]
    client.v4_changes.append((V4_CB, at, lo, hi, -liquidity))
    client.logs.append(raw_log(at, 0, V4_MANAGER, [MODIFY_LIQUIDITY, V4_CB, "0x" + word("0x" + "b7" * 20)],
                               "0x" + encode(["int24", "int24", "int256", "bytes32"],
                                             [lo, hi, -liquidity, b"\x00" * 32]).hex()))
    build_uniswap_v4_sources(declared, client, store, hidx, force=True)
    assert build_uniswap_v4_month(declared, client, store, hidx, "2024-01")["status"] == "built"  # events changed
    ok, coverage, check, rows = run(declared)
    assert ok and coverage["pass"] and check["pass"] and check["detail"].startswith(f"{unpriced} material hours")
    (row,) = rows
    assert (row["asset"], row["from"], row["to"], row["confirmed_without_market"], row["not_confirmed"]) == \
        ("cbBTC", "2024-01-01", "2024-01-02", unpriced, 0)
    assert row["priced"] + unpriced == row["material_hours"] and row["largest_pool_usd"] == "none holding both tokens"
    assert row["hooked_v4_pools_not_read"] == 0
    # left over: the boundary at midnight after the span's last day
    assert [(r["from"][:13], r["hours"]) for r in run.spans] == [("2024-01-03T00", 1)]
    # the dead pool's reads fail for three of those hours: they cannot be confirmed (the coverage check forgives them)
    client.register(UNI_CB, selector("slot0()"), uni_cb(True))
    build_onchain_month(s, client, store, hidx, "2024-01", force=True)
    ok, coverage, check, rows = run(declared)
    assert not ok and coverage["pass"] and not check["pass"] and check["detail"].startswith("cbBTC (3 hours")
    assert "3 with a pool not judged" in check["detail"]
    assert rows[0]["not_confirmed"] == 3 and rows[0]["confirmed_without_market"] == unpriced - 3
    # and a kept pool with no rows (its month not read again) leaves its hours unconfirmed too
    store.partition(R11_UNISWAP_V4, month="2024-01").unlink()
    ok, coverage, check, rows = run(declared)
    assert not check["pass"] and "with a kept pool not read" in check["detail"] and rows[0]["confirmed_without_market"] == 0


def test_the_config_names_its_v4_contracts_and_checks_no_market_spans(settings):
    p = settings.prices
    assert (p.uniswap_v4.pool_manager, p.uniswap_v4.state_view) == (V4_MANAGER, V4_STATE_VIEW)
    (ez,) = [n for n in p.no_market if n.asset == "ezETH"]
    assert ez.start == dt.datetime(2025, 11, 3, tzinfo=dt.UTC) and ez.end == dt.datetime(2026, 8, 23, tzinfo=dt.UTC)
    assert "Balancer v2 exploit" in ez.reason and "\n" not in ez.reason
    # rsETH: five spans sharing one reason (a YAML anchor), each whole days with `to` included
    rs = [n for n in p.no_market if n.asset == "rsETH"]
    days = [(n.start.date().isoformat(), (n.end - dt.timedelta(days=1)).date().isoformat()) for n in rs]
    assert days == [("2026-06-28", "2026-06-29"), ("2026-08-12", "2026-08-12"), ("2026-08-20", "2026-08-20"),
                    ("2026-08-31", "2026-09-14"), ("2026-09-23", "2026-09-23")]
    assert len({n.reason for n in rs}) == 1 and "rsETH/ETH" in rs[0].reason
    raw = {"start": "2023-09-01", "dex": {"uniswap_v3_factory": "0x" + "11" * 20},
           "assets": {"X": {"address": "0x" + "22" * 20, "class": "stable", "refs": []}}}
    assert _load_prices(raw).no_market == ()
    for bad, message in (({"Y": [{"from": "2024-01-01", "to": "2024-01-02", "reason": "r"}]}, "not an asset"),
                         ({"X": [{"from": "2024-01-02", "to": "2024-01-01", "reason": "r"}]}, "ends before"),
                         ({"X": [{"from": "2024-01-01", "to": "2024-01-02"}]}, "gives no reason")):
        with pytest.raises(SystemExit, match=message):
            _load_prices({**raw, "no_market": bad})
    with pytest.raises(SystemExit, match="lacks state_view"):
        _load_prices({**raw, "dex": {**raw["dex"], "uniswap_v4": {"pool_manager": V4_MANAGER}}})


def test_amounts_far_from_tick_zero_are_whole_units_on_both_sides():
    """A range centred on the price, far from tick 0 (a 6-decimal token against an 18-decimal one, 10^-12 raw):
    whole units of each token, as the formulas give them, and one price's worth on each side."""
    tick = -276_324
    ranges = {(tick - 600, tick + 600): 10**20}
    at = sqrt_price_at_tick(tick)
    held0, held1 = position_amounts(ranges, at)
    f0, f1 = float_amounts(ranges, at)
    assert isinstance(held0, int) and isinstance(held1, int)
    assert held0 == pytest.approx(f0, rel=1e-7) and held1 == pytest.approx(f1, rel=1e-7)
    assert math.isclose(held1 / held0, (at / 2**96) ** 2, rel_tol=1e-6)


def test_a_new_search_reuses_the_pools_and_events_when_only_the_pools_kept_elsewhere_changed(settings, store):
    s, client, hidx = sourced(settings, store)
    first = build_uniswap_v4_sources(s, client, store, hidx)
    pools_before = store.read(store.file(*V4_POOLS_FILE)).to_pylist()
    # Balancer's search is redone with the same results but a different file (as after an edit of prices.yaml)
    balancer_file = store.file("registry", "balancer_pools.parquet")
    table, man = store.read(balancer_file), store.manifest(balancer_file)
    store.write(table.slice(0, table.num_rows - 1), balancer_file, name=man["table"], params=man["params"])
    calls = client.get_logs_calls
    again = build_uniswap_v4_sources(s, client, store, hidx)
    assert again["search_reused"] and not first["search_reused"]
    assert client.get_logs_calls == calls  # no event read again
    assert store.read(store.file(*V4_POOLS_FILE)).to_pylist() == pools_before
    params = store.manifest(store.file(*V4_POOLS_FILE))["params"]
    assert params["search_reused_from"] and params["balancer_pools_sha256"] == store.manifest(balancer_file)["sha256"]
    assert build_uniswap_v4_sources(s, client, store, hidx) == {"status": "skipped (complete)"}
    # Balancer's pools found with another prices.yaml: the search refuses to compare against them
    man = store.manifest(balancer_file)
    man["params"]["config_sha256"] = "another prices.yaml"
    store.manifest_path(balancer_file).write_text(json.dumps(man))
    with pytest.raises(SystemExit, match="run `ch1runs balancer-sources`"):
        build_uniswap_v4_sources(s, client, store, hidx, force=True)


def test_a_search_stopped_part_way_carries_on_where_it_stopped(settings, store):
    """The events are read a month at a time and each month is kept: a run stopped by the endpoint's allowance
    reads only what it had not read, and ends where an uninterrupted run would."""
    s, client, hidx = sourced(settings, store)
    index_first = hidx.block_before(hidx.first_unix) + 1  # the pools were created before the index: one piece
    real, seen = client.get_logs, []

    def endpoint(addresses, from_block, to_block, topics=None):
        seen.append((topics[0] if topics else None, from_block))
        if cap[0] and from_block >= index_first:
            raise AllowanceExhausted("HTTP 402: You have reached your daily credit limit.", code=402)
        return real(addresses, from_block, to_block, topics)

    cap = [True]
    client.get_logs = endpoint
    with pytest.raises(AllowanceExhausted):
        build_uniswap_v4_sources(s, client, store, hidx)
    kept = {p.parent.parent.name + "/" + p.parent.name for p in store.files(V4_LOGS)}
    assert kept == {"kind=initialize/month=before-index"} and not store.file(*V4_POOLS_FILE).exists()
    cap[0], seen[:] = False, []
    summary = build_uniswap_v4_sources(s, client, store, hidx)
    assert (summary["pools_found"], summary["candidates"], summary["kept"]) == (6, 4, 2)
    assert not [b for t, b in seen if t == INITIALIZE and b < index_first]  # that month was not read again
    assert {p.parent.parent.name for p in store.files(V4_LOGS)} == {"kind=initialize", "kind=modify_liquidity"}
