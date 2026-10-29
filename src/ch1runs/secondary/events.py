"""H4, liquidity news alone moves suppliers: borrower-driven liquidity shocks, equation (5) (Experimental design v2,
"Estimating equations"; its open details decided with the author on 29 October 2026, docs/decisions.md).

    y_ck = sum_k theta_k (Event_c x 1[k]) + mu_c + lambda_{g(c),k} + e_ck,   k = -24 .. 48

* Candidates: the hours in which borrowing raised a pool's utilisation by at least its 99th percentile of such hourly
  rises (D6_state's `du_borrow`, the change in borrows over the hour over supply at its end, among the window's hours
  with a rise, after entry). A burst counts once: an event's candidate has no other candidate in the 24 hours
  before it.
* It qualifies when, besides, the borrowing by wallets that do not supply the pool's asset still passes the threshold
  (a borrower supplies it when D2 holds a supply position of it in the reserve at the hour's start, or when it
  deposits the asset in the same hour, D1); no adverse S (S1) is above the pool's 90th percentile in the hour or the
  24 before; no governance action falls within 48 hours either side (R18, D6_state's `governance_action`); and its
  window lies inside the data, after the pool's entry, with no hour excluded under A6.
* Controls: up to five windows of the same pool nearest in time to the event, at the same hour of the week, with
  utilisation at their start within 2 percentage points of the event's, no candidate hour from 24 hours before to 48
  after, and the events' conditions on S, governance and A6. Each event and its controls form a stack g. Such
  windows are rare near an event, so its controls can be months away (in the confirmatory window's state, a median
  of 133 days for the flat-rate events); each window's level and its 24 hours before drop out of theta, and the
  check with controls at the same hour of the day, nearer in time, is reported beside.
* The outcome: the pure suppliers' withdrawals in hour k of the window (D6_outcomes' `outflow_1h` of the hour
  before: their withdrawals in the next hour over their balance at its start), so that hours 1 to 24 add up to about
  the 24-hour outflow. Only windows with every hour present (each stack's two-way demeaning is then exact).
* theta_k is estimated with the hour before the event as reference, then centred on the 24 hours before, so the
  registered statistic, the sum of theta over hours 1 to 24 for flat-rate events, is the outflow the event adds
  over a day beyond the difference before it. Predicted positive. Errors clustered by stack; two-sided p-values
  from Student's t with G - 1 degrees of freedom.
* Flat-rate events: utilisation after the event (at the start of hour 1) below the kink, R05's optimal usage ratio
  at that hour, where the borrow curve's slope is slope1 / U*; above the kink it is slope2 / (1 - U*). Decided with
  the author on 29 October 2026 in place of the design's wording (a post-event slope below the events' median): on
  the confirmatory window's state, read before the code was frozen and with no outcome, the slopes are bimodal (45 of
  the primary sample's 55 events below the kink, at 0.023 to 0.136 a year per unit of utilisation; 10 above, at
  1.75 to 9.4), so the median fell inside the group below the kink (at 0.030, six events tied on it), split it by
  the pools' slope1 rather than the curve's flat part from its steep one, and moved with the sample. The median
  rule (strictly below the primary sample's median) is reported beside.
* The checks: no pre-trend (theta's mean over the 12 hours before less that over the 12 before them, one degree of
  freedom; and the 23 pre-event theta jointly, by Wald, where the stacks outnumber them), and no difference in S
  after events (the same study on S1 in hours 1 to 24).
* The Aave-family markets only: Compound v3's borrowers are not in D1 (D1_comet_debt rebuilds its debt), so its
  pools are not run for H4.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from ch1runs.secondary import common

K = np.arange(-24, 49)               # hours from the event's start
PRE = np.arange(-24, 0)
POST = np.arange(1, 25)
REFERENCE = -1
QUANTILE = 0.99                      # the rise from borrowing that makes a candidate
S_QUANTILE = 0.90                    # no adverse S above this percentile in the hour or the 24 before
GOV_HOURS = 48                       # no governance action within this many hours either side
SEPARATION = 24                      # a candidate with another in the 24 hours before belongs to a burst
UTIL_BAND = 0.02                     # controls: utilisation at the start within 2 points of the event's
CONTROLS = 5                         # up to five control windows per event
OUTCOME = "outflow_1h"
PREDICTION = "+"
AAVE_FAMILY = ("aave_core", "aave_prime", "sparklend")
HOUR = pd.Timedelta(hours=1)


# ---------------------------------------------------------------------------- the pools' hour grids

def _grids(df: pd.DataFrame, pilot: bool) -> dict[str, pd.DataFrame]:
    """Each pool's rows indexed by hour (every hour of its span), with the flags the events need."""
    out = {}
    for pool, g in df.groupby("pool", sort=True):
        g = g.sort_values("hour_utc").set_index("hour_utc")
        if len(g) > 1 and ((g.index[1:] - g.index[:-1]) != HOUR).any():
            raise ValueError(f"{pool}'s hours are not contiguous")
        g["entered"] = True if pilot else ~g["before_entry"].astype(bool)
        g["excluded"] = g["excluded"].fillna(False).astype(bool)
        g["governance_action"] = g["governance_action"].fillna(False).astype(bool)
        out[pool] = g
    return out


