"""Shock variants for the robustness checks (chunk 11; notebook 04, part 3), computed from D4 and D5 alone and joined
to the shocks before the blinding moves them (`panel.load_panel(..., leave_out=..., eth_vol=True)`): never beside an
outcome, and never set beside the blinded panel's own columns, which would show the shift.

* S1 without an asset (A1's "leave one collateral out"; decided with the author on 28 October 2026: each collateral
  that backs at least 10% of some lending pool's debt on average over the window, one at a time; the pools those of
  the primary sample since 29 October). S1 is recomputed by shocks.py's own code with that asset's share of the
  pool's debt set to 0, so that the debt it backs moves with no price, as debt backed by nothing does. Where S1 is
  defined, so is S1 without any one asset (leaving an asset out can only lower the unpriced share), so the variant
  has no gap of its own.
* ETH's realised volatility (the check the design keeps from its first version; decided on 28 October 2026: in
  place of S1 wherever S1 enters): 100 x the square root of the sum of ETH's squared 5-minute log returns in the
  hour (D5_five_minute, along ETH's path in D5), in per cent, the same for every pool; empty in an hour without any
  5-minute return.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ch1runs.analysis import data

WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
HEAVY = 0.10                        # the collateral left out, one at a time: backing this much of some pool's debt


def _months(start: pd.Timestamp, end: pd.Timestamp) -> list[str]:
    return sorted(set(pd.date_range(start, end - pd.Timedelta(hours=1), freq="h").strftime("%Y-%m")))


def symbols(settings) -> dict[str, str]:
    """Each Aave-family reserve's symbol, by address (the registry; none without it)."""
    try:
        names = data.sql(data.connect(settings), "SELECT DISTINCT reserve, symbol FROM tokens")
    except duckdb.Error:                                # no registry: the addresses stand in
        return {}
    return dict(zip(names["reserve"].str.lower(), names["symbol"], strict=True))


def heavy_collateral(settings, window: str, markets: list[str], floor: float = HEAVY,
                     keep_few: bool = False) -> pd.DataFrame:
    """The collateral that backs at least `floor` of some lending pool's debt on average over the window's days (D4;
    a day on which it backs none of the pool's debt counts as 0), the pools those of the primary sample (100 or
    more non-intermediated suppliers before entry; `keep_few` for all): one row per asset, with its symbol, the
    largest such average and the pool it backs, largest first. No outcome and no shock is read."""
    start, end = data.windows(settings)[window]
    pl = data.pools(data.connect(settings))
    few = pl["fewer_than_100_suppliers"].fillna(False).astype(bool) & (not keep_few)
    keys = pl[(pl["class"] == "lending") & pl["market"].isin(markets) & ~few][["market", "reserve", "pool"]]
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.register("keys", keys)
    path = str(Path(settings.data_dir) / "derived/D4_exposure_daily/market=*/month=*/part-0.parquet").replace("'", "''")
    days = (end - start).days
    t = con.execute(
        f"SELECT k.pool, lower(t.collateral) AS asset, sum(t.share) / {days} AS share "
        f"FROM read_parquet('{path}', union_by_name = true) t JOIN keys k ON t.market = k.market AND "
        f"t.reserve = k.reserve WHERE t.collateral <> '' AND t.day >= DATE '{start.date()}' "
        f"AND t.day < DATE '{end.date()}' GROUP BY 1, 2").df()
    t = t[t["share"] >= floor].sort_values("share", ascending=False)
    top = t.groupby("asset", sort=False).head(1).reset_index(drop=True)
    top["symbol"] = top["asset"].map(symbols(settings)).fillna(top["asset"].str[:10])
    return top[["asset", "symbol", "share", "pool"]].rename(columns={"share": "largest share", "pool": "of"})


def column(symbol: str) -> str:
    """The panel's column for S1 without an asset."""
    return f"s1_without_{symbol}"


def s1_without(settings, start: pd.Timestamp, end: pd.Timestamp, keys: pd.DataFrame, assets: dict[str, str]
               ) -> pd.DataFrame:
    """S1 without each asset of `assets` ({address: symbol}), one row per pool and hour of [start, end), one column
    each (`column(symbol)`); and `s1_recomputed`, S1 with none left out, which must equal D6_shocks' S1 (the check
    that the recomputation is shocks.py's)."""
    from ch1runs import shocks
    from ch1runs.exposure import UNBACKED
    from ch1runs.storage import Store

    store = Store(settings.data_dir)
    months = _months(start, end)
    hours = np.arange(int(start.timestamp()), int(end.timestamp()), 3600, dtype=np.int64)
    prices = shocks.Prices(store, months, hours, [])
    grid = pd.date_range(start, end, freq="h", inclusive="left")
    out = []
    for market, mine in keys.groupby("market"):
        shares = shocks._shares(store, market, months)
        market_days = {d for by_day in shares.values() for d in by_day}
        for reserve in sorted(set(mine["reserve"])):
            by_day = shares.get(reserve, {})
            collateral = sorted({k for d in by_day.values() for k in d if k != UNBACKED})
            base = shocks.pool_shocks(reserve, collateral, by_day, prices, hours, 0, None, market_days)["s1"]
            row = pd.DataFrame({"market": market, "reserve": reserve, "hour_utc": grid, "s1_recomputed": base})
            for asset, symbol in assets.items():
                if asset not in collateral:                 # it backs none of this pool's debt
                    row[column(symbol)] = base
                    continue
                cut = {d: {k: (0.0 if k == asset else v) for k, v in day.items()} for d, day in by_day.items()}
                row[column(symbol)] = shocks.pool_shocks(reserve, collateral, cut, prices, hours, 0, None,
                                                         market_days)["s1"]
            out.append(row)
    return pd.concat(out, ignore_index=True)


def eth_volatility(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """ETH's realised volatility in each hour of [start, end) (the module's head): hour_utc, eth_vol."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    d5 = str(Path(settings.data_dir) / "derived/D5_asset_hour_returns/month=*/part-0.parquet").replace("'", "''")
    d5f = str(Path(settings.data_dir) / "derived/D5_five_minute/month=*/part-0.parquet").replace("'", "''")
    lo, hi = start.isoformat(), end.isoformat()
    t = con.execute(
        f"SELECT p.hour_utc, f.r5 FROM read_parquet('{d5}', union_by_name = true) p "
        f"JOIN read_parquet('{d5f}', union_by_name = true) f ON f.path = p.path AND f.hour_utc = p.hour_utc "
        f"WHERE p.asset = '{WETH}' AND p.hour_utc >= TIMESTAMPTZ '{lo}' AND p.hour_utc < TIMESTAMPTZ '{hi}'").df()
    grid = pd.date_range(start, end, freq="h", inclusive="left")
    vol = pd.Series(np.nan, index=grid)
    if len(t):
        r = np.array([np.asarray(x, dtype=float) if x is not None else np.full(12, np.nan) for x in t["r5"]])
        seen = (~np.isnan(r)).sum(axis=1)
        v = np.where(seen > 0, 100 * np.sqrt(np.nansum(r**2, axis=1)), np.nan)
        vol = pd.Series(v, index=pd.DatetimeIndex(t["hour_utc"])).groupby(level=0).first().reindex(grid)
    return pd.DataFrame({"hour_utc": grid, "eth_vol": vol.to_numpy()})
