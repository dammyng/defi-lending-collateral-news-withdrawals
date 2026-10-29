"""H2, the rate kink stabilises (Experimental design v2, "Estimating equations" (2) and (3); decided with the author
on 29 October 2026, docs/decisions.md).

Equation (2), the dose-response around the kink: utilisation at the hour's start relative to the pool's kink U*
(D6_state's `kink`, the optimal usage ratio), in percentage points, d = 100 (U - U*), falls in one of five bins:
more than 20 below (d < -20), 20 to 5 below (-20 <= d < -5, the reference), 5 below to the kink (-5 <= d < 0), up
to 3 above (0 <= d <= 3) and more than 3 above (d > 3). S times each bin but the reference, S itself and each bin
but the reference enter with equation (1)'s loss terms and controls (S2, S2 x U, S's 24-hour sum and its product
with U, the lagged outflows, the log balance, the depeg, net issuance); the bins replace U and S x U. The registered
statistic is beta for more than 3 above minus beta for 5 below to the kink, predicted negative (above the kink the
steep rate pays suppliers to stay, so the response stops rising). Equation (1)'s estimator and errors.

Equation (3), reported beside and not tested: theta on S x A x slope2, A = 1 above the kink, with the product's
lower-order terms. Only slopes set by a governance vote, a risk steward or the market's deployer identify theta
(`rate_regime`); the risk oracle, which moves slope2 with utilisation (from about August 2025 on WETH), enters as a
regime of its own: its hours carry S x A x R, A x R, S x R and R (R = 1 in them) in place of slope2's terms.
Prediction: theta < 0.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import estimation
from ch1runs.secondary import common

BINS = ("below20", "ref", "near", "above0", "above3")
LABELS = {"below20": "more than 20 pp below", "ref": "20 to 5 pp below (reference)", "near": "5 pp below to the kink",
          "above0": "up to 3 pp above", "above3": "more than 3 pp above"}
OTHER = tuple(b for b in BINS if b != "ref")
LOSS_AND_CONTROLS = ["s2", "s2_u", "s_prev24", "s_prev24_u", "y_prev24", "y_prev168", "log_balance", "own_depeg",
                     "net_issuance_24h"]
EQ2 = [*(f"s_{b}" for b in OTHER), "s", *(f"b_{b}" for b in OTHER), *LOSS_AND_CONTROLS]
CONTRAST = {"s_above3": 1.0, "s_near": -1.0}
PREDICTION = "-"
ORACLE = "risk_oracle"               # D6_state's rate_regime when the risk oracle set the curve last
EQ3 = ["s_a_slope2", "s_a", "s_slope2", "a_slope2", "a", "slope2_set", "s_a_r", "s_r", "a_r", "r", "s",
       *LOSS_AND_CONTROLS]


def kink_bin(df: pd.DataFrame) -> pd.Series:
    """Each pool-hour's bin of distance to the kink (`BINS`); empty where the kink or utilisation is."""
    d = 100 * (pd.to_numeric(df["utilisation"], errors="coerce") - pd.to_numeric(df["kink"], errors="coerce"))
    out = pd.Series(pd.NA, index=df.index, dtype="object")
    out[d < -20] = "below20"
    out[(d >= -20) & (d < -5)] = "ref"
    out[(d >= -5) & (d < 0)] = "near"
    out[(d >= 0) & (d <= 3)] = "above0"
    out[d > 3] = "above3"
    return out


def terms(df: pd.DataFrame) -> pd.DataFrame:
    """The panel with the bins' dummies (`b_<bin>`), S times each (`s_<bin>`) and equation (3)'s terms."""
    d = df.copy()
    d["kink_bin"] = kink_bin(d)
    known = d["kink_bin"].notna()
    for b in OTHER:
        d[f"b_{b}"] = (d["kink_bin"] == b).astype(float).where(known)
        d[f"s_{b}"] = d["s"] * d[f"b_{b}"]
    a = (pd.to_numeric(d["utilisation"], errors="coerce") > pd.to_numeric(d["kink"], errors="coerce")).astype(float)
    r = (d["rate_regime"] == ORACLE).astype(float)
    slope2 = pd.to_numeric(d["slope2"], errors="coerce").astype(float) * (1 - r)     # set by vote, steward, deployer
    d["a"], d["r"], d["slope2_set"] = a.where(known), r, slope2
    d["s_a"], d["s_r"], d["a_r"] = d["s"] * d["a"], d["s"] * r, d["a"] * r
    d["s_a_r"] = d["s"] * d["a"] * r
    d["s_slope2"], d["a_slope2"] = d["s"] * slope2, d["a"] * slope2
    d["s_a_slope2"] = d["s"] * d["a"] * slope2
    d.attrs = dict(df.attrs)
    return d