def _any_within(flag: np.ndarray, before: int, after: int) -> np.ndarray:
    """True where the flag holds anywhere from `before` positions before to `after` after."""
    n = len(flag)
    c = np.concatenate([[0], np.cumsum(flag.astype(int))])
    i = np.arange(n)
    return (c[np.clip(i + after + 1, 0, n)] - c[np.clip(i - before, 0, n)]) > 0


def _max_before(x: pd.Series, before: int) -> np.ndarray:
    """The largest value from `before` positions before to the position itself (NaN where all are NaN)."""
    return x.rolling(before + 1, min_periods=1).max().to_numpy()


def _window_ok(g: pd.DataFrame) -> np.ndarray:
    """Positions t whose window can be used: the outcome's rows t - 25 to t + 47 inside the data and after entry,
    no hour from t - 25 to t + 48 excluded under A6, and no governance action within 48 hours of t."""
    n = len(g)
    pos = np.arange(n)
    entered = g["entered"].to_numpy(dtype=bool)
    first = int(np.argmax(entered)) if entered.any() else n
    inside = (pos - 25 >= first) & (pos + 47 < n)
    bad = np.concatenate([[0], np.cumsum(g["excluded"].to_numpy(dtype=int))])
    clean = (bad[np.clip(pos + 49, 0, n)] - bad[np.clip(pos - 25, 0, n)]) == 0
    gov = _any_within(g["governance_action"].to_numpy(dtype=bool), GOV_HOURS, GOV_HOURS)
    return inside & clean & ~gov


def thresholds(df: pd.DataFrame, pilot: bool) -> pd.DataFrame:
    """Each pool's 99th percentile of its hourly rises from borrowing (`du_borrow` > 0) and 90th of S1, over the
    window's hours after entry."""
    rows = []
    for pool, g in _grids(df, pilot).items():
        live = g[g["entered"]]
        rise = live.loc[live["du_borrow"] > 0, "du_borrow"]
        rows.append({"pool": pool, "rise": float(rise.quantile(QUANTILE)) if len(rise) else np.nan,
                     "s": float(live["s"].quantile(S_QUANTILE)) if live["s"].notna().any() else np.nan})
    return pd.DataFrame(rows, columns=["pool", "rise", "s"]).set_index("pool")


def candidates(df: pd.DataFrame, thr: pd.DataFrame, pilot: bool) -> pd.DataFrame:
    """The candidate hours, each with whether it is the first of its burst and the conditions that do not need the
    borrowers: S in the hour and the 24 before, and the window (governance, A6, the data's span)."""
    rows = []
    for pool, g in _grids(df, pilot).items():
        if pool not in thr.index or not np.isfinite(thr.loc[pool, "rise"]):
            continue
        cand = (g["du_borrow"].to_numpy(dtype=float) >= thr.loc[pool, "rise"]) & g["entered"].to_numpy(dtype=bool)
        c = np.concatenate([[0], np.cumsum(cand.astype(int))])
        i = np.arange(len(cand))
        before = c[i] - c[np.clip(i - SEPARATION, 0, len(cand))]            # candidates in the 24 hours before
        s_ok = _max_before(g["s"], 24) <= thr.loc[pool, "s"]
        ok = _window_ok(g)
        u1 = g["utilisation"].shift(-1).to_numpy(dtype=float)
        supply1 = g["supply"].shift(-1).to_numpy(dtype=float)
        for j in np.flatnonzero(cand):
            rows.append({"pool": pool, "market": g["market"].iat[j], "reserve": g["reserve"].iat[j],
                         "hour_utc": g.index[j], "du_borrow": float(g["du_borrow"].iat[j]),
                         "u0": float(g["utilisation"].iat[j]), "u1": float(u1[j]), "supply1": float(supply1[j]),
                         "threshold": float(thr.loc[pool, "rise"]), "first_of_burst": bool(before[j] == 0),
                         "s_ok": bool(s_ok[j]), "window_ok": bool(ok[j])})
    return pd.DataFrame(rows, columns=["pool", "market", "reserve", "hour_utc", "du_borrow", "u0", "u1", "supply1",
                                       "threshold", "first_of_burst", "s_ok", "window_ok"])


