"""H6, loss buffers (ch1runs.exploratory.buffers), on test_secondary's panel stretched across Umbrella's activation:
the covered pools' response to S1 and its utilisation gradient halved after Post (the prediction), then the gradient
alone removed, and the readings."""

import pytest

pd = pytest.importorskip("pandas")
import numpy as np  # noqa: E402
from test_secondary import _panel  # noqa: E402

from ch1runs.analysis import estimation  # noqa: E402
from ch1runs.exploratory import buffers  # noqa: E402

NAMES = {"Core P0": "Core USDC", "Core P1": "Core USDT", "Core P2": "Core WETH", "Core P3": "Core DAI"}


def _covered_panel(phi=0.002, beta=0.0005, after_phi=0.5, after_beta=0.5, seed=5):
    df = _panel(seed=seed, pools=4, days=500)
    df["pool"] = df["pool"].map(NAMES)
    df["pool_month"] = df["pool"] + " " + df["hour_utc"].dt.strftime("%Y-%m")
    d = buffers.terms(df)
    rng = np.random.default_rng(seed)
    d["y"] = (0.01 + phi * d["s"] + beta * d["s_u"] - (1 - after_phi) * phi * d["s_cp"]
              - (1 - after_beta) * beta * d["s_u_cp"] + 0.0005 * rng.standard_normal(len(d)))
    return d


def test_a_buffer_that_scales_the_response_is_read_as_the_prediction():
    d = _covered_panel()
    assert d["cp"].sum() > 0 and set(d.loc[d["cp"] > 0, "pool"]) == set(buffers.COVERED)
    est = estimation.sample(d, columns=buffers.TERMS)
    post = est["pool"].isin(buffers.COVERED) & (est["hour_utc"] >= buffers.POST)
    r = buffers.estimate(est, float(est.loc[post, "u10"].mean()))
    u = r["mean u10, covered pools after"]
    assert r["change in the response at their mean U"]["value"] == pytest.approx(-0.001 - 0.00025 * u, abs=0.0002)
    assert r["beta / phi, before"]["value"] == pytest.approx(0.25, rel=0.1)
    assert r["change in beta / phi"]["lower"] < 0 < r["change in beta / phi"]["upper"]
    rd = buffers.reading(r)
    assert rd == {"the buffer": "lowers the response", "the gradient": "falls",
                  "the prediction (both fall in proportion)": "holds"}, rd


def test_a_buffer_that_flattens_only_the_gradient_fails_the_prediction():
    d = _covered_panel(after_phi=1.0, after_beta=-1.0, seed=6)       # phi unchanged, beta reversed after
    est = estimation.sample(d, columns=buffers.TERMS)
    post = est["pool"].isin(buffers.COVERED) & (est["hour_utc"] >= buffers.POST)
    rd = buffers.reading(buffers.estimate(est, float(est.loc[post, "u10"].mean())))
    assert rd["the gradient"] == "falls" and rd["the prediction (both fall in proportion)"] == "fails", rd


def test_the_readings_written_before_the_run():
    def st(lo, hi):
        return {"value": (lo + hi) / 2, "lower": lo, "upper": hi}

    zero = st(-1.0, 1.0)
    r = {"change in the response at their mean U": zero, "change in beta": zero, "change in beta / phi": zero,
         "phi, before (and the other pools)": st(0.1, 0.3), "beta, before (and the other pools)": zero}
    assert buffers.reading(r) == {"the buffer": "no change", "the gradient": "no change",
                                  "the prediction (both fall in proportion)": "not readable (beta before holds zero)"}
    assert np.isfinite(buffers.POST.value) and len(buffers.COVERED) == 3
