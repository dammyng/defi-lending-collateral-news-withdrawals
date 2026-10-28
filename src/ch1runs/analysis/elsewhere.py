"""The falsification placebo of collateral elsewhere (chunk 11; Experimental design v2, "Identification and
falsification": "returns of collateral that does not back the pool's loans"; decided with the author on 27
October 2026, docs/decisions.md): read from D4 and D5 only, never beside an outcome; `panel.load_panel(...,
elsewhere=True)` joins it to the shocks and blinds it with them. Like the shocks read on their own, it is never set
beside the blinded panel's placebo: the two side by side would show the shift.

As written, the design's set is nearly empty: in Aave Core the collateral that backs none of USDC's or USDT's loans
is 0.2% of the market's collateral in the confirmatory window, and nil in the pilot. So the placebo takes the
market's collateral that backs less than 1% of the pool's debt (mainly the liquid restaking tokens for the
stablecoin pools; WBTC and USDe for WETH), as S1 takes the pool's own:

    S1_elsewhere(j, t) = 100 x max(0, -sum_k v_jk,d x dlog(P_k,t / P_j,t))

over the collateral k of pool j's market that backs less than 1% of j's debt on day d (D4's share; j's own asset
left out), weighted by what each backs in the market's other pools that day (v sums to one), with D5's market
returns. As for S1, assets without a market return count as unmoved up to 5% of the weight. Where the placebo is
not defined (no such collateral, no return for the pool's asset, too much unpriced), it is 0, so that it has no
gap of its own: a gap moved by the blinding would show the number (27 October 2026).
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

SHARE_BELOW = 0.01                  # the collateral backing less than this part of the pool's debt
UNPRICED_LIMIT = 0.05               # as S1 (shocks.py)
HOUR = pd.Timedelta(hours=1)


def _parquet(settings, table: str, partitions: str) -> str:
    return str(Path(settings.data_dir) / table / partitions / "part-0.parquet").replace("'", "''")


def baskets(settings, start: pd.Timestamp, end: pd.Timestamp, keys: pd.DataFrame) -> pd.DataFrame:
    """Each pool's basket by day: the collateral of its market backing less than 1% of its debt, and its weight (what
    it backs in the market's other pools, as a share of the basket). One row per pool, day and asset; with
    `basket_share`, the basket's share of all the collateral the market's other pools are backed by."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    markets = sorted(set(keys["market"]))
    path = _parquet(settings, "derived/D4_exposure_daily", "market=*/month=*")
    d4 = con.execute(
        f"SELECT market, reserve, collateral, day, backed_usd, share FROM read_parquet('{path}', union_by_name = true) "
        f"WHERE day >= DATE '{start.date()}' AND day < DATE '{end.date()}' AND collateral <> '' "
        f"AND market IN ({', '.join(repr(m) for m in markets)})").df()
    out = []
    if d4.empty:
        return pd.DataFrame(columns=["market", "reserve", "day", "asset", "weight", "basket_share"])
    total = d4.groupby(["market", "day", "collateral"], as_index=False)["backed_usd"].sum()
    for (m, r), _ in keys.groupby(["market", "reserve"]):
        mine = d4[(d4["market"] == m) & (d4["reserve"] == r)][["day", "collateral", "backed_usd", "share"]]
        t = total[total["market"] == m].merge(mine, on=["day", "collateral"], how="left", suffixes=("", "_own"))
        t["other"] = t["backed_usd"] - t["backed_usd_own"].fillna(0.0)          # what the other pools are backed by
        t = t[t["collateral"] != r]
        everything = t.groupby("day")["other"].transform("sum")
        b = t[(t["share"].fillna(0.0) < SHARE_BELOW) & (t["other"] > 0)].copy()
        if b.empty:
            continue
        b["weight"] = b["other"] / b.groupby("day")["other"].transform("sum")
        b["basket_share"] = b.groupby("day")["other"].transform("sum") / everything.loc[b.index]
        b["market"], b["reserve"] = m, r
        out.append(b.rename(columns={"collateral": "asset"})[["market", "reserve", "day", "asset", "weight",
                                                              "basket_share"]])
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(
        columns=["market", "reserve", "day", "asset", "weight", "basket_share"])


def _returns(settings, start: pd.Timestamp, end: pd.Timestamp, assets: list[str]) -> pd.DataFrame:
    """D5's market log returns, hour by asset (columns), over [start, end)."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    path = _parquet(settings, "derived/D5_asset_hour_returns", "month=*")
    con.register("wanted", pd.DataFrame({"asset": assets}))
    r = con.execute(
        f"SELECT t.asset, t.hour_utc, t.log_return FROM read_parquet('{path}', union_by_name = true) t "
        f"JOIN wanted w ON t.asset = w.asset WHERE t.hour_utc >= TIMESTAMPTZ '{start.isoformat()}' "
        f"AND t.hour_utc < TIMESTAMPTZ '{end.isoformat()}'").df()
    grid = pd.date_range(start, end, freq="h", inclusive="left")
    return r.pivot_table(index="hour_utc", columns="asset", values="log_return").reindex(index=grid, columns=assets)


def collateral_elsewhere(settings, start: pd.Timestamp, end: pd.Timestamp, keys: pd.DataFrame) -> pd.DataFrame:
    """The placebo (the module's head), one row per pool and hour of [start, end): `s1_elsewhere`, in per cent, 0
    where it is not defined."""
    b = baskets(settings, start, end, keys)
    grid = pd.date_range(start, end, freq="h", inclusive="left")
    rows = []
    assets = sorted(set(b["asset"]) | set(keys["reserve"])) if not b.empty else sorted(set(keys["reserve"]))
    R = _returns(settings, start, end, assets)
    day_of = grid.normalize().date
    for (m, r), _ in keys.groupby(["market", "reserve"]):
        x = np.full(len(grid), np.nan)
        own = R[r].to_numpy() if r in R else np.full(len(grid), np.nan)
        mine = b[(b["market"] == m) & (b["reserve"] == r)]
        for day, w in mine.groupby("day"):
            hours = np.flatnonzero(day_of == pd.Timestamp(day).date())
            if not len(hours):
                continue
            Rk = R.loc[grid[hours], w["asset"].to_numpy()].to_numpy()
            weight = w["weight"].to_numpy()
            priced = ~np.isnan(Rk)
            rel = np.where(priced, Rk - own[hours, None], 0.0)
            unpriced = (weight * ~priced).sum(axis=1)
            move = rel @ weight
            x[hours] = np.where(np.isnan(own[hours]) | (unpriced > UNPRICED_LIMIT), np.nan, move)
        rows.append(pd.DataFrame({"market": m, "reserve": r, "hour_utc": grid,
                                  "s1_elsewhere": np.nan_to_num(100 * np.maximum(0.0, -x), nan=0.0)}))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(
        columns=["market", "reserve", "hour_utc", "s1_elsewhere"])
