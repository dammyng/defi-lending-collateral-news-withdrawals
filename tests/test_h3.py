"""Chunk 12's H3 (ch1runs.h3): equation (4)'s weighted least squares with pool x hour effects recovers a planted
beta_w and takes out what varies by pool-hour alone; the conditional logit recovers a planted log-odds from strata of
an exit and 20 sampled controls; the window's guard; the whole run on the blinded pilot with D7 beside the analysis
panel; and H3's record. Needs the analysis packages (pandas, DuckDB)."""

import json
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
from test_analysis import END, START, USDC, WETH, _world, _write  # noqa: E402

from ch1runs.analysis import blinding  # noqa: E402
from ch1runs.h3 import claims, record  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
HOUR = pd.Timedelta(hours=1)
TYPES = np.array(["plain", "safe", "eip7702_delegated", "vault", "contract"])


def _strata(rng, hours, pools=3, share=0.4, controls=20, at_risk=400):
    """Pool-hours with one or two exits, each with `controls` controls weighted to a risk set of `at_risk`; the
    pool-hour's S1 and utilisation (u10) and each row's wallet variables, as `claims.sample` leaves them."""
    out = []
    for j in range(pools):
        for k, h in enumerate(hours):
            if rng.random() > share:
                continue
            s = rng.exponential(0.6) * (rng.random() < 0.6)
            u10 = 5 + 3 * np.sin(k / 50 + j) + 0.3 * rng.standard_normal()
            n_exit = 1 + (rng.random() < 0.3)
            weight = (at_risk - n_exit) / (n_exit * controls)
            for e in range(n_exit):
                n = 1 + controls
                out.append(pd.DataFrame({
                    "pool": f"Core P{j}", "market": "aave_core", "hour_utc": h, "stratum": f"{j}-{k}-{e}",
                    "exit": np.r_[True, np.zeros(controls, dtype=bool)], "weight": np.r_[1.0, np.full(controls, weight)],
                    "s": s, "u10": u10, "balance_usd": np.exp(rng.normal(9, 2, n)),
                    "tenure_hours": np.exp(rng.normal(7, 1.5, n)) + 1, "exits_90d": rng.poisson(0.4, n),
                    "wallet_type": rng.choice(TYPES, n, p=[0.7, 0.1, 0.05, 0.05, 0.1]),
                    "gas_usd": np.exp(rng.normal(0, 0.5)) * np.ones(n), "at_risk": at_risk,
                    "exits_at_hour": n_exit, "claim_over_spare": rng.random(n), "share_feasible": 0.0}))
    return pd.concat(out, ignore_index=True)


def test_least_squares_recovers_beta_w_and_takes_out_the_pool_hours():
    rng = np.random.default_rng(11)
    hours = pd.date_range("2024-04-01", periods=1500, freq="h", tz="UTC")
    d = claims.terms(_strata(rng, hours))
    effect = d.groupby(["pool", "hour_utc"])["s"].transform(lambda x: rng.standard_normal())      # alpha_{j x t}
    d["share_feasible"] = (0.3 + effect + 0.0008 * d["s_lb_u"] - 0.002 * d["s_lb"] + 0.001 * d["lb_u"]
                           + 0.01 * d["lb"] + 0.05 * d["smart"] + 0.02 * d["lgas_lb"]
                           + 0.05 * rng.standard_normal(len(d)))
    d["e"] = d["share_feasible"]
    f = claims.fit(d)
    r = f.table.loc[claims.TARGET]
    assert abs(r["coefficient"] - 0.0008) < 4 * r["se"] and r["se"] < 0.0002
    assert abs(f.table.loc["lgas_lb", "coefficient"] - 0.02) < 4 * f.table.loc["lgas_lb", "se"]
    assert 1400 < f.hours <= 1500
    g = claims.fit(d, columns=["s", "u10", *claims.EQ4])                      # pool-hour terms: taken out
    assert {"s", "u10"} <= set(g.dropped)
    assert g.table.loc[claims.TARGET, "coefficient"] == pytest.approx(r["coefficient"], rel=1e-6)
    st = claims.statistic(f, d)
    assert st["lower"] < 0.0008 < st["upper"] and 0 <= st["p"] <= 1 and st["exits"] == int(d["exit"].sum())
    extra = claims.larger_claim(f, np.array([5.0, 9.0]))
    assert extra["extra e"].iloc[1] - extra["extra e"].iloc[0] == pytest.approx(
        np.log(10) * 4 * r["coefficient"], rel=1e-9)


def test_the_conditional_logit_recovers_the_log_odds_from_sampled_controls():
    rng = np.random.default_rng(5)
    rows, k = [], 0
    for h in pd.date_range("2024-04-01", periods=2500, freq="h", tz="UTC"):
        n = 300
        lb = rng.normal(9, 2, n)
        smart = (rng.random(n) < 0.2).astype(float)
        s, u = rng.exponential(0.6), 5 + 3 * rng.random()
        eta = -6.5 + rng.normal(0, 0.5) + 0.25 * lb + 0.4 * smart + 0.01 * s * lb * u
        exit_ = rng.random(n) < 1 / (1 + np.exp(-eta))
        for i in np.flatnonzero(exit_):
            c = rng.choice(np.flatnonzero(~exit_), size=20, replace=False)
            idx = np.r_[i, c]
            rows.append(pd.DataFrame({"pool": "Core P0", "hour_utc": h, "stratum": f"s{k}",
                                      "exit": np.r_[True, np.zeros(20, dtype=bool)], "lb": lb[idx],
                                      "smart": smart[idx], "s_lb_u": s * lb[idx] * u}))
            k += 1
    d = pd.concat(rows, ignore_index=True)
    f = claims.clogit(d, columns=["lb", "smart", "s_lb_u"])
    for term, value in (("lb", 0.25), ("smart", 0.4), ("s_lb_u", 0.01)):
        r = f.table.loc[term]
        assert abs(r["coefficient"] - value) < 4 * r["se"], (term, r["coefficient"], r["se"])


