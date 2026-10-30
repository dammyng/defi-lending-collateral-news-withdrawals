"""Exploratory, H6 (Experimental design v2: "Hypotheses", H6, and "Estimating equations", (7)): loss buffers. A buffer
lowers lambda, the expected bad-debt loss per dollar lent net of the buffer, and lambda scales the whole response to
news: the response to S1 (phi) and its utilisation gradient (beta) shrink together, leaving beta / phi unchanged. The
design: "Equation (1) with S and S x U each interacted with Covered x Post, where Covered marks Core USDC, USDT and
WETH and Post starts on 5 Jun 2025. Prediction: both fall in proportion, leaving beta/phi unchanged. With three
covered pools and the older Safety Module already in place, this is described, not tested."

Equation (1) as registered (H1's primary sample, outcome, terms, sample rule, hour and pool-month fixed effects, and
Driscoll-Kraay errors with the fixed-b critical value), with two terms added: s_cp = S1 x CP and s_u_cp = S1 x u10 x
CP, where CP is 1 in the covered pools (Core USDC, USDT and WETH) from 00:00 UTC on 5 June 2025, Umbrella's
activation, and 0 elsewhere. CP's own level is left to the pool-month effects, as the design's equation has it. In
the other pools, and in the covered pools before Post, the response is phi + beta x u10; in the covered pools after,
(phi + phi_cp) + (beta + beta_cp) x u10.

Reported: phi and beta before and after for the covered pools, their changes, the covered pools' response at their
mean utilisation after Post with the old coefficients and the new, its change, and beta / phi before and after and
its change, each ratio with its delta-method 95% interval.

Readings, written before the run (`reading`):

* the buffer *lowers the response* if the change in the covered pools' response at their mean utilisation after Post,
  phi_cp + beta_cp x u10-bar, has its 95% fixed-b interval below zero; *raises* it if above; otherwise *no change*;
* the gradient *falls* if beta_cp's interval lies below zero, *rises* if above, and otherwise shows *no change*;
* the prediction, both falling in proportion, is *readable* only if phi before has its interval above zero and beta
  before its interval clear of zero; it then *holds* if the response falls and the change in beta / phi has its 95%
  interval around zero, and *fails* otherwise; it is *not readable* where beta before holds zero, as H1 found.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, estimation
from ch1runs.exploratory.suppliers import _stat
from ch1runs.secondary import common

COVERED = ("Core USDC", "Core USDT", "Core WETH")
POST = pd.Timestamp("2025-06-05", tz="UTC")            # Umbrella's activation (the design's protocol changes)
TERMS = [*estimation.EQ1, "s_cp", "s_u_cp"]
NAN = float("nan")


def terms(panel: pd.DataFrame) -> pd.DataFrame:
    """The panel with CP (the covered pools from Post on) and its two interactions."""
    d = panel.copy()
    d["cp"] = (d["pool"].isin(COVERED) & (pd.to_datetime(d["hour_utc"], utc=True) >= POST)).astype(float)
    d["s_cp"] = d["s"] * d["cp"]
    d["s_u_cp"] = d["s_u"] * d["cp"]
    return d


def _side(st: dict) -> str:
    lo, hi = st.get("lower", NAN), st.get("upper", NAN)
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "not estimable"
    return "above" if lo > 0 else "below" if hi < 0 else "within"


def ratio(f: estimation.Fit, num: dict, den: dict) -> dict:
    """num / den for two linear combinations of the coefficients, with the delta method's standard error and the 95%
    fixed-b interval."""
    a, _ = f.combination(num)
    b, _ = f.combination(den)
    names = sorted(set(num) | set(den))
    gn = np.array([num.get(n, 0.0) for n in names]) / b
    gd = -np.array([den.get(n, 0.0) for n in names]) * a / b**2
    g = gn + gd
    se = float(np.sqrt(g @ f.cov.loc[names, names].to_numpy() @ g))
    cv = confirmatory.critical_values(f)[0.95]
    v = a / b
    return {"value": v, "se": se, "lower": v - cv * se, "upper": v + cv * se}


def ratio_change(f: estimation.Fit) -> dict:
    """(beta + beta_cp) / (phi + phi_cp) - beta / phi, with the delta method's standard error and the 95% fixed-b
    interval."""
    c = f.table["coefficient"]
    phi, beta, pc, bc = (float(c[k]) for k in ("s", "s_u", "s_cp", "s_u_cp"))
    pa, ba = phi + pc, beta + bc
    names = ["s", "s_u", "s_cp", "s_u_cp"]
    g = np.array([-ba / pa**2 + beta / phi**2, 1 / pa - 1 / phi, -ba / pa**2, 1 / pa])
    se = float(np.sqrt(g @ f.cov.loc[names, names].to_numpy() @ g))
    cv = confirmatory.critical_values(f)[0.95]
    v = ba / pa - beta / phi
    return {"value": v, "se": se, "lower": v - cv * se, "upper": v + cv * se}


def estimate(est: pd.DataFrame, covered_post_u10: float) -> dict:
    f = estimation.fit(est, TERMS)
    u = covered_post_u10
    out = {"fit": f, "mean u10, covered pools after": u,
           "phi, before (and the other pools)": _stat(*f.combination({"s": 1.0}), f),
           "beta, before (and the other pools)": _stat(*f.combination({"s_u": 1.0}), f),
           "phi, covered pools after": _stat(*f.combination({"s": 1.0, "s_cp": 1.0}), f),
           "beta, covered pools after": _stat(*f.combination({"s_u": 1.0, "s_u_cp": 1.0}), f),
           "change in phi": _stat(*f.combination({"s_cp": 1.0}), f),
           "change in beta": _stat(*f.combination({"s_u_cp": 1.0}), f),
           "response at their mean U, old coefficients": _stat(*f.combination({"s": 1.0, "s_u": u}), f),
           "response at their mean U, new coefficients": _stat(*f.combination(
               {"s": 1.0, "s_u": u, "s_cp": 1.0, "s_u_cp": u}), f),
           "change in the response at their mean U": _stat(*f.combination({"s_cp": 1.0, "s_u_cp": u}), f)}
    out["beta / phi, before"] = ratio(f, {"s_u": 1.0}, {"s": 1.0})
    out["beta / phi, covered pools after"] = ratio(f, {"s_u": 1.0, "s_u_cp": 1.0}, {"s": 1.0, "s_cp": 1.0})
    out["change in beta / phi"] = ratio_change(f)
    return out


def reading(r: dict) -> dict:
    """The readings written before the run (the module's head)."""
    resp = {"below": "lowers the response", "above": "raises the response", "within": "no change"}.get(
        _side(r["change in the response at their mean U"]), "not estimable")
    grad = {"below": "falls", "above": "rises", "within": "no change"}.get(_side(r["change in beta"]),
                                                                           "not estimable")
    phi, beta = r["phi, before (and the other pools)"], r["beta, before (and the other pools)"]
    if _side(phi) == "above" and _side(beta) in ("above", "below"):
        same = _side(r["change in beta / phi"]) == "within"
        prediction = "holds" if (resp == "lowers the response" and same) else "fails"
    else:
        prediction = "not readable (beta before holds zero)" if _side(beta) == "within" else "not readable"
    return {"the buffer": resp, "the gradient": grad, "the prediction (both fall in proportion)": prediction}


def run(settings, window: str = "confirmatory") -> dict:
    """H6 on the window: the estimates, a table of them and the readings."""
    panel = terms(common.load(settings, window, group="pure"))
    est = common.nonempty(estimation.sample(panel, columns=TERMS))
    post = est["pool"].isin(COVERED) & (pd.to_datetime(est["hour_utc"], utc=True) >= POST)
    if not post.any():
        raise ValueError("no covered pool-hour after Post in the window")
    r = estimate(est, float(est.loc[post, "u10"].mean()))
    table = pd.DataFrame({k: v for k, v in r.items() if isinstance(v, dict)}).T
    hours = {"pool-hours": len(est), "covered pool-hours after Post": int(post.sum()),
             "covered pool-hours before Post": int((est["pool"].isin(COVERED) & ~post).sum())}
    return {"window": window, "estimates": r, "table": table[["value", "se", "lower", "upper", "p"]],
            "hours": hours, "reading": reading(r)}
