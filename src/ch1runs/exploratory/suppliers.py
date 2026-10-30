"""Exploratory, for the paper (decided on 27 October 2026, before it was estimated: docs/decisions.md, second table,
"Analyses added for the paper (supplier types; exploratory)"), run after the secondary family: equation (1) for the
two parts of the pure suppliers, those who hold directly (D6's group `pure_direct`) and the managed ones, vaults and
other contracts (the pure less the direct), and the difference of their beta, for the registered outcome and for the
robustness outcome without what is put back within a day (`outflow_24h_kept_out`).

The managed part's outflow is exact, as the capped outflow is a sum over wallets:

    y_managed = (y_pure x b_pure - y_direct x b_direct) / (b_pure - b_direct)

with its balance b_pure - b_direct, its lagged outflows built the same way at t - 25 and t - 169 (from the 24-hour and
7-day outflows, as the panel's are, whatever the outcome), and its log balance. It is used in the pool-hours where
the managed balance is $1m or more at the start of hour t. Equation (1)'s terms, sample rule (the primary sample),
estimator and errors (Driscoll-Kraay, 48 hours, the fixed-b critical value) throughout. The difference, beta_managed
- beta_direct, comes from one regression of the two parts stacked, every term and both sets of fixed effects their
own, so that the coefficients are the parts' own and the covariance is joint, the scores of both added by hour on one
clock. It is reported twice: with each part on its own sample (the decision's wording), and with the direct part on
the managed part's pool-hours, so that the hours compared are the same.

Beside them, descriptive: each part's response to S1 itself at its mean utilisation, phi + beta U-bar, the level that
the fund literature's flow-performance sensitivity measures (Chen, Goldstein and Jiang 2010).

Readings, written before the run (`reading`; the decision of 27 October set no prediction, as two forces pull apart:
large, institutional holders internalising their exit's cost, and managers who fear redemptions leaving early):

* a part *amplifies* if its beta's 95% fixed-b interval lies above zero, *dampens* if below, and otherwise *holds
  zero*;
* holder type *matters* if the difference's interval excludes zero in both versions, is *suggestive* if in one, and
  *makes no difference* if in neither;
* a part *responds to bad news* if phi + beta U-bar has its interval above zero;
* for the paper in the line of the fund-fragility literature: the holder-type channel is *there* if a part amplifies
  or holder type matters, for the registered outcome; otherwise it is *absent*, and the case for that paper rests on
  the allocators' cash hoarding (the second analysis of 27 October, to come).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, data, estimation, panel
from ch1runs.secondary import common

MANAGED_MIN_USD = 1_000_000            # the managed part is used where it holds $1m or more (27 October)
OUTCOMES = {"outflow_24h": "the registered 24-hour outflow",
            "outflow_24h_kept_out": "without what is put back within a day"}
PARTS = {"pure": "all the pure suppliers (H1's group: the registered beta)",
         "direct": "the direct holders (pure_direct)",
         "managed": "the managed: vaults and other contracts (pure less direct)"}
DAY = pd.Timedelta(days=1)
HOUR = pd.Timedelta(hours=1)
KEYS = ["market", "reserve", "hour_utc"]


def managed_part(settings, pure: pd.DataFrame, window: str, outcome: str = "outflow_24h",
                 min_usd: float = MANAGED_MIN_USD) -> pd.DataFrame:
    """The managed part's panel: the pure panel's state, shocks and flags, with the managed part's outcome, lagged
    outflows, balance and log balance in place of the pure suppliers', in the pool-hours where it holds `min_usd` or
    more."""
    keys = pure[["market", "reserve", "pool"]].drop_duplicates().reset_index(drop=True)
    start, end = data.windows(settings)[window]
    cols = sorted({"balance", "outflow_24h", "outflow_168h", outcome})
    o = panel._read(settings, "derived/D6_outcomes", ['"group"', *cols], start - 8 * DAY, end, keys,
                    where="t.\"group\" IN ('pure', 'pure_direct')")
    p = o[o["group"] == "pure"].drop(columns="group").set_index(KEYS)
    d = o[o["group"] == "pure_direct"].drop(columns="group").set_index(KEYS)
    p, d = p.align(d, join="inner")
    bm = p["balance"] - d["balance"]
    m = pd.DataFrame({"balance": bm.where(bm > 0)})
    for c in cols:
        if c != "balance":
            m[c] = (p[c] * p["balance"] - d[c] * d["balance"]) / m["balance"]
    m = m.reset_index()
    out = pure.drop(columns=["y", "y_prev24", "y_prev168", "balance", "log_balance"], errors="ignore")
    out = out.merge(m[[*KEYS, outcome, "balance"]].rename(columns={outcome: "y"}), on=KEYS, how="left")
    for name, col, lag in (("y_prev24", "outflow_24h", 25), ("y_prev168", "outflow_168h", 169)):
        past = m[[*KEYS, col]].rename(columns={col: name})
        past["hour_utc"] = past["hour_utc"] + lag * HOUR          # the outflow over t - lag + 1 .. t - 1, seen at t
        out = out.merge(past, on=KEYS, how="left")
    out["log_balance"] = np.log(out["balance"].where(out["balance"] > 0))
    usd = out["balance"] * pd.to_numeric(out["price_usd"], errors="coerce")
    out = out[usd >= min_usd].sort_values(["pool", "hour_utc"]).reset_index(drop=True)
    out.attrs = dict(pure.attrs) | {"group": "managed (pure less pure_direct)", "managed_min_usd": min_usd}
    return out


def load_parts(settings, window: str, outcome: str = "outflow_24h", min_usd: float = MANAGED_MIN_USD,
               panels: tuple | None = None) -> dict:
    """The three panels for `outcome` (the window's guard and blinding as the secondary family's: `common.load`);
    `panels`, the pure and direct panels already loaded (they hold every outcome: `y` is set from the one asked)."""
    pure, direct = panels or (common.load(settings, window, group="pure"),
                              common.load(settings, window, group="pure_direct"))
    pure, direct = pure.copy(), direct.copy()
    for df in (pure, direct):
        df["y"] = df[outcome]
    return {"pure": pure, "direct": direct, "managed": managed_part(settings, pure, window, outcome, min_usd)}


def shares(parts: dict) -> pd.DataFrame:
    """The managed part's share of the pure suppliers' balance, pool by pool, over the pool-hours the primary sample
    keeps: its median, 10th and 90th percentiles, and the hours in which it holds $1m or more."""
    est = estimation.sample(parts["pure"])
    p = parts["pure"].merge(est[["pool", "hour_utc"]], on=["pool", "hour_utc"])
    m = parts["managed"][["pool", "hour_utc", "balance"]].rename(columns={"balance": "managed"})
    p = p.merge(m, on=["pool", "hour_utc"], how="left")
    p["share"] = (p["managed"] / p["balance"]).fillna(0.0)
    t = p.groupby("pool")["share"].quantile([0.1, 0.5, 0.9]).unstack()
    t.columns = ["p10", "median", "p90"]
    t["pool-hours"] = p.groupby("pool").size()
    t["with $1m or more managed"] = p.groupby("pool")["managed"].count()
    return t


def stack(a: pd.DataFrame, b: pd.DataFrame, names=("direct", "managed"), columns=estimation.EQ1) -> pd.DataFrame:
    """Two estimation samples stacked, each term and each set of fixed effects its own (`<term>_<name>`, `hour_g`,
    `pm_g`): one regression gives each part's coefficients and their joint covariance."""
    parts = []
    for name, est in zip(names, (a, b), strict=True):
        s = est[["pool", "hour_utc", "pool_month", "y"]].copy()
        for other in names:
            for c in columns:
                s[f"{c}_{other}"] = est[c].to_numpy(dtype=float) if other == name else 0.0
        s["hour_g"] = s["hour_utc"].astype(str) + " " + name
        s["pm_g"] = s["pool_month"] + " " + name
        s["part"] = name
        parts.append(s)
    return pd.concat(parts, ignore_index=True)


