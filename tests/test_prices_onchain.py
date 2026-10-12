"""Chunk 5, on-chain prices (R11) and the price checks, on a fake chain with Uniswap v3 and Curve pools, rate
getters, Aave's adapter, a Pendle market and a Chainlink feed (all at their real addresses), plus exchange
minutes written straight into R10."""

import dataclasses
import datetime as dt
import json
import math

import numpy as np
import pyarrow as pa
import pytest
from eth_abi import decode as abi_decode
from eth_abi import encode

from ch1runs import qa
from ch1runs.abi import selector
from ch1runs.multicall import Call, Result
from ch1runs.prices_cex import R10
from ch1runs.prices_cex import _table as r10_table
from ch1runs.prices_onchain import (
    ANSWER_UPDATED,
    ASSETS_FILE,
    NATIVE,
    PENDLE_FILE,
    POOLS_FILE,
    R11,
    R11_CHAINLINK,
    REVERT_RECHECK_BLOCKS,
    TRANSFER_TOPIC,
    build_chainlink_month,
    build_onchain_month,
    build_price_sources,
    candidate_id,
    deploy_blocks,
    pool_values,
    pt_price,
    settle_dropped,
    two_sided_value,
    uniswap_price,
)
from ch1runs.prices_usd import UsdPrices, carry_forward
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, Revert, raw_log, utc, word

WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
WBTC = "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599"
USDE = "0x4c9edd5852cd905f086c759e8383e09bff1e68b3"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
USDT = "0xdac17f958d2ee523a2206206994597c13d831ec7"
LUSD = "0x5f98805a4e8be255a32880fdec7f6728c6568ba0"
WSTETH = "0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0"
RSETH = "0xa1290d69c65a6fe4df752f95823fae25cb99e5a7"
CBBTC = "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf"
PT = "0x9f56094c450763769ba0ea9fe2876070c0fd5f77"  # PT-sUSDE-25SEP2025
FACTORY = "0x1f98431c8ad98523631ae4a59f267346ea31f984"
METAREG = "0xf98b45fa17de75fb1ad0e7afd971b0ca00e379fc"
AAVE_ORACLE = "0x54586be62e3c3580375ae3723c145253060ca0c2"
ETH_USD = "0x5f4ec3df9cbd43714fe2740f5e3616155c5b8419"
UNI_WST, UNI_WST_DUST, CURVE_WST, UNI_CB, UNI_STABLE, CURVE_META, UNI_FLIP = ("0x" + x * 20 for x in
                                                                              ("a1", "a2", "a3", "a4", "a5", "a6", "a7"))
MIN_SQRT_RATIO = 4295128739  # Uniswap v3's lowest price
ADAPTER, SY, YT, MARKET, ROUTER, LP = ("0x" + x * 20 for x in ("b1", "b2", "b3", "b4", "b5", "b6"))
AGG1, AGG2 = "0x" + "c1" * 20, "0x" + "c2" * 20
EXPIRY = to_unix(utc(2024, 9, 25))
LN_RATE = 10 * 10**16  # ln(1 + implied rate) = 0.10
ZERO = "0x" + "00" * 20
# token balances held by the pools, in token units ("ETH" is native ether)
BALANCES = {(WETH, UNI_WST): 20_000, (WSTETH, UNI_WST): 15_000, (WETH, UNI_WST_DUST): 10, (WSTETH, UNI_WST_DUST): 5,
            ("ETH", CURVE_WST): 50_000, (WSTETH, CURVE_WST): 30_000, (WBTC, UNI_CB): 300, (CBBTC, UNI_CB): 250,
            (USDC, UNI_STABLE): 40_000_000, (USDT, UNI_STABLE): 35_000_000, (LUSD, CURVE_META): 5_000_000}
DECIMALS = {WSTETH: 18, RSETH: 18, CBBTC: 8, WETH: 18, WBTC: 8, PT: 18, USDC: 6, USDT: 6, LUSD: 18, "ETH": 18}


def sqrt_x96(price_raw: float) -> int:
    return int(math.sqrt(price_raw) * 2**96)


def _arg(args: bytes, i: int) -> str:
    return "0x" + args[32 * i + 12 : 32 * (i + 1)].hex()


