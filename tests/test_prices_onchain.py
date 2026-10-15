"""Chunk 5, on-chain prices (R11) and the price checks, in the simulated world of `price_world`: Uniswap v3 and
Curve pools, rate getters, Aave's adapter, a Pendle market and a Chainlink feed (all at their real addresses),
plus exchange minutes written straight into R10."""

import dataclasses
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
from ch1runs.prices_onchain import (
    ASSETS_FILE,
    NATIVE,
    PENDLE_FILE,
    POOLS_FILE,
    R11,
    R11_CHAINLINK,
    REVERT_RECHECK_BLOCKS,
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
from ch1runs.util import to_unix

from conftest import FakeClient, Revert, utc
from price_world import (
    ADAPTER,
    AGG2,
    BALANCES,
    CBBTC,
    CURVE_META,
    CURVE_WST,
    ETH_USD,
    EXPIRY,
    LN_RATE,
    LUSD,
    MARKET,
    PT,
    UNI_CB,
    UNI_FLIP,
    UNI_STABLE,
    UNI_WST,
    UNI_WST_DUST,
    USDC,
    USDT,
    WETH,
    WSTETH,
    make_world,
    priced_world,
    sqrt_x96,
    write_minutes,
)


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
    price, method = usd.usd("rsETH")  # a rate but no Uniswap or Curve pool: Balancer's composable pool prices it
    assert price[0] == pytest.approx(1.035 * eth) and method[0] == "dex"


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
    assert (same["months_updated"], same["months_read_in_full"], same["pool_months_to_read"]) == (0, 0, 0)
    monkeypatch.setitem(BALANCES, (WETH, UNI_WST), 0.0001)  # the Uniswap pool loses its WETH: one-sided
    monkeypatch.setitem(BALANCES, (WETH, UNI_WST_DUST), 20_000)  # and the dust pool grows
    monkeypatch.setitem(BALANCES, (WSTETH, UNI_WST_DUST), 15_000)
    out = build_price_sources(s, client, store, hidx, dry_run=True)
    assert len(out["would_drop"]) == 1 and UNI_WST in out["would_drop"][0]
    assert len(out["would_add"]) == 1 and UNI_WST_DUST in out["would_add"][0] and not out["would_change"]
    # one month to update in place, reading one pool; none to read in full
    assert (out["months_updated"], out["months_read_in_full"], out["pool_months_to_read"]) == (1, 0, 1)
    assert out["from_month"] == "2024-01" and pools_path.read_bytes() == before


def test_a_month_whose_pools_changed_is_updated_in_place(settings, store, monkeypatch):
    """The search keeps another set of pools: the month drops the rows of the pool no longer kept and reads only
    the pool added, nothing else; if anything else the month read has changed, it is read again in full."""
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    build_onchain_month(s, client, store, hidx, "2024-01")
    path = store.partition(R11, month="2024-01")
    before = store.read(path).to_pylist()
    monkeypatch.setitem(BALANCES, (WETH, UNI_WST), 0.0001)
    monkeypatch.setitem(BALANCES, (WETH, UNI_WST_DUST), 20_000)
    monkeypatch.setitem(BALANCES, (WSTETH, UNI_WST_DUST), 15_000)
    build_price_sources(s, client, store, hidx, force=True)
    seen = requests_by_selector(client)
    out = build_onchain_month(s, client, store, hidx, "2024-01")
    assert out["status"] == "updated (1 pools read, 1 removed)"
    asked = set().union(*(sels for _b, sels in seen))
    assert asked == {selector("slot0()"), selector("balanceOf(address)")}  # the added pool's reads alone
    after = store.read(path).to_pylist()
    hours = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1))
    assert not [r for r in after if r["source"] == UNI_WST]
    assert len([r for r in after if r["source"] == UNI_WST_DUST]) == hours
    assert sorted((r["snapshot_utc"], r["source"], r["ref_key"], r["value"]) for r in after
                  if r["source"] not in (UNI_WST, UNI_WST_DUST)) == \
        sorted((r["snapshot_utc"], r["source"], r["ref_key"], r["value"]) for r in before if r["source"] != UNI_WST)
    params = store.manifest(path)["params"]
    assert params["updated"]["pools_added"] == [f"{UNI_WST_DUST}|{WSTETH}|WETH"]
    assert params["updated"]["pools_dropped"] == [f"{UNI_WST}|{WSTETH}|WETH"]
    assert build_onchain_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)"
    # a month whose other sources differ from the stored key is read again in full
    manifest = store.manifest(path)
    store.write(store.read(path), path, name="R11_onchain_prices", params={**manifest["params"],
                                                                         "sources_sha256": "another"})
    assert build_onchain_month(s, client, store, hidx, "2024-01")["status"] == "built"
