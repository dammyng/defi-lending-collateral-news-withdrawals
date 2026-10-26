"""Reading the frozen tables for the notebooks.

Every table is a set of Parquet files in the data folder (`CH1RUNS_DATA_DIR` in `.env`). DuckDB reads them where
they are, so a query over all 36 months takes seconds and nothing is copied. `connect()` opens a DuckDB
connection with one view per table (`VIEWS`, below); `sql(con, query)` runs a query and returns a pandas
DataFrame. Times are in UTC.

The blinding (docs/decisions.md, 25 and 26 October 2026): the shocks (D6_shocks) are not among the views. Read
them on their own with `shocks_alone()`, and never put them beside the outcomes: the only code that does is the
blinded loader (panel.py), which moves them by a secret number of days until gate G2.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from ch1runs.config import load_settings

# view name -> (what the table is, its files in the data folder, the query that shapes it from them: {0}, {1}
# are the files in order; None: every column of the one file, as it is)
VIEWS: dict[str, tuple[str, list[str], str | None]] = {
    "pools": ("the study's pools and their class under the design's frozen rules",
              ["derived/D6_pools.parquet"], None),
    "state": ("each pool's state, its suppliers by group and the hour's flows, hour by hour",
              ["derived/D6_state/market=*/month=*/part-0.parquet"], None),
    "outcomes": ("each group's outflows after each hour, as shares of its balance at the hour's start",
                 ["derived/D6_outcomes/market=*/month=*/part-0.parquet"], None),
    "destinations": ("where each group's withdrawals went within the hour",
                     ["derived/D6_destinations/market=*/month=*/part-0.parquet"], None),
    "bot_links": ("the wallets linked to the named MEV bots", ["derived/D6_bot_links.parquet"], None),
    "episodes": ("the stress episodes: the design's, and those its rule adds", ["derived/D5_episodes.parquet"], None),
    "wallets": ("each wallet's status (pure, levered) and type, in runs of hours",
                ["derived/D3_wallet_status/month=*/part-0.parquet"], None),
    "ledger": ("every change to each wallet's supply and debt (D1), in the protocols' scaled units",
               ["derived/D1_ledger/market=*/month=*/part-0.parquet"], None),
    "labels": ("what each wallet is (R15): a plain account, a Safe, a vault, an exchange..., with a note where known",
               ["raw/R15_wallet_labels/part-0.parquet"],
               "SELECT address, arg_max(type, interval) AS type, arg_max(detail, interval) AS detail FROM {0} "
               "GROUP BY address"),
    "tokens": ("each pool's token and its decimals (the Aave-family reserves and Compound v3's base tokens)",
               ["registry/reserves.parquet", "registry/comet_markets.parquet"],
               "SELECT market, reserve, symbol, decimals FROM {0} UNION ALL "
               "SELECT market, base_token AS reserve, base_symbol AS symbol, base_decimals AS decimals FROM {1}"),
    "reserves": ("the Aave-family markets' reserves and their tokens", ["registry/reserves.parquet"], None),
}
SHOCKS = "derived/D6_shocks/market=*/month=*/part-0.parquet"
MARKETS = {"aave_core": "Core", "aave_prime": "Prime", "sparklend": "Spark", "comet_usdc": "Comet",
           "comet_usdt": "Comet", "comet_weth": "Comet", "comet_usds": "Comet", "comet_wsteth": "Comet"}
MARKET_NAMES = {"aave_core": "Aave Core", "aave_prime": "Aave Prime", "sparklend": "SparkLend",
                "comet_usdc": "Compound v3 USDC", "comet_usdt": "Compound v3 USDT", "comet_weth": "Compound v3 WETH",
                "comet_usds": "Compound v3 USDS", "comet_wsteth": "Compound v3 wstETH"}


def _quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def connect(settings=None) -> duckdb.DuckDBPyConnection:
    """A DuckDB connection with a view for each table in VIEWS whose files are there (times in UTC)."""
    settings = settings or load_settings()
    root = Path(settings.data_dir)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    for name, (_what, files, query) in VIEWS.items():
        if not all(list(root.glob(f)) for f in files):
            continue
        src = [f"read_parquet({_quote(root / f)}, union_by_name = true)" for f in files]
        con.execute(f"CREATE VIEW {name} AS " + (query.format(*src) if query else f"SELECT * FROM {src[0]}"))
    return con


def sql(con: duckdb.DuckDBPyConnection, query: str) -> pd.DataFrame:
    """Run a query and return the result as a pandas DataFrame."""
    return con.execute(query).df()


def views(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """The views this connection has, with the tables they read and what each is."""
    have = set(sql(con, "SELECT view_name FROM duckdb_views() WHERE NOT internal")["view_name"])
    return pd.DataFrame([{"view": n, "table": ", ".join(f.split("/")[1].removesuffix(".parquet") for f in files),
                          "what": w} for n, (w, files, _q) in VIEWS.items() if n in have])


def label(market: str, symbol: str) -> str:
    """A pool's short name: `Core USDC`, `Prime WETH`, `Spark DAI`, `Comet USDC`."""
    return f"{MARKETS.get(market, market)} {symbol}"


def market_name(market: str) -> str:
    """A market's name for titles: `Aave Core`, `SparkLend`, `Compound v3 USDC`."""
    return MARKET_NAMES.get(market, market)


def index_scale(market: str) -> float:
    """The ledger's amounts are scaled: tokens (in the smallest unit) = scaled amount x index / this. Aave's
    indexes are 'rays' (10^27); Compound v3's base supply index has 15 decimals."""
    return 1e15 if market.startswith("comet") else 1e27


def pools(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """The pools with their class (lending, low utilisation, neither, design placebo) and a short name."""
    df = sql(con, "SELECT * FROM pools ORDER BY class, market, symbol")
    df["pool"] = [label(m, s) for m, s in zip(df["market"], df["symbol"], strict=True)]
    return df


def windows(settings=None) -> dict[str, tuple[pd.Timestamp, pd.Timestamp]]:
    """The design's windows (config/study.yaml), as [start, end) in UTC: pilot, confirmatory, prospective."""
    settings = settings or load_settings()
    return {k: (pd.Timestamp(w.start, tz="UTC"), pd.Timestamp(w.end, tz="UTC") + pd.Timedelta(days=1))
            for k, w in settings.windows.items()}


def shocks_alone(settings=None, columns: list[str] | None = None, where: str = "") -> pd.DataFrame:
    """D6_shocks on their own (market, reserve, hour and the columns asked for). Never join the result with the
    outcomes: until G2 only the blinded loader (panel.py) may put them side by side."""
    settings = settings or load_settings()
    cols = ", ".join(["market", "reserve", "hour_utc", *(columns or ["s1", "s2", "favourable"])])
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    q = (f"SELECT {cols} FROM read_parquet({_quote(Path(settings.data_dir) / SHOCKS)}, union_by_name = true)"
         + (f" WHERE {where}" if where else ""))
    return con.execute(q).df()


def data_report(settings=None) -> dict[str, Any] | None:
    """The data report of the freeze (reports/data_report.json), if it has been written."""
    settings = settings or load_settings()
    p = Path(settings.reports_dir) / "data_report.json"
    return json.loads(p.read_text()) if p.is_file() else None
