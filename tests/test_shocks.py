"""Chunk 9, the panel's shocks (D6_shocks), in the world of `exposure_world`: WST falls 2% from 05:00 to 06:00
on 1 October in the market, while its oracle stays put."""

import math

import exposure_world as X
import pytest

from ch1runs.exposure import build_exposure
from ch1runs.shocks import D6_SHOCKS, build_month
from ch1runs.timeindex import HourIndex


def _rows(store, market="aave_core"):
    rows = store.read(store.partition(D6_SHOCKS, market=market, month="2023-10")).to_pylist()
    return {(r["reserve"], int(r["hour_utc"].timestamp())): r for r in rows}


def test_s1_weights_the_hour_s_moves_by_the_day_s_shares(settings):
    win, store = X.build(settings)
    hidx = HourIndex.from_store(store)
    build_exposure(win, store, hidx)
    out = build_month(win, store, hidx, "aave_core", "2023-10", {X.USDC: "USDC", X.WETH: "WETH", X.WST: "WST"})
    assert out["status"] == "built"
    rows = _rows(store)
    usdc_debt = 12_000 + 1_770 + 100
    fall = rows[(X.USDC, X.FALL_HOUR)]
    s_wst = 1_770 / usdc_debt
    assert fall["s1"] == pytest.approx(100 * s_wst * -math.log(0.98))
    assert fall["favourable"] == 0 and fall["s1_oracle"] == 0          # the oracle did not move
    assert fall["s2"] == pytest.approx(100 * 1_770 / usdc_debt)         # the design's band: F within 5% of it
    assert fall["s2_liq"] == 0 and fall["s2_underwater"] == 0            # but not open to liquidation
    assert fall["s2_oracle"] == 0                                        # the oracle did not move
    assert fall["zone_share"] == fall["liq_share"] == pytest.approx(100 * 100 / usdc_debt)  # U's, backed by nothing
    assert fall["s1_w7"] is None                                         # no shares a week before 1 October
    assert fall["vol24"] == pytest.approx(fall["s1"])                    # the only move of the day so far
    assert rows[(X.USDC, X.FALL_HOUR + X.HOUR)]["s1_prev24"] == pytest.approx(fall["s1"])
    assert rows[(X.USDC, X.FALL_HOUR - X.HOUR)]["s1"] == 0
    assert fall["unpriced_share"] == 0 and fall["adverse_bar"] is None  # no 5-minute bars in this world
    b_usdc = 8_000 * 7_800 / (7_800 + 2_300 * 0.81)
    weth = rows[(X.WETH, X.FALL_HOUR)]
    assert weth["s1"] == pytest.approx(100 * (28_600 - b_usdc) / 28_600 * -math.log(0.98))
    assert rows[(X.USDC, X.FALL_HOUR + 8 * 24 * X.HOUR)]["s1_w7"] == 0     # a week on: the shares of 2 October
    # 3 October, 10:00: WST has no market return (12.8% of the USDC pool's exposure, over the 5% limit), and its
    # oracle falls 4%: the shocks are missing, the fill versions move WST by its oracle
    gap = rows[(X.USDC, X.GAP_HOUR)]
    assert gap["s1"] is None and gap["s2"] is None and gap["unpriced_share"] == pytest.approx(s_wst)
    assert gap["s1_fill"] == pytest.approx(100 * s_wst * -math.log(0.96))
    assert gap["s2_fill"] == 0                                               # F and E within 5% since midnight
    assert gap["zone_share"] is None                                         # missing with the shocks
    assert rows[(X.WETH, X.GAP_HOUR)]["s2_fill"] == 0
    assert rows[(X.USDC, X.GAP_HOUR + X.HOUR)]["s1_fill"] == 0


def test_the_shock_checks_pass(settings):
    import json

    from ch1runs.qa_panel import qa_shocks
    from ch1runs.shocks import build_shocks

    win, store = X.build(settings)
    hidx = HourIndex.from_store(store)
    build_exposure(win, store, hidx)
    assert {o["status"] for o in build_shocks(win, store, hidx)} == {"built"}
    assert qa_shocks(win, store, hidx)
    report = json.loads((win.reports_dir / "qa" / "chunk9_shocks.json").read_text())
    assert all(c["pass"] for c in report["checks"])
    (again,) = [c for c in report["checks"] if c["check"].startswith("S1 recomputed")]
    assert again["detail"].startswith("0 of ")
