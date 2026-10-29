"""The blinded analysis panel (chunk 11): one row per pool and hour of an analysis window, with the pool's state at
the hour's start (D6_state), what a group of suppliers withdrew after it (D6_outcomes) and the hour's shocks
(D6_shocks), the shocks moved by the secret number of days until gate G2 (blinding.py; `blind_shocks`, which
leaves the gaps in S1 where the data have them). It is the only code that puts the outcomes and the shocks side by
side.

The variables of equation (1) (Experimental design v2, "Estimating equations"), as columns:

* `y`: the group's outflow over hours t+1 to t+h (h = 24 unless asked otherwise; 1, 6, 12, 24, 48, 72 or 168), a
  share of its balance at t; or another of D6_outcomes' columns (`outcome=`), such as the robustness outcomes
  `outflow_24h_kept_out` (decided on 26 October 2026, (b): the 24-hour outflow without what each wallet puts back
  into the pool within 24 hours) and `outflow_24h_with_failed` (A5, 29 October 2026: with the withdrawals that
  failed for want of cash, R14);
* `s` (S1, per cent) and `u10` (utilisation at t in units of 10 percentage points), and `s_u` = s x u10;
* the loss terms `s2` and `s2_u`;
* the controls: `s_prev24` (S1 summed over the 24 hours before) and `s_prev24_u`; the group's own outflow over
  the 24 hours and the 7 days before t (`y_prev24`, `y_prev168`); `log_balance`; in stablecoin pools the own
  asset's depeg (`own_depeg`) and net issuance (`net_issuance_24h`);
* the fixed effects' keys: `hour_utc` (all pools together) and `pool_month`.

Exclusions and flags: `excluded` marks the hours from the start of a freeze, a pause or a change to the pool's own
supply or borrow cap to 24 hours after it ends (assumption A6 as the design writes it, decided on 28 October 2026:
`cap_change`, from R04's SupplyCapChanged and BorrowCapChanged); `excluded_wide`, the rule before it and now its
robustness check, marks the same around any change to the pool's configuration that R18 records (D6_state's
`governance_action`). `u_above_99` (A5), `before_entry` (the hours before the pool enters the sample, D6_pools)
and `few_suppliers` (the pool had fewer than 100 non-intermediated suppliers before it entered, D6_pools: left out
of the primary sample, decided with the author on 29 October 2026) are flags for the analysis to use, not drops.

The moderator `hours_of_cover` is the definition decided with the author on 29 October 2026 (`hours_of_cover`
below): spare cash over the median of the pool's daily withdrawals in the 90 whole days before, divided by 24. It
replaces D6_state's own column, the design's literal definition over hours, which is empty wherever fewer than half
the hours have a withdrawal.

Two additions for the falsification tests (notebook 04, part 2; 0.19.0): `elsewhere=True` adds the placebo of
collateral elsewhere (`s1_elsewhere`, elsewhere.py), joined to the shocks before the blinding moves them, so that it
moves with them; `destinations=True` adds where the group's withdrawals over the next 24 hours went within the hour
(D6_destinations), each destination as a share of the balance at t (`dest_lending`, `dest_exchange`, ...).

Three additions for the robustness checks (notebook 04, part 3; 0.20.0), the first two joined to the shocks before
the blinding moves them, so that they move with them and have no gap of their own: `leave_out` ({address: symbol})
adds S1 without each of those assets (`s1_without_<symbol>`, variants.py); `eth_vol=True` adds ETH's realised
volatility in the hour (`eth_vol`); and `from_bar=True` adds the design's 5-minute timing of the outcome,
`y_from_bar`: the withdrawals from the 5-minute bar of the hour's largest adverse move to the end of hour t + 24
(D6_outcomes' `outflow_24h_from_bar`, at D6_shocks' `adverse_bar`, which moves with the shocks), from the hour's
start where no adverse move is timed.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ch1runs.analysis import blinding, data, variants
from ch1runs.analysis import elsewhere as collateral
from ch1runs.config import load_settings

STATE = ["utilisation", "spare_cash", "supply", "borrows", "price_usd", "supply_usd", "kink", "slope2",
         "rate_regime", "supply_rate", "rate_gap", "uncovered_loss_share", "net_issuance_24h", "pure_top10",
         "coverage_shortfall", "hours_of_cover", "intermediated_share", "withdrawn", "deposited", "du_borrow",
         "du_supply", "frozen_any", "paused_any", "governance_action"]
HORIZONS = (1, 6, 12, 24, 48, 72, 168)       # D6_outcomes' outflows (12 and 48 from 29 October 2026)
OUTCOMES = ["balance", "count", *[f"outflow_{h}h" for h in HORIZONS], "outflow_24h_uncapped", "outflow_24h_kept_out",
            "outflow_24h_with_failed", "outflow_24h_with_failed_strict", "exit_share_24h", "net_flow_24h",
            "outflow_over_spare_24h", "exits_by_borrowing_24h"]
SHOCKS = ["s1", "favourable", "s1_oracle", "s1_w7", "s1_fill", "s2", "s2_liq", "s2_underwater", "s2_oracle",
          "s2_fill", "zone_share", "liq_share", "s1_prev24", "vol24", "own_depeg", "unpriced_share", "adverse_bar",
          "adverse_bar_move", "timed_share"]
GROUPS = ("pure", "pure_strict", "pure_direct", "pure_no_bots", "levered", "sky", "treasury")
DESTINATIONS = ("lending", "same_pool", "exchange", "swap", "held", "unidentified", "unobserved")
HOUR = pd.Timedelta(hours=1)
CAP_EVENTS = ("SupplyCapChanged", "BorrowCapChanged")     # A6's cap changes (R04, the Aave-family markets)
COVER_DAYS = 90                                             # the hours of cover's window of daily withdrawals


def _read(settings, table: str, columns: list[str], lo: pd.Timestamp, hi: pd.Timestamp,
          keys: pd.DataFrame, where: str = "") -> pd.DataFrame:
    """Rows of a D6 table for the pools in `keys` (market, reserve) and the hours [lo, hi)."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.register("keys", keys[["market", "reserve"]])
    path = str(Path(settings.data_dir) / table / "market=*" / "month=*" / "part-0.parquet").replace("'", "''")
    cols = ", ".join(f"t.{c}" for c in ["market", "reserve", "hour_utc", *columns])
    q = (f"SELECT {cols} FROM read_parquet('{path}', union_by_name = true) t "
         "JOIN keys k ON t.market = k.market AND t.reserve = k.reserve "
         f"WHERE t.hour_utc >= TIMESTAMPTZ '{lo.isoformat()}' AND t.hour_utc < TIMESTAMPTZ '{hi.isoformat()}'"
         + (f" AND {where}" if where else ""))
    return con.execute(q).df()