def hours_by_bin(df: pd.DataFrame, keep_few: bool = False) -> pd.DataFrame:
    """The pool-hours the sample rule keeps in each bin, pool by pool (the state alone)."""
    d = terms(df)
    est = estimation.sample(d, EQ2, keep_few=keep_few)
    keep = d.merge(est[["pool", "hour_utc"]], on=["pool", "hour_utc"])
    t = keep.groupby(["pool", "kink_bin"]).size().unstack(fill_value=0).reindex(columns=list(BINS), fill_value=0)
    t.loc["all"] = t.sum()
    return t.rename(columns=LABELS)


def estimate(df: pd.DataFrame, bandwidth: int = common.BANDWIDTH, keep_few: bool = False) -> dict:
    """Equation (2): each bin's beta relative to the reference, and the registered contrast with its standard
    error, fixed-b critical value and two-sided p-value."""
    est = common.nonempty(estimation.sample(terms(df), EQ2, keep_few=keep_few))
    f = estimation.fit(est, EQ2, bandwidth=bandwidth)
    missing = [c for c in CONTRAST if c in f.dropped]
    if missing:
        raise ValueError(f"{', '.join(missing)} has no variation left once the fixed effects are out")
    value, se = f.combination(CONTRAST)
    cv = common.critical_value(f, bandwidth)
    betas = f.table.loc[[f"s_{b}" for b in OTHER]].rename(index={f"s_{b}": LABELS[b] for b in OTHER})
    return {"value": value, "se": se, "t": value / se, "critical value": cv, "lower": value - cv * se,
            "upper": value + cv * se, "p": common.fixed_b_p(value / se, f.hours, bandwidth), "pool-hours": len(est),
            "pools": int(est["pool"].nunique()), "betas": betas, "fit": f}


def slope2(df: pd.DataFrame, bandwidth: int = common.BANDWIDTH, keep_few: bool = False) -> dict:
    """Equation (3), reported and not tested: theta on S x A x slope2 (slope2 set by vote, steward or deployer),
    the risk oracle's hours a regime of their own."""
    est = common.nonempty(estimation.sample(terms(df), EQ3, keep_few=keep_few))
    f = estimation.fit(est, EQ3, bandwidth=bandwidth)
    if "s_a_slope2" in f.dropped:
        return {"note": "theta not estimable: slope2 set by vote, steward or deployer does not vary within the "
                        "pool-months above the kink", "dropped": f.dropped, "pool-hours": len(est)}
    row = f.table.loc["s_a_slope2"]
    cv = common.critical_value(f, bandwidth)
    value, se = float(row["coefficient"]), float(row["se"])
    return {"value": value, "se": se, "t": value / se, "critical value": cv, "lower": value - cv * se,
            "upper": value + cv * se, "pool-hours": len(est), "dropped": f.dropped,
            "oracle hours": int(est["r"].sum()),
            "fit": f}


def run(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None) -> dict:
    """H2 as registered (the primary sample), with every Aave v3 lending pool and SparkLend's and Compound v3's
    beside, the hours in each bin, and equation (3)."""
    df = common.load(settings, window, group=group, outcome=outcome)
    main = estimate(df)
    rows = [("registered: the primary sample", main)]
    try:
        rows.append(("every Aave v3 lending pool", estimate(df, keep_few=True)))
    except (ValueError, np.linalg.LinAlgError) as exc:
        rows.append(("every Aave v3 lending pool", {"note": f"not estimable: {exc}"}))
    try:
        rep = common.load(settings, window, markets_=common.REPLICATION_MARKETS, group=group, outcome=outcome)
        rows.append(("SparkLend and Compound v3 (beside)", estimate(rep)))
    except (ValueError, np.linalg.LinAlgError) as exc:
        rows.append(("SparkLend and Compound v3 (beside)", {"note": f"not estimable: {exc}"}))
    table = pd.DataFrame([{"check": n, **{k: v for k, v in r.items() if k not in ("fit", "betas")}}
                          for n, r in rows]).set_index("check")
    try:
        eq3 = slope2(df)
    except (ValueError, np.linalg.LinAlgError) as exc:
        eq3 = {"note": f"not estimable: {exc}"}
    return {"registered": main, "table": table, "bins": hours_by_bin(df), "slope2": eq3, "panel": df}
