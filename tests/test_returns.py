"""Chunk 9, asset returns (D5) and the episodes of oracle divergence, in the simulated world of `price_world`."""

import dataclasses
import datetime as dt
import math

import numpy as np
import pyarrow as pa
import pytest

from ch1runs.config import Episode
from ch1runs.prices_usd import UsdPrices, in_months, month_of
from ch1runs.returns import (
    D5,
    D5_FIVE,
    EPISODES_FILE,
    build_returns,
    find_episodes,
    load_episodes,
)
from ch1runs.util import to_unix, unix_seconds

from conftest import utc
from price_world import CBBTC, PT, RSETH, WETH, WSTETH, priced_world, write_minutes, write_oracle

H = 3600
ETH = 2001.0 * 0.9995


def _rows(store, month="2024-01"):
    t = store.read(store.partition(D5, month=month))
    out = {}
    for r in t.to_pylist():
        out[(r["key"], int(r["hour_utc"].timestamp()))] = r
    return out


def test_prices_returns_oracle_and_paths(settings, store):
    s, _client, hidx = priced_world(settings, store)
    build_returns(s, store, hidx)
    rows = _rows(store)
    t0 = to_unix(utc(2024, 1, 1, 12))
    times = np.array(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1), dtype=np.int64)
    usd = UsdPrices(s, store, times)
    k = int(np.searchsorted(times, t0))
    for key in ("WETH", "wstETH", "cbBTC", "rsETH", "PT-sUSDE-25SEP2025"):
        r = rows[(key, t0)]
        assert r["price_usd"] == pytest.approx(usd.usd(key)[0][k])
        # prices are constant in this world, but for the PT, which accrues at its implied rate (10% a year)
        drift = 0.10 * H / (365 * 86400) if key.startswith("PT-") else 0.0
        assert r["log_return"] == pytest.approx(drift, abs=1e-9)
        assert r["adverse"] == pytest.approx(0.0, abs=1e-9) and r["favourable"] == pytest.approx(drift, abs=1e-9)
    assert rows[("WETH", t0)]["path"] == "binance:ETHUSDT"
    assert rows[("wstETH", t0)]["path"] == "binance:ETHUSDT"   # a Curve pool against native ether
    assert rows[("cbBTC", t0)]["path"] == "binance:WBTCBTC"    # priced against WBTC, which Binance prices in BTC
    assert rows[("PT-sUSDE-25SEP2025", t0)]["path"] == "binance:USDEUSDT"
    assert rows[("USDC", t0)]["own_depeg"] == pytest.approx(abs(math.log(rows[("USDC", t0)]["price_usd"])))
    assert rows[("WETH", t0)]["own_depeg"] is None
    w = rows[("wstETH", t0)]
    assert w["oracle_usd"] == pytest.approx(ETH * 1.15, rel=1e-6) and w["oracle_source"] == "aave_core"
    assert w["oracle_gap"] == pytest.approx(math.log(w["price_usd"] / w["oracle_usd"]))
    assert w["material"] and w["collateral"] and not w["below_oracle"]  # $2.3bn supplied, 80% threshold
    assert not rows[("USDC", t0)]["material"]  # no oracle for it in this world
    # the last hour has no end price, so no return
    last = max(t for (key, t) in rows if key == "WETH")
    assert rows[("WETH", last)]["log_return"] is None
    first = min(t for (key, t) in rows if key == "WETH")
    assert first == to_unix(utc(2024, 1, 1, 1))


def test_five_minute_bars_time_the_fall_within_the_hour(settings, store):
    s, _client, hidx = priced_world(settings, store)
    shock = to_unix(utc(2024, 1, 1, 10))

    def eth(t):  # 2% lower from 10:11 on 1 January
        return 2001.0 * (0.98 if t >= shock + 11 * 60 else 1.0)

    write_minutes(store, "binance", "ETHUSDT", hidx.first_unix - 3600, hidx.last_unix + 60, eth)
    build_returns(s, store, hidx)
    five = store.read(store.partition(D5_FIVE, month="2024-01"))
    rows = {(r["path"], int(r["hour_utc"].timestamp())): r for r in five.to_pylist()}
    r = rows[("binance:ETHUSDT", shock)]
    assert r["adverse_bar"] == 2  # the bar from 10:10 to 10:15
    assert r["r5"][2] == pytest.approx(math.log(0.98))
    assert sum(r["r5"]) == pytest.approx(math.log(0.98))
    assert rows[("binance:ETHUSDT", shock + H)]["adverse_bar"] is None  # nothing fell the hour after
    d5 = _rows(store)
    assert d5[("WETH", shock)]["log_return"] == pytest.approx(math.log(0.98))
    assert d5[("WETH", shock)]["adverse"] == pytest.approx(-math.log(0.98))


