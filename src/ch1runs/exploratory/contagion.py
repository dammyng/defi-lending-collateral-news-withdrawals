"""Exploratory, H5 (Experimental design v2: "Hypotheses", H5, and "Estimating equations", (6)): contagion through
borrowing. A full pool imposes a cost on its suppliers, who cannot withdraw; one with no debt can still leave by
borrowing another asset against the stuck deposit, which moves the squeeze to the borrowed asset's pool. The design:
"For each hour a pool sits at 99% utilisation or above, borrowing by its stranded suppliers who had no debt before
is traced into the borrowed asset's pool. Reported: the share of that pool's rise in utilisation due to such
borrowing, and its pure suppliers' outflow against matched hours. No test." Signs and sizes, no test.

Definitions:

* a *full hour* of pool p: an hour at whose start p's utilisation is 99% or more (D6_state); p is one of the
  Aave-family lending pools (D6_pools' class `lending` in Aave Core, Aave Prime and SparkLend: a Compound v3 base
  supplier cannot borrow against its supply); a *spell* is a run of consecutive full hours;
* p's *stranded suppliers* in a full hour: the wallets holding $1 or more of p's aTokens at the hour's start (D1's
  balance after their last transaction before it, at that transaction's index) and pure then (D3: no debt of $1 or
  more in the 24 hours before);
* their *borrowing*: D1's borrow rows (variable and stable debt) of those wallets in the hour, in another reserve q
  of the same market; a wallet stranded in several full pools at once has its borrowing shared between them by its
  dollar balances in them;
* for each full pool p and borrowed pool q: the stranded borrowing's share of all of q's borrowing in p's full hours
  (D6_state's `borrowed`), and of the rise in q's utilisation over those hours: the stranded borrowing over q's
  supply, hour by hour, against the sum of D6_state's `du_borrow` and `du_supply` over the same hours (the share
  where that sum is above zero). Pooled over every full hour, each borrowed pool-hour counted once: the stranded
  borrowing's share of the borrowed pools' borrowing, and of the dollars of borrowing their rise in utilisation
  amounts to (the rise times their supply in dollars);
* for each pool q into which p's stranded suppliers borrowed: q's pure suppliers' outflow (D6_outcomes'
  `outflow_24h`) in p's full hours against matched hours of q: the same pool, utilisation within 2 percentage points,
  the same hour of the week, q itself below 99%, no lending pool of the market full in that hour or the 24 before,
  and no named episode (R18's incidents) within seven days; the difference with the matched hours' mean, averaged over
  p's full hours with at least one match.

Beside them, two descriptions:

* the *routes* by which the stranded suppliers of a spell's first hour leave, in the spell and the 24 hours after it:
  withdrawals from p (each transaction's net in p), aTokens transferred out of p (a sale or move of the claim, D1's
  transfer rows) and borrowing in the market's other pools, in dollars and as shares of their balance at the start;
* the *order of exits* in the named episodes (R18's incidents in the window; the design's D9, computed here rather
  than stored): over the 24 hours from each episode's start, in the lending pools of its markets (every lending pool
  when it names none), the pure suppliers' withdrawals by their size at the start (the 10 largest, the next 90 and
  the rest) and by their type (D3's, grouped), with each class's balance, its withdrawals in the first hour, six
  hours and day, and the minutes until it had made half of its day's withdrawals (a block's time taken as its hour's
  first block's time plus 12 seconds a block, R01).

Readings, written before the run (`reading`):

* borrowing *carries the squeeze* if, pooled, the stranded borrowing is 10% or more of the borrowed pools' borrowing
  and 25% or more of the dollars their rise in utilisation amounts to; it is *some* if it is 5% or more of either;
  otherwise *little*;
* the borrowed pools' suppliers *leave more* if their pure outflow in the full hours exceeds the matched hours' on
  average (pooled over every full hour and borrowed pool with a match) and in a majority of the pairs (p, q) with
  matches; otherwise *not seen*;
* contagion through borrowing is *seen* if borrowing carries the squeeze, or some, and the borrowed pools' suppliers
  leave more; there is *a borrowing route only* if the first holds without the second; otherwise it is *not seen*;
* in an episode's pool, exits are *led by the largest* if the 10 largest made half of their day's withdrawals at
  least 60 minutes before the rest did, *led by the rest* if 60 minutes or more after, and are *together* otherwise
  (*not comparable* when either class withdrew nothing).
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ch1runs.analysis import data
from ch1runs.exploratory import hoarding as H
from ch1runs.secondary import common

AAVE = ("aave_core", "aave_prime", "sparklend")
FULL = 0.99
MATCH_PP = 0.02
QUIET = 24                                  # hours with no full lending pool in the market before a matched hour
EPISODE_DAYS = 7                            # no named episode within this many days of a matched hour
DUST_USD = 1.0
TOP = (10, 100)                             # the 10 largest, the next 90, the rest
CARRY_BORROWING, CARRY_RISE, SOME = 0.10, 0.25, 0.05
LEAD_MINUTES = 60
MIN_SPELL = 6                               # the routes out are read for spells of six full hours or more
SECONDS_A_BLOCK = 12
HOUR = pd.Timedelta(hours=1)
DAY = pd.Timedelta(days=1)
SMART = ("safe", "erc4337_account", "eip7702_delegated", "proxy_wallet")
POOLS = "derived/D6_pools.parquet"
STATE = "derived/D6_state"
OUTCOMES = "derived/D6_outcomes"
LEDGER = "derived/D1_ledger"
D2_STATE = "derived/D2_state"
D3 = "derived/D3_wallet_status"
R01 = "raw/R01_hour_blocks"
R05 = "raw/R05_lending_hourly_state"
R07 = "raw/R07_comet_hourly_state"
INCIDENTS = "raw/R18_incidents/part-0.parquet"
CLASSES = ["the 10 largest", "the next 90", "the rest"]
NAN = float("nan")


# ---------------------------------------------------------------------------------------------- reading


def _query(settings, table: str, levels: tuple, select: str, where: str = "", frames: dict | None = None,
           columns=()) -> pd.DataFrame:
    """`select` from a Hive-partitioned table, with `frames` registered by name for `where` (empty, with `columns`,
    when the table has no file)."""
    root = Path(settings.data_dir) / table
    pattern = "/".join([*(f"{lv}=*" for lv in levels), "part-0.parquet"])
    if not any(root.glob(pattern)):
        return pd.DataFrame(columns=list(columns))
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    for name, frame in (frames or {}).items():
        con.register(name, frame)
    path = str(root / pattern).replace("'", "''")
    return con.execute(f"SELECT {select} FROM read_parquet('{path}', union_by_name = true) t"
                       + (f" WHERE {where}" if where else "")).df()


def _between(start: pd.Timestamp, end: pd.Timestamp, column: str = "t.hour_utc", months: bool = False) -> str:
    """A condition on `column` in [start, end); `months` adds one on the partitions' month, so that DuckDB reads
    only those files."""
    cond = f"{column} >= TIMESTAMPTZ '{start.isoformat()}' AND {column} < TIMESTAMPTZ '{end.isoformat()}'"
    if months:
        ms = pd.period_range(start.strftime("%Y-%m"), (end - pd.Timedelta(seconds=1)).strftime("%Y-%m"), freq="M")
        cond += " AND t.month IN (" + ", ".join(f"'{m}'" for m in ms.strftime("%Y-%m")) + ")"
    return cond


def lending_pools(settings) -> pd.DataFrame:
    p = pd.read_parquet(Path(settings.data_dir) / POOLS, columns=["market", "reserve", "symbol", "class"])
    p["reserve"] = p["reserve"].str.lower()
    return p


def pool_hours(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """D6_state for every pool over [start, end): utilisation, supply, borrowing, the change in utilisation from
    borrowing and from supply, and the oracle price."""
    cols = ["market", "reserve", "symbol", "hour_utc", "utilisation", "supply", "borrowed", "du_borrow", "du_supply",
            "price_usd"]
    d = _query(settings, STATE, ("market", "month"), "t.market, lower(t.reserve) AS reserve, t.symbol, t.hour_utc, "
               "t.utilisation, t.supply, t.borrowed, t.du_borrow, t.du_supply, t.price_usd", _between(start, end),
               columns=cols)
    d["hour_utc"] = H._utc(d["hour_utc"])
    for c in cols[4:]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.drop_duplicates(["market", "reserve", "hour_utc"]).reset_index(drop=True)


def pure_outflow(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    d = _query(settings, OUTCOMES, ("market", "month"), "t.market, lower(t.reserve) AS reserve, t.hour_utc, "
               "t.outflow_24h", _between(start, end) + " AND t.\"group\" = 'pure'",
               columns=["market", "reserve", "hour_utc", "outflow_24h"])
    d["hour_utc"] = H._utc(d["hour_utc"])
    return d.drop_duplicates(["market", "reserve", "hour_utc"])


def incidents(settings, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    path = Path(settings.data_dir) / INCIDENTS
    if not path.is_file():
        return pd.DataFrame(columns=["key", "title", "start_utc", "markets"])
    d = pd.read_parquet(path, columns=["key", "title", "start_utc", "markets"])
    d["start_utc"] = H._utc(d["start_utc"])
    d["markets"] = d["markets"].apply(lambda m: list(m) if m is not None else [])
    return d[(d["start_utc"] >= start) & (d["start_utc"] < end)].sort_values("start_utc").reset_index(drop=True)


def ledger_rows(settings, where: str, frames: dict | None = None) -> pd.DataFrame:
    """D1's rows matching `where`, with the change's amount and the balance after the transaction in whole tokens:
    aTokens and variable debt scaled x index / 10^27, Compound v3 / 10^15, stable debt as its principal."""
    cols = ["market", "reserve", "token_type", "owner", "channel", "block_number", "transaction_index", "log_index",
            "part", "hour_utc", "transaction_hash", "sc", "idx", "bal"]
    d = _query(settings, LEDGER, ("market", "month"),
               "t.market, lower(t.reserve) AS reserve, t.token_type, lower(t.owner) AS owner, t.channel, "
               "t.block_number, t.transaction_index, t.log_index, t.part, t.hour_utc, t.transaction_hash, "
               "CAST(t.scaled_change AS DOUBLE) AS sc, CAST(t.\"index\" AS DOUBLE) AS idx, "
               "CAST(t.balance_after_tx AS DOUBLE) AS bal", where, frames, columns=cols)
    dec = 10.0 ** d["reserve"].map(H.reserve_decimals(settings)).astype(float).to_numpy()
    unit = np.where(d["market"].astype(str).str.startswith("comet"), 1e15, 1e27)
    scale = np.where(d["token_type"] == "sdebt", 1.0, d["idx"].astype(float).to_numpy() / unit)
    d["amount"] = d["sc"].astype(float).abs().to_numpy() * scale / dec
    d["balance"] = d["bal"].astype(float).to_numpy() * scale / dec
    d["sign"] = np.sign(d["sc"].astype(float).to_numpy())
    d["hour_utc"] = H._utc(d["hour_utc"])
    return d.drop(columns=["sc", "idx", "bal"]).reset_index(drop=True)


def status_at(settings, pairs: pd.DataFrame) -> pd.DataFrame:
    """D3's status of each (owner, at) in `pairs`: `pure` and `wallet_type` at the hour `at` (False and None where
    the wallet has no D3 row then: no position in the eight markets)."""
    out = pairs[["owner", "at"]].copy()
    out["pure"], out["wallet_type"] = False, None
    if pairs.empty:
        return out
    months = sorted({t.strftime("%Y-%m") for t in pairs["at"]})
    owners = pd.DataFrame({"owner": pd.Series(sorted(set(pairs["owner"])), dtype=object)})
    month_list = ", ".join(f"'{m}'" for m in months)
    d = _query(settings, D3, ("month",), "lower(t.wallet) AS owner, t.from_utc, t.to_utc, t.pure, t.wallet_type",
               f"lower(t.wallet) IN (SELECT owner FROM owners) AND t.month IN ({month_list})", {"owners": owners},
               columns=["owner", "from_utc", "to_utc", "pure", "wallet_type"])
    if d.empty:
        return out
    d["from_utc"], d["to_utc"] = H._utc(d["from_utc"]), H._utc(d["to_utc"])
    # one string type on both sides: under pandas 3 an empty frame's strings come back as objects
    d["owner"] = d["owner"].astype(str)
    left = out.drop(columns=["pure", "wallet_type"]).assign(
        _row=np.arange(len(out)), owner=out["owner"].astype(str), at=H._utc(out["at"])).sort_values("at")
    m = pd.merge_asof(left, d.sort_values("from_utc"), left_on="at", right_on="from_utc", by="owner",
                      direction="backward").sort_values("_row")
    ok = (m["to_utc"] > m["at"]).fillna(False).to_numpy()
    out["pure"] = m["pure"].where(ok, False).fillna(False).astype(bool).to_numpy()
    out["wallet_type"] = m["wallet_type"].where(ok).to_numpy()
    return out


def type_group(t) -> str:
    if t is None or (isinstance(t, float) and np.isnan(t)):
        return "unknown"
    return "plain" if t == "plain" else "smart wallet" if t in SMART else "vault" if t == "vault" else "other contract"


# ---------------------------------------------------------------------------------------------- full pools


def full_hours(st: pd.DataFrame, pools: pd.DataFrame) -> pd.DataFrame:
    lend = pools[(pools["class"] == "lending") & pools["market"].isin(AAVE)][["market", "reserve"]]
    f = st.merge(lend, on=["market", "reserve"])
    f = f[f["utilisation"] >= FULL]
    return f[["market", "reserve", "symbol", "hour_utc", "utilisation"]].sort_values(
        ["market", "reserve", "hour_utc"]).reset_index(drop=True)


def spells(full: pd.DataFrame) -> pd.DataFrame:
    """The runs of consecutive full hours, pool by pool: first and last hour, hours and peak utilisation."""
    if full.empty:
        return pd.DataFrame(columns=["market", "reserve", "symbol", "start", "last", "hours", "peak"])
    f = full.sort_values(["market", "reserve", "hour_utc"]).copy()
    same = (f["market"] == f["market"].shift()) & (f["reserve"] == f["reserve"].shift())
    f["spell"] = (~(same & (f["hour_utc"].diff() == HOUR))).cumsum()
    s = f.groupby("spell").agg(market=("market", "first"), reserve=("reserve", "first"), symbol=("symbol", "first"),
                               start=("hour_utc", "min"), last=("hour_utc", "max"), hours=("hour_utc", "size"),
                               peak=("utilisation", "max"))
    return s.reset_index(drop=True)


def stranded_borrowing(settings, full: pd.DataFrame, st: pd.DataFrame) -> pd.DataFrame:
    """One row per borrow by a stranded supplier and full pool it was stranded in: the market, the full pool p, the
    borrowed reserve q, the hour, the owner, and its share of the amount in q's tokens and in dollars."""
    cols = ["market", "p", "q", "hour_utc", "owner", "tokens", "usd"]
    if full.empty:
        return pd.DataFrame(columns=cols)
    hours = full[["market", "hour_utc"]].drop_duplicates()
    months = ", ".join(f"'{m}'" for m in sorted({t.strftime("%Y-%m") for t in hours["hour_utc"]}))
    b = ledger_rows(settings, "t.channel = 'borrow' AND t.token_type IN ('vdebt', 'sdebt') AND t.month IN ("
                    + months + ") AND EXISTS (SELECT 1 FROM hours h WHERE h.market = t.market AND "
                    "h.hour_utc = t.hour_utc)", {"hours": hours})
    if b.empty:
        return pd.DataFrame(columns=cols)
    grid = b[["owner", "market", "hour_utc"]].drop_duplicates().merge(
        full[["market", "hour_utc", "reserve"]], on=["market", "hour_utc"])
    held = ledger_rows(settings, "t.token_type = 'atoken' AND lower(t.owner) IN (SELECT owner FROM owners)",
                       {"owners": pd.DataFrame({"owner": pd.Series(sorted(set(b["owner"])), dtype=object)})})
    for frame in (grid, held):
        for c in ("owner", "market", "reserve"):
            frame[c] = frame[c].astype(str)
    grid["balance"] = H.positions(held, grid.assign(at=grid["hour_utc"]))
    price = st[["market", "reserve", "hour_utc", "price_usd"]]
    grid = grid.merge(price, on=["market", "reserve", "hour_utc"], how="left")
    grid["usd"] = grid["balance"] * grid["price_usd"]
    status = status_at(settings, grid[["owner", "hour_utc"]].drop_duplicates().rename(columns={"hour_utc": "at"}))
    grid = grid.merge(status.rename(columns={"at": "hour_utc"}), on=["owner", "hour_utc"], how="left")
    grid = grid[(grid["usd"] >= DUST_USD) & grid["pure"].fillna(False).astype(bool)]
    grid["weight"] = grid["usd"] / grid.groupby(["owner", "market", "hour_utc"])["usd"].transform("sum")
    out = b.merge(grid[["owner", "market", "hour_utc", "reserve", "weight"]].rename(columns={"reserve": "p"}),
                  on=["owner", "market", "hour_utc"])
    out = out[out["reserve"] != out["p"]].rename(columns={"reserve": "q"})
    out["tokens"] = out["amount"] * out["weight"]
    out = out.merge(price.rename(columns={"reserve": "q"}), on=["market", "q", "hour_utc"], how="left")
    out["usd"] = out["tokens"] * out["price_usd"]
    return out[cols].reset_index(drop=True)


