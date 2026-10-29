"""The design's robustness checks on beta (chunk 11; notebook 04, part 3; Experimental design v2, assumptions A1, A2,
A4, A5 and A6, and docs/decisions.md): equation (1) again with one thing changed at a time (the outcome, the shock,
the sample or the group of suppliers), and beta read with its Driscoll-Kraay error and the fixed-b critical value of
its own sample. The decision rule reads none of them; they are reported beside it. Where the design left a choice,
it was decided with the author on 28 October 2026.

Outcomes (y replaced; the lagged outflows stay the 24-hour and 7-day outflows before t):
* without what each wallet puts back within a day (`outflow_24h_kept_out`; decided on 26 October 2026, (b));
* uncapped (25 October); over spare cash (A5); with the exits made by borrowing against the deposit (A5's "exits by
  borrowing counted in a check": the outflow plus `exits_by_borrowing_24h`);
* timed to the 5-minute bar of the hour's largest adverse move (A5; `y_from_bar`, panel.py);
* with the withdrawals that failed for want of cash added (A5, decided with the author on 29 October 2026:
  `outflow_24h_with_failed`, D6_outcomes, from R14), and with only those whose amount was above the hour's spare
  cash (`outflow_24h_with_failed_strict`). The pilot window has none, so on it both equal the registered outcome.
Shocks (the variant replaces S1, or S2, wherever it enters: its own term and its product with U, and for S1 its
24-hour sum, taken over the panel's hours, and that sum's product with U):
* S1 with the shares of seven days before (A1); S1 and S2 at the oracles' prices (the design's check); S1 and S2
  with each unpriced asset moved by its oracle (24 October, row 4); S2 into liquidation and underwater (25 October).
Samples: the hours above 99% utilisation kept (A5), and kept with the failed withdrawals added, where the censoring
of a full pool bites; the wider exclusion, 24 hours after any configuration change
(A6's rule until 28 October); with the pools that had fewer than 100 non-intermediated suppliers before entry, which
the primary sample leaves out since 29 October (the check of 25 October turned round); without the pool-hours whose
uncovered loss passes 0.5% of supply (24 October, row 5); the stablecoin pools alone (A1). The check without the
USDS pools is gone: the primary sample leaves out both.
Groups: the pure suppliers without the debt floor (`pure_strict`, 25 October), and without vaults and other
contracts (`pure_direct`, 25 October; also falsification.py's).
Three of their own:
* A1, leave one collateral out: beta with S1 without each collateral that backs at least 10% of some lending pool's
  debt on average over the window, one at a time (variants.py);
* A2, utilisation's borrower-driven and supplier-driven parts: within each pool-month, utilisation is its level at
  the month's first hour plus its change since, from borrowing and from supply (D6_state's du_borrow and du_supply,
  which add up to each hour's change); S1 times each of the three in place of S1 x U, and the two changes in place
  of U. Each part's beta is read beside the others;
* ETH's realised volatility in place of S1 (variants.py): the design's first shock on its second's data, read as a
  comparison, not a test.
And A1's numbers, from D6_shocks alone, never beside an outcome: the share of S1's variance left once the hour's
mean is out, and once the pool-month's is out too, and the effective number of days that carry what is left.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, data, estimation, panel, variants

COLS = ["kind", "check", "beta", "se", "t", "lower", "upper", "significant", "pool-hours", "left out"]
NOT_RUN = {
    "Morpho Blue debt among the pure suppliers (A4)": "R19, optional, was not collected",
    "debt over 30 days rather than 24 hours (A4)": "not among D6's groups",
    "the paused pools left out of the whole episode (24 October)": "only Compound v3 paused withdrawals: run with "
    "the replications (replication.py; notebook 04, section 27)",
    "the pool-hours of uncovered loss analysed apart (24 October, row 5)": "they are one pool's (Core WETH, from 6 May "
    "2026): under the hour fixed effects nothing is left",
}


def fit_row(kind: str, check: str, df: pd.DataFrame, columns=estimation.EQ1, y: str = "y",
            keep_full: bool = False, term: str = estimation.TARGET, keep_few: bool = False) -> dict:
    """Equation (1) (or `columns`) on the pool-hours of `df` that the sample rule keeps: one row of the table. A
    sample with nothing left to estimate (one pool alone under the hour effects), or an outcome D6_outcomes lacks,
    gives an empty row that says so."""
    if y not in df.columns:
        return dict.fromkeys(COLS, np.nan) | {"kind": kind, "check": check, "significant": False, "pool-hours": 0,
                                               "left out": f"not estimable: D6_outcomes has no column {y!r}: rebuild "
                                                           "it (`ch1runs panel`)"}
    est = estimation.sample(df, columns, y=y, keep_full=keep_full, keep_few=keep_few)
    try:
        f = estimation.fit(est, columns, y=y)
    except (ValueError, IndexError, np.linalg.LinAlgError) as e:
        return dict.fromkeys(COLS, np.nan) | {"kind": kind, "check": check, "significant": False,
                                               "pool-hours": len(est), "left out": f"not estimable: {e}"}
    r = f.table.loc[term]
    cv = confirmatory.critical_values(f)[0.95]
    return {"kind": kind, "check": check, "beta": r["coefficient"], "se": r["se"], "t": r["t"],
            "lower": r["coefficient"] - cv * r["se"], "upper": r["coefficient"] + cv * r["se"],
            "significant": bool(abs(r["t"]) > cv), "pool-hours": len(est), "left out": ", ".join(f.dropped)}


def trailing_24h(df: pd.DataFrame, column: str) -> np.ndarray:
    """Each pool's sum of `column` over the 24 hours before each hour (t-24 to t-1) of the panel; empty where none
    of them has it."""
    out = np.full(len(df), np.nan)
    for _pool, idx in df.groupby("pool").indices.items():
        s = pd.Series(df[column].to_numpy(dtype=float)[idx], index=pd.DatetimeIndex(df["hour_utc"].to_numpy()[idx]))
        out[idx] = s.rolling("24h", closed="left", min_periods=1).sum().to_numpy()
    return out


def as_s1(df: pd.DataFrame, column: str) -> pd.DataFrame:
    """The panel with `column` in place of S1 wherever S1 enters equation (1)."""
    d = df.copy()
    d["s"] = d[column]
    d["s_u"] = d["s"] * d["u10"]
    d["s_prev24"] = trailing_24h(d, column)
    d["s_prev24_u"] = d["s_prev24"] * d["u10"]
    return d


def as_s2(df: pd.DataFrame, column: str) -> pd.DataFrame:
    """The panel with `column` in place of S2 wherever S2 enters equation (1)."""
    d = df.copy()
    d["s2"] = d[column]
    d["s2_u"] = d["s2"] * d["u10"]
    return d


def outcomes(df: pd.DataFrame) -> list[dict]:
    """The outcome checks, on a panel loaded with `from_bar=True`."""
    d = df.copy()
    d["y_with_exits"] = d["outflow_24h"] + d["exits_by_borrowing_24h"]
    return [fit_row("outcome", label, d, y=y) for label, y in (
        ("registered: the 24-hour outflow", "y"),
        ("without what is put back within a day", "outflow_24h_kept_out"),
        ("uncapped", "outflow_24h_uncapped"),
        ("over spare cash", "outflow_over_spare_24h"),
        ("with the exits made by borrowing", "y_with_exits"),
        ("from the 5-minute bar of the adverse move", "y_from_bar"),
        ("with the withdrawals that failed for want of cash (A5)", "outflow_24h_with_failed"),
        ("the same, only those above the hour's spare cash", "outflow_24h_with_failed_strict"))]


def shocks(df: pd.DataFrame) -> list[dict]:
    """The shock checks."""
    return [
        fit_row("shock", "S1 with the shares of seven days before", as_s1(df, "s1_w7")),
        fit_row("shock", "S1 and S2 at the oracles' prices", as_s2(as_s1(df, "s1_oracle"), "s2_oracle")),
        fit_row("shock", "S1 and S2 with unpriced assets moved by their oracle", as_s2(as_s1(df, "s1_fill"),
                                                                                       "s2_fill")),
        fit_row("shock", "S2 into liquidation", as_s2(df, "s2_liq")),
        fit_row("shock", "S2 underwater", as_s2(df, "s2_underwater")),
    ]


def samples(settings, df: pd.DataFrame) -> list[dict]:
    """The sample checks."""
    stable = df["stablecoin"].astype(bool)
    loss = df["uncovered_loss_share"].fillna(0.0) > 0.005
    return [
        fit_row("sample", "the hours above 99% utilisation kept", df, keep_full=True),
        fit_row("sample", "the hours above 99% kept, with the withdrawals that failed for want of cash", df,
                y="outflow_24h_with_failed", keep_full=True),
        fit_row("sample", "the wider exclusion: any configuration change", df.assign(excluded=df["excluded_wide"])),
        fit_row("sample", "with the pools with fewer than 100 suppliers", df, keep_few=True),
        fit_row("sample", "without uncovered loss above 0.5% of supply", df[~loss]),
        fit_row("sample", "the stablecoin pools alone", df[stable]),
    ]


def groups(settings, window: str, markets: list[str], outcome: str | None = None, unblind: bool = False) -> list[dict]:
    """The group checks: the panel again for each group."""
    rows = []
    for g, label in (("pure_strict", "pure suppliers without the debt floor"),
                     ("pure_direct", "without vaults and other contracts")):
        p = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=g, outcome=outcome,
                             unblind=unblind)
        rows.append(fit_row("group", label, p))
    return rows


def collateral(settings, window: str, markets: list[str], group: str = "pure", outcome: str | None = None,
               unblind: bool = False) -> tuple[pd.DataFrame, list[dict]]:
    """A1, leave one collateral out: the collateral left out (variants.heavy_collateral) and beta without each."""
    heavy = variants.heavy_collateral(settings, window, markets)
    if heavy.empty:
        return heavy, []
    assets = dict(zip(heavy["asset"], heavy["symbol"], strict=True))
    p = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=group, outcome=outcome,
                         unblind=unblind, leave_out=assets)
    return heavy, [fit_row("collateral left out", f"S1 without {sym}", as_s1(p, variants.column(sym)))
                   for sym in assets.values()]


def utilisation_split(df: pd.DataFrame) -> pd.DataFrame:
    """A2 (the module's head): beta for utilisation's level at the pool-month's first hour and for its change since,
    from borrowing and from supply, each with its interval, and how far the three add up to utilisation."""
    d = df.copy()
    month = d.groupby("pool_month", sort=False)
    start = month["utilisation"].transform("first")
    cum = {}
    for part in ("borrow", "supply"):
        du = d[f"du_{part}"].fillna(0.0)
        cum[part] = du.groupby(d["pool_month"], sort=False).cumsum() - du        # the hours before t in the month
    d["u10_borrow"], d["u10_supply"] = 10 * cum["borrow"], 10 * cum["supply"]
    d["s_u_start"], d["s_u_borrow"], d["s_u_supply"] = d["s"] * 10 * start, d["s"] * d["u10_borrow"], \
        d["s"] * d["u10_supply"]
    terms = ["s_u_start", "s_u_borrow", "s_u_supply"]
    columns = [c for c in estimation.EQ1 if c not in ("u10", "s_u")] + ["u10_borrow", "u10_supply", *terms]
    est = estimation.sample(d, columns)
    f = estimation.fit(est, columns)
    cv = confirmatory.critical_values(f)[0.95]
    t = f.table.loc[terms].copy()
    t["lower"], t["upper"] = t["coefficient"] - cv * t["se"], t["coefficient"] + cv * t["se"]
    t["significant"] = t["t"].abs() > cv
    t.index = ["level at the month's first hour", "change since, from borrowing", "change since, from supply"]
    gap = (d["utilisation"] - start - cum["borrow"] - cum["supply"]).abs().max()
    t.attrs = {"pool-hours": len(est), "largest gap from utilisation": float(gap)}
    return t


def eth_volatility(settings, window: str, markets: list[str], group: str = "pure", outcome: str | None = None,
                   unblind: bool = False) -> dict:
    """ETH's realised volatility in place of S1 (variants.py)."""
    p = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=group, outcome=outcome,
                         unblind=unblind, eth_vol=True)
    return fit_row("shock", "ETH's realised volatility in place of S1", as_s1(p, "eth_vol"))