def _gap_world(settings, store, episodes=()):
    """wstETH's oracle 10% above its market price for seven hours from 05:00 on 2 January."""
    s, _client, hidx = priced_world(settings, store)
    lo, hi = to_unix(utc(2024, 1, 2, 5)), to_unix(utc(2024, 1, 2, 12))

    def wst_oracle(t):
        return ETH * 1.169 * (1.10 if lo <= t < hi else 1.0)

    write_oracle(store, hidx, {WSTETH: (wst_oracle, 1_000_000), RSETH: (ETH * 1.04, 10_000), WETH: (ETH, 5_000_000),
                               CBBTC: (42_000.0, 1_000), PT: (0.95, 100_000_000)})
    return dataclasses.replace(s, episodes=tuple(episodes), episode_pad_hours=24), hidx, lo, hi


def test_seven_hours_below_the_oracle_open_an_episode(settings, store):
    s, hidx, lo, hi = _gap_world(settings, store)
    build_returns(s, store, hidx)
    rows = _rows(store)
    flagged = sorted(t for (key, t), r in rows.items() if key == "wstETH" and r["below_oracle"])
    assert flagged == list(range(lo, hi, H))
    eps = store.read(store.file(*EPISODES_FILE)).to_pylist()
    rule = [e for e in eps if e["source"] == "rule"]
    assert len(rule) == 1
    e = rule[0]
    assert e["episode"] == "oracle_gap_wsteth_2024_01_02" and e["assets"] == ["wstETH"]
    assert e["first_day"] == dt.date(2024, 1, 2) and e["last_day"] == dt.date(2024, 1, 2)
    assert int(e["end_utc"].timestamp()) == to_unix(utc(2024, 1, 4))  # the day's end plus 24 hours
    assert e["flagged_hours"] == 7 and e["deepest_gap"] == pytest.approx(math.log(1 / 1.10), rel=1e-3)
    assert {x["episode"] for x in load_episodes(store)} == {e["episode"]}


def test_a_run_inside_a_named_episode_is_absorbed(settings, store):
    named = Episode("test_episode", utc(2024, 1, 2), utc(2024, 1, 4), "a named episode")
    s, hidx, _lo, _hi = _gap_world(settings, store, episodes=[named])
    build_returns(s, store, hidx)
    eps = store.read(store.file(*EPISODES_FILE)).to_pylist()
    assert [e["source"] for e in eps] == ["named"]
    assert eps[0]["absorbed"].startswith("wstETH: 2024-01-02T05:00:00Z to 2024-01-02T11:00:00Z, 7 hours")


def _flagged(rows):
    return pa.table({"key": [k for k, _t, _g in rows],
                     "hour_utc": pa.array([t for _k, t, _g in rows], pa.int64()).cast(pa.timestamp("s", tz="UTC")),
                     "oracle_gap": [g for _k, _t, g in rows]})


def test_episode_rule_splits_straddling_runs_and_joins_close_ones(settings):
    day = to_unix(utc(2026, 4, 18))
    named = Episode("exploit", utc(2026, 4, 18), utc(2026, 4, 21), "18 and 19 April, padded")  # [18 Apr, 21 Apr)
    s = dataclasses.replace(settings, episodes=(named,), episode_pad_hours=24)
    rows = [("rsETH", day + 2 * 86400 + 20 * H + k * H, -0.2) for k in range(10)]   # 20 Apr 20:00 to 21 Apr 05:00
    rows += [("ezETH", day + 3 * 86400 + 20 * H + k * H, -0.07) for k in range(6)]   # 21 Apr 20:00, 14 hours later
    rows += [("weETH", day + 10 * 86400 + k * H, -0.06) for k in range(5)]            # five hours only: no run
    rows += [("cbBTC", day + 20 * 86400 + k * H, -0.06) for k in range(6)]            # 8 May, alone
    out = find_episodes(s, _flagged(rows))
    named_row = next(r for r in out if r["source"] == "named")
    assert named_row["absorbed"].startswith("rsETH: 2026-04-20T20:00:00Z to 2026-04-20T23:00:00Z, 4 hours")
    rule = [r for r in out if r["source"] == "rule"]
    assert [r["episode"] for r in rule] == ["oracle_gap_ezeth_rseth_2026_04_21", "oracle_gap_cbbtc_2026_05_08"]
    joined = rule[0]
    assert joined["assets"] == ["ezETH", "rsETH"] and joined["flagged_hours"] == 6 + 6
    assert joined["first_flagged_utc"] == day + 3 * 86400 and joined["last_flagged_utc"] == day + 3 * 86400 + 25 * H
    assert joined["first_day"] == dt.date(2026, 4, 21) and joined["last_day"] == dt.date(2026, 4, 22)
    assert joined["deepest_gap"] == pytest.approx(-0.2)


