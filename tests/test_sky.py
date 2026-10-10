"""Chunk 4, Sky: savings-rate changes (R08) and hourly vault and balance reads (R09), on the fake Aave
world (whose R03 shows the Liquidity Layer receiving aUSDC) plus fake Sky contracts (see worlds.py)."""

import dataclasses
import datetime as dt
import json

import pytest

from ch1runs import qa
from ch1runs.abi import selector
from ch1runs.decode import decode_market_month
from ch1runs.logs import extract_market_month
from ch1runs.qa import _unmatched_rate_moves
from ch1runs.registry import Registry, build_registry
from ch1runs.sky import (
    R08,
    R09_BALANCES,
    R09_D3M,
    R09_SKY,
    annual_rate,
    build_sky_rates,
    build_sky_state_month,
    bytes32,
    find_holder_tokens,
    verify_sky_config,
)
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import UTC, to_unix

from conftest import utc
from worlds import CALLER, DSR_5, DSR_8, RAY, SSR_7, SSR_65, add_alm_supply, add_sky_world, make_aave_world


def build(settings, store):
    s = dataclasses.replace(settings, markets={"aave_core": settings.markets["aave_core"]}, comets={},
                            history_start=dt.date(2023, 9, 29), state_start=dt.date(2023, 9, 29),
                            extraction_end=dt.date(2023, 10, 2))
    client, _deploy, _change = make_aave_world(s)
    chain = client.chain

    def blk(day, hour):
        target = to_unix(utc(2023, *day, hour))
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= target)

    w = {"alm": blk((9, 29), 10), "dsr": blk((9, 30), 14), "ssr": blk((10, 1), 3)}
    add_alm_supply(s, client, w["alm"])
    add_sky_world(s, client, w["dsr"], w["ssr"])
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    build_registry(s, client, store, hidx, ["aave_core"])
    registry = Registry.from_store(store)
    for month in ("2023-09", "2023-10"):
        extract_market_month(s, client, store, registry, hidx, "aave_core", month)
        decode_market_month(s, store, registry, hidx, "aave_core", month)
    return s, client, hidx, registry, w