# ---------------------------------------------------------------------------- the borrowers (D1, D2), the curve (R05)

def _decimals(settings) -> dict[tuple[str, str], int]:
    p = Path(settings.data_dir) / "registry" / "reserves.parquet"
    if not p.is_file():
        return {}
    t = pq.read_table(p, columns=["market", "reserve", "decimals"]).to_pylist()
    return {(r["market"], r["reserve"].lower()): int(r["decimals"]) for r in t if r["decimals"] is not None}


def _part(settings, table: str, market: str | None, month: str) -> Path:
    base = Path(settings.data_dir) / table
    return (base / f"market={market}" / f"month={month}" / "part-0.parquet") if market else (
        base / f"month={month}" / "part-0.parquet")


def _tokens(scaled, index, token_type: str) -> float:
    """A D1 row's change in token units (scaled x index / 10^27 for variable debt; stable debt's principal as it is)."""
    if token_type == "vdebt" and index is not None:
        return float(Decimal(scaled) * Decimal(index) / Decimal(10) ** 27)
    return float(scaled)


def borrowers(settings, cands: pd.DataFrame) -> pd.DataFrame:
    """For each candidate (market, reserve, hour_utc): the hour's borrowing in whole tokens, and that by wallets
    supplying the pool's asset (a supply position in the reserve in D2 at the end of the block before the hour, or a
    deposit of the asset in the hour in D1)."""
    dec = _decimals(settings)
    out = []
    cands = cands.assign(month=pd.to_datetime(cands["hour_utc"], utc=True).dt.strftime("%Y-%m"))
    for (market, month), grp in cands.groupby(["market", "month"]):
        d1p, d2p = (_part(settings, "derived/D1_ledger", market, month),
                    _part(settings, "derived/D2_position_spells", market, month))
        r01p = _part(settings, "raw/R01_hour_blocks", None, month)
        if not (d1p.is_file() and d2p.is_file() and r01p.is_file()):
            continue
        d1 = pq.read_table(d1p, columns=["hour_utc", "reserve", "token_type", "owner", "channel", "scaled_change",
                                         "index"], filters=[("channel", "in", ["borrow", "deposit"])]).to_pandas()
        d1["reserve"] = d1["reserve"].str.lower()
        d1["hour_utc"] = pd.to_datetime(d1["hour_utc"], utc=True)
        d2 = pq.read_table(d2p, columns=["owner", "reserve", "kind", "valid_from_block", "valid_from_tx",
                                         "valid_to_block", "supply"], filters=[("kind", "==", "reserve")]).to_pandas()
        d2["reserve"] = d2["reserve"].str.lower()
        r01 = pq.read_table(r01p, columns=["boundary_utc", "last_block_before"]).to_pandas()
        block = dict(zip(pd.to_datetime(r01["boundary_utc"], utc=True), r01["last_block_before"], strict=True))
        for ev in grp.itertuples(index=False):
            r, t = ev.reserve.lower(), pd.Timestamp(ev.hour_utc)
            rows = d1[(d1["reserve"] == r) & (d1["hour_utc"] == t)]
            b = rows[rows["channel"] == "borrow"]
            scale = 10.0 ** dec.get((market, r), 18)
            tokens = np.array([_tokens(s, i, tt) for s, i, tt in zip(b["scaled_change"], b["index"], b["token_type"],
                                                                      strict=True)], dtype=float) / scale
            deposited = set(rows.loc[(rows["channel"] == "deposit") & (rows["token_type"] == "atoken"), "owner"])
            B = block.get(t)
            supplying: set = set()
            if B is not None and len(b):
                s = d2[(d2["reserve"] == r) & d2["owner"].isin(set(b["owner"]))]
                live = (((s["valid_from_block"] <= B) | ((s["valid_from_block"] == B + 1) & (s["valid_from_tx"] == -1)))
                        & (s["valid_to_block"].isna() | (s["valid_to_block"] > B)))
                supplying = set(s.loc[live & s["supply"].map(lambda v: v is not None and v > 0), "owner"])
            sup = np.array([o in supplying or o in deposited for o in b["owner"]], dtype=bool)
            out.append({"pool": ev.pool, "hour_utc": t, "borrow_tokens": float(tokens.sum()),
                        "supplier_tokens": float(tokens[sup].sum()) if len(b) else 0.0,
                        "borrowers": int(b["owner"].nunique()),
                        "supplier_borrowers": int(b.loc[sup, "owner"].nunique()) if len(b) else 0,
                        "block_known": B is not None})
    return pd.DataFrame(out, columns=["pool", "hour_utc", "borrow_tokens", "supplier_tokens", "borrowers",
                                      "supplier_borrowers", "block_known"])


