"""The exploratory analyses (ch1runs.exploratory): H1-S's C taken apart, on panels with a planted effect in one of its
parts, and the whole run on the blinded pilot world. Needs the analysis packages (pandas, DuckDB)."""

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
from test_analysis import START, WETH, _world  # noqa: E402
from test_secondary import _panel  # noqa: E402

from ch1runs.analysis import blinding  # noqa: E402
from ch1runs.exploratory import concentration  # noqa: E402

HOUR = pd.Timedelta(hours=1)


def _parts_panel(planted: str, effect: float = -0.003, seed: int = 4) -> pd.DataFrame:
    """test_secondary's panel with the balances behind C: concentration within the pure suppliers, their share of
    supply and the buffer each moving on its own, and y with `effect` on S1 times one of log C's parts."""
    df = _panel(seed=seed, pools=4, days=150)
    rng = np.random.default_rng(seed + 1)
    n = df.groupby("pool").cumcount().to_numpy()
    j = df["pool"].str[-1].astype(int).to_numpy()
    c10 = np.clip(0.35 + 0.2 * np.sin(n / 50 + j) + 0.05 * rng.standard_normal(len(df)), 0.05, 0.95)
    p = 0.4 + 0.1 * np.cos(n / 70 + 2 * j)
    df["supply"] = 1e6
    df["spare_cash"] = df["supply"] * (1 - df["utilisation"])
    df["balance"] = df["supply"] * p
    df["pure_top10"] = df["balance"] * c10
    df["coverage_shortfall"] = df["pure_top10"] / df["spare_cash"]
    d = concentration.parts(df)
    df["y"] = df["y"] + effect * d[f"s_{planted}"]
    return df


def test_the_parts_add_up_to_log_c_and_the_split_finds_concentration():
    df = _parts_panel("lc10")
    assert concentration.describe(df).attrs["identity gap"] < 1e-9
    r = concentration.split(df)
    t = r["table"]
    assert t.loc["s_lc10", "upper"] < 0 and t.loc["s_nlb", "lower"] <= 0 <= t.loc["s_nlb", "upper"]
    assert r["reading"] == "concentration within the pure suppliers"
    assert r["pool-hours"] == r["log C"]["pool-hours"]


def test_the_split_finds_curvature_and_the_other_two_run():
    df = _parts_panel("nlb", effect=-0.004, seed=6)
    r = concentration.split(df)
    assert r["reading"] == "the response's curvature in utilisation", r["table"]
    kink_ = concentration.at_the_kink(df)
    assert {"s_lc10", "s_lp"} <= set(kink_["table"].index)
    each = concentration.without_each_pool(df)
    assert list(each.index) == [f"Core P{j}" for j in range(4)] and np.isfinite(each["value"]).all()
    assert (each["pool-hours"] < len(df)).all()


def test_the_reading_says_when_the_parts_are_not_told_apart():
    t = pd.DataFrame({"value": [-1.0, 0.0, -1.0], "se": [1.0] * 3, "lower": [-3.0, -2.0, -3.0],
                      "upper": [1.0, 2.0, 1.0]}, index=["s_lc10", "s_lp", "s_nlb"])
    assert concentration.reading(t) == "not told apart in these data"
    t.loc["s_lc10", "upper"] = -0.5
    t.loc["s_nlb", ["lower", "upper"]] = [-3.0, -0.1]
    assert concentration.reading(t).startswith("both")
    t.loc["s_nlb", "upper"] = np.nan                                   # a part left out holds no reading
    assert concentration.reading(t) == "not told apart in these data"


def test_the_run_on_the_blinded_pilot(settings, store):
    _world(store, noisy=True)
    for path in store.files("derived/D6_state"):
        t = store.read(path).to_pandas()
        n = (t["hour_utc"] - START) / HOUR
        t["supply"] = 1000.0
        t["spare_cash"] = 1000.0 * (1 - t["utilisation"])
        t["pure_top10"] = 30 + 10 * np.sin(n / 13.0 + (t["reserve"] == WETH))
        t["coverage_shortfall"] = t["pure_top10"] / t["spare_cash"]
        t["kink"] = 0.45
        store.write(pa.Table.from_pandas(t, preserve_index=False), path, name="D6_state")
    blinding.draw(settings)
    r = concentration.run(settings, "pilot")
    assert np.isfinite(r["registered"]["value"]) and r["split"]["pool-hours"] > 0
    assert set(r["split"]["table"].index) == {"s_lc10", "s_lp", "s_nlb"}
    assert isinstance(r["split"]["reading"], str) and len(r["without each pool"]) >= 1


# ---------------------------------------------------------------------------------------- the supplier split (paper)