def into_pools(sb: pd.DataFrame, st: pd.DataFrame, full: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """By full pool p and borrowed pool q (over p's full hours): the stranded borrowing ($m), all of q's borrowing
    ($m) and the share, the rise in q's utilisation from the stranded borrowing and q's whole rise (percentage
    points) and that share; and the pooled shares, each borrowed pool-hour counted once."""
    rows = []
    stq = st.assign(du=st["du_borrow"].fillna(0) + st["du_supply"].fillna(0))
    s = sb.groupby(["market", "p", "q", "hour_utc"], as_index=False)["tokens"].sum()
    frames = []
    for (m, p), fh in full.groupby(["market", "reserve"]):
        q = stq[(stq["market"] == m) & (stq["reserve"] != p) & stq["hour_utc"].isin(set(fh["hour_utc"]))]
        q = q.rename(columns={"reserve": "q"}).merge(s[(s["market"] == m) & (s["p"] == p)].drop(columns="p"),
                                                     on=["market", "q", "hour_utc"], how="left")
        q["tokens"] = q["tokens"].fillna(0.0)
        q["p"] = p
        frames.append(q)
    if not frames:
        return pd.DataFrame(), {}
    x = pd.concat(frames, ignore_index=True)
    x["stranded_usd"] = x["tokens"] * x["price_usd"]
    x["borrowed_usd"] = x["borrowed"] * x["price_usd"]
    x["du_stranded"] = (x["tokens"] / x["supply"]).where(x["supply"] > 0)
    symbols = st.drop_duplicates(["market", "reserve"]).set_index(["market", "reserve"])["symbol"]
    for (m, p, q), g in x.groupby(["market", "p", "q"]):
        if g["stranded_usd"].sum() <= 0 and g["borrowed_usd"].sum() <= 0:
            continue
        du_q, du_s = float(g["du"].sum()), float(g["du_stranded"].sum())
        rows.append({"market": m, "full pool": symbols.get((m, p), p), "borrowed pool": symbols.get((m, q), q),
                     "hours": len(g), "stranded borrowing ($m)": g["stranded_usd"].sum() / 1e6,
                     "all borrowing ($m)": g["borrowed_usd"].sum() / 1e6,
                     "share of the borrowing": g["stranded_usd"].sum() / g["borrowed_usd"].sum()
                     if g["borrowed_usd"].sum() > 0 else NAN,
                     "rise in U from it (pp)": 100 * du_s, "rise in U (pp)": 100 * du_q,
                     "share of the rise": du_s / du_q if du_q > 0 else NAN})
    table = pd.DataFrame(rows)
    if not table.empty:
        table = table.sort_values("stranded borrowing ($m)", ascending=False).reset_index(drop=True)
    once = x.groupby(["market", "q", "hour_utc"]).agg(stranded=("stranded_usd", "sum"), borrowed=("borrowed_usd",
                                                                                                   "first"),
                                                      du=("du", "first"), supply=("supply", "first"),
                                                      price=("price_usd", "first"))
    lent = once["supply"] > 0
    rise = float((once["du"] * once["supply"] * once["price"])[lent].sum())
    pooled = {"stranded borrowing ($m)": once["stranded"].sum() / 1e6,
              "the borrowed pools' borrowing ($m)": once["borrowed"].sum() / 1e6,
              "share of the borrowing": once["stranded"].sum() / once["borrowed"].sum()
              if once["borrowed"].sum() > 0 else NAN,
              "the rise in their utilisation, in dollars of borrowing ($m)": rise / 1e6,
              "share of the rise": once.loc[lent, "stranded"].sum() / rise if rise > 0 else NAN}
    return table, pooled


def matched_outflow(st: pd.DataFrame, out: pd.DataFrame, full: pd.DataFrame, episodes: pd.DataFrame,
                    sb: pd.DataFrame) -> tuple:
    """The borrowed pools' pure outflow in the full pools' hours against matched hours (the module's head): one row
    per pair (p, q) of a full pool and a pool its stranded suppliers borrowed from (`sb`), with its hours matched,
    mean outflow, mean of the matched hours and their difference; and the pooled difference and the number of pairs
    above zero."""
    borrowed = sb[sb["tokens"] > 0].groupby(["market", "p"])["q"].agg(lambda q: set(q)).to_dict()
    x = st[["market", "reserve", "symbol", "hour_utc", "utilisation"]].merge(out, on=["market", "reserve",
                                                                                     "hour_utc"], how="left")
    busy = set()
    for m, t in full[["market", "hour_utc"]].drop_duplicates().itertuples(index=False):
        busy.update((m, t + k * HOUR) for k in range(QUIET + 1))
    disturbed = np.array([(m, t) in busy for m, t in zip(x["market"], x["hour_utc"], strict=True)], dtype=bool)
    near = np.zeros(len(x), dtype=bool)
    for t in episodes["start_utc"]:
        near |= ((x["hour_utc"] - t).abs() <= pd.Timedelta(days=EPISODE_DAYS)).to_numpy()
    x["how"] = x["hour_utc"].dt.weekday * 24 + x["hour_utc"].dt.hour
    controls = x[(x["utilisation"] < FULL) & x["outflow_24h"].notna() & ~disturbed & ~near]
    rows, frames = [], []
    for (m, p), fh in full.groupby(["market", "reserve"]):
        t = x[(x["market"] == m) & x["reserve"].isin(borrowed.get((m, p), set())) & (x["reserve"] != p)
              & x["hour_utc"].isin(set(fh["hour_utc"])) & (x["utilisation"] < FULL) & x["outflow_24h"].notna()]
        if t.empty:
            continue
        c = controls[controls["market"] == m][["reserve", "how", "utilisation", "outflow_24h"]]
        j = t.merge(c, on=["reserve", "how"], suffixes=("", "_c"))
        j = j[(j["utilisation_c"] - j["utilisation"]).abs() <= MATCH_PP]
        mc = j.groupby(["reserve", "hour_utc"])["outflow_24h_c"].agg(["mean", "size"]).reset_index()
        t = t.merge(mc, on=["reserve", "hour_utc"])
        if t.empty:
            continue
        t["diff"] = t["outflow_24h"] - t["mean"]
        t["p"] = p
        frames.append(t)
        for _q, g in t.groupby("reserve"):
            rows.append({"market": m, "full pool": fh["symbol"].iloc[0], "borrowed pool": g["symbol"].iloc[0],
                         "hours matched": len(g), "outflow": g["outflow_24h"].mean(),
                         "matched hours' outflow": g["mean"].mean(), "difference": g["diff"].mean(),
                         "matched hours, median": float(g["size"].median())})
    table = pd.DataFrame(rows)
    allt = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["diff"])
    pooled = {"full hours x borrowed pools matched": len(allt),
              "outflow, mean": float(allt["outflow_24h"].mean()) if len(allt) else NAN,
              "matched hours' outflow, mean": float(allt["mean"].mean()) if len(allt) else NAN,
              "difference, mean": float(allt["diff"].mean()) if len(allt) else NAN,
              "pairs": len(table), "pairs above zero": int((table["difference"] > 0).sum()) if len(table) else 0}
    if not table.empty:
        table = table.sort_values("hours matched", ascending=False).reset_index(drop=True)
    return table, pooled


