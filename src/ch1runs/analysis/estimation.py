"""Equation (1)'s estimator as one module (chunk 11): the pool-hours kept, the hour and pool-month fixed effects
taken out, least squares, and Driscoll and Kraay's standard errors (Bartlett kernel, 48 hours). Notebook 03 does
the same steps by hand in parts 1 and 2 and checks this module against them in part 4; the code to be registered
at G2 is this one.

The fixed effects are taken out exactly, in one step, rather than by alternating projections (part 1): by
Frisch-Waugh-Lovell, the hour means are taken out first; the pool-month effects g then solve a small system, one
equation per pool-month, C g = r, with C = D'MD and r = D'Mv (D the pool-month dummies, M the hour demeaning);
what is left of v is Mv - MDg. It is the same projection, done in one pass, which matters when it is done thousands
of times (the power simulation).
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
HOUR = pd.Timedelta(hours=1)


def sample(df: pd.DataFrame, columns=EQ1, y: str | None = "y") -> pd.DataFrame:
    """The pool-hours the estimation keeps (notebook 03, section 1): every variable present, outside the excluded
    hours (A6), and after the pool entered the sample (not applied in the pilot, where every pool is still being
    measured). The depeg exists only for stablecoin pools and net issuance only for USDC and USDT: elsewhere they
    are set to 0, which with the pool-month fixed effects is the same as leaving them out there."""
    d = df.copy()
    if "own_depeg" in columns:
        d["own_depeg"] = d["own_depeg"].where(d["stablecoin"].astype(bool), 0.0)
    if "net_issuance_24h" in columns:
        has = d.groupby("pool")["net_issuance_24h"].transform(lambda x: x.notna().any())
        d["net_issuance_24h"] = d["net_issuance_24h"].where(has, 0.0)
    need = [*([y] if y else []), *columns]
    entered = ~d["before_entry"].astype(bool) | (d.attrs.get("window") == "pilot")
    keep = d[need].notna().all(axis=1) & ~d["excluded"].astype(bool) & entered
    out = d.loc[keep, ["pool", "hour_utc", "pool_month", *need]].reset_index(drop=True)
    out.attrs = dict(df.attrs)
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
    table: pd.DataFrame              # coefficient, se, t; one row per regressor
    residuals: np.ndarray            # one per pool-hour kept, in the sample's order
    dof: int                         # pool-hours less regressors and fixed effects

    @property
    def sigma(self) -> float:
        return float(np.sqrt(self.residuals @ self.residuals / self.dof))


def fit(est: pd.DataFrame, columns=EQ1, y: str = "y", bandwidth: int = BANDWIDTH, fe=FE) -> Fit:
    """Least squares of `y` on `columns` with the hour and pool-month fixed effects, on the pool-hours kept (the
    result of `sample`), and Driscoll-Kraay standard errors with `bandwidth` hours."""
    P = Projection(est, fe)
    Z = P(est[[y, *columns]].to_numpy(dtype=float))
    yd, X = Z[:, 0], Z[:, 1:]
    b, *_ = np.linalg.lstsq(X, yd, rcond=None)
    e = yd - X @ b
    A = np.linalg.inv(X.T @ X)
    V = A @ long_run(scores_by_hour(X, e, est["hour_utc"]), bandwidth) @ A
    se = np.sqrt(np.diag(V))
    table = pd.DataFrame({"coefficient": b, "se": se, "t": b / se}, index=list(columns))
    return Fit(table, e, len(est) - len(columns) - P.fixed_effects)
