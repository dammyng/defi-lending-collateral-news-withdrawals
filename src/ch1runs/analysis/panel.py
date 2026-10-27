"""The blinded analysis panel (chunk 11): one row per pool and hour of an analysis window, with the pool's state at
the hour's start (D6_state), what a group of suppliers withdrew after it (D6_outcomes) and the hour's shocks
(D6_shocks), the shocks moved by the secret number of days until gate G2 (blinding.py). It is the only code that
puts the outcomes and the shocks side by side.

The variables of equation (1) (Experimental design v2, "Estimating equations"), as columns:

* `y`: the group's outflow over hours t+1 to t+h (h = 24 unless asked otherwise), a share of its balance at t; or
  another of D6_outcomes' columns (`outcome=`), such as the robustness outcome `outflow_24h_kept_out` (decided on
  26 October 2026, (b): the 24-hour outflow without what each wallet puts back into the pool within 24 hours);
* `s` (S1, per cent) and `u10` (utilisation at t in units of 10 percentage points), and `s_u` = s x u10;
* the loss terms `s2` and `s2_u`;
* the controls: `s_prev24` (S1 summed over the 24 hours before) and `s_prev24_u`; the group's own outflow over
  the 24 hours and the 7 days before t (`y_prev24`, `y_prev168`); `log_balance`; in stablecoin pools the own
  asset's depeg (`own_depeg`) and net issuance (`net_issuance_24h`);
* the fixed effects' keys: `hour_utc` (all pools together) and `pool_month`.

Exclusions and flags: `excluded` marks the hours from the start of a freeze, pause or governance action to 24 hours
after it ends (assumption A6); `u_above_99` (A5) and `before_entry` (the hours before the pool enters the sample,
D6_pools) are flags for the analysis to use, not drops.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ch1runs.analysis import blinding, data
from ch1runs.config import load_settings

STATE = ["utilisation", "spare_cash", "supply", "borrows", "price_usd", "supply_usd", "kink", "slope2",
         "rate_regime", "supply_rate", "rate_gap", "uncovered_loss_share", "net_issuance_24h", "pure_top10",
         "coverage_shortfall", "hours_of_cover", "intermediated_share", "withdrawn", "deposited", "du_borrow",
         "du_supply", "frozen_any", "paused_any", "governance_action"]
OUTCOMES = ["balance", "count", "outflow_1h", "outflow_6h", "outflow_24h", "outflow_72h", "outflow_168h",
            "outflow_24h_uncapped", "outflow_24h_kept_out", "exit_share_24h", "net_flow_24h",
            "outflow_over_spare_24h", "exits_by_borrowing_24h"]
SHOCKS = ["s1", "favourable", "s1_oracle", "s1_w7", "s1_fill", "s2", "s2_liq", "s2_underwater", "s2_oracle",
          "s2_fill", "zone_share", "liq_share", "s1_prev24", "vol24", "own_depeg", "unpriced_share", "adverse_bar",
          "adverse_bar_move", "timed_share"]
GROUPS = ("pure", "pure_strict", "pure_direct", "pure_no_bots", "levered", "sky", "treasury")
HOUR = pd.Timedelta(hours=1)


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


def shift_circular(hours: pd.Series, start: pd.Timestamp, end: pd.Timestamp, days: int) -> pd.Series:
    """Each hour moved forward by `days` days within [start, end), the end wrapping round to the start."""
    offset = (pd.to_datetime(hours, utc=True) - start) + pd.Timedelta(days=days)
    return start + offset % (end - start)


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


def within_24h_after(flag: pd.Series, hours: pd.Series, pools: pd.Series) -> pd.Series:
    """True from each flagged hour to 24 hours after it, pool by pool (the hours t-24 to t)."""
    out = np.zeros(len(flag), dtype=bool)
    for _pool, idx in flag.groupby(pools.to_numpy()).indices.items():
        s = pd.Series(flag.to_numpy(dtype=float)[idx], index=pd.DatetimeIndex(hours.to_numpy()[idx]))
        out[idx] = s.rolling("25h", min_periods=1).max().to_numpy() > 0
    return pd.Series(out, index=flag.index)


def load_panel(settings=None, *, window: str = "confirmatory", pools: str | list[str] = "lending",
               markets: list[str] | None = None, group: str = "pure", horizon: int = 24,
               outcome: str | None = None, unblind: bool = False, shocks: bool = True) -> pd.DataFrame:
    """The analysis panel (the module's head) for `window` (pilot, confirmatory, prospective), the pools of a
    class of D6_pools (`lending`, `low utilisation`) or a list of names (`Core USDC`), optionally only those of
    `markets`, and a group of suppliers (`pure`, `pure_direct`, `pure_no_bots`, ...). `y` is the outflow over
    `horizon` hours, or the column `outcome` of D6_outcomes (`outflow_24h_kept_out`, ...); the lagged outflows
    stay the 24-hour and 7-day outflows before t. Blinded unless `unblind`, which needs gate G2 (the git tag
    `code-g2`). With `shocks=False` it reads no shock at all (no S1, S2 or depeg; nothing to blind): the outcomes
    beside the state alone, as the power simulation's check of the outcomes' noise uses them."""
    settings = settings or load_settings()
    if unblind and not blinding.may_unblind(settings):
        raise PermissionError(f"unblinding needs gate G2: the repository has no tag `{blinding.UNBLIND_TAG}`")
    if group not in GROUPS:
        raise ValueError(f"no group {group!r}: choose one of {', '.join(GROUPS)}")
    if f"outflow_{horizon}h" not in OUTCOMES:
        raise ValueError(f"no outflow over {horizon} hours: choose one of 1, 6, 24, 72, 168")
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
    keys = pick[["market", "reserve", "symbol", "pool", "class", "enters_utc"]].reset_index(drop=True)
    # the pool's state at each hour's start, and the group's outflows after it (the week before, for the lags)
    state = _read(settings, "derived/D6_state", ["symbol", *STATE], start, end, keys)
    have = _columns(settings, "derived/D6_outcomes")
    if outcome is not None and outcome not in have:
        raise ValueError(f"D6_outcomes has no column {outcome!r}: rebuild it (`ch1runs panel`)")
    outc = _read(settings, "derived/D6_outcomes", [c for c in OUTCOMES if c in have], start - 8 * pd.Timedelta(days=1),
                 end, keys, where=f"t.\"group\" = '{group}'")
    df = state.merge(outc[outc["hour_utc"] >= start], on=["market", "reserve", "hour_utc"], how="left")
    for name, col, lag in (("y_prev24", "outflow_24h", 25), ("y_prev168", "outflow_168h", 169)):
        past = outc[["market", "reserve", "hour_utc", col]].rename(columns={col: name})
        past["hour_utc"] = past["hour_utc"] + lag * HOUR        # the outflow over t-lag+1 .. t-1, seen at t
        df = df.merge(past, on=["market", "reserve", "hour_utc"], how="left")
    # the shocks, moved by the secret number of days until G2
    if shocks:
        sh = _read(settings, "derived/D6_shocks", SHOCKS, start, end, keys)
        days = 0 if unblind else blinding.shift_days(settings)
        if days:
            sh["hour_utc"] = shift_circular(sh["hour_utc"], start, end, days)
        df = df.merge(sh, on=["market", "reserve", "hour_utc"], how="left")
    # the variables of equation (1)
    df = df.merge(keys[["market", "reserve", "pool", "class", "enters_utc"]], on=["market", "reserve"], how="left")
    df = df.sort_values(["pool", "hour_utc"]).reset_index(drop=True)
    df["y"] = df[outcome or f"outflow_{horizon}h"]
    if shocks:
        shock_terms(df)
        df["stablecoin"] = df.groupby("pool")["own_depeg"].transform(lambda x: x.notna().any())
    else:
        df["u10"] = 10 * df["utilisation"]
    df["log_balance"] = np.log(df["balance"].where(df["balance"] > 0))
    df["pool_month"] = df["pool"] + " " + df["hour_utc"].dt.strftime("%Y-%m")
    # exclusions (A6) and flags
    acted = (df["frozen_any"].fillna(False).astype(bool) | df["paused_any"].fillna(False).astype(bool)
             | df["governance_action"].fillna(False).astype(bool))
    df["excluded"] = within_24h_after(acted, df["hour_utc"], df["pool"])
    df["u_above_99"] = df["utilisation"] > 0.99
    df["before_entry"] = df["hour_utc"] < pd.to_datetime(df["enters_utc"], utc=True)
    df.attrs.update({"blinded": (not unblind) if shocks else None, "shocks": shocks, "window": window,
                     "start": start, "end": end, "group": group, "horizon": horizon,
                     "outcome": outcome or f"outflow_{horizon}h",
                     "pools": sorted(df["pool"].unique())})     # those with data in the window
    return df