def _stat(value: float, se: float, f: estimation.Fit) -> dict:
    cv = confirmatory.critical_values(f)[0.95]
    t = value / se if se > 0 else np.nan
    return {"value": value, "se": se, "t": t, "lower": value - cv * se, "upper": value + cv * se,
            "p": common.fixed_b_p(t, f.hours) if np.isfinite(t) else np.nan}


def compare(a: pd.DataFrame, b: pd.DataFrame, names=("direct", "managed")) -> dict:
    """The two parts' beta, their difference (b less a) and each part's response at its mean utilisation, from the
    stacked regression."""
    st = stack(a, b, names)
    cols = [f"{c}_{n}" for n in names for c in estimation.EQ1]
    f = estimation.fit(st, cols, y="y", fe=("hour_g", "pm_g"))
    out = {"fit": f, "pool-hours": {n: int((st["part"] == n).sum()) for n in names}}
    for n, est in zip(names, (a, b), strict=True):
        out[n] = _stat(*f.combination({f"s_u_{n}": 1.0}), f)
        ubar = float(est["u10"].mean())
        level = f.combination({f"s_{n}": 1.0, f"s_u_{n}": ubar})
        out[f"{n}, level at mean U"] = _stat(*level, f) | {"mean U": ubar / 10}
    out["difference"] = _stat(*f.combination({f"s_u_{names[1]}": 1.0, f"s_u_{names[0]}": -1.0}), f)
    return out