def post_curve(settings, events: pd.DataFrame) -> pd.DataFrame:
    """The borrow curve after each event, R05's at the start of hour 1: the kink (`kink1`, U*) and the slope at the
    post-event utilisation `u1` (`slope`: slope1 / U* below the kink, slope2 / (1 - U*) above; a year, per unit of
    utilisation)."""
    out = pd.DataFrame({"kink1": np.nan, "slope": np.nan}, index=events.index, dtype=float)
    if events.empty:
        return out
    after = pd.to_datetime(events["hour_utc"], utc=True) + HOUR
    for (market, month), idx in events.groupby([events["market"], after.dt.strftime("%Y-%m")]).groups.items():
        p = _part(settings, "raw/R05_lending_hourly_state", market, month)
        if not p.is_file():
            continue
        r05 = pq.read_table(p, columns=["snapshot_utc", "reserve", "optimal_usage_ratio_ray",
                                        "variable_rate_slope1_ray", "variable_rate_slope2_ray"]).to_pandas()
        r05["reserve"] = r05["reserve"].str.lower()
        r05["snapshot_utc"] = pd.to_datetime(r05["snapshot_utc"], utc=True)
        r05 = r05.drop_duplicates(["reserve", "snapshot_utc"]).set_index(["reserve", "snapshot_utc"])
        for i in idx:
            key = (events.at[i, "reserve"].lower(), after.at[i])
            if key not in r05.index:
                continue
            row = r05.loc[key]
            try:
                kink = float(row["optimal_usage_ratio_ray"]) / 1e27
                s1, s2 = float(row["variable_rate_slope1_ray"]) / 1e27, float(row["variable_rate_slope2_ray"]) / 1e27
            except (TypeError, ValueError):
                continue
            if 0 < kink < 1:
                out.at[i, "kink1"] = kink
                out.at[i, "slope"] = s1 / kink if events.at[i, "u1"] < kink else s2 / (1 - kink)
    return out


def flat_rate(events: pd.DataFrame) -> pd.Series:
    """Flat-rate events: utilisation after the event below the kink (not flat where the kink is unknown)."""
    return pd.Series(events["u1"].to_numpy(dtype=float) < events["kink1"].to_numpy(dtype=float), index=events.index)


