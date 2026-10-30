"""Exploratory, beside H5 (asked for on 30 October 2026, before any balance, flow or utilisation of Core WETH after
April 2026 was read): a pool that broke the buck. At 18:00 UTC on 6 May 2026 Aave Core's WETH reserve recorded a
deficit of 52,964 WETH, about 2.6% of its supply (the rsETH positions liquidated after that day's governance vote),
still uncovered at the window's end (docs/decisions.md, 24 October, row 5). aWETH still pays out at par, so if nobody
covers the hole it falls on whoever withdraws last: the first-mover advantage that dilution gives in a fund, switched
on in the pool whose suppliers H1 found calm. A recovery meant to make users whole had been proposed from 24 April
(Aave's treasury, Kelp's recovered rsETH, frozen funds, other protocols' pledges). Did Core WETH's pure suppliers run,
or stay?

Spans and cohorts. A span runs from one month boundary (00:00 UTC on the 1st) to a later one; its cohort, pool by
pool, is the pure suppliers (D3 at the start: A4) holding $1 or more of the pool at the start
(`contagion.suppliers_at`). The treated span runs from 1 May to 1 October 2026, five months: the first month boundary
after Core WETH's full spell of 18 to 29 April, five days before the deficit was recorded (Aave's incident report of
20 April had modelled a shortfall on Core WETH). The placebo spans are every five-month span starting at a month
boundary from 1 November 2023 and ending by 1 April 2026, before the exploit of 18 April (25 of them). Beside the
readings, a check that reads nothing: 1 June to 1 October 2026 (after the deficit was recorded), four months, against
the four-month placebo spans (26). The treated span's first weeks may hold withdrawals decided in April by suppliers
stuck in the full spell; the check leaves them out.

The pools: Core WETH, treated, and as controls the other WETH lending pools (D6_pools' class `lending`): Aave Prime's,
SparkLend's and Compound v3's, each in a span whose cohort holds $1m or more at its start. Prime's is also compared
alone: an Aave v3 pool like Core's, so as exposed to any pull towards Aave V4 (on Ethereum from March 2026), and
without a hole of its own (its uncovered loss is dust).

For each span:

* the retained share R: the share of the cohort's balance at the start still held at the end,
  sum(balance at the start x min(1, scaled balance at the end / scaled balance at the start)) / sum(balance at the
  start); scaled balances (D2_state at the month's end), so that interest does not count; a wallet that leaves and
  comes back by the end counts as kept, a transfer out as gone. Pooled over the controls in tokens (all WETH);
* G = R(Core) - R(controls), and G_prime = R(Core) - R(Prime);
* by size, in Core: R of the 10 largest wallets at the start less R of the rest (D_top);
* the wanted withdrawals W: the mean over the span's days of the pure group's 24-hour outflow from 00:00 UTC with the
  withdrawals that failed for want of cash added (D6_outcomes' `outflow_24h_with_failed`, A5's, which equals
  `outflow_24h` where R14 holds none), Core's less the controls' (balance-weighted across them, day by day);
* beside them, Core's state over the span (D6_state): the share of its hours at 99% utilisation or more, its mean
  supply rate, its mean rival-rate gap (the best rival rate less its own) and its mean uncovered loss share.

Readings, written before the run (`reading`), each against the placebo spans:

* the lock: if Core WETH sat at 99% utilisation or more in half the treated span's hours or more, staying was not a
  choice and its balances are *not readable (locked)*; the wanted withdrawals are then the only reading of a run;
* they *ran* if G and G_prime are both below every placebo span's (each against its own placebo spans); they *stayed
  more than usual* if G is above every placebo span's; it is *mixed* if one of G and G_prime is below every placebo
  span's and the other not; otherwise they *stayed* (no sign of a run);
* the wanted withdrawals: *more asked to leave* if W is above every placebo span's, *fewer asked to leave* if below
  every one, otherwise *no sign*;
* who left: *the largest first* if D_top is below every placebo span's, *the rest first* if above every one,
  otherwise *no difference by size*;
* a flag, not a reading: Core's rival-rate gap over the treated span above every placebo span's, when yield-chasing
  could explain a run as well (H1's check found the pure outflow moving with the rival rates' levels).

Reported beside: each statistic's rank p-values against the placebo spans, (1 + #{placebo <= x}) / (1 + n) and its
mirror. It tests nothing registered. What it cannot tell: why they stayed, if they did (trust in the recovery,
inattention, the cost of leaving); aWETH's price on the secondary market would say, and is not read here.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.exploratory import contagion as C
from ch1runs.secondary import common

WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
CORE = "aave_core"
PRIME = "aave_prime"
CONTROLS = (PRIME, "sparklend", "comet_weth")
POOLS = (CORE, *CONTROLS)
TREATED = pd.Timestamp("2026-05-01", tz="UTC")      # the first month boundary after the full spell of 18 to 29 April
CHECK = pd.Timestamp("2026-06-01", tz="UTC")        # the first after the deficit was recorded (6 May, 18:00 UTC)
END = pd.Timestamp("2026-10-01", tz="UTC")          # the window's end
FIRST = pd.Timestamp("2023-11-01", tz="UTC")        # the first placebo span's start (D3 from October 2023)
BEFORE = pd.Timestamp("2026-04-01", tz="UTC")       # the placebo spans end by the month boundary before the exploit
MIN_COHORT_USD = 1e6                                # a control enters a span whose cohort holds this much at its start
TOP = 10
FULL = 0.99
LOCKED = 0.5                                        # the treated span's share of full hours that makes it unreadable
STATS = ["G", "G prime", "R core", "D top", "W"]
NAN = float("nan")


# ---------------------------------------------------------------------------------------------- spans and reads


def spans(first: pd.Timestamp, before: pd.Timestamp, treated: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """The placebo spans, as long as the treated one in months, starting at each month boundary from `first` and
    ending by `before`; then the treated span."""
    n = (end.year - treated.year) * 12 + end.month - treated.month
    rows, s = [], first
    while s + pd.DateOffset(months=n) <= before:
        rows.append({"kind": "placebo", "start": s, "end": s + pd.DateOffset(months=n)})
        s = s + pd.DateOffset(months=1)
    rows.append({"kind": "treated", "start": treated, "end": end})
    return pd.DataFrame(rows)


def state(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Core WETH's D6_state over [start, end): utilisation, price, supply rate, rival-rate gap, uncovered loss."""
    cols = ["hour_utc", "utilisation", "price_usd", "supply_rate", "rate_gap", "uncovered_loss_share"]
    d = C._query(settings, C.STATE, ("market", "month"), ", ".join(f"t.{c}" for c in cols),
                 f"t.market = '{CORE}' AND lower(t.reserve) = '{WETH}' AND " + C._between(start, end, months=True),
                 columns=cols)
    d["hour_utc"] = C.H._utc(d["hour_utc"])
    for c in cols[1:]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.drop_duplicates("hour_utc").sort_values("hour_utc").reset_index(drop=True)


