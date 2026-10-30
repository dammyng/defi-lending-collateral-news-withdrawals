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
