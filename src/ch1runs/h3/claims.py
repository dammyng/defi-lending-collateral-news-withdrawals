"""H3, equation (4): claims relative to spare cash (Experimental design v2, "Estimating equations" (4); its details
decided with the author on 30 October 2026, docs/decisions.md, fourth table).

    e_ijt = beta_w (S x log b x U) + lambda (S x log b) + kappa (log b x U) + W' omega + alpha_{j x t}

on D7, the wallets' exit histories: at each pool-hour t with an exit, the exit and 20 controls drawn from the wallets
at risk there, each control weighted so that the pool-hour's weights add up to its risk set.

* e: the share of the wallet's feasible exit (the smaller of its balance and spare cash at the start of hour t)
  withdrawn in hours t + 1 to t + 24, at most 1 (D7's `share_feasible`);
* b: the wallet's balance at the start of hour t, in dollars (in tokens the estimates are the same: the pool-hour
  effects take out the price); S: the pool-hour's S1, in per cent; U: its utilisation in tens of percentage points
  (equation (1)'s u10). S and U come from the analysis panel, which moves the shocks on the pilot (the blinding);
* W: log b; log tenure (hours since the wallet's first supply, at least one); its exits from the pool in the 90 days
  before; its type, a plain wallet (the reference), a smart account (a Safe, an ERC-4337 account, an EIP-7702
  delegate or a proxy wallet) or another (vaults, exchanges and other contracts), alone and times S, U and S x U; and
  log gas cost x log b, the gas cost that of the hour before t (D7's `gas_usd`);
* alpha: pool x hour effects. They absorb S, U and S x U, so that only wallets of the same pool and hour are
  compared.

Weighted least squares with D7's sampling weights, the pool-hour effects taken out within each pool-hour;
Driscoll-Kraay errors, the scores added over each hour's pools (Bartlett kernel, 48 hours), with equation (1)'s
fixed-b critical value and p-value. The registered statistic is beta_w, predicted positive, tested two-sided at 5%
within the Holm family (H1-S, H2, H3, H4). The sample: the wallet rows of the pool-hours that equation (1)'s sample
rule keeps in H1's primary sample (A6's exclusions, the hours above 99% utilisation, the hours before entry and the
pools of few suppliers left out), every term present; every Aave v3 lending pool as a check. The design's other
check: a conditional logit on the exit indicator, each exit's stratum (the exit and its controls) its own,
unweighted (the controls are a random sample of the stratum's risk set, which the conditional likelihood allows),
with the same errors over the strata's hours.

The pool-hours without an exit have no rows in D7, so the weights rebuild the risk sets of the pool-hours that have
one: equation (4) compares wallets within the pool-hours in which someone exits, as the conditional logit does.

The window's guard: until H3's code is registered (the tag `code-g2h3`), only the pilot runs, blinded.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ch1runs import exits
from ch1runs.analysis import data, estimation, panel
from ch1runs.secondary import common
from ch1runs.util import git

TAG = "code-g2h3"                    # H3's registered code, after the family's `code-g2s`
TARGET = "s_lb_u"                    # beta_w's term, S x log b x U
PREDICTION = "+"
OUTCOME = "share_feasible"           # e
EQ4 = ["s_lb_u", "s_lb", "lb_u", "lb", "ltenure", "exits90", "smart", "other", "smart_s", "other_s", "smart_u",
       "other_u", "smart_s_u", "other_s_u", "lgas_lb"]
LABELS = {"s_lb_u": "S x log b x U (beta_w)", "s_lb": "S x log b (lambda)", "lb_u": "log b x U (kappa)",
          "lb": "log b", "ltenure": "log tenure", "exits90": "exits in the 90 days before",
          "smart": "smart account", "other": "other (vaults, exchanges, contracts)", "smart_s": "smart account x S",
          "other_s": "other x S", "smart_u": "smart account x U", "other_u": "other x U",
          "smart_s_u": "smart account x S x U", "other_s_u": "other x S x U", "lgas_lb": "log gas cost x log b"}
TYPES = {"plain": "plain", "safe": "smart", "erc4337_account": "smart", "eip7702_delegated": "smart",
         "proxy_wallet": "smart"}  # every other type of D3's (vault, exchange, contract) is "other"
KINDS = ("plain", "smart", "other")
BANDWIDTH = common.BANDWIDTH
LEVEL = common.LEVEL
D7_COLUMNS = ["exit", "weight", "balance_usd", "share_feasible", "claim_over_spare", "tenure_hours", "exits_90d",
              "gas_usd", "at_risk", "exits_at_hour"]          # with the pool, hour, stratum and wallet type
HOUR = pd.Timedelta(hours=1)
TOL = estimation.TOL


def may_run(settings) -> bool:
    """H3's code is registered: the repository has the tag `code-g2h3`."""
    return git(settings.root, "rev-parse", "-q", "--verify", f"refs/tags/{TAG}") is not None