def test_sky_offline(settings, store):
    s, client, hidx, registry, w = build(settings, store)

    # R08: the dsr change from the Pot's LogNote (not its drip or vow calls), the ssr change from sUSDS.
    assert build_sky_rates(s, client, store, hidx) == {"status": "built", "changes": 2, "unverified": 0,
                                                       "unexplained_daily_moves": 0}
    assert build_sky_rates(s, client, store, hidx) == {"status": "skipped (complete)"}
    r08 = store.read(store.partition(R08)).to_pylist()
    dsr, ssr = r08
    assert (dsr["rate"], dsr["block_number"], dsr["old_value"], dsr["new_value"]) == \
        ("dsr", w["dsr"], str(DSR_5), str(DSR_8))
    assert dsr["caller"] == CALLER and dsr["verified"] and dsr["hour_utc"].hour == 14
    assert abs(dsr["new_annual_rate"] - 0.08) < 1e-9 and abs(dsr["old_annual_rate"] - 0.05) < 1e-9
    assert (ssr["rate"], ssr["old_value"], ssr["new_value"], ssr["caller"]) == ("ssr", str(SSR_65), str(SSR_7), None)
    assert abs(ssr["new_annual_rate"] - 0.07) < 1e-9

    # R09
    pairs = find_holder_tokens(store, registry, s.sky.holders)
    assert [(p["holder_label"], p["symbol"], p["first_transfer_block"]) for p in pairs] == \
        [("alm_proxy", "USDC", w["alm"])]
    notes = verify_sky_config(s, client, hidx.block_before(hidx.last_unix))
    assert len(notes) == 1 and notes[0].startswith("DIRECT-SPK-AAVE-LIDO-USDS: not initialised")
    for month in ("2023-09", "2023-10"):
        assert build_sky_state_month(s, client, store, hidx, pairs, month)["status"] == "built"
    assert build_sky_state_month(s, client, store, hidx, pairs, "2023-10")["status"] == "skipped (complete)"
    n = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1))
    hourly = store.read_all(R09_SKY).to_pylist()
    assert len(hourly) == n and all(r["failed_reads"] is None for r in hourly)
    assert {r["dsr"] for r in hourly if r["block_number"] < w["dsr"]} == {str(DSR_5)}
    assert {r["dsr"] for r in hourly if r["block_number"] >= w["dsr"]} == {str(DSR_8)}
    assert abs(hourly[-1]["ssr_annual"] - 0.07) < 1e-9
    vaults = store.read_all(R09_D3M).to_pylist()
    assert len(vaults) == 2 * n  # the Aave Prime D3M is not onboarded on the fake chain
    spark = next(r for r in vaults if r["ilk"] == "DIRECT-SPARK-DAI")
    assert spark["debt"] == str(600_000_000 * 10**18) and spark["line"] == str(1_000_000_000 * 10**18)
    assert spark["hub_pool"] == spark["urn"] and spark["urn_art"] == spark["art"]
    assert spark["autoline_line"] == str(2_000_000_000 * 10**18) and spark["autoline_ttl"] == 86400
    allocator = next(r for r in vaults if r["ilk"] == "ALLOCATOR-SPARK-A")
    assert allocator["debt"] == str(2_000_000_000 * 10**18 * 105 * 10**25 // RAY) and allocator["hub_pool"] is None
    balances = store.read_all(R09_BALANCES).to_pylist()
    assert balances and {r["balance"] for r in balances} == {str(3_000_000 * 10**6)}
    assert min(r["block_number"] for r in balances) >= w["alm"] and not any(r["failed"] for r in balances)

    assert qa.qa_sky(s, store, hidx)


def test_a_rate_change_missing_from_the_logs_is_caught(settings, store):
    """An endpoint that drops the Pot's log: the daily readings show a move that R08 cannot explain."""
    s, client, hidx, _registry, _w = build(settings, store)
    pot = s.sky.pot.lower()
    client.logs = [x for x in client.logs if x["address"].lower() != pot]
    out = build_sky_rates(s, client, store, hidx)
    assert out["changes"] == 1 and out["unexplained_daily_moves"] == 1
    assert build_sky_rates(s, client, store, hidx)["status"] == "built"  # not skipped while unexplained
    assert not qa.qa_sky(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk4_sky.json").read_text())
    failed = [c["check"] for c in report["checks"] if not c["pass"]]
    assert failed == ["every daily move of dsr or ssr since the start of the index has a logged change",
                      "R09 present"]  # R09 is not built in this test


def test_wrong_urn_in_config_stops(settings, store):
    s, client, hidx, _registry, _w = build(settings, store)
    urn = next(i.urn for i in s.sky.ilks if i.ilk == "DIRECT-SPARK-DAI")
    client.register(urn, selector("ilk()"), lambda a, b: bytes32("DIRECT-AAVEV2-DAI"))
    with pytest.raises(SystemExit, match="reports ilk 'DIRECT-AAVEV2-DAI'"):
        verify_sky_config(s, client, hidx.block_before(hidx.last_unix))


def test_rate_moves_without_a_logged_change_are_flagged():
    t0 = dt.datetime(2024, 1, 1, tzinfo=UTC)
    hourly = [{"snapshot_utc": t0 + dt.timedelta(hours=i), "block_number": 100 + 300 * i,
               "dsr": "1" if i < 2 else "2", "ssr": None} for i in range(4)]
    assert _unmatched_rate_moves(hourly, [{"rate": "dsr", "block_number": 650}]) == []
    assert _unmatched_rate_moves(hourly, [{"rate": "dsr", "block_number": 900}]) == [
        {"rate": "dsr", "hour": "2024-01-01T02:00:00Z", "from": "1", "to": "2"}]


def test_annual_rate():
    assert abs(annual_rate(DSR_5) - 0.05) < 1e-9 and annual_rate(RAY) == 0.0 and annual_rate(None) is None
