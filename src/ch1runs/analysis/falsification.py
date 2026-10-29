"""The design's falsification tests for equation (1) (chunk 11; Experimental design v2, "Identification and
falsification"; notebook 04, part 2). Each predicts one result under complementarity and another under a rival
reading of beta. Equation (1) is estimated with terms added, or with another outcome or group of suppliers, and the
test reads one coefficient, with its Driscoll-Kraay error and the fixed-b critical value of its own sample. The
decision rule reads none of them (it reads H1-P and the pre-shock placebo, confirmatory.py); they are reported
beside it. The specifications are the code's reading of the design's table, recorded in docs/decisions.md on 27
October 2026; the set of collateral elsewhere was decided with the author that day, and on 28 October how three of
the tests are read: the placebo on the WETH pools, the rate gaps with a check on the outside rates themselves, and
the destinations by what leaves lending.

* Good news: the favourable move F (S1's mirror image) and F x U added. Complementarity: no rise (F x U not
  positive). Rival: a rise, if any price move sets off rebalancing.
* Utilisation 30 days earlier, U30, beside the current one: U30 and S1 x U30 added. Complementarity: no effect
  once current utilisation is in. Rival: the same effect, if utilisation stands for a lasting trait of the pool.
* Collateral elsewhere: the adverse move, against the pool's asset, of the market's collateral that backs less than
  1% of the pool's debt (elsewhere.py; blinded with the other shocks), and its product with U, added, in the main
  test only in the pools whose asset is not a dollar stablecoin (WETH's): in the stablecoin pools it moves with S1.
  Complementarity: zero. Rival: non-zero, if S1 stands for market-wide stress.
* Yield-chasing: the rate gap to the other two protocols and, in stablecoin pools, to Sky's savings rate (the
  better of the SSR and the DSR), in percentage points a year, each also times S1, added. Complementarity: beta
  survives. Rival: beta moves to the rate-gap terms. Each gap holds the pool's own rate, which moves with
  utilisation, so a check enters the outside rates themselves instead; yield-chasing explains beta only if beta
  falls in both.
* Bots and contracts: beta for the pure suppliers without the wallets linked to the MEV bots (`pure_no_bots`, decided
  on 26 October 2026, (a)) and without vaults and other contracts (`pure_direct`). Complementarity: beta survives.
  Rival: it falls, if parked arbitrage capital or contracts' rebalancing drive it.
* Where withdrawn funds go within the hour (D6_destinations): equation (1) once for each destination of the group's
  withdrawals over the next 24 hours, as a share of its balance at t. Complementarity: the extra withdrawals leave
  lending (to exchanges, or held). Rival: they go to another lending venue. The statistic: beta out of lending less
  beta to lending; swaps, the unidentified, the same pool and the unobserved are reported, not read.
* Not run: SparkLend's DAI and USDS (the design placebo), with too few non-intermediated suppliers (decided on 25
  October 2026); H1-S, also in the design's table, is a secondary hypothesis (equation (1b), chunk 12).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ch1runs.analysis import confirmatory, data, estimation, panel

HOUR = pd.Timedelta(hours=1)
KEYS = ["market", "reserve", "hour_utc"]
GROUPS = {"pure": ("the primary sample", ""),
          "pure_no_bots": ("beta survives", "beta falls, if parked arbitrage capital drives it"),
          "pure_direct": ("beta survives", "beta falls, if vaults' and other contracts' rebalancing drives it")}
OUT_OF_LENDING = ("exchange", "held")      # the design's "out of lending: to exchanges or held"
READ = {"lending": "the rival", "exchange": "out of lending", "held": "out of lending", "same pool": "not read",
        "swap": "not read", "unidentified": "not read", "unobserved": "not read", "out of lending": "complementarity",
        "out of lending less lending": "the statistic", "all": "the total"}
NOT_RUN = {"SparkLend DAI and USDS (the design placebo)": "too few non-intermediated suppliers (decided on 25 "
           "October 2026: 8 and none before entry, against the design's 200)",
           "coverage shortfall at a given utilisation (H1-S)": "a secondary hypothesis, equation (1b): chunk 12"}


@dataclass
class Test:
    """One falsification test: the terms it reports (its statistic first) with their errors and fixed-b intervals,
    the size of its sample, and what each reading predicts."""
    name: str
    statistic: str
    terms: pd.DataFrame
    n: int
    complementarity: str
    rival: str
    fit: estimation.Fit | None = None

    @property
    def row(self) -> pd.Series:
        return self.terms.loc[self.statistic]


def _table(f: estimation.Fit) -> pd.DataFrame:
    """A fit's table with the 95% interval at the fixed-b critical value of its sample."""
    cv = confirmatory.critical_values(f)[0.95]
    t = f.table.copy()
    t["lower"], t["upper"] = t["coefficient"] - cv * t["se"], t["coefficient"] + cv * t["se"]
    t["significant"] = t["t"].abs() > cv
    return t


