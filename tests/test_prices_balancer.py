"""Chunk 5, Balancer pools (R11's Balancer table, 0.3.2), and the coverage check on the hours an asset is material,
in the simulated world of `price_world`."""

import json

import numpy as np
import pytest
from eth_abi import encode

from ch1runs import qa
from ch1runs.abi import selector
from ch1runs.multicall import Result
from ch1runs.prices_balancer import (
    BALANCER_FILE,
    POOL_REGISTERED,
    R11_BALANCER,
    build_balancer_month,
    build_balancer_sources,
    refused_by_pool,
)
from ch1runs.prices_onchain import ASSETS_FILE, build_onchain_month, build_price_sources, candidate_id
from ch1runs.prices_usd import UsdPrices
from ch1runs.util import to_unix

from conftest import Revert, utc
from price_world import (
    BAL2_CBW,
    BAL2_DUST,
    BAL2_RS,
    BAL2_STABLE,
    BAL3_RS,
    BAL3_USD,
    BAL3_WST,
    BAL_BALANCES,
    BAL_QUERIES,
    BAL_V2_VAULT,
    BAL_V3_ROUTER,
    BAL_V3_VAULT,
    CBBTC,
    LUSD,
    MIN_SQRT_RATIO,
    PT,
    RSETH,
    UNI_CB,
    USDC,
    USDT,
    WAUSDC,
    WAWETH,
    WETH,
    WSTETH,
    make_world,
    priced_world,
    sqrt_x96,
    write_oracle,
)

ETH = 2001.0 * 0.9995  # WETH's dollar price in the world: Binance ETHUSDT through Coinbase USDT-USD
PAUSED_FROM = to_unix(utc(2024, 1, 2))
QUERY_V3 = selector("querySwapSingleTokenExactIn(address,address,address,uint256,address,bytes)")


def boundaries(hidx) -> np.ndarray:
    return np.array(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1), dtype=np.int64)


def sourced(settings, store):
    s, client, hidx = make_world(settings, store)
    build_price_sources(s, client, store, hidx)
    return s, client, hidx


def test_the_v3_event_is_the_one_the_vault_emits():
    # keccak of PoolRegistered with the token configs, role accounts, hooks config and liquidity management of the
    # Vault deployed in December 2024 (VaultExtension's ABI, balancer-deployments v3/tasks/20241204-v3-vault)
    assert POOL_REGISTERED == "0xbc1561eeab9f40962e2fb827a7ff9c7cdb47a9d7c84caeefa4ed90e043842dad"