def daily(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """The four pools' pure group at 00:00 UTC each day in [start, end) (D6_outcomes): its balance and the 24-hour
    outflow with the withdrawals that failed for want of cash added (`wanted`)."""
    cols = ["market", "hour_utc", "balance", "outflow_24h", "outflow_24h_with_failed"]
    names = ", ".join(f"'{m}'" for m in POOLS)
    d = C._query(settings, C.OUTCOMES, ("market", "month"),
                 "t.market, t.hour_utc, CAST(t.balance AS DOUBLE) AS balance, t.outflow_24h, "
                 "t.outflow_24h_with_failed",
                 f"t.market IN ({names}) AND lower(t.reserve) = '{WETH}' AND t.\"group\" = 'pure' AND "
                 "date_part('hour', t.hour_utc) = 0 AND " + C._between(start, end, months=True), columns=cols)
    d["hour_utc"] = C.H._utc(d["hour_utc"])
    for c in cols[2:]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["wanted"] = d["outflow_24h_with_failed"].fillna(d["outflow_24h"])
    return d.drop_duplicates(["market", "hour_utc"]).reset_index(drop=True)


def price_at(st: pd.DataFrame, at: pd.Timestamp) -> float:
    """WETH's oracle price at the boundary `at`, or the last one within six hours before it (Core WETH's D6_state)."""
    x = st[(st["hour_utc"] <= at) & (st["hour_utc"] > at - pd.Timedelta(hours=6))].dropna(subset=["price_usd"])
    return float(x["price_usd"].iloc[-1]) if len(x) else NAN


def cohort(settings, market: str, at: pd.Timestamp, price: float) -> pd.DataFrame:
    """The pool's pure suppliers holding $1 or more at the month boundary `at`: scaled balance, tokens, dollars."""
    s = C.suppliers_at(settings, market, WETH, at, price)
    if s.empty:
        return pd.DataFrame({"owner": pd.Series(dtype=str), **{c: pd.Series(dtype=float)
                                                             for c in ("scaled", "tokens", "usd")}})
    s = s[s["pure"]]
    return s[["owner", "scaled", "tokens", "usd"]].astype(
        {"owner": str, "scaled": float, "tokens": float, "usd": float}).reset_index(drop=True)


def scaled(settings, market: str, at: pd.Timestamp) -> pd.Series:
    """Every wallet's scaled balance in the pool at the month boundary `at` (D2_state of the month before it)."""
    month = (at - C.HOUR).strftime("%Y-%m")
    kind = "base" if market.startswith("comet") else "reserve"
    d = C._query(settings, C.D2_STATE, ("market", "month"),
                 "lower(t.owner) AS owner, CAST(t.supply AS DOUBLE) AS scaled",
                 f"t.market = '{market}' AND t.month = '{month}' AND lower(t.reserve) = '{WETH}' AND "
                 f"t.kind = '{kind}'", columns=["owner", "scaled"])
    d["owner"] = d["owner"].astype(str)
    return d.groupby("owner")["scaled"].sum()


def read(settings, sp: pd.DataFrame, st: pd.DataFrame, markets=POOLS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The cohorts at every span's start and the scaled balances at every span's end, for `markets`."""
    coh, bal = [], []
    for m in markets:
        for at in sorted(set(sp["start"])):
            c = cohort(settings, m, at, price_at(st, at))
            coh.append(c.assign(market=m, at=at))
        for at in sorted(set(sp["end"])):
            s = scaled(settings, m, at)
            bal.append(pd.DataFrame({"owner": s.index.astype(str), "scaled": s.to_numpy(dtype=float), "market": m,
                                     "at": at}))
    coh, bal = pd.concat(coh, ignore_index=True), pd.concat(bal, ignore_index=True)
    coh[["scaled", "tokens", "usd"]] = coh[["scaled", "tokens", "usd"]].astype(float)
    bal["scaled"] = bal["scaled"].astype(float)
    return coh, bal


# ---------------------------------------------------------------------------------------------- statistics


def kept(c: pd.DataFrame, end: pd.Series) -> np.ndarray:
    """Each cohort wallet's kept share: min(1, its scaled balance at the end / at the start)."""
    e = c["owner"].map(end).fillna(0.0).to_numpy(dtype=float)
    s = c["scaled"].to_numpy(dtype=float)
    return np.minimum(1.0, np.divide(e, s, out=np.zeros_like(e), where=s > 0))


def share(c: pd.DataFrame | None) -> float:
    """The retained share of a cohort carrying `k` (kept share) and `tokens`."""
    if c is None or c.empty or c["tokens"].sum() <= 0:
        return NAN
    return float((c["tokens"] * c["k"]).sum() / c["tokens"].sum())


def table(coh: pd.DataFrame, bal: pd.DataFrame, dl: pd.DataFrame, st: pd.DataFrame, sp: pd.DataFrame) -> pd.DataFrame:
    """One row per span: the cohorts, the retained shares, G, G_prime, D_top, W and Core's state."""
    rows = []
    for s in sp.itertuples(index=False):
        row = {"kind": s.kind, "start": s.start, "end": s.end}
        parts: dict[str, pd.DataFrame | None] = {}
        for m in POOLS:
            c = coh[(coh["market"] == m) & (coh["at"] == s.start)].reset_index(drop=True)
            e = bal[(bal["market"] == m) & (bal["at"] == s.end)].set_index("owner")["scaled"]
            c = c.assign(k=kept(c, e)) if len(c) else c.assign(k=pd.Series(dtype=float))
            ok = m == CORE or float(c["usd"].sum()) >= MIN_COHORT_USD
            parts[m] = c if ok else None
            row[f"{m}: wallets"], row[f"{m}: WETH"] = len(c), float(c["tokens"].sum()) if len(c) else 0.0
            row[f"{m}: in"] = ok
        core = parts[CORE]
        if core is None or core.empty:
            raise ValueError(f"Core WETH has no pure cohort at {s.start}: check D2_state and R05's index there")
        ctrl = [p for m, p in parts.items() if m != CORE and p is not None and len(p)]
        row["R core"] = share(core)
        row["R controls"] = share(pd.concat(ctrl, ignore_index=True)) if ctrl else NAN
        row["R prime"] = share(parts[PRIME])
        row["G"], row["G prime"] = row["R core"] - row["R controls"], row["R core"] - row["R prime"]
        top = core.nlargest(TOP, "tokens")
        row["R top 10"], row["R rest"] = share(top), share(core.drop(top.index))
        row["D top"] = row["R top 10"] - row["R rest"]
        d = dl[(dl["hour_utc"] >= s.start) & (dl["hour_utc"] < s.end)]
        wc = d[d["market"] == CORE].set_index("hour_utc")["wanted"]
        x = d[d["market"].isin([m for m in CONTROLS if parts[m] is not None]) & (d["balance"] > 0)].dropna(
            subset=["wanted"])
        wk = (x.assign(wb=x["wanted"] * x["balance"]).groupby("hour_utc")[["wb", "balance"]].sum()
              .pipe(lambda g: g["wb"] / g["balance"]))
        both = pd.concat([wc.rename("core"), wk.rename("controls")], axis=1).dropna()
        row["W core"], row["W controls"] = float(wc.mean()), float(wk.mean()) if len(wk) else NAN
        row["W"] = float((both["core"] - both["controls"]).mean()) if len(both) else NAN
        z = st[(st["hour_utc"] >= s.start) & (st["hour_utc"] < s.end)]
        row["hours at 99% or more"] = float((z["utilisation"] >= FULL).mean()) if len(z) else NAN
        for c, name in (("supply_rate", "supply rate"), ("rate_gap", "rival-rate gap"),
                        ("uncovered_loss_share", "uncovered loss share")):
            row[name] = float(z[c].mean()) if len(z) else NAN
        rows.append(row)
    return pd.DataFrame(rows)


def _below_all(x: float, xs: pd.Series) -> bool:
    xs = xs.dropna()
    return bool(np.isfinite(x) and len(xs) and x < xs.min())


def _above_all(x: float, xs: pd.Series) -> bool:
    xs = xs.dropna()
    return bool(np.isfinite(x) and len(xs) and x > xs.max())


def ranks(tab: pd.DataFrame) -> pd.DataFrame:
    """Each statistic's rank p-values against the placebo spans: (1 + #{placebo <= x}) / (1 + n), and >=."""
    t, p = tab[tab["kind"] == "treated"].iloc[0], tab[tab["kind"] == "placebo"]
    out = []
    for k in [*STATS, "rival-rate gap"]:
        xs, x = p[k].dropna(), float(t[k])
        n = len(xs)
        lo = (1 + int((xs <= x).sum())) / (1 + n) if n and np.isfinite(x) else NAN
        hi = (1 + int((xs >= x).sum())) / (1 + n) if n and np.isfinite(x) else NAN
        out.append({"statistic": k, "treated": x, "placebo spans": n, "placebo min": xs.min() if n else NAN,
                    "placebo median": xs.median() if n else NAN, "placebo max": xs.max() if n else NAN,
                    "p, as low": lo, "p, as high": hi})
    return pd.DataFrame(out)


def reading(tab: pd.DataFrame) -> dict:
    """The readings written before the run (the module's head)."""
    t, p = tab[tab["kind"] == "treated"].iloc[0], tab[tab["kind"] == "placebo"]
    g_low, gp_low = _below_all(t["G"], p["G"]), _below_all(t["G prime"], p["G prime"])
    if np.isfinite(t["hours at 99% or more"]) and t["hours at 99% or more"] >= LOCKED:
        run = "not readable (locked)"
    elif g_low and gp_low:
        run = "ran"
    elif _above_all(t["G"], p["G"]):
        run = "stayed more than usual"
    elif g_low or gp_low:
        run = "mixed"
    else:
        run = "stayed"
    wanted = ("more asked to leave" if _above_all(t["W"], p["W"]) else "fewer asked to leave"
              if _below_all(t["W"], p["W"]) else "no sign")
    size = ("the largest first" if _below_all(t["D top"], p["D top"]) else "the rest first"
            if _above_all(t["D top"], p["D top"]) else "no difference by size")
    flag = ("yield-chasing could explain it too" if _above_all(t["rival-rate gap"], p["rival-rate gap"])
            else "none")
    return {"run": run, "wanted withdrawals": wanted, "who left": size, "flag: rival rates": flag}


# ---------------------------------------------------------------------------------------------- run


def compute(settings, treated: pd.Timestamp = TREATED, check: pd.Timestamp = CHECK, end: pd.Timestamp = END,
            first: pd.Timestamp = FIRST, before: pd.Timestamp = BEFORE, reads=None) -> dict:
    """The spans' table, the ranks and the readings, for the treated span and for the check; `reads`, the cohorts and
    balances read beforehand (`read`), in place of reading them."""
    main, chk = spans(first, before, treated, end), spans(first, before, check, end)
    st, dl = state(settings, first, end), daily(settings, first, end)
    coh, bal = reads if reads is not None else read(settings, pd.concat([main, chk]), st)
    tab, tab_check = table(coh, bal, dl, st, main), table(coh, bal, dl, st, chk)
    return {"spans": tab, "ranks": ranks(tab), "reading": reading(tab), "check": tab_check,
            "check ranks": ranks(tab_check), "check reading": reading(tab_check)}


def run(settings, reads=None) -> dict:
    """The test on the data: the treated span from 1 May 2026 and the check from 1 June, against the placebo spans
    from November 2023 to March 2026 (its treated spans lie in the confirmatory window)."""
    common.check_window(settings, "confirmatory")
    return compute(settings, reads=reads)