# ---------------------------------------------------------------------------------------------- suppliers at a time


def _index_at(settings, market: str, reserve: str, at: pd.Timestamp) -> float:
    """The pool's supply index at the boundary `at` (R05's normalised income; Compound v3, R07's base supply index)."""
    month = at.strftime("%Y-%m")
    if market.startswith("comet"):
        d = _query(settings, R07, ("month",), "t.base_supply_index AS i",
                   f"t.market = '{market}' AND t.month = '{month}' AND t.snapshot_utc = TIMESTAMPTZ "
                   f"'{at.isoformat()}'", columns=["i"])
    else:
        d = _query(settings, R05, ("market", "month"), "t.normalized_income AS i",
                   f"t.market = '{market}' AND t.month = '{month}' AND lower(t.reserve) = '{reserve}' AND "
                   f"t.snapshot_utc = TIMESTAMPTZ '{at.isoformat()}'", columns=["i"])
    v = pd.to_numeric(d["i"], errors="coerce").dropna()
    return float(v.iloc[0]) if len(v) else NAN


def suppliers_at(settings, market: str, reserve: str, at: pd.Timestamp, price: float) -> pd.DataFrame:
    """Every wallet's balance in the pool at the boundary `at` (D2_state at the end of the month before, then D1's
    rows of the month before `at`), in tokens at the pool's index then and in dollars at `price`, with D3's pure
    and type at `at`; wallets with $1 or more."""
    prev = pd.Period((at - HOUR).strftime("%Y-%m"), "M") if (at.day, at.hour) == (1, 0) else (
        pd.Period(at.strftime("%Y-%m"), "M") - 1)
    month_start = (prev + 1).to_timestamp().tz_localize("UTC")
    kinds = "('base')" if market.startswith("comet") else "('reserve')"
    s = _query(settings, D2_STATE, ("market", "month"), "lower(t.owner) AS owner, CAST(t.supply AS DOUBLE) AS scaled",
               f"t.market = '{market}' AND t.month = '{prev.strftime('%Y-%m')}' AND lower(t.reserve) = '{reserve}' "
               f"AND t.kind IN {kinds}", columns=["owner", "scaled"])
    token = "base" if market.startswith("comet") else "atoken"
    r = _query(settings, LEDGER, ("market", "month"), "lower(t.owner) AS owner, t.block_number, t.transaction_index, "
               "t.log_index, t.part, CAST(t.balance_after_tx AS DOUBLE) AS scaled",
               f"t.market = '{market}' AND lower(t.reserve) = '{reserve}' AND t.token_type = '{token}' AND "
               f"t.month = '{(prev + 1).strftime('%Y-%m')}' AND " + _between(month_start, at),
               columns=["owner", "block_number", "transaction_index", "log_index", "part", "scaled"])
    if len(r):
        r = r.sort_values(["block_number", "transaction_index", "log_index", "part"]).drop_duplicates("owner",
                                                                                                    keep="last")
        s = pd.concat([s[~s["owner"].isin(set(r["owner"]))], r[["owner", "scaled"]]], ignore_index=True)
    s["owner"] = s["owner"].astype(str)
    dec = 10.0 ** float(H.reserve_decimals(settings).get(reserve, np.nan))
    unit = 1e15 if market.startswith("comet") else 1e27
    s["tokens"] = s["scaled"].astype(float) * _index_at(settings, market, reserve, at) / unit / dec
    s["usd"] = s["tokens"] * price
    s = s[s["usd"] >= DUST_USD].reset_index(drop=True)
    status = status_at(settings, s[["owner"]].assign(at=at))
    s["pure"], s["wallet_type"] = status["pure"].to_numpy(), status["wallet_type"].to_numpy()
    return s


