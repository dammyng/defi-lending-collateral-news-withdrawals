"""Equation (1)'s estimator as one module (chunk 11): the pool-hours kept, the hour and pool-month fixed effects
taken out, least squares, Driscoll and Kraay's standard errors (Bartlett kernel, 48 hours) and fixed-b critical
values. Notebook 03 does the same steps by hand in parts 1 and 2 and checks this module against them in part 4;
the code to be registered at G2 is this one.

The fixed effects are taken out exactly, in one step, rather than by alternating projections (part 1): by
Frisch-Waugh-Lovell, the hour means are taken out first; the pool-month effects g then solve a small system, one
equation per pool-month, C g = r, with C = D'MD and r = D'Mv (D the pool-month dummies, M the hour demeaning);
what is left of v is Mv - MDg. It is the same projection, done in one pass, which matters when it is done thousands
of times (the power simulation).

Two rules decided on 27 October 2026 (docs/decisions.md): the hours above 99% utilisation are left out (assumption
A5, as the design reads; `keep_full` keeps them, for the robustness check), and a regressor with no variation left
once the fixed effects are out, such as a covariate constant within every pool-month or S2 in pools with almost no
debt, is left out of the regression and named (`Fit.dropped`), rather than stopping the estimator with a singular
matrix. A third, decided with the author on 29 October 2026: the pools that had fewer than 100 non-intermediated
suppliers before they entered (D6_pools; the panel's `few_suppliers`) are left out of the primary sample, the
design's robustness check made the rule (`keep_few` keeps them, for the robustness check, and for H1-P's
override).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

EQ1 = ["s", "u10", "s_u", "s2", "s2_u", "s_prev24", "s_prev24_u", "y_prev24", "y_prev168", "log_balance",
       "own_depeg", "net_issuance_24h"]
TARGET = "s_u"                      # beta's term, S1 x U
FE = ("hour_utc", "pool_month")
BANDWIDTH = 48                      # hours: twice the 24-hour horizon
FULL = 0.99                         # A5: hours with utilisation above this are left out
TOL = 1e-9                          # a regressor keeping less than this part of its spread is left out
HOUR = pd.Timedelta(hours=1)


def sample(df: pd.DataFrame, columns=EQ1, y: str | None = "y", keep_full: bool = False,
           keep_few: bool = False) -> pd.DataFrame:
    """The pool-hours the estimation keeps (notebook 03, section 1): every variable present, outside the excluded
    hours (A6), at utilisation of 99% or less (A5: in a full pool nobody can withdraw, so the outcome is capped;
    decided on 27 October 2026; `keep_full` keeps them, for the robustness check), after the pool entered the
    sample (not applied in the pilot, where every pool is still being measured), and in pools that had 100 or more
    non-intermediated suppliers before they entered (decided on 29 October 2026; `keep_few` keeps the others; a
    frame without the panel's `few_suppliers` keeps every pool). The depeg exists only for stablecoin pools and net
    issuance only for USDC and USDT: elsewhere they are set to 0, which with the pool-month fixed effects is the
    same as leaving them out there."""
    d = df.copy()
    if "own_depeg" in columns:
        d["own_depeg"] = d["own_depeg"].where(d["stablecoin"].astype(bool), 0.0)
    if "net_issuance_24h" in columns:
        has = d.groupby("pool")["net_issuance_24h"].transform(lambda x: x.notna().any())
        d["net_issuance_24h"] = d["net_issuance_24h"].where(has, 0.0)
    need = [*([y] if y else []), *columns]
    entered = ~d["before_entry"].astype(bool) | (d.attrs.get("window") == "pilot")
    utilisation = d["utilisation"] if "utilisation" in d else d["u10"] / 10
    full = (utilisation > FULL) & (not keep_full)
    few = (d["few_suppliers"].astype(bool) if "few_suppliers" in d else pd.Series(False, index=d.index)) & (
        not keep_few)
    keep = d[need].notna().all(axis=1) & ~d["excluded"].astype(bool) & ~full & entered & ~few
    out = d.loc[keep, ["pool", "hour_utc", "pool_month", *need]].reset_index(drop=True)
    out.attrs = dict(df.attrs) | {
        "full_hours_left_out": int((full & d[need].notna().all(axis=1) & ~d["excluded"].astype(bool) & entered
                                    & ~few).sum()),
        "pools_left_out_few_suppliers": sorted(d.loc[few, "pool"].unique()) if "pool" in d else []}
    return out


def _sums(codes: np.ndarray, V: np.ndarray, size: int) -> np.ndarray:
    return np.column_stack([np.bincount(codes, weights=V[:, j], minlength=size) for j in range(V.shape[1])])


class Projection:
    """Takes the hour and pool-month fixed effects out of columns of the pool-hours kept, exactly (the module's
    head). Built once for a sample; then applied to any number of columns or draws."""

    def __init__(self, frame: pd.DataFrame, fe=FE):
        self.a = pd.factorize(frame[fe[0]], sort=True)[0]          # the hours
        self.b = pd.factorize(frame[fe[1]], sort=True)[0]          # the pool-months
        self.na = np.bincount(self.a).astype(float)
        self.nb = np.bincount(self.b).astype(float)
        W = np.zeros((len(self.na), len(self.nb)))
        np.add.at(W, (self.a, self.b), 1.0)
        W /= np.sqrt(self.na)[:, None]
        C = np.diag(self.nb) - W.T @ W                               # D'MD: pool-months after the hour means
        self.C_pinv = np.linalg.pinv(C, rcond=1e-9, hermitian=True)  # one direction is the hours' own constant
        self.fixed_effects = len(self.na) + len(self.nb) - 1

    def _hour_demean(self, V: np.ndarray) -> np.ndarray:
        return V - (_sums(self.a, V, len(self.na)) / self.na[:, None])[self.a]

    def __call__(self, values) -> np.ndarray:
        V = np.asarray(values, dtype=float)
        one = V.ndim == 1
        V = V[:, None] if one else V
        Va = self._hour_demean(V)                                     # Mv
        g = self.C_pinv @ _sums(self.b, Va, len(self.nb))             # the pool-month effects
        out = Va - self._hour_demean(g[self.b])                       # Mv - MDg
        return out[:, 0] if one else out


def scores_by_hour(X: np.ndarray, e: np.ndarray, hours: pd.Series) -> np.ndarray:
    """Each hour's score, x times the residual added over the pools: one row per hour from the first to the last
    (an hour with no pool-hour kept is a row of zeros, so that a lag counts hours, not rows)."""
    t = ((pd.to_datetime(hours, utc=True) - pd.to_datetime(hours, utc=True).min()) // HOUR).to_numpy()
    return _sums(t, X * e[:, None], int(t.max()) + 1)


def long_run(h: np.ndarray, bandwidth: int = BANDWIDTH) -> np.ndarray:
    """Newey and West's long-run variance of the rows of h: Bartlett weights 1 - l/M for lags l below M."""
    S = h.T @ h
    for lag in range(1, bandwidth):
        G = h[lag:].T @ h[:-lag]
        S = S + (1 - lag / bandwidth) * (G + G.T)
    return S


@dataclass
class Fit:
    """Equation (1) estimated: the coefficients with their Driscoll-Kraay errors, and what is left unexplained."""
    table: pd.DataFrame              # coefficient, se, t; one row per regressor (empty for one left out)
    residuals: np.ndarray            # one per pool-hour kept, in the sample's order
    dof: int                         # pool-hours less regressors and fixed effects
    cov: pd.DataFrame | None = None  # the coefficients' Driscoll-Kraay covariance
    dropped: tuple = ()              # regressors with no variation left once the fixed effects are out
    hours: int = 0                   # the hours the scores span: the T of fixed-b critical values

    @property
    def sigma(self) -> float:
        return float(np.sqrt(self.residuals @ self.residuals / self.dof))

    def combination(self, weights: dict) -> tuple[float, float]:
        """A linear combination of the coefficients, such as phi + beta x U-bar, and its standard error."""
        names = list(weights)
        missing = [n for n in names if n not in self.cov.index]
        if missing:
            raise ValueError(f"no coefficient for {', '.join(missing)} (left out: {', '.join(self.dropped) or 'none'})")
        w = np.array([weights[n] for n in names], dtype=float)
        value = float(w @ self.table.loc[names, "coefficient"].to_numpy())
        return value, float(np.sqrt(w @ self.cov.loc[names, names].to_numpy() @ w))


def independent(X: np.ndarray, raw: np.ndarray, tol: float = TOL) -> np.ndarray:
    """Which columns to keep, in order: a column is left out when what is left of it, once the fixed effects and
    the columns kept before it are out (`X`, after the projection), is less than `tol` of its own spread before
    them (`raw`). So a term with no variation of its own, or one that repeats others, is left out, and the terms
    listed first are kept."""
    scale = np.sqrt(((raw - raw.mean(axis=0)) ** 2).sum(axis=0))
    basis, keep = [], []
    for j in range(X.shape[1]):
        r = X[:, j].astype(float).copy()
        for _ in range(2):                                  # twice: Gram-Schmidt, made safe for rounding
            for q in basis:
                r -= (q @ r) * q
        norm = float(np.linalg.norm(r))
        keep.append(bool(scale[j] > 0 and norm > tol * scale[j]))
        if keep[-1]:
            basis.append(r / norm)
    return np.array(keep, dtype=bool)


def fit(est: pd.DataFrame, columns=EQ1, y: str = "y", bandwidth: int = BANDWIDTH, fe=FE) -> Fit:
    """Least squares of `y` on `columns` with the hour and pool-month fixed effects, on the pool-hours kept (the
    result of `sample`), and Driscoll-Kraay standard errors with `bandwidth` hours. A regressor with no variation
    left once the fixed effects are out is left out and named in `dropped`; its row of the table is empty."""
    columns = list(columns)
    P = Projection(est, fe)
    Z = P(est[[y, *columns]].to_numpy(dtype=float))
    yd, X = Z[:, 0], Z[:, 1:]
    keep = independent(X, est[columns].to_numpy(dtype=float))
    if not keep.any():                      # one pool alone under the hour effects, for instance
        raise ValueError("no regressor has variation left once the fixed effects are out")
    used = [c for c, k in zip(columns, keep, strict=True) if k]
    X = X[:, keep]
    b, *_ = np.linalg.lstsq(X, yd, rcond=None)
    e = yd - X @ b
    A = np.linalg.inv(X.T @ X)
    h = scores_by_hour(X, e, est["hour_utc"])
    V = A @ long_run(h, bandwidth) @ A
    se = np.sqrt(np.diag(V))
    with np.errstate(divide="ignore", invalid="ignore"):          # an outcome that never moves: no t
        t = b / se
    table = pd.DataFrame({"coefficient": b, "se": se, "t": t}, index=used).reindex(columns)
    return Fit(table, e, len(est) - len(used) - P.fixed_effects, pd.DataFrame(V, index=used, columns=used),
               tuple(c for c in columns if c not in used), h.shape[0])


def fixed_b_critical_values(b: float, levels=(0.95,), n: int = 1000, reps: int = 100_000,
                            seed: int = 20261027) -> dict:
    """Two-sided critical values of a t-test whose long-run variance uses the Bartlett kernel with bandwidth b x the
    sample's length (Kiefer and Vogelsang's fixed-b theory), by simulation: `reps` series of `n` independent normal
    draws, the t-statistic of their mean, its `levels` quantiles in absolute value (0.95 for a test at 5%; 0.90 for
    each of two one-sided tests at 5%). Notebook 03, section 9, gives the pilot's 1.995 and the confirmatory
    window's 1.971 with these defaults."""
    rng = np.random.default_rng(seed)
    M = max(1, round(b * n))
    t = []
    for _ in range(reps // 5000):
        e = rng.standard_normal((5000, n))
        mean = e.mean(axis=1)
        dev = e - mean[:, None]
        S = (dev * dev).sum(axis=1)
        for lag in range(1, M):
            S += 2 * (1 - lag / M) * (dev[:, lag:] * dev[:, :-lag]).sum(axis=1)
        t.append(np.sqrt(n) * mean / np.sqrt(S / n))
    a = np.abs(np.concatenate(t))
    return {level: float(np.quantile(a, level)) for level in levels}


def fixed_b_critical_value(b: float, level: float = 0.95, **kw) -> float:
    """One fixed-b critical value (`fixed_b_critical_values`)."""
    return fixed_b_critical_values(b, (level,), **kw)[level]