def _columns(settings, table: str) -> set[str]:
    """The columns a partitioned D6 table has (its files' union)."""
    path = str(Path(settings.data_dir) / table / "market=*" / "month=*" / "part-0.parquet").replace("'", "''")
    con = duckdb.connect()
    return set(con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}', union_by_name = true)").df()["column_name"])


def cap_changes(settings, start: pd.Timestamp, end: pd.Timestamp, keys: pd.DataFrame) -> pd.DataFrame:
    """The hours of [start, end) in which a pool's own supply or borrow cap was changed (R04's SupplyCapChanged and
    BorrowCapChanged for its asset, in the Aave-family markets; a Compound v3 market's base asset has no cap): one
    row per pool and hour, (market, reserve, hour_utc)."""
    root = Path(settings.data_dir) / "raw" / "R04_lending_config_logs"
    empty = pd.DataFrame(columns=["market", "reserve", "hour_utc"])
    if not any(root.glob("market=*/month=*/part-0.parquet")):
        return empty
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.register("keys", keys[["market", "reserve"]].drop_duplicates())
    path = str(root / "market=*" / "month=*" / "part-0.parquet").replace("'", "''")
    events = ", ".join(f"'{e}'" for e in CAP_EVENTS)
    return con.execute(
        f"SELECT DISTINCT t.market, k.reserve, t.hour_utc FROM read_parquet('{path}', union_by_name = true) t "
        "JOIN keys k ON t.market = k.market AND lower(t.asset) = lower(k.reserve) "
        f"WHERE t.event IN ({events}) AND t.hour_utc >= TIMESTAMPTZ '{start.isoformat()}' "
        f"AND t.hour_utc < TIMESTAMPTZ '{end.isoformat()}'").df()