def test_month_filters_keep_files_without_a_month(tmp_path):
    a, b, c = (tmp_path / "x/month=2024-01/part-0.parquet", tmp_path / "x/month=2024-03/part-0.parquet",
               tmp_path / "registry/assets.parquet")
    assert month_of(a) == "2024-01" and month_of(c) is None
    assert in_months([a, b, c], ("2024-02", "2024-03")) == [b, c]
    assert in_months([a, b, c], None) == [a, b, c]


def test_a_month_is_rebuilt_only_when_an_input_changes(settings, store):
    s, _client, hidx = priced_world(settings, store)
    assert build_returns(s, store, hidx)[0]["status"] == "built"
    assert build_returns(s, store, hidx)[0]["status"] == "skipped (complete)"
    write_minutes(store, "coinbase", "ETH-USD", hidx.first_unix - 3600, hidx.last_unix + 60, lambda t: 2000.5)
    assert build_returns(s, store, hidx)[0]["status"] == "built"
    hours = unix_seconds(store.read(store.partition(D5, month="2024-01"), columns=["hour_utc"]).column("hour_utc"))
    assert hours.min() == to_unix(utc(2024, 1, 1, 1))


def _r04(store, market, rows):
    from ch1runs.emode import R04

    cols = ["block_number", "log_index", "event", "asset", "category_id", "parameter", "new_value"]
    store.write(pa.table({c: [r[i] for r in rows] for i, c in enumerate(cols)}),
                store.partition(R04, market=market, month="2024-01"), name="R04")


def test_emode_thresholds_follow_the_legacy_category_then_the_bitmap(store):
    from ch1runs.emode import EModes

    a, b = "0x" + "aa" * 20, "0x" + "bb" * 20
    _r04(store, "aave_core", [
        (100, 1, "EModeCategoryAdded", None, 1, "liquidation_threshold", "9300"),
        (100, 2, "EModeCategoryAdded", None, 1, "label", "ETH correlated"),
        (101, 1, "EModeAssetCategoryChanged", a, None, "category_id", "1"),
        (200, 5, "EModeCategoryAdded", None, 1, "liquidation_threshold", "9500"),
        (300, 1, "AssetCollateralInEModeChanged", a, 1, "collateral", "true"),   # the v3.2 upgrade
        (300, 2, "EModeCategoryAdded", None, 2, "liquidation_threshold", "9200"),
        (300, 3, "AssetCollateralInEModeChanged", b, 2, "collateral", "true"),
        (400, 1, "AssetCollateralInEModeChanged", b, 2, "collateral", "false"),
    ])
    m = EModes(store, "aave_core")
    assert m.labels[1] == "ETH correlated" and m.bitmap_from == 300
    assert m.category_lt(1, 99) == 0 and m.category_lt(1, 150) == 9300 and m.category_lt(1, 200) == 9500
    assert m.is_collateral(1, a, 150) and not m.is_collateral(1, b, 150)       # its own category, by event
    assert m.is_collateral(1, a, 150, legacy=0) is False                       # R05's reading wins where given
    assert m.threshold(1, a, 250, reserve_lt=8100) == 9500 and m.threshold(0, a, 250, reserve_lt=8100) == 8100
    assert m.threshold(2, b, 350, reserve_lt=0) == 9200                        # collateral only through e-mode
    assert m.threshold(2, b, 400, reserve_lt=0) == 0                           # taken off the bitmap
    assert m.collateral_spans() == {a: [(300, None, 1)], b: [(300, 400, 2)]}


def test_the_checks_pass_on_a_clean_build_and_catch_a_stale_month(settings, store):
    import json

    from ch1runs.qa_returns import qa_returns

    s, _client, hidx = priced_world(settings, store)
    build_returns(s, store, hidx)
    assert qa_returns(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk9_returns.json").read_text())
    assert all(c["pass"] for c in report["checks"])
    write_minutes(store, "coinbase", "ETH-USD", hidx.first_unix - 3600, hidx.last_unix + 60, lambda t: 2000.5)
    assert not qa_returns(s, store, hidx)  # an input changed since the month was built