def make_world(settings, store, price_start: dt.date = dt.date(2024, 1, 1), flip: bool = False):
    """Two days in January 2024: wstETH on a Uniswap v3 pool (and a dust one) and a Curve pool against native
    ether; cbBTC against WBTC; one USDC/USDT pool that quotes each against the other; a LUSD metapool that
    quotes LUSD against the base pool's USDC and USDT; rsETH's rate from Aave's adapter; a Pendle market for
    one PT; and the ETH / USD feed. With `flip`, a third wstETH/WETH pool, the deepest when the sources are
    sampled, that sits at Uniswap's lowest price with one side empty from 09:00 to 19:00 on 1 January and
    holds about $4,000 from 19:00 to midnight."""
    prices = dataclasses.replace(settings.prices, start=price_start,
                                 chainlink=tuple(f for f in settings.prices.chainlink if f.key == "eth_usd"))
    s = dataclasses.replace(settings, markets={}, comets={}, history_start=dt.date(2024, 1, 1),
                            comet_history_start=None, state_start=dt.date(2024, 1, 1),
                            extraction_end=dt.date(2024, 1, 2), prices=prices)
    client = FakeClient(FakeChain(utc(2023, 12, 31), days=4))
    chain, reg = client.chain, client.register
    born = chain.first + 10
    for a in (UNI_WST, UNI_WST_DUST, CURVE_WST, UNI_CB, UNI_STABLE, CURVE_META, UNI_FLIP, WSTETH, PT, MARKET, SY):
        client.code_from[a] = born
    # registries: the lending markets that name these assets
    listed = [WSTETH, RSETH, CBBTC, PT, WETH, USDC, USDT, LUSD]
    symbols = ["wstETH", "rsETH", "cbBTC", "PT-sUSDE-25SEP2025", "WETH", "USDC", "USDT", "LUSD"]
    store.write(pa.table({"market": ["aave_core"] * len(listed), "reserve": listed, "symbol": symbols,
                          "decimals": pa.array([DECIMALS[a] for a in listed], pa.int32())}),
                store.file("registry", "reserves.parquet"), name="reserves")

    def ret(types, values):
        return lambda a, b: encode(types, values)

    def flip_state(block: int) -> str:
        hour = (chain.timestamp(block) - to_unix(utc(2024, 1, 1))) // 3600
        return "dead" if 9 <= hour < 19 else "small" if 19 <= hour < 24 else "deep"

    flip_balances = {"deep": {WSTETH: 100_000, WETH: 100_000}, "dead": {WSTETH: 100_000, WETH: 0.0001},
                     "small": {WSTETH: 1, WETH: 1}}

    def balance(token: str, holder: str, block: int) -> int:
        amount = flip_balances[flip_state(block)].get(token, 0) if flip and holder == UNI_FLIP else \
            BALANCES.get((token, holder), 0)
        return int(amount * 10**DECIMALS[token])

    for token, sym in ((WSTETH, "wstETH"), (RSETH, "rsETH"), (CBBTC, "cbBTC"), (WETH, "WETH"), (WBTC, "WBTC"),
                       (PT, "PT-sUSDE-25SEP2025"), (USDC, "USDC"), (USDT, "USDT"), (LUSD, "LUSD")):
        reg(token, selector("symbol()"), ret(["string"], [sym]))
        reg(token, selector("decimals()"), ret(["uint8"], [DECIMALS[token]]))
        reg(token, selector("balanceOf(address)"),
            lambda a, b, token=token: encode(["uint256"], [balance(token, _arg(a, 0), b)]))
    reg(s.rpc.multicall.address, selector("getEthBalance(address)"),
        lambda a, b: encode(["uint256"], [BALANCES.get(("ETH", _arg(a, 0)), 0) * 10**18]))
    pools = {(WSTETH, WETH, 100): UNI_WST, (WSTETH, WETH, 500): UNI_WST_DUST, (CBBTC, WBTC, 500): UNI_CB,
             (USDC, USDT, 100): UNI_STABLE}
    if flip:
        pools[(WSTETH, WETH, 3000)] = UNI_FLIP

    def get_pool(args, block):  # the factory answers for either order of the two tokens
        a, b, fee = _arg(args, 0), _arg(args, 1), int.from_bytes(args[64:96], "big")
        return encode(["address"], [pools.get((a, b, fee)) or pools.get((b, a, fee)) or ZERO])

    reg(FACTORY, selector("getPool(address,address,uint24)"), get_pool)
    slot0 = ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"]
    reg(UNI_WST, selector("slot0()"), ret(slot0, [sqrt_x96(1.17), 0, 0, 1, 1, 0, True]))
    reg(UNI_WST_DUST, selector("slot0()"), ret(slot0, [sqrt_x96(1.30), 0, 0, 1, 1, 0, True]))
    reg(UNI_CB, selector("slot0()"), ret(slot0, [sqrt_x96(1 / 0.999), 0, 0, 1, 1, 0, True]))  # WBTC is token0
    reg(UNI_STABLE, selector("slot0()"), ret(slot0, [sqrt_x96(0.9998), 0, 0, 1, 1, 0, True]))  # USDC is token0
    reg(UNI_FLIP, selector("slot0()"), lambda a, b: encode(slot0, [
        MIN_SQRT_RATIO + 1 if flip_state(b) == "dead" else sqrt_x96(1.168), 0, 0, 1, 1, 0, True]))

    curve = {(WSTETH, NATIVE): (CURVE_WST, (0, 1, False)), (LUSD, USDC): (CURVE_META, (0, 2, True)),
             (LUSD, USDT): (CURVE_META, (0, 3, True))}

    def find_pools(args, block):
        hit = curve.get((_arg(args, 0), _arg(args, 1)))
        return encode(["address[]"], [[hit[0]] if hit else []])

    def coin_indices(args, block):
        hit = curve.get((_arg(args, 1), _arg(args, 2)))
        return encode(["int128", "int128", "bool"], list(hit[1]))

    reg(METAREG, selector("find_pools_for_coins(address,address)"), find_pools)
    reg(METAREG, selector("get_coin_indices(address,address,address)"), coin_indices)
    reg(CURVE_WST, selector("get_dy(int128,int128,uint256)"),
        lambda a, b: encode(["uint256"], [int.from_bytes(a[64:96], "big") * 1169 // 1000]))
    reg(CURVE_META, selector("get_dy_underlying(int128,int128,uint256)"),  # LUSD (18) into USDC or USDT (6)
        lambda a, b: encode(["uint256"], [int.from_bytes(a[64:96], "big") * 997 // 1000 // 10**12]))
    reg(WSTETH, selector("stEthPerToken()"), ret(["uint256"], [1_150_000_000_000_000_000]))
    reg(AAVE_ORACLE, selector("getSourceOfAsset(address)"),
        lambda a, b: encode(["address"], [ADAPTER if _arg(a, 0) == RSETH else ZERO]))
    reg(ADAPTER, selector("getRatio()"), ret(["int256"], [1_040_000_000_000_000_000]))
    reg(ADAPTER, selector("RATIO_DECIMALS()"), ret(["uint8"], [18]))
    # Pendle: the PT, its SY and the market, which receives PT when liquidity is first added
    reg(PT, selector("SY()"), ret(["address"], [SY]))
    reg(PT, selector("expiry()"), ret(["uint256"], [EXPIRY]))
    reg(SY, selector("assetInfo()"), ret(["uint8", "address", "uint8"], [0, USDE, 18]))
    reg(MARKET, selector("readTokens()"), ret(["address", "address", "address"], [SY, PT, YT]))
    reg(MARKET, selector("_storage()"), ret(["int128", "int128", "uint96", "uint16", "uint16", "uint16"],
                                            [10**24, 10**24, LN_RATE, 0, 1, 1]))
    reg(ROUTER, selector("readTokens()"), lambda a, b: (_ for _ in ()).throw(RuntimeError("no such function")))

    def t(addr):
        return "0x" + word(addr)

    client.logs += [raw_log(born + 3, 0, PT, [TRANSFER_TOPIC, t(ZERO), t(LP)], "0x" + word(10**21)),
                    raw_log(born + 5, 0, PT, [TRANSFER_TOPIC, t(LP), t(ROUTER)], "0x" + word(10**20)),
                    raw_log(born + 6, 0, PT, [TRANSFER_TOPIC, t(ROUTER), t(MARKET)], "0x" + word(10**20))]
    # Chainlink ETH / USD: two phases; answers from the second aggregator
    reg(ETH_USD, selector("description()"), ret(["string"], ["ETH / USD"]))
    reg(ETH_USD, selector("decimals()"), ret(["uint8"], [8]))
    reg(ETH_USD, selector("phaseId()"), ret(["uint16"], [2]))
    reg(ETH_USD, selector("phaseAggregators(uint16)"),
        lambda a, b: encode(["address"], [AGG1 if int.from_bytes(a[:32], "big") == 1 else AGG2]))
    for code in (ETH_USD, FACTORY, METAREG, AAVE_ORACLE):
        client.code_from[code] = chain.first
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    for k, boundary in enumerate(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1)):
        b = hidx.block_before(boundary) - 3
        client.logs.append(raw_log(b, 1, AGG2, [ANSWER_UPDATED, "0x" + word(2000 * 10**8 + k), "0x" + word(1000 + k)],
                                   "0x" + word(chain.timestamp(b))))
    return s, client, hidx


def test_price_sources_pools_rates_pendle_and_chainlink(settings, store):
    s, client, hidx = make_world(settings, store)
    summary = build_price_sources(s, client, store, hidx)
    assert summary["pendle_markets"] == 1 and summary["chainlink_aggregators"] == 2
    pools = {candidate_id(r): r for r in store.read(store.file(*POOLS_FILE)).to_pylist()}
    # one shared pool is two candidates (USDC against USDT, USDT against USDC); the metapool two more
    assert set(pools) == {f"{UNI_WST}|{WSTETH}|WETH", f"{UNI_WST_DUST}|{WSTETH}|WETH", f"{CURVE_WST}|{WSTETH}|ETH",
                          f"{UNI_CB}|{CBBTC}|WBTC", f"{UNI_STABLE}|{USDC}|USDT", f"{UNI_STABLE}|{USDT}|USDC",
                          f"{CURVE_META}|{LUSD}|USDC", f"{CURVE_META}|{LUSD}|USDT"}
    assert summary["pools_kept"] == 7 and summary["pool_candidates"] == 8
    dust = pools[f"{UNI_WST_DUST}|{WSTETH}|WETH"]
    assert not dust["kept"] and dust["max_share"] < 0.001  # 5 wstETH and 10 WETH against 72,772 wstETH of value
    curve_wst = pools[f"{CURVE_WST}|{WSTETH}|ETH"]
    assert curve_wst["ref"] == NATIVE and curve_wst["dy_call"] == "get_dy(int128,int128,uint256)"
    assert curve_wst["quote_amount"] == str(10**17)
    meta = pools[f"{CURVE_META}|{LUSD}|USDT"]
    assert meta["underlying"] and (meta["i"], meta["j"]) == (0, 3)
    assert meta["dy_call"] == "get_dy_underlying(int128,int128,uint256)"
    pendle = store.read(store.file(*PENDLE_FILE)).to_pylist()[0]
    assert (pendle["market"], pendle["asset_key"], pendle["expiry"]) == (MARKET, "USDe", EXPIRY)
    assets = {r["key"]: r for r in store.read(store.file(*ASSETS_FILE)).to_pylist()}
    assert assets["PT-sUSDE-25SEP2025"]["class"] == "pt" and assets["rsETH"]["rate_mode"] == "aave_adapter"
    # deployed before the window: dated from its first block (the day before the first price hour, or the index's)
    assert assets["wstETH"]["deploy_block"] == hidx.block_before(hidx.first_unix)
    assert build_price_sources(s, client, store, hidx) == {"status": "skipped (complete)"}
    # A Chainlink proxy that is not the configured feed stops the search.
    client.register(ETH_USD, selector("description()"), lambda a, b: encode(["string"], ["BTC / USD"]))
    with pytest.raises(SystemExit, match="describes itself"):
        build_price_sources(s, client, store, hidx, force=True)


def test_onchain_prices_and_chainlink_answers(settings, store):
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    assert build_onchain_month(s, client, store, hidx, "2024-01")["status"] == "built"
    rows = store.read(store.partition(R11, month="2024-01")).to_pylist()
    n = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1))
    assert not any(r["failed_reads"] for r in rows)
    pool_rows = [r for r in rows if r["kind"] == "pool" and r["asset_key"] == "wstETH"]
    assert len(pool_rows) == 2 * n and "chosen" not in rows[0] and "value_asset" not in rows[0]  # reads only
    curve_row = next(r for r in pool_rows if r["source"] == CURVE_WST)
    assert curve_row["value"] == pytest.approx(1.169)
    assert (curve_row["depth_asset"], curve_row["depth_ref"]) == pytest.approx((30_000, 50_000))
    uni = next(r for r in pool_rows if r["source"] == UNI_WST)
    assert uni["value"] == pytest.approx(1.17) and (uni["depth_asset"], uni["depth_ref"]) == (15_000, 20_000)
    cb = next(r for r in rows if r["asset_key"] == "cbBTC")
    assert cb["value"] == pytest.approx(0.999) and cb["ref_key"] == "WBTC"
    # the shared pool prices each token against the other
    usdc = next(r for r in rows if r["asset_key"] == "USDC")
    usdt = next(r for r in rows if r["asset_key"] == "USDT")
    assert usdc["value"] == pytest.approx(0.9998) and usdt["value"] == pytest.approx(1 / 0.9998)
    assert usdc["source"] == usdt["source"] == UNI_STABLE and usdt["depth_asset"] == 35_000_000
    # the metapool: no reference balance (it holds the base pool's LP token)
    lusd = [r for r in rows if r["asset_key"] == "LUSD" and int(r["snapshot_utc"].timestamp()) == hidx.first_unix]
    assert {r["ref_key"] for r in lusd} == {"USDC", "USDT"}
    assert all(r["value"] == pytest.approx(0.997) and r["depth_ref"] is None for r in lusd)
    rates = {r["asset_key"]: r for r in rows if r["kind"] == "rate"}
    assert rates["wstETH"]["value"] == pytest.approx(1.15) and rates["wstETH"]["venue"] == "token"
    assert rates["rsETH"]["value"] == pytest.approx(1.04) and rates["rsETH"]["source"] == ADAPTER
    pt = next(r for r in rows if r["kind"] == "pt")
    t0 = int(pt["snapshot_utc"].timestamp())
    assert pt["value"] == pytest.approx(math.exp(-0.10 * (EXPIRY - t0) / (365 * 86400))) and pt["ref_key"] == "USDe"
    assert pt_price(LN_RATE, EXPIRY, EXPIRY + 1) == 1.0
    assert build_onchain_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)"

    # one answer just before each boundary; the first falls before the index's first block
    assert build_chainlink_month(s, client, store, hidx, "eth_usd", "2024-01")["answers"] == n - 1
    answers = store.read(store.partition(R11_CHAINLINK, feed="eth_usd", month="2024-01")).to_pylist()
    assert answers[0]["answer_value"] == pytest.approx(2000.0) and answers[0]["aggregator"] == AGG2
    assert answers[0]["round_id"] == "1001" and answers[0]["hour_utc"].hour == 0


def test_a_pool_sets_the_price_only_while_it_holds_both_tokens_and_ranks_on_the_day_before(settings, store):
    """The deepest wstETH pool sits at Uniswap's lowest price with its WETH gone from 09:00 to 19:00 on 1 January,
    then holds $4,000 until midnight: the Curve pool sets the price then, and on 2 January too while the day
    before is what ranks the pools."""
    s, _client, hidx = priced_world(settings, store, flip=True)
    times = np.array(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1), dtype=np.int64)
    usd = UsdPrices(s, store, times)
    price, method = usd.usd("wstETH")
    cands, chosen, _quote = usd.dex_detail("wstETH")
    source = [cands[i]["source"] if i >= 0 else None for i in chosen]
    eth = 2001.0 * 0.9995

    def at(day, hour):
        return int(np.searchsorted(times, to_unix(utc(2024, 1, day, hour))))

    assert all(m == "dex" for m in method) and np.all(np.abs(np.log(price / (1.17 * eth))) < 0.01)  # never garbage
    assert source[at(1, 5)] == UNI_FLIP and price[at(1, 5)] == pytest.approx(1.168 * eth)
    assert source[at(1, 12)] == CURVE_WST and price[at(1, 12)] == pytest.approx(1.169 * eth)   # flip pool dead
    assert source[at(1, 22)] == CURVE_WST                                                     # flip pool too small
    assert source[at(2, 5)] == UNI_FLIP                                  # deepest again, and a day earlier too
    assert source[at(2, 12)] == CURVE_WST  # deep again now, but it could not set the price a day earlier


def test_two_sided_value_keeps_drained_pools_and_drops_dead_ones():
    assert two_sided_value(1.17, 15_000, 20_000, False) == pytest.approx((15_000 * 1.17 + 20_000) / 1.17)
    assert two_sided_value(2.9e-39, 2.1, 0.0022, False) is None  # at Uniswap's lowest price: asset side worthless
    assert two_sided_value(3.4e38, 0.03, 11.4, False) is None    # at its highest: the reference side is nothing
    assert two_sided_value(0.02, 0.0, 0.0, False) is None         # empty
    assert two_sided_value(None, 10.0, 10.0, False) is None       # no price
    # rsETH's last pool after April 2026: 952 rsETH and 0.44 wstETH, still trading at 0.70
    assert two_sided_value(0.699, 952.5, 0.44, False) == pytest.approx((952.5 * 0.699 + 0.44) / 0.699)
    assert two_sided_value(0.997, 5_000_000, None, True) == 10_000_000  # a metapool's asset side counts twice
    pool = {"pool": "p1", "asset": WSTETH, "ref_key": "WETH", "underlying": False}
    dead = {"pool": "p2", "asset": WSTETH, "ref_key": "wstETH", "underlying": False}
    values = pool_values([(pool, {"price": 1.0, "depth_asset": 10.0, "depth_ref": 20.0}),
                          (dead, {"price": 2.9e-39, "depth_asset": 2.1, "depth_ref": 0.0022})])
    assert values == {"p1|" + WSTETH + "|WETH": 30.0}  # the dead pool counts for nothing (it used to count 10^36)


def test_carry_forward_fills_short_gaps_only():
    times = np.arange(0, 30 * 3600, 3600, dtype=np.int64)
    x = np.arange(30, dtype=float)
    x[3:6] = np.nan    # 3 hours
    x[10:25] = np.nan  # 15 hours
    out = carry_forward(times, x, 12 * 3600)
    assert list(out[3:6]) == [2.0, 2.0, 2.0] and list(out[10:22]) == [9.0] * 12 and np.isnan(out[22:25]).all()


def test_deploy_blocks_and_settled_reads(settings):
    client = FakeClient()
    client.code_from.update({"0x01": 105, "0x02": 50})
    assert deploy_blocks(client, ["0x01", "0x02", "0x03"], 100, 200) == {"0x01": 105, "0x02": 100, "0x03": None}
    # A read that came back without data is sent again on its own: an answer replaces it, a revert is marked.
    client.register("0x0a", selector("decimals()"), lambda a, b: encode(["uint8"], [6]))
    client.register("0x0b", selector("decimals()"), lambda a, b: (_ for _ in ()).throw(Revert(b"")))
    calls = {k: Call(k, selector("decimals()"), k) for k in ("0x0a", "0x0b")}
    out = settle_dropped(client, calls, [Result("0x0a", False, b""), Result("0x0b", False, b"")], 1)
    assert out[0] == Result("0x0a", True, encode(["uint8"], [6])) and out[1] == Result("0x0b", False, b"\x00")


def test_uniswap_price_orientation():
    assert uniswap_price(sqrt_x96(1.17), True, 18, 18) == pytest.approx(1.17)
    assert uniswap_price(sqrt_x96(1 / 0.999), False, 8, 8) == pytest.approx(0.999)
    # USDC (6 decimals) is token0 against WETH: 1 USDC = 1/3000 WETH
    raw = (1 / 3000) * 10**18 / 10**6  # WETH wei per USDC unit
    assert uniswap_price(sqrt_x96(raw), True, 6, 18) == pytest.approx(1 / 3000)


def write_minutes(store, venue, symbol, start, stop, price, hole=None):
    times = [t for t in range(start, stop, 60) if not (hole and hole[0] <= t < hole[1])]
    store.write(r10_table({"venue": [venue] * len(times), "symbol": [symbol] * len(times),
                           "open_time": [t * 1000 for t in times], "open": [price(t) for t in times],
                           "high": [price(t) for t in times], "low": [price(t) for t in times],
                           "close": [price(t) for t in times], "volume": [1.0] * len(times),
                           "quote_volume": [None] * len(times), "trades": [None] * len(times)}),
                store.partition(R10, venue=venue, symbol=symbol, month="2024-01"), name="R10_cex_prices",
                params={"venue": venue, "symbol": symbol, "month": "2024-01", "status": "built"})


def write_oracle(store, hidx, prices):
    times = hidx.boundaries(hidx.first_unix, hidx.last_unix + 1)
    rows = {"snapshot_utc": [], "reserve": [], "price": [], "base_currency_unit": [], "decimals": [],
            "scaled_a_token_supply": [], "normalized_income": []}
    for t in times:
        for reserve, (usd, supply) in prices.items():
            rows["snapshot_utc"].append(t)
            rows["reserve"].append(reserve)
            rows["price"].append(str(int(usd * 10**8)))
            rows["base_currency_unit"].append(str(10**8))
            rows["decimals"].append(18)
            rows["scaled_a_token_supply"].append(str(int(supply * 10**18)))
            rows["normalized_income"].append(str(10**27))
    tab = pa.table({**rows, "snapshot_utc": pa.array(rows["snapshot_utc"], pa.timestamp("s", tz="UTC")),
                    "decimals": pa.array(rows["decimals"], pa.int32())})
    store.write(tab, store.partition(R05, market="aave_core", month="2024-01"), name="R05")


def priced_world(settings, store, flip=False):
    s, client, hidx = make_world(settings, store, flip=flip)
    build_price_sources(s, client, store, hidx)
    build_onchain_month(s, client, store, hidx, "2024-01")
    build_chainlink_month(s, client, store, hidx, "eth_usd", "2024-01")
    start, stop = hidx.first_unix - 3600, hidx.last_unix + 60
    for venue, symbol, p in (("binance", "ETHUSDT", 2001.0), ("coinbase", "ETH-USD", 2000.0),
                             ("binance", "BTCUSDT", 42_010.0), ("coinbase", "BTC-USD", 42_000.0),
                             ("binance", "USDCUSDT", 1.0), ("coinbase", "USDT-USD", 0.9995),
                             ("binance", "USDEUSDT", 1.0005), ("binance", "WBTCBTC", 0.9998)):
        write_minutes(store, venue, symbol, start, stop, lambda t, p=p: p)
    eth = 2001.0 * 0.9995
    write_oracle(store, hidx, {WSTETH: (eth * 1.15, 1_000_000), RSETH: (eth * 1.04, 10_000), WETH: (eth, 5_000_000),
                               CBBTC: (42_000.0, 1_000), PT: (0.95, 100_000_000)})
    return s, client, hidx


def test_usd_prices_follow_the_chain_of_references(settings, store):
    s, _client, hidx = priced_world(settings, store)
    times = np.array(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1), dtype=np.int64)
    usd = UsdPrices(s, store, times)
    eth = 2001.0 * 0.9995
    price, method = usd.usd("WETH")
    assert price[0] == pytest.approx(eth) and method[0] == "exchange"
    price, method = usd.usd("wstETH")
    assert price[0] == pytest.approx(1.169 * eth) and method[0] == "dex"  # the Curve pool against native ether
    price, method = usd.usd("cbBTC")
    assert price[0] == pytest.approx(0.999 * 0.9998 * 42_010.0 * 0.9995, rel=1e-3) and method[0] == "dex"
    price, method = usd.usd("PT-sUSDE-25SEP2025")
    expected = math.exp(-0.10 * (EXPIRY - int(times[0])) / (365 * 86400)) * 1.0005 * 0.9995
    assert price[0] == pytest.approx(expected) and method[0] == "pt"
    price, method = usd.usd("rsETH")  # a rate but no pool and no underlying: no market price
    assert np.isnan(price).all()