def test_balancer_sources_find_v2_and_v3_pools_and_keep_them_by_the_rule_of_price_sources(settings, store):
    s, client, hidx = make_world(settings, store)
    with pytest.raises(SystemExit, match="price-sources"):
        build_balancer_sources(s, client, store, hidx)  # Balancer pools are kept against the pools it found
    build_price_sources(s, client, store, hidx)
    summary = build_balancer_sources(s, client, store, hidx)
    assert (summary["v2_pools"], summary["v3_pools"], summary["candidates"], summary["kept"]) == (5, 3, 9, 6)
    assert summary["assets_with_balancer_pools"] == {"LUSD": 2, "USDT": 1, "rsETH": 2, "wstETH": 1}
    pools = {candidate_id(r): r for r in store.read(store.file(*BALANCER_FILE)).to_pylist()}
    # USDC's pool with XYZ holds no reference of USDC; cbBTC's pool with wstETH neither: wstETH answers asset()
    # like a wrapper of WETH, but it is an asset in its own right, not its redemption value
    assert set(pools) == {f"{BAL2_RS}|{RSETH}|WETH", f"{BAL2_DUST}|{RSETH}|WETH", f"{BAL3_RS}|{RSETH}|WETH",
                          f"{BAL3_WST}|{WSTETH}|WETH", f"{BAL2_STABLE}|{LUSD}|USDC", f"{BAL2_STABLE}|{LUSD}|USDT",
                          f"{BAL2_STABLE}|{USDC}|USDT", f"{BAL2_STABLE}|{USDT}|USDC", f"{BAL3_USD}|{USDT}|USDC"}
    assert not any(r["pool"] == BAL2_CBW for r in pools.values())
    v2 = pools[f"{BAL2_RS}|{RSETH}|WETH"]
    assert v2["venue"] == "balancer_v2" and v2["pool_id"].startswith(BAL2_RS) and v2["kept"]
    assert v2["max_share"] == 1.0 and BAL2_RS not in v2["pool_tokens"]  # its own token is left out
    boosted = pools[f"{BAL3_RS}|{RSETH}|WETH"]  # WETH held as Aave's waEthWETH
    assert (boosted["ref"], boosted["ref_token"], boosted["wrapper"]) == (WETH, WAWETH, WAWETH)
    assert boosted["max_share"] == pytest.approx((3_000 + 2_900 * 1.02 / 1.036) / (8_000 + 9_000 / 1.035))
    dust = pools[f"{BAL2_DUST}|{RSETH}|WETH"]
    assert not dust["kept"] and dust["max_share"] < 1e-3
    # wstETH's pool is measured against the deepest wstETH pool of any venue: Curve's, 72,772 wstETH of value
    wst = pools[f"{BAL3_WST}|{WSTETH}|WETH"]
    assert wst["kept"] and wst["max_share"] == pytest.approx((5_000 + 5_850 / 1.1695) / (30_000 + 50_000 / 1.169))
    # USDC against USDT: 2% of the Uniswap pool; LUSD's are a third of Curve's metapool, which counts twice
    assert not pools[f"{BAL2_STABLE}|{USDC}|USDT"]["kept"] and pools[f"{BAL2_STABLE}|{LUSD}|USDC"]["kept"]
    assert pools[f"{BAL2_STABLE}|{LUSD}|USDT"]["quote_amount"] == str(100 * 10**18)
    usd = pools[f"{BAL3_USD}|{USDT}|USDC"]  # registered at noon on 1 January: dated from it
    assert usd["kept"] and usd["deploy_block"] == usd["registered_block"] > hidx.block_before(hidx.first_unix)
    assert (usd["ref_token"], usd["ref_token_decimals"], usd["quote_amount"]) == (WAUSDC, 6, str(100 * 10**6))
    params = store.manifest(store.file(*BALANCER_FILE))["params"]
    assert params["wrappers"] == {WAWETH: WETH, WAUSDC: USDC} and params["venues_left_out"] == {}
    assert build_balancer_sources(s, client, store, hidx) == {"status": "skipped (complete)"}


def test_a_dry_run_of_the_balancer_search_reports_what_would_change(settings, store, monkeypatch):
    s, client, hidx = sourced(settings, store)
    build_balancer_sources(s, client, store, hidx)
    before = store.file(*BALANCER_FILE).read_bytes()
    same = build_balancer_sources(s, client, store, hidx, dry_run=True)
    assert same["dry_run"] and not (same["would_add"] or same["would_drop"] or same["would_change"])
    monkeypatch.setitem(BAL_BALANCES, (BAL3_RS, WAWETH), 0.0001)  # the boosted pool loses its WETH: one-sided
    out = build_balancer_sources(s, client, store, hidx, dry_run=True)
    assert len(out["would_drop"]) == 1 and BAL3_RS in out["would_drop"][0] and not out["would_add"]
    assert (out["months_updated"], out["months_read_in_full"], out["pool_months_to_read"]) == (1, 0, 0)
    assert store.file(*BALANCER_FILE).read_bytes() == before


