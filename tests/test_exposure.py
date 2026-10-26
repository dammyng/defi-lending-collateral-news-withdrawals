"""Chunk 9, exposure shares and the debt pushed near liquidation (D4), in the world of `exposure_world`."""

import exposure_world as X
import pytest

from ch1runs.exposure import D4, D4_HOURLY, UNBACKED, build_exposure
from ch1runs.timeindex import HourIndex


def _daily(store, market):
    rows = store.read(store.partition(D4, market=market, month="2023-10")).to_pylist()
    return {(r["reserve"], r["collateral"]): r for r in rows if int(r["snapshot_utc"].timestamp()) == X.OCT}


def test_shares_split_each_debt_by_value_times_threshold(settings):
    win, store = X.build(settings)
    out = build_exposure(win, store, HourIndex.from_store(store))
    assert {o["status"] for o in out} == {"built"}
    d = _daily(store, "aave_core")
    usdc_debt = 12_000 + 1_770 + 100
    assert d[(X.USDC, X.WETH)]["pool_debt_usd"] == pytest.approx(usdc_debt)
    assert d[(X.USDC, X.WETH)]["backed_usd"] == pytest.approx(12_000)        # A
    assert d[(X.USDC, X.WST)]["backed_usd"] == pytest.approx(1_770)          # F
    assert d[(X.USDC, UNBACKED)]["backed_usd"] == pytest.approx(100)         # U: WETH supplied, not collateral
    assert d[(X.USDC, UNBACKED)]["near_liquidation_usd"] == pytest.approx(100)
    assert d[(X.USDC, X.WST)]["near_liquidation_usd"] == pytest.approx(0)    # F at 1.0525: not yet
    b_usdc = 8_000 * 7_800 / (7_800 + 2_300 * 0.81)                          # B's debt, split by value x threshold
    assert d[(X.WETH, X.USDC)]["backed_usd"] == pytest.approx(b_usdc)
    assert d[(X.WETH, X.WST)]["backed_usd"] == pytest.approx(8_000 - b_usdc + 20_600)
    assert d[(X.WETH, X.WST)]["near_liquidation_usd"] == pytest.approx(20_600)  # E, in e-mode at 93%: 1.038
    assert d[(X.WETH, X.WST)]["borrowers"] == 2
    for pool in (X.USDC, X.WETH):
        assert sum(r["share"] for (j, _k), r in d.items() if j == pool) == pytest.approx(1.0)
    c = _daily(store, "comet_usdc")
    assert c[(X.USDC, X.WETH)]["backed_usd"] == pytest.approx(1_100) and c[(X.USDC, X.WETH)]["share"] == 1.0


def test_the_hour_s_prices_push_debt_near_liquidation(settings):
    win, store = X.build(settings)
    build_exposure(win, store, HourIndex.from_store(store))
    rows = store.read(store.partition(D4_HOURLY, market="aave_core", month="2023-10")).to_pylist()
    h = {(r["reserve"], int(r["hour_utc"].timestamp())): r for r in rows}
    usdc_debt = 12_000 + 1_770 + 100
    before, fall, after = (h[(X.USDC, X.FALL_HOUR + k * X.HOUR)] for k in (-1, 0, 1))
    assert before["zone"] == pytest.approx(100 / usdc_debt) and before["zone_in"] == 0
    assert fall["zone_in"] == pytest.approx(1_770 / usdc_debt) and fall["zone_out"] == 0   # F crosses 1.05
    assert after["zone"] == pytest.approx(1_870 / usdc_debt) and after["zone_in"] == 0
    assert fall["zone_in_oracle"] == 0                                         # the oracle did not move
    # U's debt has no collateral: open to liquidation and underwater all along; F stays above both
    assert fall["liq"] == fall["under"] == pytest.approx(100 / usdc_debt)
    assert fall["liq_in"] == fall["under_in"] == 0
    assert h[(X.WETH, X.FALL_HOUR)]["zone_in"] == 0                            # E was in the zone already
    # a new day, a new snapshot: at market prices F is still within 5% of liquidation (WST stays 2% below its
    # oracle), so it does not enter the zone again; at the oracle's it is outside
    nxt = h[(X.USDC, X.OCT + 24 * X.HOUR)]
    assert nxt["zone"] == pytest.approx(1_870 / usdc_debt) and nxt["zone_in"] == 0
    assert nxt["zone_oracle"] == pytest.approx(100 / usdc_debt)
    assert len({int(r["hour_utc"].timestamp()) for r in rows}) == 31 * 24