def exclusions(df: pd.DataFrame, caps: pd.DataFrame) -> pd.DataFrame:
    """A6's exclusions, in place: `cap_change` (the hours with one, `cap_changes`), `excluded` (from a freeze, a pause
    or a cap change to 24 hours after it ends: A6 as the design writes it) and `excluded_wide` (the same around any
    configuration change R18 records, D6_state's `governance_action`: the robustness check)."""
    if caps.empty:
        df["cap_change"] = False
    else:
        hit = df.merge(caps.assign(cap_change=True), on=["market", "reserve", "hour_utc"], how="left")["cap_change"]
        df["cap_change"] = hit.fillna(False).astype(bool).to_numpy()
    frozen = df["frozen_any"].fillna(False).astype(bool) | df["paused_any"].fillna(False).astype(bool)
    df["excluded"] = within_24h_after(frozen | df["cap_change"], df["hour_utc"], df["pool"])
    df["excluded_wide"] = within_24h_after(frozen | df["governance_action"].fillna(False).astype(bool),
                                           df["hour_utc"], df["pool"])
    return df


def shift_circular(hours: pd.Series, start: pd.Timestamp, end: pd.Timestamp, days: int) -> pd.Series:
    """Each hour moved forward by `days` days within [start, end), the end wrapping round to the start."""
    offset = (pd.to_datetime(hours, utc=True) - start) + pd.Timedelta(days=days)
    return start + offset % (end - start)


