"""The design's checks on equation (1)'s errors (chunk 11; Experimental design v2, "Inference": "Checks: a wild
bootstrap over days, two-way clustering by pool and day, and leave-one-episode-out estimates, starting with April
2026"; notebook 04, part 3), with beta's standard error at other bandwidths (an open question before G2). Each takes
the pool-hours kept (`estimation.sample`) and reads beta, the coefficient on S1 x U.

By Frisch-Waugh-Lovell, beta is the regression of y on S1 x U once the fixed effects and the other regressors are
taken out of both: with x and e those residuals of S1 x U and of y, beta = x'e / x'x. The first two checks work on
these alone.

* The wild bootstrap over days, with the null imposed (Cameron, Gelbach and Miller 2008; MacKinnon and Webb 2017):
  under beta = 0 the residual of y is e itself; each draw multiplies the residuals of one day by one weight from
  Webb's six-point distribution, the same for every pool and hour of that day, refits, and takes beta's t with
  errors clustered by day. p is the share of 9,999 draws whose |t| is at least the actual |t|. Every draw is
  computed in the space of days: with w the weights, the draw's beta is u'w / x'x and its scores by day are
  A w - beta q (u, A and q from the sample once, `Bootstrap`), so that a draw costs a product of a few hundred
  numbers, not a regression. The 24-hour outcomes of adjacent days overlap, so days are not quite independent, and
  the check errs on the narrow side.
* Two-way clustering by pool and day (Cameron, Gelbach and Miller 2011): V_pool + V_day - V_pool x day, each with
  its small-sample factor G / (G - 1). The error reported is the largest of that and the two one-way errors
  (decided with the author on 29 October 2026): with few pools the formula can come out below clustering by day
  alone, when the pool-by-day cells hold more of the variance than the pools, and the check should not be the
  narrower for it. The t is read against Student's t with G - 1 degrees of freedom, G the smaller number of
  clusters: the pools, four in the pilot and eight after it, so the check is coarse.
* Leaving out each episode (D5_episodes: the design's, and those its rule adds), newest first, April 2026's first:
  beta without the pool-hours of the episode's block, [start_utc, end_utc), the day after its last included. No
  episode falls in the pilot.
* The bandwidth: beta's Driscoll-Kraay standard error at 24, 48 (registered), 96 and 168 hours, each with its
  fixed-b critical value.
"""

from __future__ import annotations

from math import lgamma, pi
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, estimation

REPS = 9_999
SEED = 20261028
BANDWIDTHS = (24, 48, 96, 168)
WEBB = np.array([-np.sqrt(1.5), -1.0, -np.sqrt(0.5), np.sqrt(0.5), 1.0, np.sqrt(1.5)])


def t_quantile(p: float, df: int) -> float:
    """Student's t quantile with `df` degrees of freedom, by integrating its density (Simpson's rule) and bisection:
    scipy is not among the analysis packages."""
    c = np.exp(lgamma((df + 1) / 2) - lgamma(df / 2)) / np.sqrt(df * pi)

    def cdf(x: float) -> float:
        g = np.linspace(0.0, x, 20_001)
        f = c * (1 + g * g / df) ** (-(df + 1) / 2)
        return 0.5 + (g[1] - g[0]) / 3 * (f[0] + f[-1] + 4 * f[1:-1:2].sum() + 2 * f[2:-1:2].sum())

    lo, hi = 0.0, 1000.0
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) < p else (lo, mid)
    return (lo + hi) / 2


def _setup(est: pd.DataFrame, columns, y: str, target: str, fe):
    """S1 x U and y with the fixed effects and the other regressors (those with variation left) taken out, the
    others with the fixed effects out, and the projection."""
    columns = list(columns)
    P = estimation.Projection(est, fe)
    Z = P(est[[y, *columns]].to_numpy(dtype=float))
    yd, X = Z[:, 0], Z[:, 1:]
    keep = estimation.independent(X, est[columns].to_numpy(dtype=float))
    j = columns.index(target)
    if not keep[j]:
        raise ValueError("S1 x U has no variation left once the fixed effects are out")
    others = X[:, [i for i, k in enumerate(keep) if k and i != j]]
    if others.shape[1]:
        coef_x, *_ = np.linalg.lstsq(others, X[:, j], rcond=None)
        coef_y, *_ = np.linalg.lstsq(others, yd, rcond=None)
        return X[:, j] - others @ coef_x, yd - others @ coef_y, others, P
    return X[:, j], yd, others, P