from ch1runs.analysis import estimation  # noqa: E402
from ch1runs.exploratory import suppliers  # noqa: E402


def _direct_world(store):
    """The pilot world with the direct holders 70 of the pure suppliers' 100 tokens, withdrawing 0.8 of their share:
    the managed part (30 tokens) then withdraws (100 y - 0.8 y x 70) / 30 = 1.4667 y of its balance."""
    for path in store.files("derived/D6_outcomes"):
        t = store.read(path).to_pandas()
        d = t["group"] == "pure_direct"
        p = t[t["group"] == "pure"].set_index(["reserve", "hour_utc"])
        key = pd.MultiIndex.from_frame(t.loc[d, ["reserve", "hour_utc"]])
        t.loc[d, "balance"] = 70.0
        for c in ("outflow_24h", "outflow_168h", "outflow_24h_kept_out"):
            t.loc[d, c] = 0.8 * p.loc[key, c].to_numpy()
        store.write(pa.Table.from_pandas(t, preserve_index=False), path, name="D6_outcomes")


def test_the_managed_part_is_the_pure_less_the_direct(settings, store):
    _world(store, noisy=True)
    _direct_world(store)
    blinding.draw(settings)
    parts = suppliers.load_parts(settings, "pilot", min_usd=1.0)
    p, m = parts["pure"].set_index(["pool", "hour_utc"]), parts["managed"].set_index(["pool", "hour_utc"])
    j = m.index.intersection(p.index)
    assert len(j) > 1000 and np.allclose(m.loc[j, "balance"], 30.0)
    assert np.allclose(m.loc[j, "y"], (100 - 0.8 * 70) / 30 * p.loc[j, "y"], equal_nan=True)
    assert np.allclose(m.loc[j, "y_prev24"], (100 - 0.8 * 70) / 30 * p.loc[j, "y_prev24"], equal_nan=True)
    assert np.allclose(m.loc[j, "s"], p.loc[j, "s"], equal_nan=True)            # the same (blinded) shocks
    few = suppliers.load_parts(settings, "pilot", min_usd=1e6)["managed"]
    assert few.empty or (few["balance"] * few["price_usd"] >= 1e6).all()        # WETH's $90k is below $1m


def test_the_stack_gives_each_part_its_own_beta_and_their_difference():
    a = estimation.sample(_panel(seed=3, su=0.0))
    b = estimation.sample(_panel(seed=5, su=0.003))
    r = suppliers.compare(a, b)
    for name, est in (("direct", a), ("managed", b)):
        alone = estimation.fit(est).table.loc["s_u"]
        assert r[name]["value"] == pytest.approx(alone["coefficient"], rel=1e-8, abs=1e-12)
    assert r["difference"]["value"] == pytest.approx(r["managed"]["value"] - r["direct"]["value"], abs=1e-12)
    assert r["difference"]["lower"] < 0.003 < r["difference"]["upper"] and r["difference"]["lower"] > 0
    assert suppliers.classify(r["managed"]) == "amplifies" and suppliers.classify(r["direct"]) == "holds zero"


def test_the_readings_written_before_the_run():
    def stats(lo, hi):
        return {"value": (lo + hi) / 2, "lower": lo, "upper": hi}
    own = {"direct": stats(-1, 1), "managed": stats(0.5, 2), "difference": stats(-0.5, 2),
           "direct, level at mean U": stats(0.1, 1), "managed, level at mean U": stats(-1, 1)}
    same = own | {"difference": stats(0.2, 2)}
    r = suppliers.reading(own, same)
    assert r["managed"] == "amplifies" and r["holder type"] == "suggestive"
    assert r["holder-type channel, for the paper"] == "there"
    assert r["response at mean utilisation"] == {"direct": "responds to bad news", "managed": "no response"}
    none = own | {"managed": stats(-1, 1)}
    assert suppliers.reading(none, own)["holder-type channel, for the paper"] == "absent"


def test_the_split_runs_on_the_blinded_pilot(settings, store):
    _world(store, noisy=True)
    _direct_world(store)
    blinding.draw(settings)
    out = suppliers.run(settings, "pilot", min_usd=1.0)
    assert set(out) == set(suppliers.OUTCOMES)
    t = out["outflow_24h"]["table"]
    assert {"direct", "managed", "managed less direct", "managed less direct, on the same pool-hours"} <= set(t.index)
    assert np.isfinite(t["value"].astype(float)).all()
    assert out["outflow_24h"]["shares"]["median"].between(0.29, 0.31).all()
    assert out["outflow_24h"]["reading"]["holder-type channel, for the paper"] in ("there", "absent")