def test_price_checks_pass_then_catch_an_inverted_pool(settings, store):
    s, client, hidx = priced_world(settings, store)
    assert qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    names = {c["check"]: c for c in report["checks"]}
    assert names["every Chainlink feed answers at least every 25 hours, every month"]["pass"]
    rows = {r["asset"]: r for r in report["tables"][
        "Market price against the oracle and against the other markets, hours outside named episodes"]}
    assert rows["wstETH"]["methods"].startswith("dex") and rows["PT-sUSDE-25SEP2025"]["methods"].startswith("pt")
    # Inverting the Curve pool's quote (WETH per wstETH read as wstETH per WETH) is a gross error.
    client.register(CURVE_WST, selector("get_dy(int128,int128,uint256)"),
                    lambda a, b: encode(["uint256"], [int.from_bytes(a[64:96], "big") * 1000 // 1169]))
    build_onchain_month(s, client, store, hidx, "2024-01", force=True)
    assert not qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    failing = [c["check"] for c in report["checks"] if not c["pass"]]
    assert any("from the median of its market quotes" in c for c in failing)  # Curve against Uniswap


def test_an_hour_whose_reads_failed_as_a_whole_is_read_again(settings, store):
    """When most of an hour's reads come back empty (the request failed as a whole), the hour is read again;
    a single read without data (a Curve pool reverting without a reason) is not."""
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    target = hidx.boundaries(hidx.first_unix, hidx.last_unix + 1)[5]
    block = hidx.block_before(target)
    real = client.eth_call_many
    dropped = []

    def flaky(calls):
        out = real(calls)
        if not dropped and any(b == block for _to, _d, b in calls):
            dropped.append(block)
            for k, (_to, d, b) in enumerate(calls):
                if b == block:
                    (items,) = abi_decode(["(address,bool,bytes)[]"], bytes.fromhex(d[2:])[4:])
                    out[k] = "0x" + encode(["(bool,bytes)[]"], [[(False, b"") for _ in items]]).hex()
        return out

    client.eth_call_many = flaky
    client.register(UNI_CB, selector("slot0()"), lambda a, b: (_ for _ in ()).throw(RuntimeError("no reason")))
    build_onchain_month(s, client, store, hidx, "2024-01")
    rows = [r for r in store.read(store.partition(R11, month="2024-01")).to_pylist()
            if int(r["snapshot_utc"].timestamp()) == target]
    assert dropped == [block] and rows
    # read again in full; only cbBTC's pool, which now fails on its own, has no price
    assert {r["asset_key"] for r in rows if r["kind"] == "pool" and r["value"]} == {"wstETH", "USDC", "USDT", "LUSD"}
    assert [r["failed_reads"] for r in rows if r["asset_key"] == "cbBTC"] == ["price"]


def requests_by_selector(client) -> list[tuple[int, set[bytes]]]:
    """Record every Multicall3 request as (block, selectors of its sub-calls)."""
    seen: list[tuple[int, set[bytes]]] = []
    real = client.eth_call_many

    def spy(calls):
        for _to, d, b in calls:
            (items,) = abi_decode(["(address,bool,bytes)[]"], bytes.fromhex(d[2:])[4:])
            seen.append((b, {bytes(data[:4]) for _t, _a, data in items}))
        return real(calls)

    client.eth_call_many = spy
    return seen


def count_single_calls(client) -> list[tuple[str, bytes, int]]:
    """Record every eth_call sent on its own (outside Multicall3)."""
    seen: list[tuple[str, bytes, int]] = []
    real = client.eth_call

    def spy(to, data_hex, block):
        seen.append((to, bytes.fromhex(data_hex[2:10]), block))  # the 4-byte selector
        return real(to, data_hex, block)

    client.eth_call = spy
    return seen


def test_a_read_that_reverts_is_settled_about_once_a_day(settings, store):
    """cbBTC's pool reverts without data every hour (a drained pool): it is sent alone about once a day, not
    every hour, and every hour records the failed price."""
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    client.register(UNI_CB, selector("slot0()"), lambda a, b: (_ for _ in ()).throw(Revert(b"")))
    single = count_single_calls(client)
    build_onchain_month(s, client, store, hidx, "2024-01")
    rows = [r for r in store.read(store.partition(R11, month="2024-01")).to_pylist() if r["asset_key"] == "cbBTC"]
    hours = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1))
    assert len(rows) == hours and all(r["failed_reads"] == "price" for r in rows)
    sent = [b for to, sel, b in single if to == UNI_CB and sel == selector("slot0()")]
    span = hidx.block_before(hidx.last_unix) - hidx.block_before(hidx.first_unix)
    assert 1 <= len(sent) <= span // REVERT_RECHECK_BLOCKS + 1 < hours


def test_adapter_ratios_ride_in_the_first_round_once_the_source_is_known(settings, store):
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    seen = requests_by_selector(client)
    build_onchain_month(s, client, store, hidx, "2024-01")
    alone = [b for b, sels in seen if selector("getRatio()") in sels and selector("getSourceOfAsset(address)") not in sels]
    hours = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1))
    assert 0 < len(alone) <= s.rpc.multicall.hours_per_batch < hours  # a second round only before the first guess
    rates = [r for r in store.read(store.partition(R11, month="2024-01")).to_pylist() if r["asset_key"] == "rsETH"]
    assert len(rates) == hours and all(r["value"] == pytest.approx(1.04) and not r["failed_reads"] for r in rates)