def with_terms(df: pd.DataFrame, extra: list[str], y: str = "y") -> tuple[pd.DataFrame, estimation.Fit, pd.DataFrame]:
    """Equation (1) with the regressors `extra` added, on the pool-hours that have them too: the sample, the fit and
    its table."""
    columns = [*estimation.EQ1, *extra]
    est = estimation.sample(df, columns, y=y)
    f = estimation.fit(est, columns, y=y)
    return est, f, _table(f)


def good_news(df: pd.DataFrame) -> Test:
    """Good news: the favourable move and its product with utilisation added."""
    d = df.copy()
    d["f"] = d["favourable"]
    d["f_u"] = d["f"] * d["u10"]
    est, f, t = with_terms(d, ["f", "f_u"])
    return Test("good news", "f_u", t.loc[["f_u", "f", "s_u"]], len(est),
                "no rise: utilisation does not amplify good news", "a rise, if any price move sets off rebalancing", f)


def utilisation_before(settings, df: pd.DataFrame, days: int = 30) -> pd.DataFrame:
    """Each pool's utilisation `days` days before each hour of the panel (D6_state; none before the state's first
    hour)."""
    lag = days * 24 * HOUR
    keys = df[["market", "reserve"]].drop_duplicates()
    st = panel._read(settings, "derived/D6_state", ["utilisation"], df.attrs["start"] - lag, df.attrs["end"] - lag,
                     keys)
    st["hour_utc"] = st["hour_utc"] + lag
    return st.rename(columns={"utilisation": "utilisation_before"})[[*KEYS, "utilisation_before"]]


def lasting_trait(settings, df: pd.DataFrame, days: int = 30) -> Test:
    """Utilisation 30 days earlier, and S1 times it, beside the current utilisation."""
    d = df.merge(utilisation_before(settings, df, days), on=KEYS, how="left")
    d.attrs = dict(df.attrs)
    d["u10_before"] = 10 * d["utilisation_before"]
    d["s_u_before"] = d["s"] * d["u10_before"]
    est, f, t = with_terms(d, ["u10_before", "s_u_before"])
    return Test(f"utilisation {days} days earlier", "s_u_before", t.loc[["s_u_before", "u10_before", "s_u"]],
                len(est), "no effect once current utilisation is in",
                "the same effect, if utilisation stands for a lasting trait of the pool", f)


def collateral_elsewhere(df: pd.DataFrame, stablecoins: bool = False) -> Test:
    """Collateral elsewhere: the placebo (load_panel(..., elsewhere=True)) and its product with utilisation added.
    The main test (decided with the author on 28 October 2026) enters them only in the pools whose asset is not a
    dollar stablecoin, WETH's (Core WETH in the pilot; Core and Prime WETH after it): in the stablecoin pools the
    placebo moves with S1 (correlation 0.61 to 0.84 in the pilot), so there it is 0. Those pools stay in the
    sample, because the hour fixed effects need them: on WETH's one or two pools alone they would take out all, or
    nearly all, of the variation. `stablecoins=True` enters every pool's placebo, the test as first specified,
    reported beside the main one."""
    if "s1_elsewhere" not in df:
        raise ValueError("the panel has no placebo of collateral elsewhere: load it with elsewhere=True")
    d = df.copy()
    on = pd.Series(True, index=d.index) if stablecoins else ~d["stablecoin"].astype(bool)
    d["s_else"] = d["s1_elsewhere"].where(on, 0.0)
    d["s_else_u"] = d["s_else"] * d["u10"]
    est, f, t = with_terms(d, ["s_else", "s_else_u"])
    name = "collateral elsewhere, all pools" if stablecoins else "collateral elsewhere, non-stablecoin pools"
    return Test(name, "s_else_u", t.loc[["s_else_u", "s_else", "s_u"]], len(est), "zero",
                "non-zero, if S1 stands for market-wide stress", f)