def shock_variance(settings, window: str, markets: list[str], keep_few: bool = False) -> dict:
    """A1's numbers, from D6_shocks alone (the module's head), on the primary sample's lending pools (100 or more
    non-intermediated suppliers before entry; `keep_few` for all)."""
    start, end = data.windows(settings)[window]
    pl = data.pools(data.connect(settings))
    few = pl["fewer_than_100_suppliers"].fillna(False).astype(bool) & (not keep_few)
    keys = pl[(pl["class"] == "lending") & pl["market"].isin(markets) & ~few][["market", "reserve", "pool"]]
    sh = panel._read(settings, "derived/D6_shocks", ["s1"], start, end, keys).merge(keys, on=["market", "reserve"])
    sh = sh[sh["s1"].notna()].reset_index(drop=True)
    sh["pool_month"] = sh["pool"] + " " + sh["hour_utc"].dt.strftime("%Y-%m")
    s = sh["s1"].to_numpy(dtype=float)
    total = ((s - s.mean()) ** 2).sum()
    hour = s - sh.groupby("hour_utc")["s1"].transform("mean").to_numpy()
    both = estimation.Projection(sh)(s)
    d = pd.to_datetime(sh["hour_utc"], utc=True).dt.floor("D")
    v = pd.Series(both**2).groupby(d.to_numpy()).sum()
    return {"pool-hours": len(sh), "pools": sh["pool"].nunique(),
            "left once the hour's mean is out": float((hour**2).sum() / total),
            "left once the pool-month's is out too": float((both**2).sum() / total),
            "days": int(v.size), "effective days": float(v.sum() ** 2 / (v**2).sum())}


def run(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None) -> dict:
    """Every robustness check on Aave's lending pools, blinded on the pilot until G2 (confirmatory.check_window)."""
    confirmatory.check_window(settings, window)
    unblind = window != "pilot"
    markets = confirmatory.markets(window)
    df = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=group, outcome=outcome,
                          unblind=unblind, from_bar=True)
    heavy, left = collateral(settings, window, markets, group, outcome, unblind)
    rows = [*outcomes(df), *shocks(df), eth_volatility(settings, window, markets, group, outcome, unblind),
            *samples(settings, df), *groups(settings, window, markets, outcome, unblind), *left]
    return {"table": pd.DataFrame(rows, columns=COLS), "split": utilisation_split(df), "left out": heavy,
            "shocks": shock_variance(settings, window, markets), "not run": NOT_RUN}