def test_a_balancer_month_whose_pools_changed_is_updated_in_place(settings, store, monkeypatch):
    s, client, hidx = sourced(settings, store)
    build_balancer_sources(s, client, store, hidx)
    build_balancer_month(s, client, store, hidx, "2024-01")
    monkeypatch.setitem(BAL_BALANCES, (BAL3_RS, WAWETH), 0.0001)  # dropped: one-sided
    monkeypatch.setitem(BAL_BALANCES, (BAL2_DUST, RSETH), 5_000)  # added: no longer dust
    monkeypatch.setitem(BAL_BALANCES, (BAL2_DUST, WETH), 5_000)
    build_balancer_sources(s, client, store, hidx, force=True)
    quoted = []
    real = client._dispatch

    def spy(target, data, block):
        if data[:4] in (selector("querySwap((bytes32,uint8,address,address,uint256,bytes),(address,bool,address,bool))"),
                        QUERY_V3):
            quoted.append(bytes(data))
        return real(target, data, block)

    client._dispatch = spy
    out = build_balancer_month(s, client, store, hidx, "2024-01")
    assert out["status"] == "updated (1 pools read, 1 removed)" and out["failed_rows"] == 3
    assert quoted and all(BAL2_DUST[2:] in q.hex() for q in quoted)  # the added pool's quotes alone
    rows = store.read(store.partition(R11_BALANCER, month="2024-01")).to_pylist()
    assert {r["source"] for r in rows} == {BAL2_RS, BAL2_DUST, BAL2_STABLE, BAL3_WST, BAL3_USD}
    assert build_balancer_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)"


def test_balancer_sources_stop_when_the_events_or_the_quotes_are_missing(settings, store):
    s, client, hidx = sourced(settings, store)
    v2_logs = [x for x in client.logs if x["address"] == BAL_V2_VAULT]
    client.logs = [x for x in client.logs if x["address"] != BAL_V2_VAULT]
    with pytest.raises(SystemExit, match="no v2 pool"):
        build_balancer_sources(s, client, store, hidx)
    client.logs += v2_logs
    # an endpoint that does not run eth_call as a static call: every v3 query is refused for the call itself
    client.register(BAL_V3_ROUTER, QUERY_V3, lambda a, b: (_ for _ in ()).throw(Revert(selector("NotStaticCall()"))))
    with pytest.raises(SystemExit, match="answered for none"):
        build_balancer_sources(s, client, store, hidx)
    path = store.file(*ASSETS_FILE)
    manifest = store.manifest(path)
    store.write(store.read(path), path, name="price_assets", params={**manifest["params"], "config_sha256": "old"})
    with pytest.raises(SystemExit, match="has changed since"):
        build_balancer_sources(s, client, store, hidx)


def test_pools_that_all_refuse_their_quotes_are_not_taken_for_an_endpoint_fault(settings, store):
    """Every v3 pool refuses its quotes (paused): no v3 price, but neither the search nor the checks blame the
    endpoint, as they do when the call itself is refused (above)."""
    s, client, hidx = priced_world(settings, store)  # the v3 pools are kept: they quoted when sampled
    paused = lambda a, b: (_ for _ in ()).throw(Revert(selector("PoolPaused(address)") + b"\x00" * 32))  # noqa: E731
    client.register(BAL_V3_ROUTER, QUERY_V3, paused)
    out = build_balancer_month(s, client, store, hidx, "2024-01", force=True)
    assert out["failed_rows"] == 3  # the wrapper's three hours, nothing more
    assert out["reverted_rows"] == sum(1 for r in store.read(store.partition(R11_BALANCER, month="2024-01")).to_pylist()
                                       if r["venue"] == "balancer_v3")
    assert qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    silent = next(c for c in report["checks"] if c["check"].startswith("every month, each Balancer venue"))
    assert silent["pass"]
    # searching again: no v3 quote, every refusal the pools' own, so the v3 pools are simply not kept
    summary = build_balancer_sources(s, client, store, hidx, force=True)
    assert summary["candidates_quoting"]["balancer_v3"] == 0 and summary["kept_v3"] == 0


