"""H1-S, scarcity at a given utilisation: equation (1b) (Experimental design v2, "Estimating equations"; decided with
the author on 29 October 2026, docs/decisions.md).

    y = beta_c (S x C) + gamma_c C + beta (S x U) + phi S + gamma U + kappa' L + X' delta + alpha_pm + tau_t + e

C is the coverage shortfall at the hour's start, the ten largest pure-supplier balances over spare cash (D6_state's
`coverage_shortfall`): above 1, those ten alone could drain the pool. With S x U and the loss terms kept, beta_c is
identified from how concentrated claims are at the same utilisation. Prediction: beta_c > 0. Equation (1)'s
estimator, sample rule and errors (analysis.estimation); the registered statistic is beta_c's t, two-sided against
the fixed-b critical value, its p-value from the same simulation.

* C enters in levels, as the design writes it; log C is a robustness check. C is skewed where spare cash dips: in
  the confirmatory window's state, on the hours the sample rule can keep in the primary sample's pools, its medians
  are 1 to 3, its 99th percentiles 2.5 to 8.5 and its maxima 11 to 52, and the top 1% of hours carry a quarter of
  its variance.
* The design's other robustness for H1-S, hours of cover in place of C: log hours of cover (spare cash over the
  median day's withdrawals over 24, analysis.panel.hours_of_cover), predicted negative.
* Every Aave v3 lending pool as a robustness check; SparkLend's and Compound v3's beside.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import estimation
from ch1runs.secondary import common

TARGET = "s_c"
EQ1B = [TARGET, "c", *estimation.EQ1]
FORMS = ("levels", "log")
PREDICTION = "+"


def terms(df: pd.DataFrame, form: str = "levels", source: str = "coverage_shortfall") -> pd.DataFrame:
    """The panel with C (`c`, from `source`, in levels or logs) and S x C (`s_c`)."""
    if form not in FORMS:
        raise ValueError(f"C enters in {' or '.join(FORMS)}, not {form!r}")
    d = df.copy()
    c = pd.to_numeric(d[source], errors="coerce").astype(float)
    d["c"] = np.log(c.where(c > 0)) if form == "log" else c
    d[TARGET] = d["s"] * d["c"]
    d.attrs = dict(df.attrs)
    return d


def estimate(df: pd.DataFrame, form: str = "levels", source: str = "coverage_shortfall",
             bandwidth: int = common.BANDWIDTH, keep_few: bool = False) -> dict:
    """Equation (1b) on the pool-hours the sample rule keeps: beta_c with its standard error, fixed-b critical
    value and two-sided p-value, and the fit."""
    d = terms(df, form, source)
    est = common.nonempty(estimation.sample(d, EQ1B, keep_few=keep_few))
    f = estimation.fit(est, EQ1B, bandwidth=bandwidth)
    if TARGET in f.dropped:
        raise ValueError("S x C has no variation left once the fixed effects are out")
    row = f.table.loc[TARGET]
    cv = common.critical_value(f, bandwidth)
    value, se = float(row["coefficient"]), float(row["se"])
    return {"value": value, "se": se, "t": value / se, "critical value": cv, "lower": value - cv * se,
            "upper": value + cv * se, "p": common.fixed_b_p(value / se, f.hours, bandwidth),
            "pool-hours": len(est), "pools": int(est["pool"].nunique()), "fit": f}


def run(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None) -> dict:
    """H1-S as registered (the primary sample, C in levels), with its checks: log C, log hours of cover in place of
    C, every Aave v3 lending pool, and SparkLend's and Compound v3's lending pools beside."""
    df = common.load(settings, window, group=group, outcome=outcome)
    main = estimate(df)
    rows = [("registered: C in levels", main)]
    for name, kw in (("log C", {"form": "log"}),
                     ("log hours of cover in place of C (predicted negative)", {"form": "log",
                                                                                 "source": "hours_of_cover"}),
                     ("every Aave v3 lending pool", {"keep_few": True})):
        try:
            rows.append((name, estimate(df, **kw)))
        except (ValueError, np.linalg.LinAlgError) as exc:
            rows.append((name, {"note": f"not estimable: {exc}"}))
    try:
        rep = common.load(settings, window, markets_=common.REPLICATION_MARKETS, group=group, outcome=outcome)
        rows.append(("SparkLend and Compound v3 (beside)", estimate(rep)))
    except (ValueError, np.linalg.LinAlgError) as exc:
        rows.append(("SparkLend and Compound v3 (beside)", {"note": f"not estimable: {exc}"}))
    table = pd.DataFrame([{"check": n, **{k: v for k, v in r.items() if k != "fit"}} for n, r in rows]).set_index(
        "check")
    return {"registered": main, "table": table, "panel": df}
