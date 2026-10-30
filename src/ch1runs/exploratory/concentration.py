"""Exploratory, after the secondary family's one run (G3s, 30 October 2026): why H1-S's beta_c came out negative.

Not registered. H1-S's registered statistic, beta_c on S1 x C, was significant with the sign against its prediction
(-0.00096, Holm-adjusted p 0.029; docs/pipeline.md, G3s). These analyses were written after that run to read it; they
test nothing, and their readings were written down here before they were run.

C, the ten largest pure-supplier balances over spare cash, is a product of three parts:

    log C = log c10 + log p - log b
    c10   the ten largest pure balances over the pure suppliers' balance: concentration within the group whose
          outflow is the outcome
    p     the pure suppliers' balance over the pool's supply: the group's share of the pool
    b     spare cash over supply, 1 - U: the buffer (-log b rises as spare cash runs out)

The registered check with log C gives the three parts one coefficient. Freeing them asks which part carries the sign:

* `split`: equation (1b) with log C's three parts and their products with S1 in place of C and S1 x C, with equation
  (1)'s terms (S1 x U among them); on H1's primary sample, and on every Aave v3 lending pool beside it.
* `at_the_kink`: equation (2)'s bins, which leave the response's shape in utilisation free, with log c10 and log p and
  their products with S1: concentration at a given distance to the kink.
* `without_each_pool`: the registered beta_c without each of the primary sample's pools.

Readings, written before the run (`reading`): concentration within the group carries the reversal if S1 x log c10
is negative, its 95% fixed-b interval below zero, while S1 x (-log b) holds zero; the response's curvature in
utilisation (flattening as spare cash runs out) carries it if S1 x (-log b) is negative, its interval below zero,
while S1 x log c10 holds zero; both if both are below zero; the group's share of the pool if S1 x log p alone is
below zero; otherwise the parts are not told apart in these data. A beta_c that loses its sign, or keeps it with
an interval that holds zero, with one pool left out rests on that pool. Equation (1)'s estimator, errors and sample
rule throughout; no adjustment for the number of looks, as nothing here is a test.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import estimation
from ch1runs.secondary import common, coverage, kink

PARTS = {"lc10": "log c10: the top ten's share of the pure suppliers' balance",
         "lp": "log p: the pure suppliers' share of supply",
         "nlb": "-log b: -log(spare cash / supply), the buffer's scarcity"}
SPLIT = [*(f"s_{k}" for k in PARTS), *PARTS, *estimation.EQ1]
AT_KINK = ["s_lc10", "s_lp", "lc10", "lp", *kink.EQ2]


def parts(df: pd.DataFrame) -> pd.DataFrame:
    """The panel with log C's three parts (`lc10`, `lp`, `nlb`), their products with S1 (`s_<part>`) and log C
    itself (`log_c`); empty where a balance, supply or spare cash is not positive."""
    d = df.copy()
    num = {c: pd.to_numeric(d[c], errors="coerce").astype(float) for c in ("pure_top10", "balance", "supply",
                                                                          "spare_cash", "coverage_shortfall")}
    ok = (num["pure_top10"] > 0) & (num["balance"] > 0) & (num["supply"] > 0) & (num["spare_cash"] > 0)
    d["lc10"] = np.log((num["pure_top10"] / num["balance"]).where(ok))
    d["lp"] = np.log((num["balance"] / num["supply"]).where(ok))
    d["nlb"] = -np.log((num["spare_cash"] / num["supply"]).where(ok))
    for k in PARTS:
        d[f"s_{k}"] = d["s"] * d[k]
    d["log_c"] = np.log(num["coverage_shortfall"].where(num["coverage_shortfall"] > 0))
    d.attrs = dict(df.attrs)
    return d


def describe(df: pd.DataFrame, keep_few: bool = False) -> pd.DataFrame:
    """Each part's median and spread, pool by pool, on the pool-hours the split keeps, and how far log C is from the
    sum of its parts (zero up to rounding, as the balance cancels)."""
    d = parts(df)
    est = estimation.sample(d, SPLIT, keep_few=keep_few)
    keep = d.merge(est[["pool", "hour_utc"]], on=["pool", "hour_utc"])
    keep["c10"], keep["p"], keep["b"] = np.exp(keep["lc10"]), np.exp(keep["lp"]), np.exp(-keep["nlb"])
    t = keep.groupby("pool")[["c10", "p", "b"]].agg(["median", "min", "max"]).round(3)
    gap = (keep["log_c"] - (keep["lc10"] + keep["lp"] + keep["nlb"])).abs()
    t.attrs["identity gap"] = float(gap.max()) if len(gap) else np.nan
    return t


def _terms(f: estimation.Fit, names, cv: float) -> pd.DataFrame:
    rows = []
    for n in names:
        if n in f.dropped:
            rows.append({"term": n, "note": "left out: no variation once the fixed effects are out"})
            continue
        r = f.table.loc[n]
        value, se = float(r["coefficient"]), float(r["se"])
        rows.append({"term": n, "value": value, "se": se, "t": value / se, "lower": value - cv * se,
                     "upper": value + cv * se, "p": common.fixed_b_p(value / se, f.hours, common.BANDWIDTH)})
    return pd.DataFrame(rows).set_index("term")


def _fit(d: pd.DataFrame, terms: list[str], keep_few: bool) -> tuple[pd.DataFrame, estimation.Fit, float]:
    est = common.nonempty(estimation.sample(d, terms, keep_few=keep_few))
    f = estimation.fit(est, terms, bandwidth=common.BANDWIDTH)
    return est, f, common.critical_value(f, common.BANDWIDTH)


def reading(t: pd.DataFrame) -> str:
    """The reading written before the run, from the split's three products with S1."""
    def below(k: str) -> bool:
        row = t.loc[f"s_{k}"]
        return bool(np.isfinite(row.get("upper", np.nan)) and row["upper"] < 0)

    def holds_zero(k: str) -> bool:
        row = t.loc[f"s_{k}"]
        return bool(np.isfinite(row.get("upper", np.nan)) and row["lower"] <= 0 <= row["upper"])

    if below("lc10") and below("nlb"):
        return "both: concentration within the pure suppliers and the response's curvature in utilisation"
    if below("lc10") and holds_zero("nlb"):
        return "concentration within the pure suppliers"
    if below("nlb") and holds_zero("lc10"):
        return "the response's curvature in utilisation"
    if below("lp") and holds_zero("lc10") and holds_zero("nlb"):
        return "the pure suppliers' share of the pool"
    return "not told apart in these data"