def test_a_window_before_balancer_v3_leaves_v3_out(settings, store):
    s, client, hidx = sourced(settings, store)
    for contract in (BAL_V3_VAULT, BAL_V3_ROUTER):
        client.code_from[contract] = client.chain.head + 1  # deployed after the index ends
    summary = build_balancer_sources(s, client, store, hidx)
    assert summary["v3_pools"] == 0 and "no code" in summary["venues_left_out"]["balancer_v3"]
    assert {r["venue"] for r in store.read(store.file(*BALANCER_FILE)).to_pylist()} == {"balancer_v2"}


def test_balancer_prices_read_quotes_balances_fees_and_wrapper_rates(settings, store):
    s, client, hidx = sourced(settings, store)
    build_balancer_sources(s, client, store, hidx)
    out = build_balancer_month(s, client, store, hidx, "2024-01")
    rows = store.read(store.partition(R11_BALANCER, month="2024-01")).to_pylist()
    times = boundaries(hidx)
    noon = to_unix(utc(2024, 1, 1, 12))
    assert out["status"] == "built" and len(rows) == 5 * len(times) + int((times > noon).sum())  # no dust pool
    first = {(r["source"], r["ref_key"]): r for r in rows if int(r["snapshot_utc"].timestamp()) == hidx.first_unix}
    v2 = first[(BAL2_RS, "WETH")]
    assert v2["value"] == pytest.approx(1.035) and (v2["depth_asset"], v2["depth_ref"]) == (8_000, 9_000)
    assert (v2["fee"], v2["venue"], v2["ref_token"], v2["ref_rate"], v2["failed_reads"]) == \
        (400, "balancer_v2", WETH, None, None)
    v3 = first[(BAL3_RS, "WETH")]  # quoted in waEthWETH, turned into WETH at the wrapper's rate
    assert v3["value"] == pytest.approx(1.036) and v3["ref_rate"] == pytest.approx(1.02)
    assert v3["depth_ref"] == pytest.approx(2_900 * 1.02) and (v3["fee"], v3["ref_key"]) == (100, "WETH")
    lusd = first[(BAL2_STABLE, "USDT")]  # 100 LUSD (18 decimals) into USDT (6 decimals)
    assert lusd["value"] == pytest.approx(0.998) and lusd["raw"] == str(99_800_000)
    assert (lusd["depth_asset"], lusd["depth_ref"]) == (2_000_000, 1_000_000)
    assert BAL3_USD not in {r["source"] for r in rows if r["snapshot_utc"].timestamp() <= noon}
    usdt = [r for r in rows if r["source"] == BAL3_USD]  # 6-decimal wrapper of a 6-decimal reference
    fine = next(r for r in usdt if not r["failed_reads"])
    assert fine["value"] == pytest.approx(1.0002) and fine["ref_rate"] == pytest.approx(1.1)
    assert fine["depth_ref"] == pytest.approx(2_800_000 * 1.1) and fine["depth_asset"] == 3_000_000
    # the wrapper's rate reverts without data for three hours: failed reads, no price
    broken = [r for r in usdt if r["failed_reads"]]
    assert len(broken) == 3 and all(r["failed_reads"] == "wrapper" and r["value"] is None for r in broken)
    # the paused pool: the quote is refused by the pool, the balances still read; not a failed read
    paused = [r for r in rows if r["source"] == BAL3_WST and r["snapshot_utc"].timestamp() > PAUSED_FROM]
    assert paused and all(r["value"] is None and r["failed_reads"] == "price:reverted" and r["depth_asset"] == 5_000
                          for r in paused)
    params = store.manifest(store.partition(R11_BALANCER, month="2024-01"))["params"]
    assert (params["failed_rows"], params["reverted_rows"]) == (3, len(paused))
    assert build_balancer_month(s, client, store, hidx, "2024-01")["status"] == "skipped (complete)"