def state_columns(settings, df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Columns of D6_state at each hour of the panel, for its pools."""
    keys = df[["market", "reserve"]].drop_duplicates()
    return panel._read(settings, "derived/D6_state", columns, df.attrs["start"], df.attrs["end"], keys)


def savings_rates(settings, df: pd.DataFrame) -> pd.DataFrame:
    """Sky's savings rates (the SSR and the DSR, a year) at each hour of the panel (D6_state)."""
    return state_columns(settings, df, ["ssr", "dsr"])


def rate_gaps(settings, df: pd.DataFrame) -> pd.DataFrame:
    """The panel with the yield-chasing terms, in percentage points a year: `gap`, the same asset's best supply rate
    in the two other protocols less the pool's (D6_state's rate_gap); `sky_gap`, in stablecoin pools, the better of
    Sky's two savings rates less the pool's supply rate (0 elsewhere); and their products with S1 (`gap_s`,
    `sky_gap_s`)."""
    d = df.merge(savings_rates(settings, df), on=KEYS, how="left")
    d.attrs = dict(df.attrs)
    d["gap"] = 100 * d["rate_gap"]
    sky = np.fmax(d["ssr"], d["dsr"]) - d["supply_rate"]
    d["sky_gap"] = (100 * sky).where(d["stablecoin"].astype(bool), 0.0)
    d["gap_s"], d["sky_gap_s"] = d["gap"] * d["s"], d["sky_gap"] * d["s"]
    return d


def explained_by_utilisation(df: pd.DataFrame, column: str) -> pd.Series:
    """For each pool, the share of `column`'s variation within its pool-months that utilisation and its square
    explain (least squares once the pool-month means are out): how far a term moves with utilisation alone, as the
    pool's own supply rate does along its rate curve. Empty for a pool where the column never moves."""
    out = {}
    for pool, g in df[["pool", "pool_month", "u10", column]].dropna().groupby("pool"):
        v = pd.DataFrame({"u": g["u10"], "u2": g["u10"] ** 2, "y": g[column]})
        v = v - v.groupby(g["pool_month"]).transform("mean")
        X, y = v[["u", "u2"]].to_numpy(), v["y"].to_numpy()
        b, *_ = np.linalg.lstsq(X, y, rcond=None)
        e = y - X @ b
        out[pool] = 1 - (e @ e) / (y @ y) if y @ y > 0 else np.nan
    return pd.Series(out, name=column, dtype=float)


def yield_chasing(settings, df: pd.DataFrame) -> Test:
    """The rate gaps and their products with S1 added; beta beside beta on the same pool-hours without them."""
    est, f, t = with_terms(rate_gaps(settings, df), ["gap", "gap_s", "sky_gap", "sky_gap_s"])
    plain = _table(estimation.fit(est, estimation.EQ1)).loc[["s_u"]].rename(index={"s_u": "s_u without the gaps"})
    terms = pd.concat([t.loc[["s_u"]], plain, t.loc[["gap_s", "sky_gap_s", "gap", "sky_gap"]]])
    return Test("yield-chasing", "s_u", terms, len(est), "beta survives the rate gaps",
                "beta moves to the rate-gap terms, if yield-chasing drives it", f)


def outside_rates(settings, df: pd.DataFrame) -> pd.DataFrame:
    """The panel with the outside rates themselves, in percentage points a year (the check decided on 28 October
    2026): `rival`, the same asset's best supply rate in the two other protocols (D6_state's rival_supply_rate);
    `sky`, in stablecoin pools, the better of Sky's two savings rates (0 elsewhere); and their products with S1
    (`rival_s`, `sky_s`). Unlike the gaps they leave out the pool's own rate, which moves with utilisation, so that
    it stays with beta. They are outside options, not exogenous: the rivals' rates move with the same demand to
    borrow."""
    d = df.merge(state_columns(settings, df, ["rival_supply_rate", "ssr", "dsr"]), on=KEYS, how="left")
    d.attrs = dict(df.attrs)
    d["rival"] = 100 * d["rival_supply_rate"]
    d["sky"] = (100 * np.fmax(d["ssr"], d["dsr"])).where(d["stablecoin"].astype(bool), 0.0)
    d["rival_s"], d["sky_s"] = d["rival"] * d["s"], d["sky"] * d["s"]
    return d


def yield_chasing_outside(settings, df: pd.DataFrame) -> Test:
    """The check on yield-chasing: the outside rates and their products with S1 added; beta beside beta on the same
    pool-hours without them. Read with the registered test: yield-chasing explains beta only if beta falls in both;
    if it falls with the gaps but survives the outside rates, the fall is the pool's own rate repeating S1 x U."""
    est, f, t = with_terms(outside_rates(settings, df), ["rival", "rival_s", "sky", "sky_s"])
    plain = (_table(estimation.fit(est, estimation.EQ1)).loc[["s_u"]]
             .rename(index={"s_u": "s_u without the outside rates"}))
    terms = pd.concat([t.loc[["s_u"]], plain, t.loc[["rival_s", "sky_s", "rival", "sky"]]])
    return Test("yield-chasing, outside rates (check)", "s_u", terms, len(est), "beta survives the outside rates",
                "beta moves to the outside-rate terms, if yield-chasing drives it", f)


def groups(settings, window: str, markets: list[str], outcome: str | None = None, unblind: bool = False,
           names=tuple(GROUPS), loaded: dict | None = None) -> pd.DataFrame:
    """Beta for each group of suppliers (`GROUPS`): the pure suppliers, those without the wallets linked to the MEV
    bots, and those without vaults and other contracts; `loaded`, panels already loaded, by group."""
    rows = {}
    for g in names:
        p = (loaded or {}).get(g)
        if p is None:
            p = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=g, outcome=outcome,
                                 unblind=unblind)
        est = estimation.sample(p)
        rows[g] = (_table(estimation.fit(est)).loc[estimation.TARGET].to_dict()
                   | {"pool-hours": len(est), "complementarity predicts": GROUPS.get(g, ("", ""))[0],
                      "the rival": GROUPS.get(g, ("", ""))[1]})
    return pd.DataFrame.from_dict(rows, orient="index")