def test_curve_functions_are_learnt_once_and_unreadable_pendle_markets_are_left_out(settings, store):
    s, client, hidx = make_world(settings, store)
    seen = requests_by_selector(client)
    client.register(PT, selector("expiry()"), lambda a, b: (_ for _ in ()).throw(RuntimeError("timed out")))
    summary = build_price_sources(s, client, store, hidx)
    end_block = hidx.block_before(hidx.last_unix)
    wrong = selector("get_dy(uint256,uint256,uint256)")  # CURVE_WST answers only the int128 form
    assert {b for b, sels in seen if wrong in sels} == {end_block}
    assert summary["pt_unread"] == ["PT-sUSDE-25SEP2025"] and summary["pendle_markets"] == 1
    pendle = store.read(store.file(*PENDLE_FILE)).to_pylist()[0]
    assert pendle["expiry"] is None and "could not be read" in pendle["note"]
    build_onchain_month(s, client, store, hidx, "2024-01")  # the market is not read, and nothing breaks
    assert not [r for r in store.read(store.partition(R11, month="2024-01")).to_pylist() if r["kind"] == "pt"]


def test_a_conversion_series_that_stops_early_fails_the_gap_check(settings, store):
    s, _client, hidx = priced_world(settings, store)
    write_minutes(store, "coinbase", "USDT-USD", hidx.first_unix - 3600, hidx.last_unix - 86400, lambda t: 0.9995)
    assert not qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    gap = next(c for c in report["checks"] if c["check"].startswith("the series that convert prices"))
    assert not gap["pass"] and "USDT-USD" in gap["detail"] and "hours without a price" in gap["detail"]