def _circular_sum(values: np.ndarray, present: np.ndarray, first: int, last: int) -> tuple[np.ndarray, np.ndarray]:
    """For each point of an hourly series, the sum of `values` (where `present`) over the points first to last
    hours before it (0 is the point itself), the series' start wrapping round to its end; and how many of those
    points are present."""
    n = len(values)
    copies = 2 + -(-first // n)                            # enough copies before the last to look back `first`
    v = np.tile(np.where(present, values, 0.0), copies)
    c = np.tile(present.astype(np.int64), copies)
    cv = np.concatenate([[0.0], np.cumsum(v)])
    cc = np.concatenate([[0], np.cumsum(c)])
    i = np.arange(n) + n * (copies - 1)                    # the last copy, with room to look back across the start
    lo, hi = i - first, i - last + 1                       # the points i - first .. i - last
    return cv[hi] - cv[lo], cc[hi] - cc[lo]


BY_VALUE = ("adverse_bar", "adverse_bar_move", "timed_share",    # empty in hours without an adverse move
            "s1_elsewhere")                                       # the placebo: moves with its hour, no gap of its own
RECOMPUTED = ("s1_prev24", "vol24")                            # computed again from the moved S1


def blind_shocks(sh: pd.DataFrame, days: int, names: dict | None = None) -> pd.DataFrame:
    """The shocks blinded, pool by pool. The hours that have S1, and every other shock column the pool has at all,
    pass their shocks forward `days` days, counted in those hours, the last wrapping round to the first; every
    column moves with its hour, so that an hour's S1, S2 and depeg stay together. An hour without one of them (no
    market price, S1 with the shares of seven days before not yet possible, no oracle, a pool not yet listed) keeps
    no shock at all. The gaps therefore stay where the data have them, whatever the number: a gap moved with the
    shift would show it (decided on 27 October 2026, after a moved gap had shown it). The 5-minute bar's columns
    are empty in hours without an adverse move, so they move with their hour's S1 and are not asked for. Where a
    pool has every column in every hour, this is the circular shift of `shift_circular`. Where it has gaps, it
    wraps round fewer hours than the window has, so the shocks that wrap round come nearer their own hours: in the
    pilot, whose first week has no shocks, 23 days or more rather than 30. S1's 24-hour sum and the 24-hour
    volatility are then computed again from the moved S1, as D6_shocks computes them, so that no seam shows where
    the hours wrap round.

    A pool with shocks in fewer than 174 days of the window (`blinding.MAX_DAYS` + `blinding.CLEAR_DAYS`) is
    refused: its shocks could wrap round to within three weeks of their own hours, or, below 153 days, to any
    distance, none included. The rule does not depend on the number, so a refusal says nothing about it; no pool of
    the classes lending and low utilisation is that short in the pilot or the confirmatory window (decided on 27
    October 2026). `names` gives the pools' names, by (market, reserve), for the message."""
    cols = [c for c in sh.columns if c not in ("market", "reserve", "hour_utc")]
    least = 24 * (blinding.MAX_DAYS + blinding.CLEAR_DAYS)              # the hours with shocks a pool needs
    out, short = [], []
    for key, g in sh.groupby(["market", "reserve"], sort=False):
        g = g.sort_values("hour_utc").reset_index(drop=True)
        vals = g[cols].astype("float64").to_numpy()
        present = ~np.isnan(vals)
        need = [cols.index("s1")] + [cols.index(c) for c in cols if c not in ("s1", *BY_VALUE, *RECOMPUTED)
                                     and present[:, cols.index(c)].any()]
        has = present[:, need].all(axis=1)
        idx = np.flatnonzero(has)
        if 0 < len(idx) < least:
            short.append((names or {}).get(key, " ".join(key)))
            continue
        moved = np.full_like(vals, np.nan)
        if len(idx):
            moved[idx] = vals[np.roll(idx, (24 * days) % len(idx))]   # hour idx[i] takes the shocks of idx[i - k]
            pos = ((g["hour_utc"] - g["hour_utc"].iloc[0]) // HOUR).to_numpy()
            s1 = np.full(int(pos[-1]) + 1, np.nan)
            s1[pos] = moved[:, cols.index("s1")]
            on = ~np.isnan(s1)
            if "s1_prev24" in cols:                                     # the 24 hours before, as D6_shocks
                total, seen = _circular_sum(s1, on, 24, 1)
                moved[:, cols.index("s1_prev24")] = np.where(has, np.where(seen > 0, total, np.nan)[pos], np.nan)
            if "vol24" in cols and "favourable" in cols:                # the hour and the 23 before
                fav = np.zeros_like(s1)
                fav[pos] = np.nan_to_num(moved[:, cols.index("favourable")])
                total, seen = _circular_sum(s1**2 + fav**2, on, 23, 0)
                moved[:, cols.index("vol24")] = np.where(has, np.where(seen > 0, np.sqrt(total), np.nan)[pos], np.nan)
        res = g[["market", "reserve", "hour_utc"]].copy()
        res[cols] = moved
        out.append(res)
    if short:
        raise ValueError(f"the blind cannot move the shocks of {', '.join(short)} far enough: they have shocks in "
                         f"fewer than {least // 24} days of the window; leave them out")
    return pd.concat(out, ignore_index=True) if out else sh


def shock_terms(df: pd.DataFrame) -> pd.DataFrame:
    """Equation (1)'s shock terms from the panel's columns, in place: S1 in per cent (`s`), utilisation in units of
    10 percentage points (`u10`), and the products with it of S1, S2 and S1's 24-hour sum. Run again whenever a
    shock column moves (randomisation.py)."""
    df["s"] = df["s1"]
    df["u10"] = 10 * df["utilisation"]
    df["s_u"] = df["s"] * df["u10"]
    df["s2_u"] = df["s2"] * df["u10"]
    df["s_prev24"] = df["s1_prev24"]
    df["s_prev24_u"] = df["s_prev24"] * df["u10"]
    return df


def hours_of_cover(settings, start: pd.Timestamp, end: pd.Timestamp, keys: pd.DataFrame) -> pd.DataFrame:
    """The hours of cover (decided with the author on 29 October 2026): spare cash at the hour's start over the
    typical hourly withdrawal, the median of the pool's daily withdrawals (all wallets, net of same-transaction
    round trips: D6_state's `withdrawn`) over the 90 whole days before the hour's day, divided by 24. Empty where
    that median is zero (more than half of those days without a withdrawal) or the 90 days reach before D6_state.
    The design's version, D6_state's own `hours_of_cover`, takes the median over hours, which is zero wherever
    fewer than half the hours have a withdrawal (every hour of Core DAI's in the confirmatory window). One row per
    pool and hour of [start, end): market, reserve, hour_utc, hours_of_cover."""
    lo = start.floor("D") - pd.Timedelta(days=COVER_DAYS)
    st = _read(settings, "derived/D6_state", ["withdrawn", "spare_cash"], lo, end, keys)
    out = []
    for _pool, g in st.groupby(["market", "reserve"], sort=False):
        g = g.sort_values("hour_utc")
        hours = pd.DatetimeIndex(pd.to_datetime(g["hour_utc"], utc=True))
        day = hours.floor("D")
        daily = g["withdrawn"].astype(float).groupby(day).sum(min_count=1)
        daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), freq="D"))   # no rows: no data
        typical = daily.rolling(COVER_DAYS, min_periods=COVER_DAYS).median().shift(1) / 24
        t = typical.reindex(day).to_numpy()
        with np.errstate(divide="ignore", invalid="ignore"):
            cover = np.where(t > 0, g["spare_cash"].to_numpy(dtype=float) / t, np.nan)
        inside = np.asarray((hours >= start) & (hours < end))
        rows = g.loc[inside, ["market", "reserve", "hour_utc"]].reset_index(drop=True)
        out.append(rows.assign(hours_of_cover=cover[inside]))
    if not out:
        return pd.DataFrame(columns=["market", "reserve", "hour_utc", "hours_of_cover"])
    return pd.concat(out, ignore_index=True)


