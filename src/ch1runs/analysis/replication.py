"""The secondary horizons and the replications (chunk 11; notebook 04, part 4; Experimental design v2, "Estimating
equations": "Horizons of 1, 6 and 72 hours are secondary; the response over 1 to 48 hours is shown as a figure";
"Inference, power and decision rules": "Replication: SparkLend and Compound v3 pooled replicate if beta has the
same sign and its 90% interval excludes zero", and the decision table's Inconclusive row: "a pooled run with the
replication pools follows, labelled as a second look"). None of them enters the decision rule.

* The horizons: equation (1) with the outflow over 1, 6, 12, 48 and 72 hours as y (24, the primary, beside them),
  the lagged outflows staying the 24-hour and 7-day outflows before t, on the primary sample, with Driscoll-Kraay
  errors at a bandwidth of twice the horizon (the design's rule: 48 hours for the 24-hour outcome, 144 for the
  72-hour one) and the fixed-b critical value of each. The design's secondary horizons are 1, 6 and 72; 12 and 48
  were added to D6_outcomes with the author on 29 October 2026, so that the figure spans the design's 1 to 48 hours
  at 1, 6, 12, 24 and 48 (and 72), not at every hour (`NOT_RUN`).
* The replication: equation (1) on SparkLend's and Compound v3's lending pools together, by the primary sample's
  rule (100 or more non-intermediated suppliers before entry), with beta's 90% interval at the fixed-b critical
  value: it replicates when beta has the primary beta's sign and its 90% interval excludes zero. Each protocol's
  pools alone are shown beside, where two or more are left to carry the hour fixed effects.
* The paused pools (24 October 2026: the robustness check of leaving out paused hours): only Compound v3 paused
  withdrawals in the window, so the check is the replication's: each pool paused at some hour of a stress episode
  (D5_episodes) left out for the whole episode (D6_state and D5_episodes alone say which).
* The second look: equation (1) on every market's lending pools together, Aave v3's with the replications', by the
  same rule; read only if the decision is Inconclusive, and labelled so.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, data, estimation, inference, panel

HORIZONS = (1, 6, 12, 24, 48, 72)  # 24 is the primary; the design's secondary horizons are 1, 6 and 72; 12 and 48
                                   # from 29 October 2026, for the figure's span of 1 to 48 hours
FIT_COLUMNS = ["beta", "se", "t", "c95", "lower95", "upper95", "c90", "lower90", "upper90", "pools", "pool-hours",
               "hours", "left out", "note"]
NOT_RUN = {
    "the response at every hour from 1 to 48 (the design's figure)": "decided with the author on 29 October 2026: "
    "12 and 48 hours added to D6_outcomes, so the figure shows 1, 6, 12, 24, 48 and 72; not every hour",
    "the prospective window (17 October 2026 to 31 March 2027)": "pulled by the frozen pipeline in week 26 and run "
    "once, beta with its interval and no threshold (chunk 12)",
}


def replication_markets(settings) -> list[str]:
    """The markets whose design role is a replication: SparkLend and the Compound v3 markets."""
    out = [k for k, m in settings.markets.items() if m.design_role.startswith("replication")]
    out += [k for k, c in settings.comets.items() if c.design_role.startswith("replication")]
    return sorted(out)


def fit(est: pd.DataFrame, bandwidth: int = estimation.BANDWIDTH) -> dict:
    """Beta on the pool-hours kept, with its standard error and both fixed-b intervals (95% two-sided; 90%, for
    the replication's rule); a sample that cannot carry it (one pool under the hour effects) says so."""
    base = {"pools": int(est["pool"].nunique()) if len(est) else 0, "pool-hours": len(est),
            "hours": int(est["hour_utc"].nunique()) if len(est) else 0}
    try:
        f = estimation.fit(est, bandwidth=bandwidth)
    except (ValueError, IndexError, KeyError, np.linalg.LinAlgError) as e:
        return dict.fromkeys(FIT_COLUMNS, np.nan) | base | {"left out": "", "note": f"not estimable: {e}"}
    if estimation.TARGET in f.dropped:
        return dict.fromkeys(FIT_COLUMNS, np.nan) | base | {"left out": ", ".join(f.dropped),
                                                             "note": "not estimable: S1 x U has no variation left"}
    r = f.table.loc[estimation.TARGET]
    cv = confirmatory.critical_values(f, bandwidth)
    b, se = float(r["coefficient"]), float(r["se"])
    return {"beta": b, "se": se, "t": b / se, "c95": cv[0.95], "lower95": b - cv[0.95] * se,
            "upper95": b + cv[0.95] * se, "c90": cv[0.90], "lower90": b - cv[0.90] * se, "upper90": b + cv[0.90] * se,
            **base, "left out": ", ".join(f.dropped), "note": ""}


def horizons(settings, window: str = "pilot", group: str = "pure", unblind: bool = False) -> pd.DataFrame:
    """Beta at each horizon on the primary sample, at twice the horizon's bandwidth (the module's head)."""
    rows = {}
    have = panel._columns(settings, "derived/D6_outcomes")
    for h in HORIZONS:
        if f"outflow_{h}h" not in have:
            rows[h] = {"bandwidth": 2 * h, **dict.fromkeys(FIT_COLUMNS, np.nan),
                       "note": f"not estimable: D6_outcomes has no column 'outflow_{h}h': rebuild it (`ch1runs panel`)"}
            continue
        p = panel.load_panel(settings, window=window, pools="lending", markets=confirmatory.markets(window),
                             group=group, horizon=h, unblind=unblind)
        rows[h] = {"bandwidth": 2 * h, **fit(estimation.sample(p), bandwidth=2 * h)}
    out = pd.DataFrame(rows).T
    out.index.name = "horizon (hours)"
    return out


def replication(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None,
                unblind: bool = False, primary_beta: float | None = None) -> dict:
    """The replication on SparkLend's and Compound v3's lending pools together, each protocol's alone beside it,
    and the design's rule against the primary beta (the module's head)."""
    df = panel.load_panel(settings, window=window, pools="lending", markets=replication_markets(settings),
                          group=group, outcome=outcome, unblind=unblind)
    est = estimation.sample(df)
    market = dict(zip(df["pool"], df["market"], strict=False))
    rows = {"SparkLend and Compound v3": fit(est)}
    for name, keep in (("SparkLend", lambda m: m == "sparklend"), ("Compound v3", lambda m: m.startswith("comet"))):
        part = est[[keep(market[p]) for p in est["pool"]]].reset_index(drop=True)
        rows[name] = fit(part)
    pooled = rows["SparkLend and Compound v3"]
    same = None if primary_beta is None or np.isnan(pooled["beta"]) else bool(np.sign(pooled["beta"])
                                                                              == np.sign(primary_beta))
    excludes = None if np.isnan(pooled["beta"]) else bool(pooled["lower90"] > 0 or pooled["upper90"] < 0)
    verdict = {"the primary beta": primary_beta, "same sign": same, "90% interval excludes zero": excludes,
               "replicates": None if same is None or excludes is None else same and excludes}
    return {"table": pd.DataFrame(rows).T[FIT_COLUMNS], "verdict": verdict, "pools": sorted(est["pool"].unique()),
            "left out for few suppliers": est.attrs.get("pools_left_out_few_suppliers", []), "panel": df, "est": est}


def paused_in_episodes(settings, window: str, markets: list[str]) -> pd.DataFrame:
    """Each lending pool of `markets` that paused withdrawals in some hour of a stress episode, with the episode and
    its paused hours (D6_state and D5_episodes alone: no outcome, no shock)."""
    start, end = data.windows(settings)[window]
    pl = data.pools(data.connect(settings))
    keys = pl[(pl["class"] == "lending") & pl["market"].isin(markets)][["market", "reserve", "pool"]]
    cols = ["pool", "episode", "from", "to", "paused hours"]
    if keys.empty:
        return pd.DataFrame(columns=cols)
    st = panel._read(settings, "derived/D6_state", ["paused_any"], start, end, keys.reset_index(drop=True)).merge(
        keys, on=["market", "reserve"])
    paused = st[st["paused_any"].fillna(False).astype(bool)]
    rows = []
    for e in inference.episodes(settings, start, end).itertuples(index=False):
        hit = paused[(paused["hour_utc"] >= e.start_utc) & (paused["hour_utc"] < e.end_utc)]
        rows += [{"pool": pool, "episode": e.episode, "from": e.start_utc, "to": e.end_utc, "paused hours": int(n)}
                 for pool, n in hit.groupby("pool").size().items()]
    return pd.DataFrame(rows, columns=cols).sort_values(["from", "pool"]).reset_index(drop=True)


def without_paused_episodes(est: pd.DataFrame, paused: pd.DataFrame) -> pd.DataFrame:
    """The pool-hours kept, less each paused pool's hours of the episode in which it paused."""
    out = pd.Series(False, index=est.index)
    for pool, lo, hi in zip(paused["pool"], paused["from"], paused["to"], strict=True):
        out |= (est["pool"] == pool) & (est["hour_utc"] >= lo) & (est["hour_utc"] < hi)
    return est[~out].reset_index(drop=True)


def second_look(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None,
                unblind: bool = False) -> dict:
    """Every market's lending pools together, Aave v3's with the replications' (the module's head)."""
    markets = sorted(set(confirmatory.markets(window)) | set(replication_markets(settings)))
    df = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=group, outcome=outcome,
                          unblind=unblind)
    est = estimation.sample(df)
    return {"fit": fit(est), "pools": sorted(est["pool"].unique()), "markets": markets}


def run(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None,
        primary_beta: float | None = None) -> dict:
    """Part 4 in one call: blinded on the pilot until G2 (confirmatory.check_window)."""
    confirmatory.check_window(settings, window)
    unblind = window != "pilot"
    rep = replication(settings, window, group, outcome, unblind, primary_beta)
    paused = paused_in_episodes(settings, window, replication_markets(settings))
    kept = without_paused_episodes(rep["est"], paused)
    return {"horizons": horizons(settings, window, group, unblind), "replication": rep, "paused": paused,
            "without paused episodes": fit(kept), "second look": second_look(settings, window, group, outcome,
                                                                              unblind),
            "not run": NOT_RUN}