def test_a_key_renamed_in_the_config_needs_no_rebuild_of_r11(settings, store):
    s, _client, hidx = priced_world(settings, store)
    assets = {("wstETH2" if k == "wstETH" else k): (dataclasses.replace(a, key="wstETH2") if k == "wstETH" else a)
              for k, a in s.prices.assets.items()}
    s2 = dataclasses.replace(s, prices=dataclasses.replace(s.prices, assets=assets))
    times = np.array(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1), dtype=np.int64)
    price, method = UsdPrices(s2, store, times).usd("wstETH2")
    assert method[0] == "dex" and price[0] == pytest.approx(1.169 * 2001.0 * 0.9995)


def test_an_outage_of_the_whole_venue_is_carried_over_but_a_gap_in_one_series_fails(settings, store):
    s, _client, hidx = priced_world(settings, store)
    start, stop = hidx.first_unix - 3600, hidx.last_unix + 60
    hole = (to_unix(utc(2024, 1, 1, 16)), to_unix(utc(2024, 1, 1, 21)))  # 5 hours without a candle
    for symbol, p in (("ETH-USD", 2000.0), ("BTC-USD", 42_000.0), ("USDT-USD", 0.9995)):
        write_minutes(store, "coinbase", symbol, start, stop, lambda t, p=p: p, hole=hole)
    assert qa.qa_prices(s, store, hidx)  # the whole of Coinbase was silent: an outage, carried over
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    outages = report["tables"][next(k for k in report["tables"] if k.startswith("Venue outages"))]
    assert outages == [{"venue": "coinbase", "from": "2024-01-01T17:00:00Z", "to": "2024-01-01T21:00:00Z",
                        "hours": 5}]
    long_hole = (to_unix(utc(2024, 1, 1, 6)), to_unix(utc(2024, 1, 2, 12)))  # 30 hours: data never downloaded
    for symbol, p in (("ETH-USD", 2000.0), ("BTC-USD", 42_000.0), ("USDT-USD", 0.9995)):
        write_minutes(store, "coinbase", symbol, start, stop, lambda t, p=p: p, hole=long_hole)
    assert not qa.qa_prices(s, store, hidx)
    for symbol, p in (("BTC-USD", 42_000.0), ("USDT-USD", 0.9995)):
        write_minutes(store, "coinbase", symbol, start, stop, lambda t, p=p: p, hole=hole)
    write_minutes(store, "coinbase", "ETH-USD", start, stop, lambda t: 2000.0)  # ETH-USD traded all along
    assert not qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    gap = next(c for c in report["checks"] if c["check"].startswith("the series that convert prices"))
    assert not gap["pass"] and "USDT-USD: 5 hours without a price while the venue traded" in gap["detail"]