def _withdrawals(rows: pd.DataFrame) -> pd.DataFrame:
    """Each owner's transactions' withdrawals net of deposits into the same pool (H.pool_flows by transaction)."""
    m = rows[rows["channel"].isin(["withdrawal", "deposit"])]
    if m.empty:
        return pd.DataFrame(columns=["owner", "transaction_hash", "hour_utc", "block_number", "W"])
    signed = np.where(m["channel"] == "withdrawal", m["amount"], -m["amount"])
    tx = (m.assign(signed=signed).groupby(["owner", "transaction_hash"], as_index=False)
          .agg(W=("signed", "sum"), hour_utc=("hour_utc", "first"), block_number=("block_number", "first")))
    return tx[tx["W"] > 0].reset_index(drop=True)


def routes(settings, sp: pd.DataFrame, st: pd.DataFrame) -> pd.DataFrame:
    """For each spell of `MIN_SPELL` hours or more, the stranded suppliers at its first hour and how they leave in the
    spell and the day after it: withdrawn from the pool, transferred out of it and borrowed in the market's other
    pools, in $m and as shares of their balance, and the share of the wallets taking each route."""
    rows = []
    price = st.set_index(["market", "reserve", "hour_utc"])["price_usd"]
    for s in sp[sp["hours"] >= MIN_SPELL].itertuples(index=False):
        px = float(price.get((s.market, s.reserve, s.start), np.nan))
        sup = suppliers_at(settings, s.market, s.reserve, s.start, px)
        sup = sup[sup["pure"]]
        if sup.empty:
            continue
        owners = pd.DataFrame({"owner": pd.Series(sorted(set(sup["owner"])), dtype=object)})
        r = ledger_rows(settings, f"t.market = '{s.market}' AND lower(t.owner) IN (SELECT owner FROM owners) AND "
                        + _between(s.start, s.last + HOUR + DAY, months=True), {"owners": owners})
        mine = r[(r["reserve"] == s.reserve) & (r["token_type"] == "atoken")]
        w = _withdrawals(mine)
        sent = mine[(mine["channel"] == "transfer") & (mine["sign"] < 0)]
        bor = r[(r["channel"] == "borrow") & (r["reserve"] != s.reserve)].merge(
            st[["market", "reserve", "hour_utc", "price_usd"]], on=["market", "reserve", "hour_utc"], how="left")
        bal = float(sup["usd"].sum())
        users = {"withdrew": set(w["owner"]), "transferred out": set(sent["owner"]), "borrowed": set(bor["owner"])}
        rows.append({"market": s.market, "pool": s.symbol, "spell starts": s.start, "hours": s.hours,
                     "stranded wallets": len(sup), "their balance ($m)": bal / 1e6,
                     "withdrawn": w["W"].sum() * px / bal, "transferred out": sent["amount"].sum() * px / bal,
                     "borrowed elsewhere": float((bor["amount"] * bor["price_usd"]).sum()) / bal,
                     **{f"wallets that {k}": len(v) / len(sup) for k, v in users.items()}})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------- episodes