def within_24h_after(flag: pd.Series, hours: pd.Series, pools: pd.Series) -> pd.Series:
    """True from each flagged hour to 24 hours after it, pool by pool (the hours t-24 to t)."""
    out = np.zeros(len(flag), dtype=bool)
    for _pool, idx in flag.groupby(pools.to_numpy()).indices.items():
        s = pd.Series(flag.to_numpy(dtype=float)[idx], index=pd.DatetimeIndex(hours.to_numpy()[idx]))
        out[idx] = s.rolling("25h", min_periods=1).max().to_numpy() > 0
    return pd.Series(out, index=flag.index)


def _destinations(settings, start: pd.Timestamp, end: pd.Timestamp, keys: pd.DataFrame, group: str,
                  horizon: int) -> pd.DataFrame:
    """The group's withdrawals over hours t+1 to t+horizon by where they went within the hour (D6_destinations, by
    the group of each wallet at the start of its withdrawal's hour), in tokens, one row per pool and hour of [start,
    end); hours with no withdrawals count as nothing."""
    d = _read(settings, "derived/D6_destinations", list(DESTINATIONS), start + HOUR, end + horizon * HOUR, keys,
              where=f"t.\"group\" = '{group}'")
    grid = pd.date_range(start, end + horizon * HOUR, freq="h", inclusive="left")
    out = []
    for (m, r), _ in keys.groupby(["market", "reserve"]):
        g = d[(d["market"] == m) & (d["reserve"] == r)].set_index("hour_utc")[list(DESTINATIONS)]
        g = g.groupby(level=0).sum().reindex(grid, fill_value=0.0).fillna(0.0)
        cs = np.vstack([np.zeros(len(DESTINATIONS)), np.cumsum(g.to_numpy(), axis=0)])
        n = int((end - start) / HOUR)
        ahead = cs[np.arange(n) + horizon + 1] - cs[np.arange(n) + 1]         # hours t+1 .. t+horizon
        f = pd.DataFrame(ahead, columns=[f"dest_{c}" for c in DESTINATIONS])
        f.insert(0, "hour_utc", grid[:n])
        f.insert(0, "reserve", r)
        f.insert(0, "market", m)
        out.append(f)
    return pd.concat(out, ignore_index=True)