def test_the_window_waits_for_h3_s_tag(settings):
    with pytest.raises(PermissionError, match="code-g2h3"):
        claims.check_window(settings, "confirmatory")
    claims.check_window(settings, "pilot")


def _d7(rng):
    """D7 for the world's two Aave Core pools over the pilot: every fifth hour an exit and its 20 controls, the risk
    set 100 wallets."""
    hours = pd.date_range(START, END - HOUR, freq="5h", tz="UTC")
    parts = []
    for reserve, symbol in ((USDC, "USDC"), (WETH, "WETH")):
        for h in hours:
            n = 21
            parts.append(pd.DataFrame({
                "market": "aave_core", "reserve": reserve, "symbol": symbol, "hour_utc": h,
                "stratum": f"{symbol}{int(h.timestamp())}", "exit": np.r_[True, np.zeros(20, dtype=bool)],
                "wallet": [f"0x{i:040x}" for i in range(n)], "weight": np.r_[1.0, np.full(20, 99 / 20)],
                "pure_count": 100, "at_risk": 100, "exits_at_hour": 1, "risk_balance": 1e6,
                "balance": np.exp(rng.normal(8, 2, n)), "balance_usd": np.exp(rng.normal(8, 2, n)),
                "spare_cash": 1e6, "feasible": 1.0, "withdrawn_first_hour": 0.0, "withdrawn_24h_uncapped": 0.0,
                "withdrawn_24h": 0.0, "share_feasible": np.r_[0.5 + 0.5 * rng.random(), 0.02 * rng.random(20)],
                "share_balance": 0.0, "claim_over_spare": rng.random(n),
                "wallet_type": rng.choice(TYPES, n), "tenure_hours": 1 + 1000 * rng.random(n),
                "exits_90d": rng.poisson(0.5, n), "gas_usd": 1 + rng.random()}))
    return pd.concat(parts, ignore_index=True)


def test_h3_runs_end_to_end_on_the_blinded_pilot(settings, store):
    _world(store, noisy=True)
    for path in store.files("derived/D6_state"):                              # H1-S and H2 with variation
        t = store.read(path).to_pandas()
        n = (t["hour_utc"] - START) / HOUR
        t["coverage_shortfall"] = 1.5 + np.sin(n / 7.0 + (t["reserve"] == WETH))
        t["kink"] = 0.45
        store.write(pa.Table.from_pandas(t, preserve_index=False), path, name="D6_state")
    _write(store, "derived/D7_exit_histories", _d7(np.random.default_rng(2)))
    blinding.draw(settings)
    out = claims.run(settings, "pilot")
    fam = claims.family_table(settings, "pilot", out["registered"])
    assert list(fam.index) == ["H1-S", "H2", "H3", "H4"]
    assert fam.loc["H3", "p (two-sided)"] == pytest.approx(out["registered"]["p"])
    assert fam.loc["H3", "Holm-adjusted p"] >= fam.loc["H3", "p (two-sided)"]
    assert fam.loc["H3", "statistic"].startswith("beta_w")
    assert out["blinded"] and np.isfinite(out["registered"]["value"]) and out["registered"]["pools"] == 2
    assert list(out["table"].index) == ["registered: weighted least squares, H1's primary sample",
                                        "conditional logit on the exit indicator (check)",
                                        "every Aave v3 lending pool (check)"]
    assert np.isfinite(out["table"]["value"]).all()
    assert out["sample"].loc["all", "weights over the risk sets"] == pytest.approx(1.0)
    assert out["attrs"]["rows_of_kept_pool_hours"] < len(_d7(np.random.default_rng(2)))     # A5's hour left out
    assert set(out["variables"].columns) == {"exits", "controls"}
    with pytest.raises(PermissionError):
        claims.run(settings, "confirmatory")


def test_h3_s_record_holds_its_files_and_lets_notebook_07_s_window_change():
    files = set(record.frozen_files(REPO))
    assert {"src/ch1runs/h3/claims.py", "src/ch1runs/h3/record.py", "src/ch1runs/secondary/common.py",
            "src/ch1runs/secondary/family.py", "src/ch1runs/analysis/estimation.py", "src/ch1runs/exits.py",
            "config/study.yaml"} <= files
    assert "src/ch1runs/cli.py" not in files and "src/ch1runs/__init__.py" not in files
    nb = {"cells": [{"cell_type": "code", "source": ['WINDOW = "pilot"\n', "GROUP = 'pure'"]}]}
    g3 = {"cells": [{"cell_type": "code", "source": ['WINDOW = "confirmatory"\n', "GROUP = 'pure'"]}]}
    a, b = (record.digest(record.NOTEBOOK, json.dumps(x).encode()) for x in (nb, g3))
    assert a == b != record.digest("notebooks/05_x.ipynb", json.dumps(g3).encode())
    spec = record.specification(type("S", (), {"windows": {}})())
    assert spec["equation_4"]["statistic"] == claims.TARGET and spec["d7"]["controls"] == 20