def check_window(settings, window: str) -> None:
    """Refuse any window but the pilot before H3's code is registered."""
    if window != "pilot" and not may_run(settings):
        raise PermissionError(f"the {window} window waits for H3's registration: the repository has no tag `{TAG}` "
                              "yet (docs/pipeline.md, chunk 12)")


# ---------------------------------------------------------------------------------------------- the sample


def load(settings, window: str = "pilot") -> dict:
    """D7's rows of the window's lending pools, with each pool's name, and the analysis panel of those pools (S1, U
    and the flags of the sample rule; blinded on the pilot, unblinded once H3 is registered)."""
    check_window(settings, window)
    p = panel.load_panel(settings, window=window, pools="lending", markets=common.markets(window), group="pure",
                         unblind=window != "pilot")
    keys = p[["market", "reserve", "pool"]].drop_duplicates().reset_index(drop=True)
    start, end = data.windows(settings)[window]
    rows = read_d7(settings, keys, start, end)
    if rows.empty:
        raise ValueError(f"D7 has no row in the {window} window: build it first (`ch1runs exit-histories`)")
    return {"panel": p, "rows": rows, "window": window, "blinded": bool(p.attrs.get("blinded"))}


def read_d7(settings, keys: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """D7's rows for the pools in `keys` (market, reserve, pool) and the hours [start, end): the pool's name, the hour,
    the stratum as a number (its rank among the strata's names), the wallet's type and `D7_COLUMNS`, compactly (the
    confirmatory window holds about three million rows)."""
    import duckdb

    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute("SET memory_limit = '1GB'")                             # beside the frames it fills
    con.register("keys", keys[["market", "reserve", "pool"]])
    path = str(Path(settings.data_dir) / exits.D7 / "market=*" / "month=*" / "part-0.parquet").replace("'", "''")
    cols = ", ".join(f"t.{c}" for c in D7_COLUMNS)
    q = (f"SELECT k.pool, t.hour_utc, dense_rank() OVER (ORDER BY t.stratum) - 1 AS stratum, t.wallet_type, {cols} "
         f"FROM read_parquet('{path}', union_by_name = true) t "
         "JOIN keys k ON t.market = k.market AND t.reserve = k.reserve "
         f"WHERE t.hour_utc >= TIMESTAMPTZ '{start.isoformat()}' AND t.hour_utc < TIMESTAMPTZ '{end.isoformat()}'")
    out = con.execute(q).arrow()                                       # a reader (DuckDB 1.5) or a table
    rows = (out.read_all() if hasattr(out, "read_all") else out).to_pandas()
    rows["pool"] = rows["pool"].astype("category")
    rows["wallet_type"] = rows["wallet_type"].astype("category")
    rows["stratum"] = rows["stratum"].astype(np.int64)
    return rows


def terms(rows: pd.DataFrame, inplace: bool = False) -> pd.DataFrame:
    """Equation (4)'s terms beside D7's columns, for rows that carry the pool-hour's `s` and `u10` (added to `rows`
    itself with `inplace`)."""
    d = rows if inplace else rows.copy()
    lb = np.log(d["balance_usd"].where(d["balance_usd"] > 0)).astype(float)
    s, u = d["s"].astype(float), d["u10"].astype(float)
    d["lb"] = lb
    d["s_lb"], d["lb_u"], d["s_lb_u"] = s * lb, lb * u, s * lb * u
    d["ltenure"] = np.log(d["tenure_hours"].where(d["tenure_hours"] >= 1)).astype(float)
    d["exits90"] = d["exits_90d"].astype(float)
    wt = d["wallet_type"].astype("category")
    lookup = np.array([KINDS.index(TYPES.get(str(c), "other")) for c in wt.cat.categories] + [KINDS.index("other")])
    d["kind"] = pd.Categorical.from_codes(lookup[wt.cat.codes.to_numpy()], categories=list(KINDS))   # -1: other
    for k in ("smart", "other"):
        z = (d["kind"] == k).astype(float)
        d[k], d[f"{k}_s"], d[f"{k}_u"], d[f"{k}_s_u"] = z, z * s, z * u, z * s * u
    d["lgas_lb"] = np.log(d["gas_usd"].where(d["gas_usd"] > 0)).astype(float) * lb
    d["e"] = d[OUTCOME].astype(float)
    return d


def sample(loaded: dict, keep_few: bool = False) -> pd.DataFrame:
    """The wallet rows equation (4) is estimated on: those of the pool-hours that equation (1)'s sample rule keeps
    with S1 and U present (`keep_few`: every lending pool, the check), with e, the weight and every term present."""
    ph = estimation.sample(loaded["panel"], columns=["s", "u10"], y=None, keep_few=keep_few)
    ph = ph[["pool", "hour_utc", "s", "u10"]].astype({"pool": loaded["rows"]["pool"].dtype})
    d = terms(loaded["rows"].merge(ph, on=["pool", "hour_utc"], how="inner"), inplace=True)
    ok = np.ones(len(d), dtype=bool)
    for c in ["e", "weight", *EQ4]:
        ok &= np.isfinite(d[c].to_numpy(dtype=float))
    out = d if ok.all() else d.loc[ok].reset_index(drop=True)
    out.attrs = {"window": loaded["window"], "blinded": loaded["blinded"], "keep_few": keep_few,
                 "rows_of_kept_pool_hours": len(d), "rows_without_a_term": int((~ok).sum()),
                 "pool_hours_kept": len(ph), "pools": sorted(out["pool"].unique())}
    return out


def describe(est: pd.DataFrame) -> pd.DataFrame:
    """The sample pool by pool: exits, controls, pool-hours and strata; the mean e of the exits and the weighted mean
    e of the controls; and the weights' sum over the risk sets' (one, as D7 draws them)."""
    d = est[["pool", "hour_utc", "exit", "weight", "e", "at_risk"]].copy()
    d["pool"] = d["pool"].astype(str)
    d["c"] = ~d["exit"].astype(bool)
    d["we"] = d["weight"] * d["e"]
    rows = []
    for pool, g in [*d.groupby("pool"), ("all", d)]:
        ex, co = g[~g["c"]], g[g["c"]]
        hours = g.drop_duplicates(["pool", "hour_utc"])
        rows.append({"pool": pool, "exits": len(ex), "controls": len(co),
                     "pool-hours": len(hours), "mean e, exits": ex["e"].mean(),
                     "mean e, controls (weighted)": co["we"].sum() / co["weight"].sum() if len(co) else np.nan,
                     "weights over the risk sets": g["weight"].sum() / hours["at_risk"].sum()})
    return pd.DataFrame(rows).set_index("pool")


def variables(est: pd.DataFrame) -> pd.DataFrame:
    """The wallets' variables for the exits and the controls (weighted to the risk sets): medians and the 10th and
    90th percentiles of the balance, the claim over spare cash, tenure, the 90-day exits and the gas cost; and the
    share of each type."""
    def q(x: pd.Series, w: pd.Series, p: float) -> float:
        o = np.argsort(x.to_numpy())
        xs, cw = x.to_numpy()[o], np.cumsum(w.to_numpy()[o])
        return float(xs[np.searchsorted(cw, p * cw[-1])]) if len(xs) else np.nan

    cols = ["weight", "balance_usd", "claim_over_spare", "tenure_hours", "exits_90d", "gas_usd", "kind"]
    is_exit = est["exit"].to_numpy(dtype=bool)
    out = {}
    for name, g in (("exits", est.loc[is_exit, cols]), ("controls", est.loc[~is_exit, cols])):
        w = g["weight"]
        col = {}
        for label, c in (("balance ($)", "balance_usd"), ("claim over spare cash", "claim_over_spare"),
                         ("tenure (days)", "tenure_hours"), ("exits in the 90 days before", "exits_90d"),
                         ("gas cost ($)", "gas_usd")):
            x = g[c].astype(float) / (24 if c == "tenure_hours" else 1)
            for p, tag in ((0.1, "p10"), (0.5, "median"), (0.9, "p90")):
                col[(label, tag)] = q(x, w, p)
        for k in KINDS:
            col[("type", k)] = float(w[g["kind"] == k].sum() / w.sum()) if len(g) else np.nan
        out[name] = col
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------------------------- the estimators


def _keep(X: np.ndarray, scale: np.ndarray, tol: float = TOL) -> np.ndarray:
    """As estimation.independent, with the columns' spread before the effects given (`scale`): a column is left out
    when what is left of it, once the effects and the columns kept before it are out, is below `tol` of it."""
    basis, keep = [], []
    for j in range(X.shape[1]):
        r = X[:, j].astype(float).copy()
        for _ in range(2):
            for q in basis:
                r -= (q @ r) * q
        norm = float(np.linalg.norm(r))
        keep.append(bool(scale[j] > 0 and norm > tol * scale[j]))
        if keep[-1]:
            basis.append(r / norm)
    return np.array(keep, dtype=bool)


def _spread(V: np.ndarray) -> np.ndarray:
    """Each column's spread about its mean (the square root of its sum of squares), a column at a time."""
    return np.array([np.sqrt(((V[:, j] - V[:, j].mean()) ** 2).sum()) for j in range(V.shape[1])])


def _hours(hours: pd.Series) -> np.ndarray:
    h = pd.to_datetime(hours, utc=True)
    return ((h - h.min()) // HOUR).to_numpy().astype(np.int64)


def _by(codes: np.ndarray, V: np.ndarray, size: int, w: np.ndarray | None = None) -> np.ndarray:
    """Each column of V (times `w`, if given) added up by `codes`, one column at a time."""
    return np.column_stack([np.bincount(codes, weights=V[:, j] if w is None else V[:, j] * w, minlength=size)
                            for j in range(V.shape[1])])


def _gram(X: np.ndarray, w: np.ndarray, chunk: int = 250_000) -> np.ndarray:
    """X' diag(w) X, a block of rows at a time."""
    out = np.zeros((X.shape[1], X.shape[1]))
    for lo in range(0, len(X), chunk):
        x = X[lo: lo + chunk]
        out += (x * w[lo: lo + chunk, None]).T @ x
    return out


def fit(est: pd.DataFrame, columns=EQ4, bandwidth: int = BANDWIDTH) -> estimation.Fit:
    """Weighted least squares of e on `columns` with pool x hour effects (the weighted means of each pool-hour taken
    out), on the rows of `sample`, with Driscoll-Kraay errors: each row's score, its weight times its regressors
    times its residual, added over each hour's pools, then Newey and West's long-run variance with `bandwidth`
    hours. A term with no variation left once the effects are out is left out and named in `dropped`."""
    columns = list(columns)
    if est.empty:
        raise ValueError("no wallet row left once the sample rule is applied")
    t = _hours(est["hour_utc"])
    g = pd.factorize(pd.factorize(est["pool"])[0].astype(np.int64) * (int(t.max()) + 1) + t)[0]   # pool-hours
    w = est["weight"].to_numpy(dtype=float)
    V = est[["e", *columns]].to_numpy(dtype=float)
    scale = _spread(V[:, 1:])
    sw = np.bincount(g, weights=w)
    for j in range(V.shape[1]):                                        # within each pool-hour, weighted
        V[:, j] -= (np.bincount(g, weights=V[:, j] * w, minlength=len(sw)) / sw)[g]
    y, X = V[:, 0], V[:, 1:]
    keep = _keep(X, scale)
    if not keep.any():
        raise ValueError("no term has variation left once the pool-hour effects are out")
    used = [c for c, k in zip(columns, keep, strict=True) if k]
    X = X[:, keep] if not keep.all() else X
    A = _gram(X, w)                                                    # X'WX
    sd = np.sqrt(np.diag(A))
    As = A / np.outer(sd, sd)                                          # scaled, for the solve
    b = np.linalg.solve(As, (X.T @ (w * y)) / sd) / sd
    e = y - X @ b
    Ainv = np.linalg.inv(As) / np.outer(sd, sd)                        # (X'WX)^-1
    h = _by(t, X, int(t.max()) + 1, w * e)
    cov = Ainv @ estimation.long_run(h, bandwidth) @ Ainv
    se = np.sqrt(np.diag(cov))
    with np.errstate(divide="ignore", invalid="ignore"):
        tt = b / se
    table = pd.DataFrame({"coefficient": b, "se": se, "t": tt}, index=used).reindex(columns)
    return estimation.Fit(table, e, len(est) - len(used) - len(sw), pd.DataFrame(cov, index=used, columns=used),
                          tuple(c for c in columns if c not in used), h.shape[0])


def _strata(est: pd.DataFrame):
    order = np.argsort(pd.factorize(est["stratum"])[0], kind="stable")
    codes = pd.factorize(est["stratum"].to_numpy()[order])[0]
    starts = np.flatnonzero(np.r_[True, codes[1:] != codes[:-1]])
    return order, codes, starts


def clogit(est: pd.DataFrame, columns=EQ4, bandwidth: int = BANDWIDTH, iterations: int = 100,
           tol: float = 1e-10) -> estimation.Fit:
    """The conditional logit of the exit indicator on `columns`, each stratum (an exit and its controls) its own,
    unweighted, by Newton's method from zero; Driscoll-Kraay errors from the strata's scores added over each hour. A
    term with no variation within the strata is left out. `residuals` holds each stratum's log-likelihood."""
    columns = list(columns)
    order, codes, starts = _strata(est)
    case = est["exit"].to_numpy(dtype=bool)[order]
    X = np.empty((len(order), len(columns)))
    for j, c in enumerate(columns):
        X[:, j] = est[c].to_numpy(dtype=float)[order]
    n_s = np.diff(np.r_[starts, len(codes)])
    within = X.copy()
    for j in range(X.shape[1]):
        within[:, j] -= (np.add.reduceat(X[:, j], starts) / n_s)[codes]
    keep = _keep(within, _spread(X))
    del within
    if not keep.any():
        raise ValueError("no term varies within the strata")
    used = [c for c, k in zip(columns, keep, strict=True) if k]
    X = X[:, keep] if not keep.all() else X
    if not (np.add.reduceat(case.astype(int), starts) == 1).all():
        raise ValueError("every stratum must hold exactly one exit")
    xcase = X[case]                                                     # in the strata's order: one each

    def parts(b):
        eta = X @ b
        eta = eta - np.maximum.reduceat(eta, starts)[codes]
        ex = np.exp(eta)
        den = np.add.reduceat(ex, starts)
        p = ex / den[codes]
        xbar = np.column_stack([np.add.reduceat(X[:, j] * p, starts) for j in range(X.shape[1])])
        ll = eta[case] - np.log(den)
        return ll, p, xbar

    b = np.zeros(X.shape[1])
    ll, p, xbar = parts(b)
    for _ in range(iterations):
        grad = (xcase - xbar).sum(axis=0)
        info = _gram(X, p) - xbar.T @ xbar
        step = np.linalg.solve(info, grad)
        for _half in range(30):                                          # the likelihood never falls
            new = parts(b + step)
            if new[0].sum() >= ll.sum() - 1e-9 * abs(ll.sum()):
                break
            step = step / 2
        b = b + step
        ll, p, xbar = new
        if np.max(np.abs(step)) < tol:
            break
    info = _gram(X, p) - xbar.T @ xbar
    Iinv = np.linalg.inv(info)
    hour_of = _hours(est["hour_utc"].iloc[order].iloc[starts])
    h = _by(hour_of, xcase - xbar, int(hour_of.max()) + 1)
    cov = Iinv @ estimation.long_run(h, bandwidth) @ Iinv
    se = np.sqrt(np.diag(cov))
    with np.errstate(divide="ignore", invalid="ignore"):
        tt = b / se
    table = pd.DataFrame({"coefficient": b, "se": se, "t": tt}, index=used).reindex(columns)
    return estimation.Fit(table, ll, len(starts) - len(used), pd.DataFrame(cov, index=used, columns=used),
                          tuple(c for c in columns if c not in used), h.shape[0])


def statistic(f: estimation.Fit, est: pd.DataFrame, term: str = TARGET) -> dict:
    """A term's coefficient with its standard error, t, 95% fixed-b interval and two-sided fixed-b p-value, and the
    sample's size."""
    base = {"rows": len(est), "exits": int(est["exit"].astype(bool).sum()), "strata": int(est["stratum"].nunique()),
            "pool-hours": len(est.drop_duplicates(["pool", "hour_utc"])), "hours": f.hours,
            "pools": int(est["pool"].nunique()), "dropped": list(f.dropped)}
    if term in f.dropped:
        return base | {"value": np.nan, "se": np.nan, "t": np.nan, "lower": np.nan, "upper": np.nan, "p": None,
                       "note": "not estimable: no variation left once the effects are out"}
    r = f.table.loc[term]
    cv = common.critical_value(f, BANDWIDTH)
    value, se = float(r["coefficient"]), float(r["se"])
    return base | {"value": value, "se": se, "t": value / se, "lower": value - cv * se, "upper": value + cv * se,
                   "p": common.fixed_b_p(value / se, f.hours, BANDWIDTH), "critical value": cv}


def coefficients(f: estimation.Fit) -> pd.DataFrame:
    """Every term's coefficient, standard error and t, with its name in words."""
    t = f.table.copy()
    t.insert(0, "term", [LABELS.get(c, c) for c in t.index])
    return t


def larger_claim(f: estimation.Fit, u10: np.ndarray, s: float = 1.0, ratio: float = 10.0) -> pd.DataFrame:
    """What equation (4) says a claim `ratio` times larger adds to e after an S1 of `s` per cent, at each utilisation
    (`u10`, tens of points): (lambda + beta_w U) S log(ratio), with its standard error, at the type of a plain
    wallet."""
    lam, bw = f.table.loc["s_lb", "coefficient"], f.table.loc[TARGET, "coefficient"]
    if not (np.isfinite(lam) and np.isfinite(bw)):
        return pd.DataFrame(columns=["u10", "extra e", "se"])
    c = f.cov.loc[["s_lb", TARGET], ["s_lb", TARGET]].to_numpy()
    k = s * np.log(ratio)
    value = k * (lam + bw * u10)
    se = k * np.sqrt(c[0, 0] + u10 ** 2 * c[1, 1] + 2 * u10 * c[0, 1])
    return pd.DataFrame({"u10": u10, "extra e": value, "se": se})


def family_table(settings, window: str, h3: dict) -> pd.DataFrame:
    """The family's table with H3 in: H1-S, H2 and H4 as their registered code computes them (secondary.family, as
    code-g2s froze it), H3's registered statistic (`h3`, `run`'s "registered") beside them, and Holm's adjustment
    over the four."""
    from ch1runs.secondary import family

    fam = family.run(settings, window)
    t = family.table({**{h: fam["parts"][h]["registered"] for h in fam["parts"]}, "H3": h3})
    t.loc["H3", "statistic"] = "beta_w on S x log b x U (equation 4)"
    return t


def run(settings, window: str = "pilot") -> dict:
    """The registered estimate and its checks on the window (the pilot, blinded, until the tag `code-g2h3`)."""
    loaded = load(settings, window)
    est = sample(loaded)
    f = fit(est)
    reg = statistic(f, est)
    rows = {"registered: weighted least squares, H1's primary sample": reg}
    out = {"registered": reg, "fit": f, "coefficients": coefficients(f), "sample": describe(est),
           "variables": variables(est), "attrs": dict(est.attrs), "window": window, "blinded": loaded["blinded"]}
    try:
        cl = clogit(est)
        rows["conditional logit on the exit indicator (check)"] = statistic(cl, est)
        out["clogit"] = cl
    except (ValueError, np.linalg.LinAlgError) as exc:
        rows["conditional logit on the exit indicator (check)"] = {"note": f"not estimable: {exc}"}
    del est
    try:
        every = sample(loaded, keep_few=True)
        rows["every Aave v3 lending pool (check)"] = statistic(fit(every), every)
    except (ValueError, np.linalg.LinAlgError) as exc:
        rows["every Aave v3 lending pool (check)"] = {"note": f"not estimable: {exc}"}
    cols = ["value", "se", "t", "lower", "upper", "p", "rows", "exits", "strata", "pool-hours", "pools", "note"]
    out["table"] = pd.DataFrame([{c: r.get(c, np.nan if c != "note" else "") for c in cols} for r in rows.values()],
                                index=list(rows))
    return out
