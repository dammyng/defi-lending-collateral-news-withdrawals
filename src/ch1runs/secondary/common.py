"""What the secondary hypotheses share (decided with the author on 29 October 2026, docs/decisions.md).

* The window's guard: until the family's code is registered (the git tag `code-g2s`), only the pilot runs, blinded
  (the loader's default); the confirmatory window then loads unblinded, as for H1 after G2.
* The sample: H1's primary sample, Aave v3's lending pools with 100 or more non-intermediated suppliers before
  entry (Aave Core alone in the pilot); every Aave v3 lending pool as a robustness check, and SparkLend's and
  Compound v3's lending pools reported beside.
* The errors: Driscoll-Kraay with equation (1)'s bandwidth and fixed-b critical values for the pool-hour models
  (H1-S, H2); the event study (H4) clusters by event.
* The family's tests: each registered statistic two-sided at 5%, Holm's adjustment over H1-S, H2, H3 and H4.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Mapping

import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, estimation, panel
from ch1runs.util import git

TAG = "code-g2s"                    # the family's registered code (H1-S, H2, H4), as `code-g2` is H1's
LEVEL = confirmatory.LEVEL
BANDWIDTH = estimation.BANDWIDTH
FAMILY = ("H1-S", "H2", "H3", "H4")
REPLICATION_MARKETS = ["sparklend", "comet_usdc", "comet_weth", "comet_usdt", "comet_usds", "comet_wsteth"]


def may_run(settings) -> bool:
    """The family's code is registered: the repository has the tag `code-g2s`."""
    return git(settings.root, "rev-parse", "-q", "--verify", f"refs/tags/{TAG}") is not None


def check_window(settings, window: str) -> None:
    """Refuse any window but the pilot before the family's code is registered."""
    if window != "pilot" and not may_run(settings):
        raise PermissionError(f"the {window} window waits for the family's registration: the repository has no tag "
                              f"`{TAG}` yet (docs/pipeline.md, chunk 12)")


def markets(window: str) -> list[str]:
    """The primary sample's markets: Aave Core in the pilot, Aave v3 (Core and Prime) after it."""
    return confirmatory.markets(window)


def load(settings, window: str = "pilot", *, pools="lending", markets_: list[str] | None = None,
         group: str = "pure", outcome: str | None = None, horizon: int = 24) -> pd.DataFrame:
    """The analysis panel (analysis.panel.load_panel) for the window, blinded on the pilot, unblinded after the
    family's registration."""
    check_window(settings, window)
    return panel.load_panel(settings, window=window, pools=pools, markets=markets_ or markets(window), group=group,
                            outcome=outcome, horizon=horizon, unblind=window != "pilot")


def nonempty(est: pd.DataFrame) -> pd.DataFrame:
    """The estimation sample, refused when the sample rule leaves no pool-hour (a check whose column is empty)."""
    if est.empty:
        raise ValueError("no pool-hour left once the sample rule is applied")
    return est


@functools.lru_cache(maxsize=16)
def _fixed_b_null(m: int, n: int = 1000, reps: int = 100_000, seed: int = 20261027) -> np.ndarray:
    """The absolute t-statistics of the fixed-b simulation for bandwidth m / n of the sample, sorted: the same
    draws as estimation.fixed_b_critical_values, whose quantiles they give."""
    rng = np.random.default_rng(seed)
    t = []
    for _ in range(reps // 5000):
        e = rng.standard_normal((5000, n))
        mean = e.mean(axis=1)
        dev = e - mean[:, None]
        S = (dev * dev).sum(axis=1)
        for lag in range(1, m):
            S += 2 * (1 - lag / m) * (dev[:, lag:] * dev[:, :-lag]).sum(axis=1)
        t.append(np.sqrt(n) * mean / np.sqrt(S / n))
    return np.sort(np.abs(np.concatenate(t)))


def fixed_b_p(t: float, hours: int, bandwidth: int = BANDWIDTH) -> float:
    """The two-sided fixed-b p-value of a Driscoll-Kraay t over `hours` hours at `bandwidth` (as
    confirmatory.critical_values: the simulation depends on b only through round(b x 1,000))."""
    m = max(1, round(bandwidth / hours * 1000))
    a = _fixed_b_null(m)
    return float((len(a) - np.searchsorted(a, abs(t), side="left")) / len(a))


def critical_value(fit: estimation.Fit, bandwidth: int = BANDWIDTH) -> float:
    return confirmatory.critical_values(fit, bandwidth)[0.95]


def _t_cdf(x: float, df: int) -> float:
    """Student's t distribution function at x >= 0 (Simpson's rule, as inference.t_quantile: no scipy)."""
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    g = np.linspace(0.0, x, 20_001)
    f = c * (1 + g * g / df) ** (-(df + 1) / 2)
    return 0.5 + (g[1] - g[0]) / 3 * (f[0] + f[-1] + 4 * f[1:-1:2].sum() + 2 * f[2:-1:2].sum())


def t_p(t: float, df: int) -> float:
    """Two-sided p-value of t with `df` degrees of freedom."""
    return float(max(0.0, 2 * (1 - _t_cdf(abs(t), df))))


def chi2_sf(x: float, k: int) -> float:
    """P(chi-squared with k degrees of freedom > x): the regularised upper incomplete gamma Q(k/2, x/2), by its
    series below a + 1 and its continued fraction above (no scipy)."""
    a, z = k / 2, x / 2
    if z <= 0:
        return 1.0
    lg = math.lgamma(a)
    if z < a + 1:
        term = total = 1 / a
        n = a
        for _ in range(10_000):
            n += 1
            term *= z / n
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return float(max(0.0, 1 - total * math.exp(-z + a * math.log(z) - lg)))
    b, c, d = z + 1 - a, 1 / 1e-300, 1 / (z + 1 - a)
    h = d
    for i in range(1, 10_000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return float(min(1.0, math.exp(-z + a * math.log(z) - lg) * h))


def holm(pvalues: Mapping[str, float | None], family=FAMILY) -> dict[str, float]:
    """Holm's step-down adjustment over the family: each hypothesis's adjusted p-value. One not yet run counts as
    p = 1, which leaves the others' adjusted values as large as they could be once it is in (conservative)."""
    p = {h: (1.0 if pvalues.get(h) is None or not np.isfinite(pvalues.get(h)) else float(pvalues[h])) for h in family}
    order = sorted(family, key=lambda h: p[h])
    m, out, running = len(family), {}, 0.0
    for i, h in enumerate(order):
        running = max(running, min(1.0, (m - i) * p[h]))
        out[h] = running
    return {h: out[h] for h in family}