def qualify(cands: pd.DataFrame, borrowing: pd.DataFrame) -> pd.DataFrame:
    """The first candidates of their bursts, with the rise left once the borrowing by suppliers of the asset is
    taken out (`du_ex`) and whether each condition holds (`qualifies`: all of them)."""
    first = cands[cands["first_of_burst"]].merge(borrowing, on=["pool", "hour_utc"], how="left")
    supplier = pd.to_numeric(first["supplier_tokens"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        first["du_ex"] = first["du_borrow"].to_numpy(dtype=float) - supplier / first["supply1"].to_numpy(dtype=float)
    known = first["block_known"].astype("boolean").fillna(False).astype(bool)
    first["borrowers_ok"] = known & (first["du_ex"] >= first["threshold"])
    first["qualifies"] = first["borrowers_ok"] & first["s_ok"] & first["window_ok"]
    return first


def counts(cands: pd.DataFrame, first: pd.DataFrame) -> pd.DataFrame:
    """How many hours pass each step, pool by pool."""
    rows = []
    for pool, c in cands.groupby("pool"):
        e = first[first["pool"] == pool]
        rows.append({"pool": pool, "candidate hours": len(c), "first of a burst": int(c["first_of_burst"].sum()),
                     "borrowers not supplying the asset": int(e["borrowers_ok"].sum()),
                     "and no adverse S above its 90th percentile": int((e["borrowers_ok"] & e["s_ok"]).sum()),
                     "and no governance action or A6 in the window": int(e["qualifies"].sum())})
    t = pd.DataFrame(rows).set_index("pool") if rows else pd.DataFrame()
    if len(t):
        t.loc["all"] = t.sum()
    return t


# ---------------------------------------------------------------------------- controls and the stacked panel

def controls(df: pd.DataFrame, events: pd.DataFrame, cands: pd.DataFrame, thr: pd.DataFrame,
             pilot: bool, by_week: bool = True) -> pd.DataFrame:
    """Each event's control windows: the same pool and hour of the week (of the day unless `by_week`), utilisation
    at the start within 2 points, no candidate hour from 24 before to 48 after, the events' conditions on S,
    governance and A6; the five nearest in time. One row per window: stack, pool, hour_utc, event."""
    rows = []
    grids = _grids(df, pilot)
    for g_id, ev in enumerate(events.itertuples(index=False)):
        g = grids[ev.pool]
        rows.append({"stack": g_id, "pool": ev.pool, "hour_utc": ev.hour_utc, "event": True})
        cand = g.index.isin(pd.DatetimeIndex(cands.loc[cands["pool"] == ev.pool, "hour_utc"]))
        busy = _any_within(cand, 24, 48)
        s_ok = _max_before(g["s"], 24) <= thr.loc[ev.pool, "s"]
        ok = _window_ok(g)
        t0 = pd.Timestamp(ev.hour_utc)
        same = (g.index.hour == t0.hour) & ((g.index.dayofweek == t0.dayofweek) if by_week else True)
        near = np.abs(g["utilisation"].to_numpy(dtype=float) - ev.u0) <= UTIL_BAND
        pick = same & near & ~busy & s_ok & ok & (g.index != t0)
        hours = g.index[pick]
        for h in hours[np.argsort(np.abs((hours - t0) / HOUR), kind="stable")][:CONTROLS]:
            rows.append({"stack": g_id, "pool": ev.pool, "hour_utc": h, "event": False})
    return pd.DataFrame(rows, columns=["stack", "pool", "hour_utc", "event"])


def stacked(df: pd.DataFrame, windows: pd.DataFrame, pilot: bool, column: str = OUTCOME,
            offset: int = -1) -> pd.DataFrame:
    """The long panel: one row per window and hour k = -24 .. 48, `y` the column at row t + k + `offset` (the
    outflow: the row before, whose next hour is hour k; S1: offset 0, hour k itself). Windows with any hour missing
    are left out, then the stacks left without an event or without a control."""
    grids = _grids(df, pilot)
    out = []
    for w_id, w in enumerate(windows.itertuples(index=False)):
        g = grids[w.pool]
        pos = g.index.get_loc(pd.Timestamp(w.hour_utc))
        idx = pos + K + offset
        if idx.min() < 0 or idx.max() >= len(g):
            continue
        y = g[column].to_numpy(dtype=float)[idx]
        if np.isfinite(y).all():
            out.append(pd.DataFrame({"stack": w.stack, "window": w_id, "event": bool(w.event), "k": K, "y": y}))
    if not out:
        return pd.DataFrame(columns=["stack", "window", "event", "k", "y"])
    long = pd.concat(out, ignore_index=True)
    kinds = long.groupby("stack")["event"].agg(["any", "all"])
    return long[long["stack"].isin(kinds.index[kinds["any"] & ~kinds["all"]])].reset_index(drop=True)


def estimate(long: pd.DataFrame) -> dict:
    """theta_k (the hour before the event the reference) centred on the 24 hours before; the registered sum over
    hours 1 to 24 with its error clustered by stack; the pre-trend's tests. A single stack gives no clustered error
    (its scores sum to zero): its errors and p-values are left empty."""
    if long.empty:
        raise ValueError("no stack with an event and a control")
    d = long.sort_values(["stack", "window", "k"]).reset_index(drop=True)
    ks = [int(k) for k in K if k != REFERENCE]
    ev, kk = d["event"].to_numpy(dtype=bool), d["k"].to_numpy()
    D = np.zeros((len(d), len(ks)))
    for j, k in enumerate(ks):
        D[ev & (kk == k), j] = 1.0
    y = d["y"].to_numpy(dtype=float)
    blocks = d.groupby("stack").indices

    def demean(v: np.ndarray) -> np.ndarray:
        out = np.empty_like(v)
        for idx in blocks.values():
            b = v[idx].reshape(-1, len(K), *v.shape[1:])                     # windows x k (x columns)
            out[idx] = (b - b.mean(axis=1, keepdims=True) - b.mean(axis=0, keepdims=True)
                        + b.mean(axis=(0, 1), keepdims=True)).reshape(v[idx].shape)
        return out

    X, yt = demean(D), demean(y)
    A = np.linalg.pinv(X.T @ X)
    b = A @ (X.T @ yt)
    e = yt - X @ b
    codes = pd.factorize(d["stack"])[0]
    G = int(codes.max()) + 1
    scores = np.zeros((G, X.shape[1]))
    np.add.at(scores, codes, X * e[:, None])
    V = G / (G - 1) * A @ (scores.T @ scores) @ A if G > 1 else np.full_like(A, np.nan)

    def se_of(c: np.ndarray) -> float:
        return float(np.sqrt(max(float(c @ V @ c), 0.0))) if G > 1 else np.nan

    theta = pd.Series(b, index=ks)
    theta.loc[REFERENCE] = 0.0
    theta = theta.sort_index()
    pre = [int(k) for k in PRE]
    w = np.array([1.0 if k in POST else (-len(POST) / len(pre) if k in pre else 0.0) for k in ks])
    value, se = float(w @ b), se_of(w)
    t = value / se if se > 0 else np.nan
    # the pre-trend: the 12 hours before less the 12 before them (one degree of freedom, sound with few stacks),
    # and the 23 pre-event theta jointly, where the stacks outnumber them
    half = np.array([1 / 12 if -12 <= k <= -2 else (-1 / 12 if -24 <= k <= -13 else 0.0) for k in ks])
    trend, trend_se = float(half @ b), se_of(half)
    trend_t = trend / trend_se if trend_se > 0 else np.nan
    p_idx = [ks.index(k) for k in pre if k != REFERENCE]
    if len(p_idx) <= G - 1:
        vals, vecs = np.linalg.eigh((V[np.ix_(p_idx, p_idx)] + V[np.ix_(p_idx, p_idx)].T) / 2)
        live = vals > 1e-10 * max(vals.max(), 0.0)
        z = vecs[:, live].T @ b[p_idx]
        wald, rank = float((z * z / vals[live]).sum()), int(live.sum())
    else:
        wald, rank = np.nan, 0
    return {"value": value, "se": se, "t": t, "p": common.t_p(t, G - 1) if np.isfinite(t) and G > 1 else np.nan,
            "stacks": G, "events": int(d.loc[ev, "window"].nunique()),
            "control windows": int(d.loc[~ev, "window"].nunique()),
            "pre-trend": trend, "pre-trend se": trend_se,
            "pre-trend p": common.t_p(trend_t, G - 1) if np.isfinite(trend_t) and G > 1 else np.nan,
            "joint pre-trend wald": wald, "joint pre-trend df": rank,
            "joint pre-trend p": common.chi2_sf(wald, rank) if rank else np.nan,
            "theta": theta - theta.loc[pre].mean()}


# ---------------------------------------------------------------------------- the whole test

def events_for(settings, df: pd.DataFrame, keep_few: bool = False, median: float | None = None) -> dict:
    """The candidates, the events (with the curve after them, whether flat-rate, and whether flat by the design's
    median rule, against `median` or, by default, these events' median slope), and the counts through each step,
    for the Aave-family pools of the panel (the primary sample's unless `keep_few`)."""
    pilot = df.attrs.get("window") == "pilot"
    sub = df[df["market"].isin(AAVE_FAMILY) & (keep_few | ~df["few_suppliers"].astype(bool))]
    thr = thresholds(sub, pilot)
    cands = candidates(sub, thr, pilot)
    first = cands[cands["first_of_burst"]]
    all_first = qualify(cands, borrowers(settings, first)) if len(first) else first.assign(
        du_ex=[], borrowers_ok=[], qualifies=[])
    curve = post_curve(settings, all_first)
    all_first["kink1"], all_first["slope"] = curve["kink1"], curve["slope"]
    q = all_first[all_first["qualifies"]].copy()
    if median is None:
        median = float(q["slope"].median()) if q["slope"].notna().any() else np.nan
    q["flat"] = flat_rate(q)
    q["flat_median"] = q["slope"] < median
    return {"panel": sub, "pilot": pilot, "thresholds": thr, "candidates": cands, "first": all_first, "events": q,
            "counts": counts(cands, all_first), "median slope": median}


def study(found: dict, events: pd.DataFrame, column: str = OUTCOME, offset: int = -1, by_week: bool = True) -> dict:
    """The stacked event study for these events (their controls found as `controls` says), with the median distance
    in days from the controls kept to their events."""
    windows = controls(found["panel"], events.reset_index(drop=True), found["candidates"], found["thresholds"],
                       found["pilot"], by_week=by_week)
    long = stacked(found["panel"], windows, found["pilot"], column, offset)
    out = estimate(long)
    kept = windows.loc[sorted(set(long["window"]))]
    t0 = kept[kept["event"]].set_index("stack")["hour_utc"]
    con = kept[~kept["event"]]
    days = (pd.to_datetime(con["hour_utc"], utc=True) - pd.to_datetime(con["stack"].map(t0), utc=True)).abs()
    out["median days to controls"] = float((days / pd.Timedelta(days=1)).median()) if len(days) else np.nan
    return out


def run(settings, window: str = "pilot", group: str = "pure") -> dict:
    """H4 as registered (flat-rate events, below the kink, in the primary sample), with the steep-rate events, all
    events, the design's median rule and controls at the same hour of the day beside, every Aave v3 lending pool,
    SparkLend's lending pools, and the two checks (the pre-trend; S after events)."""
    df = common.load(settings, window, group=group, horizon=1)
    found = events_for(settings, df)
    ev = found["events"]
    out = {"counts": found["counts"], "events": ev, "median slope": found["median slope"],
           "thresholds": found["thresholds"]}
    rows = []
    for name, sel, kw in (("registered: flat-rate events (below the kink)", ev[ev["flat"]], {}),
                          ("steep-rate events (above the kink)", ev[~ev["flat"]], {}), ("all events", ev, {}),
                          ("the design's wording: slope below the events' median", ev[ev["flat_median"]], {}),
                          ("controls at the same hour of the day", ev[ev["flat"]], {"by_week": False})):
        try:
            r = study(found, sel, **kw)
        except ValueError as exc:
            r = {"note": f"not estimable: {exc}"}
        rows.append((name, r))
    out["registered"] = rows[0][1]
    try:
        out["s after events"] = study(found, ev[ev["flat"]], column="s", offset=0)
    except ValueError as exc:
        out["s after events"] = {"note": f"not estimable: {exc}"}
    for name, kw, mk in (("every Aave v3 lending pool", {"keep_few": True}, None),
                         ("SparkLend (beside)", {}, ["sparklend"])):
        try:
            panel_ = df if mk is None else common.load(settings, window, markets_=mk, group=group, horizon=1)
            f = events_for(settings, panel_, median=found["median slope"], **kw)
            rows.append((name, study(f, f["events"][f["events"]["flat"]])))
        except ValueError as exc:
            rows.append((name, {"note": f"not estimable: {exc}"}))
    out["table"] = pd.DataFrame([{"check": n, **{k: v for k, v in r.items() if k != "theta"}} for n, r in rows]
                                ).set_index("check")
    out["theta"] = pd.DataFrame({n: r["theta"] for n, r in rows[:3] if "theta" in r})
    return out