def test_an_hour_without_a_market_return_moves_by_the_oracle_s(settings):
    win, store = X.build(settings)
    build_exposure(win, store, HourIndex.from_store(store))
    rows = store.read(store.partition(D4_HOURLY, market="aave_core", month="2023-10")).to_pylist()
    h = {(r["reserve"], int(r["hour_utc"].timestamp())): r for r in rows}
    gap = h[(X.USDC, X.GAP_HOUR)]
    usdc_debt = 12_000 + 1_770 + 100
    assert gap["liq_in"] == pytest.approx(1_770 / usdc_debt)                   # F: 2,254 x 0.81 / 1,770 x 0.96
    assert gap["zone_in_oracle"] == pytest.approx(1_770 / usdc_debt) and gap["liq_in_oracle"] == 0
    assert h[(X.USDC, X.GAP_HOUR + X.HOUR)]["liq"] == pytest.approx((100 + 1_770) / usdc_debt)
    weth = h[(X.WETH, X.GAP_HOUR)]                                             # E, in e-mode: 1.018 x 0.96
    assert weth["liq_in"] == pytest.approx(20_600 / 28_600) and weth["liq_in_oracle"] == pytest.approx(
        20_600 / 28_600)


def test_debt_that_bounces_out_of_a_zone_and_back_enters_it_once_a_day(settings):
    win, store = X.build(settings)
    build_exposure(win, store, HourIndex.from_store(store))
    rows = store.read(store.partition(D4_HOURLY, market="aave_core", month="2023-10")).to_pylist()
    h = {(r["reserve"], int(r["hour_utc"].timestamp())): r for r in rows}
    usdc_debt = 12_000 + 1_770 + 100
    up, down = h[(X.USDC, X.BOUNCE_HOUR)], h[(X.USDC, X.BOUNCE_HOUR + X.HOUR)]
    assert up["zone_out"] == pytest.approx(1_770 / usdc_debt)                 # F: 1.0315 x 1.03 > 1.05
    assert down["zone_in"] == 0                                               # back, but in the zone at 00:00
    assert h[(X.USDC, X.BOUNCE_HOUR + 2 * X.HOUR)]["zone"] == pytest.approx(1_870 / usdc_debt)


def test_a_month_is_rebuilt_only_when_an_input_changes(settings):
    win, store = X.build(settings)
    hidx = HourIndex.from_store(store)
    assert {o["status"] for o in build_exposure(win, store, hidx)} == {"built"}
    assert {o["status"] for o in build_exposure(win, store, hidx)} == {"skipped (complete)"}


def test_the_checks_pass_and_list_the_hand_check(settings):
    import json

    from ch1runs.qa_exposure import qa_exposure

    win, store = X.build(settings)
    hidx = HourIndex.from_store(store)
    build_exposure(win, store, hidx)
    assert qa_exposure(win, store, hidx)
    report = json.loads((win.reports_dir / "qa" / "chunk9_exposure.json").read_text())
    assert all(c["pass"] for c in report["checks"])


def test_the_hand_check_worksheet_is_never_overwritten(settings, monkeypatch):
    import csv

    import ch1runs.qa_exposure as QE

    monkeypatch.setattr(QE, "HAND_DATES", ("2023-10-01",))
    monkeypatch.setattr(QE, "MAIN_POOLS", ("USDC", "WETH", "WST"))
    win, store = X.build(settings)
    hidx = HourIndex.from_store(store)
    build_exposure(win, store, hidx)
    QE.qa_exposure(win, store, hidx)
    path = win.reports_dir / "hand_checks" / "d4_largest_collateral.csv"
    rows = list(csv.DictReader(path.open()))
    assert {r["pool"] for r in rows} == {"USDC", "WETH"} and all(r["matches_dashboard"] == "" for r in rows)
    rows[0]["matches_dashboard"] = "yes"                                   # filled in by hand
    QE._write_rows(path, rows)
    QE.qa_exposure(win, store, hidx)
    assert next(iter(csv.DictReader(path.open())))["matches_dashboard"] == "yes"
    assert not (path.parent / "d4_largest_collateral_current.csv").exists()
    rows[0]["collateral_1"] = "WETH 1.0%"                                 # figures that are not D4's
    QE._write_rows(path, rows)
    assert QE.qa_exposure(win, store, hidx)
    assert next(iter(csv.DictReader(path.open())))["collateral_1"] == "WETH 1.0%"
    assert (path.parent / "d4_largest_collateral_current.csv").is_file()