def block_minutes(settings, rows: pd.DataFrame, start: pd.Timestamp) -> np.ndarray:
    """Minutes from `start` to each row's block: its hour's first block's time plus 12 seconds a block (R01)."""
    if rows.empty:
        return np.array([])
    hours = sorted({t.strftime("%Y-%m") for t in rows["hour_utc"]})
    r = _query(settings, R01, ("month",), "t.boundary_utc, t.first_block_at_or_after AS b0, t.first_block_timestamp "
               "AS ts0", "t.month IN (" + ", ".join(f"'{m}'" for m in hours) + ")", columns=["boundary_utc", "b0",
                                                                                         "ts0"])
    r["boundary_utc"] = H._utc(r["boundary_utc"])
    r = r.drop_duplicates("boundary_utc").set_index("boundary_utc")
    b0 = rows["hour_utc"].map(r["b0"]).astype(float).to_numpy()
    ts0 = rows["hour_utc"].map(r["ts0"]).astype(float).to_numpy()
    ts = ts0 + (rows["block_number"].to_numpy(dtype=float) - b0) * SECONDS_A_BLOCK
    return (ts - start.timestamp()) / 60


def order_of_exits(settings, episodes: pd.DataFrame, pools: pd.DataFrame, st: pd.DataFrame) -> tuple:
    """For each episode and lending pool of its markets: the pure suppliers at its start by size class and by type,
    with their balance, withdrawals in the first hour, six hours and day ($m), the share of their balance withdrawn
    in the day, and the minutes to half of the day's withdrawals; and the reading for each pool."""
    lend = pools[pools["class"] == "lending"]
    price = st.set_index(["market", "reserve", "hour_utc"])["price_usd"]
    by_size, by_type, readings = [], [], []
    for e in episodes.itertuples(index=False):
        at = e.start_utc.floor("h")
        mk = list(e.markets) or sorted(lend["market"].unique())
        for p in lend[lend["market"].isin(mk)].itertuples(index=False):
            px = float(price.get((p.market, p.reserve, at), np.nan))
            if not np.isfinite(px):
                continue
            sup = suppliers_at(settings, p.market, p.reserve, at, px)
            sup = sup[sup["pure"]].sort_values("usd", ascending=False).reset_index(drop=True)
            if sup.empty:
                continue
            sup["size"] = np.select([sup.index < TOP[0], sup.index < TOP[1]], CLASSES[:2], CLASSES[2])
            sup["type"] = [type_group(t) for t in sup["wallet_type"]]
            owners = pd.DataFrame({"owner": pd.Series(sorted(set(sup["owner"])), dtype=object)})
            token = "base" if p.market.startswith("comet") else "atoken"
            r = ledger_rows(settings, f"t.market = '{p.market}' AND lower(t.reserve) = '{p.reserve}' AND "
                            f"t.token_type = '{token}' AND lower(t.owner) IN (SELECT owner FROM owners) AND "
                            + _between(at, at + DAY + HOUR, months=True), {"owners": owners})
            w = _withdrawals(r)
            w["minutes"] = block_minutes(settings, w, e.start_utc) if len(w) else []
            w = w[(w["minutes"] >= 0) & (w["minutes"] < 24 * 60)]
            w["usd"] = w["W"] * px
            w = w.merge(sup[["owner", "size", "type"]], on="owner")
            half = {}
            for col, out in (("size", by_size), ("type", by_type)):
                for k, g in sup.groupby(col):
                    x = w[w[col] == k].sort_values("minutes")
                    total = float(x["usd"].sum())
                    cum = x["usd"].cumsum()
                    t_half = float(x.loc[cum >= total / 2, "minutes"].iloc[0]) if total > 0 else NAN
                    half[k] = t_half
                    out.append({"episode": e.key, "market": p.market, "pool": p.symbol, col: k, "wallets": len(g),
                                "balance ($m)": g["usd"].sum() / 1e6,
                                "withdrawn, first hour ($m)": x.loc[x["minutes"] < 60, "usd"].sum() / 1e6,
                                "withdrawn, six hours ($m)": x.loc[x["minutes"] < 360, "usd"].sum() / 1e6,
                                "withdrawn, day ($m)": total / 1e6,
                                "share of balance withdrawn in the day": total / g["usd"].sum(),
                                "minutes to half": t_half})
            a, b = half.get(CLASSES[0], NAN), half.get(CLASSES[2], NAN)
            lead = ("not comparable" if not (np.isfinite(a) and np.isfinite(b)) else "led by the largest"
                    if a <= b - LEAD_MINUTES else "led by the rest" if a >= b + LEAD_MINUTES else "together")
            readings.append({"episode": e.key, "market": p.market, "pool": p.symbol, "exits": lead})
    return pd.DataFrame(by_size), pd.DataFrame(by_type), pd.DataFrame(readings)