def test_the_state_is_read_before_the_quotes_and_quotes_go_to_balancer(settings, store):
    """A v3 query leaves its swap in the Vault's storage for the rest of the call: every balance, fee and wrapper
    read of an hour comes before its first quote."""
    s, client, hidx = sourced(settings, store)
    build_balancer_sources(s, client, store, hidx)
    order = []
    real = client._dispatch

    def spy(target, data, block):
        order.append((target.lower(), data[:4]))
        return real(target, data, block)

    client._dispatch = spy
    build_balancer_month(s, client, store, hidx, "2024-01")
    v2_quote = selector("querySwap((bytes32,uint8,address,address,uint256,bytes),(address,bool,address,bool))")
    quotes = [k for k, call in enumerate(order) if call in {(BAL_QUERIES, v2_quote), (BAL_V3_ROUTER, QUERY_V3)}]
    state = [k for k, (target, _sel) in enumerate(order) if target in (BAL_V2_VAULT, BAL_V3_VAULT, WAWETH, WAUSDC)]
    assert quotes and state and max(state[:3]) < min(quotes)


def test_how_a_refused_quote_is_classified():
    assert refused_by_pool(Result("k", False, selector("PoolPaused(address)") + b"\x00" * 32))
    assert refused_by_pool(Result("k", False, bytes.fromhex("08c379a0") + b"\x00" * 96))  # v2's "BAL#..." errors
    assert not refused_by_pool(Result("k", False, selector("NotStaticCall()")))   # the call, not the pool
    assert not refused_by_pool(Result("k", False, selector("QueriesDisabled()")))
    assert not refused_by_pool(Result("k", False, b"\x00"))  # reverted without data, after it was sent alone
    assert not refused_by_pool(Result("k", True, b"\x00" * 32)) and not refused_by_pool(None)


def test_rseth_has_a_market_price_once_balancer_is_read(settings, store):
    s, client, hidx = priced_world(settings, store, balancer=False)
    times = boundaries(hidx)
    price, _method = UsdPrices(s, store, times).usd("rsETH")
    assert np.isnan(price).all()  # a rate, but no Uniswap or Curve pool: no market price
    build_balancer_sources(s, client, store, hidx)
    build_balancer_month(s, client, store, hidx, "2024-01")
    usd = UsdPrices(s, store, times)
    price, method = usd.usd("rsETH")
    cands, chosen, quote = usd.dex_detail("rsETH")
    assert all(m == "dex" for m in method) and price[0] == pytest.approx(1.035 * ETH)
    assert {cands[i]["source"] for i in chosen} == {BAL2_RS}  # the deeper pool, every hour
    boosted = [c["source"] for c in cands].index(BAL3_RS)
    assert np.nanmax(quote[boosted]) == pytest.approx(1.036 * ETH) and cands[boosted]["wrapper"] == WAWETH
    # wstETH: Balancer's pool quotes too, but Curve's is deeper
    cands, chosen, _quote = usd.dex_detail("wstETH")
    assert BAL3_WST in {c["source"] for c in cands} and BAL3_WST not in {cands[i]["source"] for i in chosen}