def load_panel(settings=None, *, window: str = "confirmatory", pools: str | list[str] = "lending",
               markets: list[str] | None = None, group: str = "pure", horizon: int = 24,
               outcome: str | None = None, unblind: bool = False, shocks: bool = True, elsewhere: bool = False,
               destinations: bool = False, leave_out: dict[str, str] | None = None, eth_vol: bool = False,
               from_bar: bool = False) -> pd.DataFrame:
    """The analysis panel (the module's head) for `window` (pilot, confirmatory, prospective), the pools of a
    class of D6_pools (`lending`, `low utilisation`) or a list of names (`Core USDC`), optionally only those of
    `markets`, and a group of suppliers (`pure`, `pure_direct`, `pure_no_bots`, ...). `y` is the outflow over
    `horizon` hours, or the column `outcome` of D6_outcomes (`outflow_24h_kept_out`, ...); the lagged outflows
    stay the 24-hour and 7-day outflows before t. Blinded unless `unblind`, which needs gate G2 (the git tag
    `code-g2`). With `shocks=False` it reads no shock at all (no S1, S2 or depeg; nothing to blind): the outcomes
    beside the state alone, as the power simulation's check of the outcomes' noise uses them. `elsewhere` and
    `destinations`: the falsification tests' additions; `leave_out`, `eth_vol` and `from_bar`: the robustness
    checks' (the module's head)."""
    settings = settings or load_settings()
    if unblind and not blinding.may_unblind(settings):
        raise PermissionError(f"unblinding needs gate G2: the repository has no tag `{blinding.UNBLIND_TAG}`")
    if group not in GROUPS:
        raise ValueError(f"no group {group!r}: choose one of {', '.join(GROUPS)}")
    if f"outflow_{horizon}h" not in OUTCOMES:
        raise ValueError(f"no outflow over {horizon} hours: choose one of {', '.join(map(str, HORIZONS))}")
    if outcome is not None and outcome not in OUTCOMES:
        raise ValueError(f"no outcome {outcome!r}: choose one of {', '.join(OUTCOMES[2:])}")
    start, end = data.windows(settings)[window]
    con = data.connect(settings)
    pl = data.pools(con)
    pick = pl[pl["class"] == pools] if isinstance(pools, str) else pl[pl["pool"].isin(pools)]
    if markets:
        pick = pick[pick["market"].isin(markets)]
    if pick.empty:
        raise ValueError(f"no pool matches {pools!r}" + (f" in {markets}" if markets else ""))
    keys = pick[["market", "reserve", "symbol", "pool", "class", "enters_utc",
                 "fewer_than_100_suppliers"]].reset_index(drop=True)
    # the pool's state at each hour's start, and the group's outflows after it (the week before, for the lags)
    state = _read(settings, "derived/D6_state", ["symbol", *STATE], start, end, keys)
    state = state.drop(columns="hours_of_cover").merge(hours_of_cover(settings, start, end, keys),
                                                        on=["market", "reserve", "hour_utc"], how="left")
    have = _columns(settings, "derived/D6_outcomes")
    for c in ((outcome,) if outcome is not None else (f"outflow_{horizon}h",)):
        if c not in have:
            raise ValueError(f"D6_outcomes has no column {c!r}: rebuild it (`ch1runs panel`)")
    if from_bar and "outflow_24h_from_bar" not in have:
        raise ValueError("D6_outcomes has no column 'outflow_24h_from_bar': rebuild it (`ch1runs panel`)")
    outc = _read(settings, "derived/D6_outcomes",
                 [c for c in OUTCOMES if c in have] + (["outflow_24h_from_bar"] if from_bar else []),
                 start - 8 * pd.Timedelta(days=1), end, keys, where=f"t.\"group\" = '{group}'")
    df = state.merge(outc[outc["hour_utc"] >= start], on=["market", "reserve", "hour_utc"], how="left")
    for name, col, lag in (("y_prev24", "outflow_24h", 25), ("y_prev168", "outflow_168h", 169)):
        past = outc[["market", "reserve", "hour_utc", col]].rename(columns={col: name})
        past["hour_utc"] = past["hour_utc"] + lag * HOUR        # the outflow over t-lag+1 .. t-1, seen at t
        df = df.merge(past, on=["market", "reserve", "hour_utc"], how="left")
    # the shocks, moved by the secret number of days until G2
    if shocks:
        sh = _read(settings, "derived/D6_shocks", SHOCKS, start, end, keys)
        if elsewhere:                                               # joined before the blinding moves the shocks
            sh = sh.merge(collateral.collateral_elsewhere(settings, start, end, keys),
                          on=["market", "reserve", "hour_utc"], how="left")
            sh["s1_elsewhere"] = sh["s1_elsewhere"].fillna(0.0)
        if leave_out:                                               # so are the robustness checks' variants
            sh = sh.merge(variants.s1_without(settings, start, end, keys, leave_out).drop(columns="s1_recomputed"),
                          on=["market", "reserve", "hour_utc"], how="left")
        if eth_vol:
            sh = sh.merge(variants.eth_volatility(settings, start, end), on="hour_utc", how="left")
        days = 0 if unblind else blinding.shift_days(settings)
        if days:
            sh = blind_shocks(sh, days, names={(m, r): p for m, r, p in keys[["market", "reserve", "pool"]]
                                               .itertuples(index=False)})
        df = df.merge(sh, on=["market", "reserve", "hour_utc"], how="left")
    # the variables of equation (1)
    df = df.merge(keys[["market", "reserve", "pool", "class", "enters_utc", "fewer_than_100_suppliers"]],
                  on=["market", "reserve"], how="left")
    df["few_suppliers"] = df.pop("fewer_than_100_suppliers").fillna(False).astype(bool)
    df = df.sort_values(["pool", "hour_utc"]).reset_index(drop=True)
    df["y"] = df[outcome or f"outflow_{horizon}h"]
    if from_bar:                                                    # the bar moved with the shocks, the outcome not
        bar = df["adverse_bar"].to_numpy(dtype=float) if shocks else np.full(len(df), np.nan)
        k = np.where(np.nan_to_num(bar, nan=-1.0) >= 0, bar, 0.0).astype(int)
        df["y_from_bar"] = [float(b[i]) if isinstance(b, list | np.ndarray) and len(b) > i else np.nan
                            for b, i in zip(df["outflow_24h_from_bar"], k, strict=True)]
        df = df.drop(columns="outflow_24h_from_bar")
    if shocks:
        shock_terms(df)
        df["stablecoin"] = df.groupby("pool")["own_depeg"].transform(lambda x: x.notna().any())
    else:
        df["u10"] = 10 * df["utilisation"]
    df["log_balance"] = np.log(df["balance"].where(df["balance"] > 0))
    if destinations:
        df = df.merge(_destinations(settings, start, end, keys, group, horizon), on=["market", "reserve", "hour_utc"],
                      how="left")
        known = df[f"outflow_{horizon}h"].notna()                   # the window inside the data, as the outflow's
        for c in DESTINATIONS:
            df[f"dest_{c}"] = (df[f"dest_{c}"] / df["balance"].where(df["balance"] > 0)).where(known)
    df["pool_month"] = df["pool"] + " " + df["hour_utc"].dt.strftime("%Y-%m")
    # exclusions (A6) and flags
    exclusions(df, cap_changes(settings, start, end, keys))
    df["u_above_99"] = df["utilisation"] > 0.99
    df["before_entry"] = df["hour_utc"] < pd.to_datetime(df["enters_utc"], utc=True)
    df.attrs.update({"blinded": (not unblind) if shocks else None, "shocks": shocks, "window": window,
                     "start": start, "end": end, "group": group, "horizon": horizon,
                     "outcome": outcome or f"outflow_{horizon}h", "elsewhere": elsewhere,
                     "destinations": destinations, "leave_out": dict(leave_out or {}), "eth_vol": eth_vol,
                     "from_bar": from_bar,
                     "pools": sorted(df["pool"].unique())})     # those with data in the window
    return df