def timeline(st: pd.DataFrame, pools: pd.DataFrame, episode, before: int = 12, after: int = 7 * 24) -> pd.DataFrame:
    """Hourly utilisation of the lending pools of an episode's markets around its start, one column per pool."""
    lend = pools[pools["class"] == "lending"]
    mk = list(episode.markets) or sorted(lend["market"].unique())
    keep = lend[lend["market"].isin(mk) & lend["market"].isin(AAVE)][["market", "reserve"]]
    t0 = episode.start_utc.floor("h")
    x = st.merge(keep, on=["market", "reserve"])
    x = x[(x["hour_utc"] >= t0 - before * HOUR) & (x["hour_utc"] <= t0 + after * HOUR)]
    x["pool"] = x["market"].str.replace("aave_", "").str.replace("sparklend", "spark") + " " + x["symbol"]
    return x.pivot_table(index="hour_utc", columns="pool", values="utilisation")


# ---------------------------------------------------------------------------------------------- readings and run


def reading(pooled: dict, matched: dict) -> dict:
    """The readings written before the run (the module's head)."""
    sb, sr = pooled.get("share of the borrowing", NAN), pooled.get("share of the rise", NAN)
    if np.isfinite(sb) and np.isfinite(sr) and sb >= CARRY_BORROWING and sr >= CARRY_RISE:
        borrowing = "carries the squeeze"
    elif (np.isfinite(sb) and sb >= SOME) or (np.isfinite(sr) and sr >= SOME):
        borrowing = "some"
    else:
        borrowing = "little"
    d, pairs, up = matched.get("difference, mean", NAN), matched.get("pairs", 0), matched.get("pairs above zero", 0)
    leave = "leave more" if (np.isfinite(d) and d > 0 and pairs and up > pairs / 2) else "not seen"
    contagion = ("seen" if borrowing != "little" and leave == "leave more" else "a borrowing route only"
                 if borrowing != "little" else "not seen")
    return {"borrowing": borrowing, "the borrowed pools' suppliers": leave, "contagion through borrowing": contagion}