def test_the_checks_read_balancer_months_and_catch_a_venue_that_never_quotes(settings, store):
    s, client, hidx = priced_world(settings, store)
    assert qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    checks = {c["check"]: c for c in report["checks"]}
    failures = next(c for k, c in checks.items() if k.startswith("no month of R11's Balancer table"))
    assert failures["pass"] and failures["detail"].startswith("3 rows")  # the wrapper's three hours
    worst = report["tables"]["Sources with the most failed reads (R11's Balancer table)"]
    assert worst[0]["source"] == BAL3_WST and worst[0]["failed"] == "price:reverted"
    venues = {r["venue"]: r for r in report["tables"]["Balancer quotes by venue and month"]}
    assert venues["balancer_v3"]["quoted"] > 0 and venues["balancer_v3"]["refused_by_the_pool"] == len(
        [t for t in boundaries(hidx) if t > PAUSED_FROM])
    # every v3 quote refused for the call itself: failed reads, and a venue that never quotes
    client.register(BAL_V3_ROUTER, QUERY_V3, lambda a, b: (_ for _ in ()).throw(Revert(selector("NotStaticCall()"))))
    build_balancer_month(s, client, store, hidx, "2024-01", force=True)
    assert not qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    silent = next(c for c in report["checks"] if c["check"].startswith("every month, each Balancer venue"))
    assert not silent["pass"] and silent["detail"] == "balancer_v3 2024-01"
    store.partition(R11_BALANCER, month="2024-01").unlink()
    assert not qa.qa_prices(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
    missing = next(c for c in report["checks"] if c["check"] == "R11's Balancer table has every month")
    assert not missing["pass"] and "balancer-prices" in missing["detail"]


def test_coverage_counts_the_hours_an_asset_is_material(settings, store):
    """cbBTC's only pool goes dead. The coverage check counts the hours in which at least $25m of cbBTC is supplied,
    and forgives a day: dead from 00:00 on 2 January and material on 1 January only, every material hour is
    priced; material on both days, a day is missing and forgiven; dead from 18:00 on 1 January, it fails."""
    s, client, hidx = priced_world(settings, store)
    times = boundaries(hidx)
    slot0 = ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"]
    chain = client.chain

    def dead_from(t0: int) -> None:
        client.register(UNI_CB, selector("slot0()"), lambda a, b: encode(slot0, [
            MIN_SQRT_RATIO + 1 if chain.timestamp(b) >= t0 else sqrt_x96(1 / 0.999), 0, 0, 1, 1, 0, True]))
        build_onchain_month(s, client, store, hidx, "2024-01", force=True)

    def cbbtc_coverage() -> tuple[bool, dict, dict]:
        ok = qa.qa_prices(s, store, hidx)
        report = json.loads((s.reports_dir / "qa" / "chunk5_prices.json").read_text())
        table = report["tables"][next(k for k in report["tables"] if k.startswith("Market price against"))]
        check = next(c for c in report["checks"] if c["check"].startswith("those assets have a market price"))
        return ok, next(r for r in table if r["asset"] == "cbBTC"), check

    oracle = {WSTETH: (ETH * 1.15, 1_000_000), RSETH: (ETH * 1.04, 10_000), WETH: (ETH, 5_000_000),
              PT: (0.95, 100_000_000)}
    dead_from(PAUSED_FROM)
    write_oracle(store, hidx, {**oracle, CBBTC: (42_000.0, lambda t: 1_000 if t < PAUSED_FROM else 100)})
    ok, row, _check = cbbtc_coverage()
    assert ok and row["material"] == "yes" and row["priced_share_material_hours"] == "100.0%"
    assert float(row["priced_share"].rstrip("%")) < 60  # over every hour the oracle prices it
    write_oracle(store, hidx, {**oracle, CBBTC: (42_000.0, 1_000)})
    assert int((times > PAUSED_FROM).sum()) <= 24  # a day without a price, at most
    ok, row, check = cbbtc_coverage()
    assert ok and check["pass"] and float(row["priced_share_material_hours"].rstrip("%")) < 60
    dead_from(to_unix(utc(2024, 1, 1, 18)))
    ok, _row, check = cbbtc_coverage()
    assert not ok and not check["pass"] and check["detail"].startswith("cbBTC (")


def test_material_hours_take_the_last_midnight_reading():
    day = to_unix(utc(2024, 1, 2))
    times = np.array([day - 3600, day, day + 3600, day + 86400], dtype=np.int64)
    by_day = {("a", day): 30e6, ("a", day + 86400): 10e6}
    # 23:00 on the day before has no reading; midnight uses its own; the next midnight is below $25m
    assert list(qa._material_hours(by_day, "a", times)) == [False, True, True, False]