def classify(r: dict) -> str:
    if not np.isfinite(r.get("upper", np.nan)):
        return "not estimable"
    return "amplifies" if r["lower"] > 0 else "dampens" if r["upper"] < 0 else "holds zero"


def reading(own: dict, same: dict) -> dict:
    """The readings written before the run (the module's head), from the two versions of the comparison."""
    excl = [bool(np.isfinite(x["difference"]["upper"]) and (x["difference"]["lower"] > 0 or
                                                            x["difference"]["upper"] < 0)) for x in (own, same)]
    holder = "matters" if all(excl) else "suggestive" if any(excl) else "makes no difference"
    parts = {n: classify(own[n]) for n in ("direct", "managed")}
    response = {n: ("responds to bad news" if own[f"{n}, level at mean U"]["lower"] > 0 else
                    "falls after bad news" if own[f"{n}, level at mean U"]["upper"] < 0 else "no response")
                for n in ("direct", "managed")}
    channel = "there" if ("amplifies" in parts.values() or holder == "matters") else "absent"
    return {"direct": parts["direct"], "managed": parts["managed"], "holder type": holder,
            "response at mean utilisation": response, "holder-type channel, for the paper": channel}


def run(settings, window: str = "confirmatory", min_usd: float = MANAGED_MIN_USD) -> dict:
    """The split for both outcomes: the registered beta of all the pure suppliers beside, each part's beta, the
    difference in both versions, the responses at mean utilisation, and the readings."""
    out = {}
    panels = (common.load(settings, window, group="pure"), common.load(settings, window, group="pure_direct"))
    for outcome in OUTCOMES:
        parts = load_parts(settings, window, outcome, min_usd, panels)
        est = {n: common.nonempty(estimation.sample(df)) for n, df in parts.items()}
        pure = estimation.fit(est["pure"])
        reg = _stat(float(pure.table.loc[estimation.TARGET, "coefficient"]),
                    float(pure.table.loc[estimation.TARGET, "se"]), pure)
        own = compare(est["direct"], est["managed"])
        hours = est["managed"][["pool", "hour_utc"]]
        same = compare(est["direct"].merge(hours, on=["pool", "hour_utc"]), est["managed"])
        rows = {"all pure suppliers (registered)": reg | {"pool-hours": len(est["pure"])},
                "direct": own["direct"] | {"pool-hours": own["pool-hours"]["direct"]},
                "managed": own["managed"] | {"pool-hours": own["pool-hours"]["managed"]},
                "managed less direct": own["difference"],
                "managed less direct, on the same pool-hours": same["difference"],
                "direct, on the managed part's pool-hours": same["direct"]
                | {"pool-hours": same["pool-hours"]["direct"]}}
        levels = {"direct": own["direct, level at mean U"], "managed": own["managed, level at mean U"]}
        out[outcome] = {"table": pd.DataFrame(rows).T[["value", "se", "t", "lower", "upper", "p", "pool-hours"]],
                        "levels": pd.DataFrame(levels).T, "reading": reading(own, same),
                        "shares": shares(parts) if outcome == "outflow_24h" else None}
    return out