def run(settings, window: str = "confirmatory") -> dict:
    """H5 on the window: the full spells, where the stranded suppliers' borrowing went and its shares, the borrowed
    pools' outflow against matched hours, the readings, the routes out, the order of exits in the named episodes,
    and the hourly utilisation around each."""
    common.check_window(settings, window)
    start, end = data.windows(settings)[window]
    pools = lending_pools(settings)
    st = pool_hours(settings, start - DAY, end + 2 * DAY)
    full = full_hours(st[(st["hour_utc"] >= start) & (st["hour_utc"] < end)], pools)
    sp = spells(full)
    episodes = incidents(settings, start, end)
    sb = stranded_borrowing(settings, full, st)
    into, pooled = into_pools(sb, st, full)
    out = pure_outflow(settings, start - DAY, end)
    matched, mpooled = matched_outflow(st[(st["hour_utc"] >= start) & (st["hour_utc"] < end)], out, full, episodes,
                                       sb)
    by_size, by_type, exits = order_of_exits(settings, episodes, pools, st)
    return {"window": window, "spells": sp, "stranded borrowing": sb, "into pools": into, "pooled": pooled,
            "matched": matched, "matched, pooled": mpooled, "reading": reading(pooled, mpooled),
            "routes": routes(settings, sp, st), "exits by size": by_size, "exits by type": by_type,
            "exits": exits, "episodes": episodes,
            "timelines": {e.key: timeline(st, pools, e) for e in episodes.itertuples(index=False)}}