def left_out(settings, window: str, markets: list[str], keep_few: bool = False) -> pd.DataFrame:
    """What each narrower group leaves out of the pure suppliers in each lending pool of `markets` that the primary
    sample keeps (100 or more non-intermediated suppliers before entry; `keep_few` for all): the share of their
    balance, in dollars added over the window's hours, held by the wallets linked to the bots and by vaults and
    other contracts (D6_state alone: no outcome, no shock), with the pools together in the last row."""
    start, end = data.windows(settings)[window]
    pl = data.pools(data.connect(settings))
    few = pl["fewer_than_100_suppliers"].fillna(False).astype(bool) & (not keep_few)
    keys = pl[(pl["class"] == "lending") & pl["market"].isin(markets) & ~few][["market", "reserve", "pool"]]
    cols = ["pure_balance", "pure_no_bots_balance", "pure_direct_balance"]
    st = panel._read(settings, "derived/D6_state", ["price_usd", *cols], start, end, keys).merge(
        keys, on=["market", "reserve"])
    usd = st[cols].mul(st["price_usd"], axis=0).groupby(st["pool"]).sum()
    usd.loc["all"] = usd.sum()
    return pd.DataFrame({"the bots' wallets": 1 - usd["pure_no_bots_balance"] / usd["pure_balance"],
                         "vaults and other contracts": 1 - usd["pure_direct_balance"] / usd["pure_balance"]})


