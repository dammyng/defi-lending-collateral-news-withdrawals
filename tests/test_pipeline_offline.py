"""Chunks 1 to 3 end to end against a fake chain and a fake Aave market (see worlds.py).

The fake market has two reserves: 'USDC' (old-style rate strategy, later moved to
the v3.1 strategy) and 'WETH' (v3.1 strategy). It emits pool, token,
configuration and rate events, and answers the contract reads chunk 3 makes.
"""

import dataclasses
import datetime as dt
import json

import pytest

from ch1runs import qa
from ch1runs.abi import selector
from ch1runs.decode import R02, R03, R04, decode_market_month
from ch1runs.logs import extract_market_month
from ch1runs.registry import Registry, build_registry
from ch1runs.state import TABLE as R05
from ch1runs.state import StateReader, build_state_month
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import utc
from worlds import AU, AW, DU, S1, S2, SU, UNKNOWN, U, make_aave_world


def aave_only(settings, start, end):
    """Settings for Aave Core alone over a few days (no Compound v3, so the hour index starts at `start`)."""
    return dataclasses.replace(settings, markets={"aave_core": settings.markets["aave_core"]}, comets={},
                               history_start=start, state_start=start, extraction_end=end)


def test_chunks_1_to_3_offline(settings, store):
    s = aave_only(settings, dt.date(2023, 9, 29), dt.date(2023, 10, 2))
    client, deploy, change_block = make_aave_world(s)

    # chunk 1
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    assert qa.qa_hours(s, store)

    # chunk 2: registry, logs, decode
    summary = build_registry(s, client, store, hidx, ["aave_core"])
    assert summary["aave_core"]["deploy_block"] == deploy
    registry = Registry.from_store(store)
    res = {r["symbol"]: r for r in registry.reserves("aave_core")}
    assert set(res) == {"USDC", "WETH"} and res["USDC"]["decimals"] == 6 and res["WETH"]["a_token"] == AW
    roles = registry.roles("aave_core")
    assert roles[S1].role == roles[S2].role == "rate_strategy" and roles[DU].role == "vdebt"

    for month in ("2023-09", "2023-10"):
        out = extract_market_month(s, client, store, registry, hidx, "aave_core", month)
        assert out["status"] == "built"
        decode_market_month(s, store, registry, hidx, "aave_core", month)

    r02 = store.read_all(R02).to_pylist()
    r03 = store.read_all(R03).to_pylist()
    r04 = store.read_all(R04).to_pylist()
    events = sorted(r["event"] for r in r02)
    assert events == ["ReserveDataUpdated", "Supply", "Withdraw"]
    supply = next(r for r in r02 if r["event"] == "Supply")
    assert supply["reserve"] == U and supply["amount"] == "5000000" and supply["on_behalf_of"] == "0x" + "e1" * 20
    assert supply["hour_utc"].hour == 5
    burn = next(r for r in r03 if r["event"] == "Burn")
    assert burn["token_type"] == "atoken" and burn["reserve"] == U and burn["balance_increase"] == "10"
    rate_rows = {r["parameter"]: r["new_value"] for r in r04 if r["event"] == "RateDataUpdate"}
    assert rate_rows == {"optimal_usage_ratio": "9000", "base_variable_borrow_rate": "0",
                         "variable_rate_slope1": "270", "variable_rate_slope2": "8000"}
    strategy_change = next(r for r in r04 if r["event"] == "ReserveInterestRateStrategyChanged")
    assert strategy_change["parameter"] == "strategy" and strategy_change["new_value"] == S2
    qa_file = s.reports_dir / "qa" / "decode" / "aave_core" / "2023-10.json"
    assert json.loads(qa_file.read_text())["unknown"][0]["topic0"] == UNKNOWN

    # chunk 3: hourly state
    reader = StateReader(s, client, registry, "aave_core")
    for month in ("2023-09", "2023-10"):
        build_state_month(s, client, store, registry, hidx, "aave_core", month, reader=reader)
    r05 = store.read_all(R05).to_pylist()
    n_boundaries = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1))
    assert len(r05) == 2 * n_boundaries
    usdc_before = next(r for r in r05 if r["symbol"] == "USDC" and r["block_number"] < change_block)
    usdc_after = next(r for r in r05 if r["symbol"] == "USDC" and r["block_number"] >= change_block)
    weth = next(r for r in r05 if r["symbol"] == "WETH")
    assert usdc_before["rate_interface"] == "v1" and usdc_before["optimal_usage_ratio_ray"] == str(92 * 10**25)
    assert usdc_after["rate_interface"] == "v2" and usdc_after["variable_rate_slope2_ray"] == str(8 * 10**26)
    assert weth["decimals"] == 18 and weth["ltv_bps"] == 7500 and weth["is_active"] is True
    assert weth["price"] == str(2500 * 10**8) and weth["base_currency_unit"] == str(10**8)
    assert weth["virtual_underlying_balance"] is None and "virt" in weth["failed_reads"]
    assert usdc_before["virtual_underlying_balance"] == "1000000"
    assert usdc_before["stable_debt_supply"] == "1000000" and weth["stable_debt_supply"] is None
    assert roles[SU].role == "sdebt"
    sources = {r["address"]: r["source"] for r in store.read(store.file("registry", "market_addresses.parquet"))
               .to_pylist()}
    assert sources[S1] == "event:ReserveInitialized" and sources[S2] == "event:ReserveInitialized"
    assert sources[s.markets["aave_core"].oracle] == "config"
    assert qa.qa_state(s, store, registry)
    # The deliberately unknown pool log is more than 0.1% of this tiny sample, so QA must flag it.
    assert not qa.qa_logs(s, store, registry, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk2_logs.json").read_text())
    failed = [c["check"] for c in report["checks"] if not c["pass"]]
    assert failed == ["unknown topics below 0.1% of logs"]


def test_market_not_yet_deployed_is_skipped(settings, store):
    s = dataclasses.replace(aave_only(settings, dt.date(2023, 9, 29), dt.date(2023, 9, 30)),
                            markets={k: settings.markets[k] for k in ("aave_core", "sparklend")})
    client, _deploy, _change = make_aave_world(s)  # the fake chain has no code at SparkLend's addresses
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    summary = build_registry(s, client, store, hidx, ["aave_core", "sparklend"])
    assert summary["sparklend"] == {"deploy_block": None, "first_listing_block": None, "reserves": 0}
    registry = Registry.from_store(store)
    assert registry.markets() == ["aave_core"] and registry.first_block("sparklend") is None
    out = extract_market_month(s, client, store, registry, hidx, "sparklend", "2023-09")
    assert out["status"] == "market not deployed yet"
    out = decode_market_month(s, store, registry, hidx, "sparklend", "2023-09")
    assert out["status"] == "market not deployed yet"
    out = build_state_month(s, client, store, registry, hidx, "sparklend", "2023-09")
    assert out["status"] == "market not deployed yet"
    # The registry records how far it reaches; going beyond it must stop rather than miss new reserves.
    assert registry.end_blocks["aave_core"] == hidx.block_before(hidx.last_unix)
    with pytest.raises(SystemExit):
        registry.require_coverage("aave_core", hidx.block_before(hidx.last_unix) + 1)
    registry.require_coverage("aave_core", hidx.block_before(hidx.last_unix))


def test_state_rereads_hours_that_lost_core_reads(settings, store):
    s = aave_only(settings, dt.date(2023, 9, 29), dt.date(2023, 9, 30))
    client, _deploy, _change = make_aave_world(s)
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    build_registry(s, client, store, hidx, ["aave_core"])
    registry = Registry.from_store(store)
    # The endpoint drops USDC's aToken supply once, at 05:00 on 29 September (as on 28 Jul 2025 in the real run).
    flaky_block = hidx.block_before(to_unix(utc(2023, 9, 29, 5)))
    good = client.contracts[(AU.lower(), selector("scaledTotalSupply()"))]
    seen = []

    def flaky(args, block):
        seen.append(block)
        if block == flaky_block and seen.count(block) == 1:
            raise RuntimeError("request dropped")
        return good(args, block)

    client.register(AU, selector("scaledTotalSupply()"), flaky)
    assert build_state_month(s, client, store, registry, hidx, "aave_core", "2023-09")["status"] == "built"
    rows = store.read_all(R05).to_pylist()
    assert seen.count(flaky_block) == 2  # read again once, then complete
    assert not any(r["failed_reads"] and "as" in r["failed_reads"].split(",") for r in rows)
    assert [r["symbol"] for r in rows] == ["USDC", "WETH"] * 48  # hour order and reserve order kept
    assert [r["snapshot_utc"] for r in rows] == sorted(r["snapshot_utc"] for r in rows)