def split(df: pd.DataFrame, keep_few: bool = False) -> dict:
    """Equation (1b) with log C's three parts in place of C: each product with S1, its 95% fixed-b interval and
    p-value, the reading, and the registered log-C check on the same panel beside them."""
    d = parts(df)
    est, f, cv = _fit(d, SPLIT, keep_few)
    t = _terms(f, [f"s_{k}" for k in PARTS], cv)
    t.insert(0, "part", [PARTS[k] for k in PARTS])
    log_c = coverage.estimate(df, form="log", keep_few=keep_few)
    return {"table": t, "reading": reading(t), "pool-hours": len(est), "pools": int(est["pool"].nunique()),
            "log C": {k: log_c[k] for k in ("value", "se", "t", "lower", "upper", "p", "pool-hours")}, "fit": f}


def at_the_kink(df: pd.DataFrame, keep_few: bool = False) -> dict:
    """Equation (2)'s bins with log c10 and log p and their products with S1: concentration at a given distance to
    the kink."""
    d = kink.terms(parts(df))
    est, f, cv = _fit(d, AT_KINK, keep_few)
    return {"table": _terms(f, ["s_lc10", "s_lp"], cv), "pool-hours": len(est), "fit": f}


def without_each_pool(df: pd.DataFrame) -> pd.DataFrame:
    """The registered beta_c (C in levels, the primary sample) with each of the sample's pools left out in turn."""
    pools = sorted(estimation.sample(coverage.terms(df), coverage.EQ1B)["pool"].unique())
    rows = []
    for p in pools:
        try:
            r = coverage.estimate(df[df["pool"] != p])
        except (ValueError, np.linalg.LinAlgError) as exc:       # one pool left alone under the hour effects
            rows.append({"left out": p, "note": f"not estimable: {exc}"})
            continue
        rows.append({"left out": p, **{k: r[k] for k in ("value", "se", "t", "lower", "upper", "p", "pool-hours")}})
    return pd.DataFrame(rows).set_index("left out")


def run(settings, window: str = "confirmatory", group: str = "pure") -> dict:
    """The three analyses on the window (the confirmatory one once the family is registered; the pilot, blinded, as
    a rehearsal), with the registered beta_c beside them."""
    df = common.load(settings, window, group=group)
    reg = coverage.estimate(df)
    out = {"registered": {k: reg[k] for k in ("value", "se", "t", "lower", "upper", "p", "pool-hours")},
           "parts": describe(df), "split": split(df), "panel": df}
    try:
        out["split, every Aave v3 lending pool"] = split(df, keep_few=True)
    except (ValueError, np.linalg.LinAlgError) as exc:
        out["split, every Aave v3 lending pool"] = {"note": f"not estimable: {exc}"}
    out["at the kink"] = at_the_kink(df)
    out["without each pool"] = without_each_pool(df)
    return out