def residuals(est: pd.DataFrame, columns=estimation.EQ1, y: str = "y", target: str = estimation.TARGET,
              fe=estimation.FE) -> tuple[np.ndarray, np.ndarray]:
    """S1 x U and y with the fixed effects and the other regressors (those with variation left) taken out:
    (x, e), so that beta = x'e / x'x."""
    x, e, _, _ = _setup(est, columns, y, target, fe)
    return x, e


def _codes(values) -> tuple[np.ndarray, int]:
    codes, uniques = pd.factorize(pd.Series(values), sort=True)
    return codes, len(uniques)


def clustered(x: np.ndarray, e: np.ndarray, groups) -> tuple[float, int]:
    """Beta's variance with errors clustered by `groups`, with the factor G / (G - 1), and G."""
    beta = (x @ e) / (x @ x)
    g, G = _codes(groups)
    score = np.bincount(g, weights=x * (e - beta * x), minlength=G)
    return float(G / (G - 1) * (score @ score) / (x @ x) ** 2), G


class Bootstrap:
    """The wild bootstrap over days with the null imposed, on the pool-hours kept (the module's head). Built once:
    beta, its t clustered by day, and what each draw needs, by day: u (u_d, the sum of x e over day d), q (the sum
    of x^2) and A, whose column d holds the scores by day of e restricted to day d once the fixed effects and the
    other regressors are taken out of it. Then `t_star(W)` gives the t of the draws with weights W (days x draws)."""

    def __init__(self, est: pd.DataFrame, columns=estimation.EQ1, y: str = "y", fe=estimation.FE):
        x, e, others, P = _setup(est, columns, y, estimation.TARGET, fe)
        d, G = _codes(pd.to_datetime(est["hour_utc"], utc=True).dt.floor("D"))
        self.beta = float((x @ e) / (x @ x))
        v, _ = clustered(x, e, d)
        self.se, self.t, self.days, self.xx = float(np.sqrt(v)), float(self.beta / np.sqrt(v)), G, float(x @ x)
        self.u = np.bincount(d, weights=x * e, minlength=G)
        self.q = np.bincount(d, weights=x * x, minlength=G)
        self.A = np.zeros((G, G))
        for lo in range(0, G, 64):                              # 64 days' residuals at a time
            cols = np.arange(lo, min(G, lo + 64))
            R = P(np.where(d[:, None] == cols[None, :], e[:, None], 0.0))
            if others.shape[1]:
                R = R - others @ np.linalg.lstsq(others, R, rcond=None)[0]
            for i, c in enumerate(cols):
                self.A[:, c] = np.bincount(d, weights=x * R[:, i], minlength=G)

    def t_star(self, W: np.ndarray) -> np.ndarray:
        """The draws' t, one per column of the weights W (one row per day)."""
        b = (self.u @ W) / self.xx                                   # each draw's beta
        S = self.A @ W - self.q[:, None] * b[None, :]                # its scores by day
        var = self.days / (self.days - 1) * (S * S).sum(axis=0) / self.xx**2
        return b / np.sqrt(var)


def wild_bootstrap(est: pd.DataFrame, columns=estimation.EQ1, y: str = "y", reps: int = REPS, seed: int = SEED,
                   fe=estimation.FE) -> dict:
    """The wild bootstrap over days, with the null imposed (the module's head): beta, its t with errors clustered by
    day, the bootstrap p, the days and the draws."""
    boot = Bootstrap(est, columns, y, fe)
    rng = np.random.default_rng(seed)
    hits = 0
    for lo in range(0, reps, 1000):
        W = rng.choice(WEBB, size=(boot.days, min(1000, reps - lo)))
        hits += int((np.abs(boot.t_star(W)) >= abs(boot.t)).sum())
    return {"beta": boot.beta, "se (by day)": boot.se, "t": boot.t, "p": hits / reps, "days": boot.days,
            "draws": reps}


