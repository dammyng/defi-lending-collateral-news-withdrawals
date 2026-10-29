"""Chunk 12's secondary hypotheses (ch1runs.secondary): the tools they share (fixed-b p-values, Student's t,
chi-squared, Holm), H1-S's and H2's estimators on panels with planted effects, H4's events, controls, borrowers and
stacked estimator, the family's table, the guard on the confirmatory window and the family's record. Needs the
analysis packages (pandas, DuckDB)."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
from test_analysis import START, USDC, WETH, _world  # noqa: E402

from ch1runs.analysis import blinding, estimation  # noqa: E402
from ch1runs.secondary import common, coverage, events, family, kink, record  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
HOUR = pd.Timedelta(hours=1)


def _panel(seed=3, pools=4, days=150, beta_c=0.0, bins=None, kink_at=0.8, su=0.0005):
    """A panel shaped as analysis.panel.load_panel's, with every term of equations (1), (1b) and (2): S1 an
    occasional adverse move, utilisation swinging round the kink, C lognormal, and y with the planted effects."""
    rng = np.random.default_rng(seed)
    out = []
    hours = pd.date_range("2024-04-01", periods=24 * days, freq="h", tz="UTC")
    n = len(hours)
    for j in range(pools):
        s = rng.exponential(0.5, n) * (rng.random(n) < 0.5)
        u = np.clip(kink_at + 0.12 * np.sin(np.arange(n) / 60 + j) + 0.03 * rng.standard_normal(n), 0.4, 0.985)
        c = np.exp(rng.normal(0.7, 0.4, n))
        f = pd.DataFrame({"pool": f"Core P{j}", "market": "aave_core", "reserve": f"0x{j:040x}", "hour_utc": hours,
                          "s": s, "utilisation": u, "u10": 10 * u, "coverage_shortfall": c,
                          "hours_of_cover": 100 / c, "kink": kink_at, "slope2": 0.6 + 0.2 * (np.arange(n) > n // 2),
                          "rate_regime": "vote", "s2": 0.1 * rng.random(n), "s_prev24": rng.exponential(0.5, n),
                          "y_prev24": rng.random(n) / 100, "y_prev168": rng.random(n) / 50,
                          "log_balance": 10 + rng.standard_normal(n), "own_depeg": np.nan,
                          "net_issuance_24h": np.nan, "stablecoin": False, "excluded": False,
                          "before_entry": False, "few_suppliers": False})
        f["s_u"], f["s2_u"], f["s_prev24_u"] = f["s"] * f["u10"], f["s2"] * f["u10"], f["s_prev24"] * f["u10"]
        y = 0.01 + su * f["s_u"] + beta_c * f["s"] * f["coverage_shortfall"] + 0.002 * rng.standard_normal(n)
        if bins:
            b = kink.kink_bin(f)
            for name, effect in bins.items():
                y = y + effect * f["s"] * (b == name)
        f["y"] = y
        f["pool_month"] = f["pool"] + " " + f["hour_utc"].dt.strftime("%Y-%m")
        out.append(f)
    df = pd.concat(out, ignore_index=True)
    df.attrs["window"] = "confirmatory"
    return df


def test_the_shared_tools():
    assert common.holm({"H1-S": 0.01, "H2": 0.04, "H3": None, "H4": 0.03}) == pytest.approx(
        {"H1-S": 0.04, "H2": 0.09, "H3": 1.0, "H4": 0.09})
    assert common.holm({"H1-S": 0.2, "H2": 0.01, "H3": 0.5, "H4": 0.6}) == pytest.approx(
        {"H1-S": 0.6, "H2": 0.04, "H3": 1.0, "H4": 1.0})
    assert common.chi2_sf(3.841459, 1) == pytest.approx(0.05, abs=1e-5)
    assert common.chi2_sf(35.1725, 23) == pytest.approx(0.05, abs=1e-4) and common.chi2_sf(0, 3) == 1.0
    assert common.t_p(1.959964, 100_000) == pytest.approx(0.05, abs=1e-4)
    assert common.t_p(2.0, 10) == pytest.approx(0.0734, abs=1e-3)
    m = round(48 / 21_900 * 1000)
    c = estimation.fixed_b_critical_values(m / 1000, (0.95,))[0.95]
    assert common.fixed_b_p(c, 21_900) == pytest.approx(0.05, abs=1e-4)
    assert common.fixed_b_p(0.0, 21_900) == 1.0 and common.fixed_b_p(50.0, 21_900) == 0.0


def test_h1s_recovers_beta_c_and_its_checks_run():
    df = _panel(beta_c=0.0006)
    r = coverage.estimate(df)
    assert abs(r["value"] - 0.0006) < 3 * r["se"] and r["p"] < 0.05 and r["pools"] == 4
    assert r["lower"] < r["value"] < r["upper"]
    null = coverage.estimate(_panel(seed=4, beta_c=0.0))
    assert abs(null["value"]) < 3 * null["se"]
    log = coverage.estimate(df, form="log")
    cover = coverage.estimate(df, form="log", source="hours_of_cover")
    assert log["value"] > 0 and cover["value"] < 0                    # less cover, the stronger response
    with pytest.raises(ValueError, match="levels or log"):
        coverage.terms(df, form="sqrt")


def test_h2_recovers_the_contrast_and_counts_the_bins():
    df = _panel(seed=5, bins={"near": 0.004, "above3": -0.002}, su=0.0)     # (2) has bins, no S x U
    r = kink.estimate(df)
    assert abs(r["value"] - (-0.006)) < 3 * r["se"] and r["p"] < 0.05
    assert set(r["betas"].index) == {kink.LABELS[b] for b in kink.OTHER}
    t = kink.hours_by_bin(df)
    assert t.loc["all"].sum() == len(estimation.sample(kink.terms(df), kink.EQ2)) and (t.loc["all"] > 0).all()
    d = pd.DataFrame({"utilisation": [0.5, 0.65, 0.76, 0.80, 0.83, 0.84, np.nan], "kink": 0.8})
    assert kink.kink_bin(d).tolist()[:6] == ["below20", "ref", "near", "above0", "above0", "above3"]
    assert pd.isna(kink.kink_bin(d).iloc[6])
    eq3 = kink.slope2(df)
    assert "value" in eq3 or "note" in eq3


def _long(stacks=80, effect=0.0005, pre_trend=0.0, seed=9):
    rng = np.random.default_rng(seed)
    rows = []
    w = 0
    for g in range(stacks):
        for c in range(4):
            ev = c == 0
            y = 0.001 + 0.0003 * rng.standard_normal(len(events.K)) + 0.0004 * rng.standard_normal()
            if ev:
                y = y + effect * (events.K >= 1) * (events.K <= 24) + pre_trend * (events.K < 0) * (events.K + 24)
            rows.append(pd.DataFrame({"stack": g, "window": w, "event": ev, "k": events.K, "y": y}))
            w += 1
    return pd.concat(rows, ignore_index=True)


def test_h4_estimator_recovers_the_day_s_added_outflow():
    r = events.estimate(_long())
    assert r["stacks"] == 80 and r["events"] == 80 and r["control windows"] == 240
    assert abs(r["value"] - 24 * 0.0005) < 3 * r["se"] and r["p"] < 0.01
    assert r["joint pre-trend df"] == 23 and r["joint pre-trend p"] > 0.001 and r["pre-trend p"] > 0.001
    assert r["theta"].loc[events.PRE].mean() == pytest.approx(0.0, abs=1e-12)
    null = events.estimate(_long(effect=0.0, seed=10))
    assert abs(null["value"]) < 3 * null["se"]
    trend = events.estimate(_long(effect=0.0, pre_trend=0.0001, seed=11))
    assert trend["pre-trend p"] < 0.01 and trend["joint pre-trend p"] < 0.01
    few = events.estimate(_long(stacks=10, seed=12))
    assert np.isnan(few["joint pre-trend wald"]) and np.isfinite(few["pre-trend p"])  # 9 < 23: no joint test
    one = events.estimate(_long(stacks=1, seed=13))                              # one stack: no clustered error
    assert np.isfinite(one["value"]) and np.isnan(one["se"]) and np.isnan(one["t"]) and np.isnan(one["p"])
    assert np.isnan(one["pre-trend se"]) and np.isnan(one["pre-trend p"])
    with pytest.raises(ValueError, match="no stack"):
        events.estimate(_long().iloc[0:0])


def _grid(days=40, spikes=(), gov=(), shock=None, util=0.6):
    hours = pd.date_range("2024-04-01", periods=24 * days, freq="h", tz="UTC")
    n = len(hours)
    du = np.full(n, 1e-5)                                  # small rises in every hour, and spikes in 1.5% at the end
    filler = n - 3 * np.arange(1, int(0.015 * n) + 1)      # so that the 99th percentile is a spike's
    for h in (*spikes, *filler):
        du[h] = 0.02
    df = pd.DataFrame({"pool": "Core USDC", "market": "aave_core", "reserve": USDC, "hour_utc": hours,
                       "du_borrow": du, "utilisation": util + 0.001 * np.sin(np.arange(n)), "supply": 1e6,
                       "s": 0.1, "excluded": False, "governance_action": False, "before_entry": False,
                       "few_suppliers": False, "outflow_1h": 0.001})
    df.loc[list(gov), "governance_action"] = True
    if shock is not None:
        df.loc[shock, "s"] = 5.0
    df.attrs["window"] = "confirmatory"
    return df


def test_h4_candidates_bursts_and_the_window_s_conditions():
    df = _grid(spikes=(200, 201, 210, 400, 600, 800), gov=(640,), shock=390)
    thr = events.thresholds(df, pilot=False)
    c = events.candidates(df, thr, pilot=False).set_index(events.candidates(df, thr, pilot=False)["hour_utc"].map(
        lambda t: int((t - df["hour_utc"].iloc[0]) / HOUR)))
    assert {200, 201, 210, 400, 600, 800} <= set(c.index)
    assert c.loc[200, "first_of_burst"] and not c.loc[201, "first_of_burst"] and not c.loc[210, "first_of_burst"]
    assert not c.loc[400, "s_ok"] and c.loc[200, "s_ok"]                         # a shock 10 hours before 400
    assert not c.loc[600, "window_ok"] and c.loc[800, "window_ok"]               # governance 40 hours after 600
    late = events.candidates(_grid(spikes=(950,)), thr, pilot=False)
    assert not late.set_index("hour_utc").iloc[-1]["window_ok"]                    # the window runs past the data


def test_h4_controls_match_the_hour_of_the_week_and_utilisation():
    df = _grid(days=80, spikes=(24 * 30 + 5,))
    thr = events.thresholds(df, pilot=False)
    cands = events.candidates(df, thr, pilot=False)
    ev = cands[cands["hour_utc"] == df["hour_utc"].iloc[24 * 30 + 5]]
    assert ev["first_of_burst"].all() and len(ev) == 1
    w = events.controls(df, ev.reset_index(drop=True), cands, thr, pilot=False)
    con = w[~w["event"]]
    t0 = ev["hour_utc"].iloc[0]
    assert 1 <= len(con) <= events.CONTROLS and (w["event"].sum() == 1)
    assert all(h.dayofweek == t0.dayofweek and h.hour == t0.hour for h in con["hour_utc"])
    assert all(abs((h - t0) / HOUR) % 168 == 0 for h in con["hour_utc"])
    long = events.stacked(df, w, pilot=False)
    assert set(long["window"]) == set(range(len(w))) and len(long) == len(w) * len(events.K)
    daily = events.controls(df, ev.reset_index(drop=True), cands, thr, pilot=False, by_week=False)
    near = daily[~daily["event"]]                                              # the same hour of the day: nearer
    assert len(near) == events.CONTROLS and all(h.hour == t0.hour for h in near["hour_utc"])
    assert max(abs((h - t0) / HOUR) for h in near["hour_utc"]) < max(abs((h - t0) / HOUR) for h in con["hour_utc"])


def test_h4_borrowers_who_supply_the_asset_are_told_apart(settings, store):
    t0 = pd.Timestamp("2024-04-10 12:00", tz="UTC")
    month = "2024-04"
    store.write(pa.Table.from_pylist([{"market": "aave_core", "reserve": USDC, "decimals": 6}]),
                store.file("registry", "reserves.parquet"), name="registry_reserves")
    store.write(pa.Table.from_pylist([{"boundary_utc": t0.to_pydatetime(), "last_block_before": 1000}]),
                store.partition("raw/R01_hour_blocks", month=month), name="R01")
    a, b, c = "0x" + "a1" * 20, "0x" + "b2" * 20, "0x" + "c3" * 20
    ray = Decimal(10) ** 27
    d1 = pa.Table.from_pylist([
        {"hour_utc": t0.to_pydatetime(), "reserve": USDC, "token_type": "vdebt", "owner": a, "channel": "borrow",
         "scaled_change": Decimal(5_000_000), "index": ray},                     # 5 USDC by a, a supplier (D2)
        {"hour_utc": t0.to_pydatetime(), "reserve": USDC, "token_type": "vdebt", "owner": b, "channel": "borrow",
         "scaled_change": Decimal(2_000_000), "index": ray},                     # 2 USDC by b, who deposits too
        {"hour_utc": t0.to_pydatetime(), "reserve": USDC, "token_type": "atoken", "owner": b, "channel": "deposit",
         "scaled_change": Decimal(1), "index": ray},
        {"hour_utc": t0.to_pydatetime(), "reserve": USDC, "token_type": "vdebt", "owner": c, "channel": "borrow",
         "scaled_change": Decimal(3_000_000), "index": ray * 2}],                # 6 USDC by c, who supplies none
        schema=pa.schema([("hour_utc", pa.timestamp("s", tz="UTC")), ("reserve", pa.string()),
                          ("token_type", pa.string()), ("owner", pa.string()), ("channel", pa.string()),
                          ("scaled_change", pa.decimal128(38, 0)), ("index", pa.decimal128(38, 0))]))
    store.write(d1, store.partition("derived/D1_ledger", market="aave_core", month=month), name="D1")
    d2 = pa.Table.from_pylist([
        {"owner": a, "reserve": USDC, "kind": "reserve", "valid_from_block": 900, "valid_from_tx": 3,
         "valid_to_block": None, "supply": Decimal(10)},
        {"owner": c, "reserve": USDC, "kind": "reserve", "valid_from_block": 900, "valid_from_tx": 3,
         "valid_to_block": 999, "supply": Decimal(10)}],                          # c's supply ended before the hour
        schema=pa.schema([("owner", pa.string()), ("reserve", pa.string()), ("kind", pa.string()),
                          ("valid_from_block", pa.int64()), ("valid_from_tx", pa.int32()),
                          ("valid_to_block", pa.int64()), ("supply", pa.decimal128(38, 0))]))
    store.write(d2, store.partition("derived/D2_position_spells", market="aave_core", month=month), name="D2")
    cand = pd.DataFrame({"pool": ["Core USDC"], "market": ["aave_core"], "reserve": [USDC], "hour_utc": [t0]})
    r = events.borrowers(settings, cand).iloc[0]
    assert r["borrow_tokens"] == pytest.approx(13.0) and r["supplier_tokens"] == pytest.approx(7.0)
    assert (r["borrowers"], r["supplier_borrowers"]) == (3, 2) and r["block_known"]


def test_h4_flat_rate_events_sit_below_the_kink(settings, store):
    t0 = pd.Timestamp("2024-04-10 12:00", tz="UTC")
    ray = 10 ** 27
    r05 = [{"snapshot_utc": (t0 + HOUR).to_pydatetime(), "reserve": r, "optimal_usage_ratio_ray": str(k * ray // 100),
            "variable_rate_slope1_ray": str(s1 * ray // 1000), "variable_rate_slope2_ray": str(s2 * ray // 100)}
           for r, k, s1, s2 in ((USDC, 90, 40, 60), (WETH, 80, 27, 80))]                # U*, slope1, slope2
    store.write(pa.Table.from_pylist(r05), store.partition("raw/R05_lending_hourly_state", market="aave_core",
                                                            month="2024-04"), name="R05")
    ev = pd.DataFrame({"pool": ["Core USDC", "Core USDC", "Core WETH", "Core WETH"], "market": "aave_core",
                       "reserve": [USDC, USDC, WETH, WETH], "hour_utc": [t0, t0, t0, t0 + HOUR],
                       "u1": [0.89, 0.93, 0.70, 0.70]})
    curve = events.post_curve(settings, ev)
    assert curve["kink1"].iloc[:3].tolist() == pytest.approx([0.9, 0.9, 0.8])
    assert curve["slope"].iloc[:3].tolist() == pytest.approx([0.04 / 0.9, 0.6 / 0.1, 0.027 / 0.8])
    assert curve.iloc[3].isna().all()                                           # no curve for that hour
    flat = events.flat_rate(ev.join(curve))
    assert flat.tolist() == [True, False, True, False]                           # the unknown kink is not flat


def test_the_family_s_table_and_the_window_s_guard(settings, store):
    t = family.table({"H1-S": {"value": 0.001, "se": 0.0004, "t": 2.5, "p": 0.012},
                      "H2": {"value": 0.002, "se": 0.002, "t": 1.0, "p": 0.32}, "H4": {"note": "not estimable"}})
    assert t.loc["H1-S", "Holm-adjusted p"] == pytest.approx(0.048) and t.loc["H1-S", "rejected at 5%"]
    assert t.loc["H1-S", "sign as predicted"] and not t.loc["H2", "sign as predicted"]
    assert not t.loc["H4", "rejected at 5%"] and t.loc["H3", "note"] == "not run yet"
    with pytest.raises(PermissionError, match="code-g2s"):
        common.check_window(settings, "confirmatory")
    common.check_window(settings, "pilot")


def test_the_three_run_end_to_end_on_the_blinded_pilot(settings, store):
    _world(store, noisy=True)
    for path in store.files("derived/D6_state"):                              # coverage and the kink with variation
        t = store.read(path).to_pandas()
        n = (t["hour_utc"] - START) / HOUR
        t["coverage_shortfall"] = 1.5 + np.sin(n / 7.0 + (t["reserve"] == WETH))
        t["kink"] = 0.45
        store.write(pa.Table.from_pandas(t, preserve_index=False), path, name="D6_state")
    blinding.draw(settings)
    h1s = coverage.run(settings, "pilot")
    assert "registered: C in levels" in h1s["table"].index and np.isfinite(h1s["registered"]["value"])
    assert "not estimable" in str(h1s["table"].loc["SparkLend and Compound v3 (beside)", "note"])
    h2 = kink.run(settings, "pilot")
    assert np.isfinite(h2["registered"]["value"]) and h2["bins"].loc["all"].sum() > 0
    h4 = events.run(settings, "pilot")                                        # no D1 here: no event qualifies
    assert "not estimable" in str(h4["registered"].get("note"))
    assert len(h4["counts"]) == 0 or h4["counts"].loc["all", "and no governance action or A6 in the window"] == 0


def test_the_family_s_record_holds_its_files_and_lets_notebook_05_s_window_change(tmp_path):
    files = set(record.frozen_files(REPO))
    assert {"src/ch1runs/secondary/events.py", "src/ch1runs/analysis/estimation.py", "src/ch1runs/analysis/g2.py",
            "config/study.yaml"} <= files
    assert "src/ch1runs/cli.py" not in files
    nb = {"cells": [{"cell_type": "code", "source": ['WINDOW = "pilot"\n', "GROUP = 'pure'"]}]}
    g3 = {"cells": [{"cell_type": "code", "source": ['WINDOW = "confirmatory"\n', "GROUP = 'pure'"]}]}
    a, b = (record.digest(record.NOTEBOOK, json.dumps(x).encode()) for x in (nb, g3))
    assert a == b != record.digest("notebooks/06_x.ipynb", json.dumps(g3).encode())
    spec = record.specification(type("S", (), {"windows": {}})())
    assert spec["H2"]["statistic"] == kink.CONTRAST and spec["H4"]["controls"] == events.CONTROLS