def test_months_written_by_030_lose_their_ranking_columns_without_new_reads(settings, store):
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    assert build_onchain_month(s, client, store, hidx, "2024-01")["status"] == "built"
    path = store.partition(R11, month="2024-01")
    manifest = store.manifest(path)
    old = store.read(path)
    old = old.append_column("value_asset", pa.array([None] * old.num_rows, pa.float64()))
    old = old.append_column("chosen", pa.array([False] * old.num_rows))
    store.write(old, path, name="R11_onchain_prices", params={**manifest["params"], "context_hours": 0},
                inputs=[store.root / i["path"] for i in manifest["inputs"]])
    sent = []
    client.eth_call_many = lambda calls: sent.append(calls)
    out = build_onchain_month(s, client, store, hidx, "2024-01")
    assert out["status"].startswith("rewritten") and not sent
    new = store.manifest(path)
    assert "chosen" not in new["columns"] and "value_asset" not in new["columns"]
    assert new["params"]["ranking_removed"] == "0.3.1" and "context_hours" not in new["params"]
    assert {k: new["params"][k] for k in ("first_boundary", "last_boundary", "n_boundaries", "sources_sha256")} == {
        k: manifest["params"][k] for k in ("first_boundary", "last_boundary", "n_boundaries", "sources_sha256")}
    assert build_onchain_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)" and not sent


def test_a_dry_run_of_the_search_reports_what_would_change_and_writes_nothing(settings, store, monkeypatch):
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    pools_path = store.file(*POOLS_FILE)
    before = pools_path.read_bytes()
    same = build_price_sources(s, client, store, hidx, dry_run=True)
    assert same["dry_run"] and not (same["would_add"] or same["would_drop"] or same["would_change"])
    assert same["r11_months_read_again"] == 0
    monkeypatch.setitem(BALANCES, (WETH, UNI_WST), 0.0001)  # the Uniswap pool loses its WETH: one-sided
    out = build_price_sources(s, client, store, hidx, dry_run=True)
    assert len(out["would_drop"]) == 1 and UNI_WST in out["would_drop"][0] and not out["would_add"]
    assert out["r11_months_read_again"] == 1 and out["from_month"] == "2024-01"
    assert pools_path.read_bytes() == before