def destinations(df: pd.DataFrame) -> pd.DataFrame:
    """Beta for each destination of the group's withdrawals over the next 24 hours (load_panel(...,
    destinations=True)), as a share of its balance at t, with the two that leave lending (`OUT_OF_LENDING`)
    together, the test's statistic (beta out of lending less beta to another lending venue, decided on 28 October
    2026: complementarity predicts it positive, the rival negative), and them all; `read as` says which reading
    each row bears on (`READ`: swaps, the unidentified, the same pool and the unobserved are not read). Every
    destination has the same pool-hours, so the betas of the seven add up to beta for them all. That total is not
    y: D6_destinations counts each withdrawal by the group of its wallet in its own hour, so wallets that join the
    group after t count and those that leave it do not, and no wallet is capped at its balance. Held is what was
    not sent on within the hour, so a later move to another venue counts as held, and the unidentified include
    bridges: the definition leans towards complementarity."""
    if "dest_lending" not in df:
        raise ValueError("the panel has no destinations: load it with destinations=True")
    d = df.copy()
    cols = [f"dest_{c}" for c in panel.DESTINATIONS]
    d["dest_all"] = d[cols].sum(axis=1, min_count=len(cols))
    d["dest_out_of_lending"] = d[[f"dest_{c}" for c in OUT_OF_LENDING]].sum(axis=1, min_count=len(OUT_OF_LENDING))
    d["dest_out_of_lending_less_lending"] = d["dest_out_of_lending"] - d["dest_lending"]
    rows = {}
    for c in [*panel.DESTINATIONS, "out_of_lending", "out_of_lending_less_lending", "all"]:
        y = f"dest_{c}"
        est = estimation.sample(d, estimation.EQ1, y=y)
        rows[c.replace("_", " ")] = (_table(estimation.fit(est, estimation.EQ1, y=y)).loc[estimation.TARGET].to_dict()
                                     | {"mean": float(est[y].mean()), "pool-hours": len(est)})
    out = pd.DataFrame.from_dict(rows, orient="index")
    out["share of the withdrawals"] = out["mean"] / out.loc["all", "mean"]
    out.loc["out of lending less lending", "share of the withdrawals"] = np.nan
    out["read as"] = [READ.get(c, "") for c in out.index]
    return out


def summary(tests: list[Test]) -> pd.DataFrame:
    """The statistic of each test, one row each, with what each reading predicts."""
    rows = {}
    for t in tests:
        r = t.row
        rows[t.name] = {"term": t.statistic, "coefficient": r["coefficient"], "se": r["se"], "t": r["t"],
                        "lower": r["lower"], "upper": r["upper"], "significant": bool(r["significant"]),
                        "pool-hours": t.n, "complementarity predicts": t.complementarity, "the rival": t.rival}
    return pd.DataFrame.from_dict(rows, orient="index")


def run(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None) -> dict:
    """Every falsification test on Aave's lending pools, blinded on the pilot until G2 (confirmatory.check_window):
    the tests (`tests`, `summary`), the destinations, the groups, and what is not run, with why."""
    confirmatory.check_window(settings, window)
    unblind = window != "pilot"
    markets = confirmatory.markets(window)
    df = panel.load_panel(settings, window=window, pools="lending", markets=markets, group=group, outcome=outcome,
                          unblind=unblind, elsewhere=True, destinations=True)
    tests = [good_news(df), lasting_trait(settings, df), collateral_elsewhere(df),
             collateral_elsewhere(df, stablecoins=True), yield_chasing(settings, df),
             yield_chasing_outside(settings, df)]
    return {"tests": tests, "summary": summary(tests), "destinations": destinations(df),
            "groups": groups(settings, window, markets, outcome, unblind, loaded={group: df}), "not run": NOT_RUN}