def two_way(est: pd.DataFrame, columns=estimation.EQ1, y: str = "y", fe=estimation.FE) -> dict:
    """Two-way clustering by pool and day (the module's head): `se` is the largest of the formula's error
    (`se (formula)`, empty where its variance is not positive) and the two one-way errors; `floored` says a one-way
    error was the larger."""
    x, e = residuals(est, columns, y, fe=fe)
    day = pd.to_datetime(est["hour_utc"], utc=True).dt.floor("D")
    v_pool, n_pool = clustered(x, e, est["pool"])
    v_day, n_day = clustered(x, e, day)
    v_both, _ = clustered(x, e, est["pool"].astype(str) + " " + day.astype(str))
    v_formula = v_pool + v_day - v_both
    v = max(v_formula, v_pool, v_day)
    floored = v > v_formula                                  # a one-way error is the larger: it is reported
    beta = float((x @ e) / (x @ x))
    df = min(n_pool, n_day) - 1
    cv = t_quantile(0.975, df)
    se = float(np.sqrt(v))
    return {"beta": beta, "se": se, "t": beta / se, "critical value": cv, "degrees of freedom": df,
            "lower": beta - cv * se, "upper": beta + cv * se, "significant": abs(beta / se) > cv,
            "se (formula)": float(np.sqrt(v_formula)) if v_formula > 0 else float("nan"),
            "se by pool": float(np.sqrt(v_pool)), "se by day": float(np.sqrt(v_day)), "pools": n_pool, "days": n_day,
            "floored": bool(floored)}


def episodes(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """The episodes of D5_episodes whose blocks overlap [start, end), newest first."""
    path = Path(settings.data_dir) / "derived" / "D5_episodes.parquet"
    if not path.is_file():
        return pd.DataFrame(columns=["episode", "source", "start_utc", "end_utc"])
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    quoted = str(path).replace("'", "''")
    e = con.execute(f"SELECT episode, source, start_utc, end_utc FROM read_parquet('{quoted}')").df()
    e = e[(e["start_utc"] < end) & (e["end_utc"] > start)]
    return e.sort_values("start_utc", ascending=False).reset_index(drop=True)


def leave_one_episode_out(settings, est: pd.DataFrame, columns=estimation.EQ1, y: str = "y") -> pd.DataFrame:
    """Beta without each episode's pool-hours in turn (the module's head); empty when no episode falls in the
    sample's window."""
    lo, hi = est["hour_utc"].min(), est["hour_utc"].max() + pd.Timedelta(hours=1)
    rows = []
    for ep in episodes(settings, lo, hi).itertuples(index=False):
        out = (est["hour_utc"] >= ep.start_utc) & (est["hour_utc"] < ep.end_utc)
        f = estimation.fit(est[~out].reset_index(drop=True), columns, y=y)
        r = f.table.loc[estimation.TARGET]
        cv = confirmatory.critical_values(f)[0.95]
        rows.append({"episode": ep.episode, "source": ep.source, "from": ep.start_utc, "to": ep.end_utc,
                     "pool-hours left out": int(out.sum()), "beta": r["coefficient"], "se": r["se"], "t": r["t"],
                     "lower": r["coefficient"] - cv * r["se"], "upper": r["coefficient"] + cv * r["se"]})
    return pd.DataFrame(rows, columns=["episode", "source", "from", "to", "pool-hours left out", "beta", "se", "t",
                                       "lower", "upper"])


def bandwidths(est: pd.DataFrame, columns=estimation.EQ1, y: str = "y", values=BANDWIDTHS) -> pd.DataFrame:
    """Beta's Driscoll-Kraay standard error and fixed-b interval at each bandwidth, in hours."""
    rows = {}
    for b in values:
        f = estimation.fit(est, columns, y=y, bandwidth=b)
        r = f.table.loc[estimation.TARGET]
        cv = confirmatory.critical_values(f, b)[0.95]
        rows[b] = {"beta": r["coefficient"], "se": r["se"], "t": r["t"], "critical value": cv,
                   "lower": r["coefficient"] - cv * r["se"], "upper": r["coefficient"] + cv * r["se"],
                   "registered": b == estimation.BANDWIDTH}
    return pd.DataFrame.from_dict(rows, orient="index").rename_axis("bandwidth (hours)")
