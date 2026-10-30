"""Exploratory, for the paper (decided on 27 October 2026, before any vault's own flows or cash were read:
docs/decisions.md, second table, "Analyses added for the paper (allocators' cash hoarding; exploratory)"; its data,
R20, on 30 October): how the allocators that hold the study's pools meet their own depositors' redemptions, the
analogue of Morris, Shim and Shin (2017) for ERC-4626 vaults.

A vault-day panel, for R20's vaults (R15's type `vault` with a balance change in a study pool):

* R and D: the vault's own depositors' redemptions and deposits on day d (its ERC-4626 Withdraw and Deposit events,
  R20_vault_flows), in its asset;
* W and S: its withdrawals from and supplies to the study's pools of its own asset on day d (D1, the eight
  markets), each transaction's net across those pools: a round trip, or a move from one study pool to another, in
  one transaction counts as neither;
* C: its idle cash, its balance of its own asset at the day's end (R20_vault_cash), and dC = C_d - C_{d-1};
* TA: its totalAssets() at the end of day d - 1, which scales the flows and dC (r = R / TA, dep = D / TA, w = W / TA,
  dc = dC / TA);
* U: its exposure-weighted utilisation at the start of day d, its pools' utilisation at 00:00 UTC (D6_state)
  weighted by its balances in them then (D1's balance after its last transaction before the day, at that
  transaction's index); u10 = 10 x U, so that a coefficient on it is per 10 percentage points.

Two regressions, each with vault and day fixed effects (the day's take out what moves every vault at once):

    (A)  w  = theta_W r + kappa_W r x u10 + gamma_W u10 + delta_W dep + vault + day + e
    (B)  dc = theta_C r + kappa_C r x u10 + gamma_C u10 + delta_C dep + vault + day + e

A pecking order pays redemptions from cash first: C falls with R (theta_C < 0), W less than one for one. Hoarding
withdraws more from the pools than redemptions require: W rises more than one for one with R (theta_W > 1) and C
rises (theta_C > 0). The prediction taken from the model: hoarding is stronger where the pools held are fuller
(kappa_C > 0). Beside them, gamma_C > 0 would be cash built as the pools fill, redemptions aside. Each response to
redemptions is read at the sample's mean u10 (theta + kappa x u10-bar) and at its 90th percentile. The errors are
clustered two ways, by vault and by day (Cameron, Gelbach and Miller 2011), with t on G - 1 degrees of freedom, G
the fewer of the two clusters.

Choices made here, before any vault's flows or cash were read (the decision of 30 October left the wrappers' rule
to this module, with its readings):

* a *wrapper* (left out: the decision's "wrappers whose only asset is one aToken") has all its study-pool events in
  one pool (R20_vaults' `pools`), idle cash below 0.1% of its total assets on 99% or more of its vault-days, and its
  balance in that pool 98% or more of its total assets on its median vault-day (vault-days from its first study-pool
  event on, with total assets above zero);
* a vault with *no pool of its own asset* (its study balances all in other assets: its asset an aToken or a Comet
  itself, or the collateral of a levered strategy) has no W in its own asset and is left out, named;
* the sample: the other vaults' days with both days' reads, total assets of $1m or more at the end of day d - 1 (at
  the asset's oracle price at the day's start, D6_state), a balance in a pool of its asset with a utilisation at the
  day's start, and own flows no larger than its size (r and dep at most 1: a day whose deposits more than double the
  vault is a launch or a migration);
* the checks, one change each: (A) with W net of S; weekly sums (vault and week effects and clusters; the week's
  flows, its change in cash, U at its start), for redemptions met a day or more later; without the vaults that
  borrow in a study market (D1's debt tokens, D1_comet_debt); only the *closed* vaults, whose study balances and idle
  cash make up 95% or more of their total assets on their median vault-day, for which C, W, S and the flows add up;
  vault-days of $10m or more; r, dep, w, nw and dc winsorised at their 1st and 99th percentiles; and without the
  vault that redeemed the most dollars.

Readings, written before the run (`reading`; the main specification, at the sample's mean u10 unless named):

* cash *rises* with redemptions if theta_C + kappa_C u10-bar has its 95% interval above zero, *falls* if below, and
  otherwise shows *no change*; withdrawals are *more than one for one* if theta_W + kappa_W u10-bar has its interval
  above one, *less than one for one* if below, and otherwise *one for one*;
* the two together say how the allocators meet redemptions (`ALLOCATORS`): they *hoard* if cash rises and
  withdrawals are more than one for one; hoarding is *suggestive* if cash rises with withdrawals one for one; *cash is
  kept, drawn from elsewhere* if it rises with withdrawals less than one for one; they *withdraw beyond redemptions,
  not into cash* if withdrawals are more than one for one with no change in cash (the excess goes to another venue,
  or is held where C does not see it); they *pass redemptions through* if cash shows no change and withdrawals are
  one for one; the redemptions are *met from elsewhere* if cash shows no change with withdrawals less than one for
  one; a *pecking order* if cash falls and withdrawals are not more than one for one; and they *withdraw beyond
  redemptions, cash falls* if both;
* the prediction *holds* if kappa_C's interval lies above zero, is *reversed* if below, is *suggestive* if only
  kappa_W's lies above zero, and is otherwise *not shown*;
* cash is *built as the pools fill* if gamma_C's interval lies above zero (*run down* if below);
* for the paper in the line of Chen, Goldstein and Jiang (2010), Goldstein, Jiang and Ng (2017) and Morris, Shim and
  Shin (2017), after H1's null and the supplier split's absent holder-type channel: *go* if the allocators hoard and
  the prediction holds, the weekly check's point estimates of theta_C + kappa_C u10-bar and of kappa_C are both
  above zero, and the cash kept per dollar redeemed at the 90th percentile of u10 (theta_C + kappa_C u10_90, its
  point estimate) is 10 cents or more; *no-go, but a section* if any of the first four ways of meeting redemptions
  above (`SECTION`: hoarding, shown or suggestive, cash kept from elsewhere, or withdrawals beyond redemptions), the
  prediction (holding or suggestive) or cash built as the pools fill shows without all of the go's conditions;
  *no-go* otherwise. The other checks are reported beside, as they come.

The liquidity layers, single allocators with no ERC-4626 depositors (R15's `liquidity_layer`: the Spark Liquidity
Layer's ALM proxy and Grove's), are described apart, from D1: their withdrawals from and supplies to each pool (each
transaction's net in the pool) by the pool's utilisation at the day's start.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ch1runs.analysis import data, estimation, inference
from ch1runs.secondary import common

VAULTS = "raw/R20_vaults.parquet"          # allocators.VAULTS
FLOWS = "raw/R20_vault_flows"              # allocators.FLOWS
CASH = "raw/R20_vault_cash"                # allocators.CASH
LEDGER = "derived/D1_ledger"
COMET_DEBT = "derived/D1_comet_debt"
STATE = "derived/D6_state"
LABELS = "raw/R15_wallet_labels"

MIN_USD = 1_000_000                        # vault-days of $1m or more (the managed part's floor, 27 October)
LARGE_USD = 10_000_000                     # the check on the larger vault-days
WRAPPER_CASH = 0.001                       # a wrapper: idle cash below 0.1% of its total assets ...
WRAPPER_DAYS = 0.99                        # ... on 99% of its vault-days or more ...
WRAPPER_POOL = 0.98                        # ... and its one pool 98% of its total assets or more, on its median day
CLOSED = 0.95                              # a closed vault: study balances and idle cash 95% of its size or more
GO_CASH = 0.10                             # go: 10 cents or more kept per dollar redeemed at the 90th percentile of U
TERMS = ["r", "r_u", "u10", "dep"]
FE = ("day", "vault")
DAY = pd.Timedelta(days=1)
WEEK = pd.Timedelta(days=7)
EQUATIONS = {"w": "(A) withdrawals from the pools, W / TA",
             "nw": "(A) withdrawals net of supplies, (W - S) / TA",
             "dc": "(B) the change in idle cash, dC / TA"}
STATS = ["theta at mean U", "theta at the 90th percentile of U", "kappa (r x u10)", "gamma (u10)", "delta (dep)"]
CHECKS = {"net of supplies": "(A) with W net of the supplies to the pools",
          "weekly": "vault-weeks: the week's flows and change in cash, U at its start, week effects and clusters",
          "without borrowers": "without the vaults that borrow in a study market",
          "closed vaults": "only the vaults whose study balances and idle cash make up 95% of their size",
          "$10m or more": "vault-days of $10m or more",
          "winsorised": "r, dep, w, nw and dc winsorised at their 1st and 99th percentiles",
          "without the largest": "without the vault that redeemed the most dollars"}
MORE, ONE, LESS = "more than one for one", "one for one", "less than one for one"
ALLOCATORS = {("rises", MORE): "hoard",
              ("rises", ONE): "hoarding suggestive",
              ("rises", LESS): "cash kept, drawn from elsewhere",
              ("no change", MORE): "withdraw beyond redemptions, not into cash",
              ("no change", ONE): "pass redemptions through",
              ("no change", LESS): "redemptions met from elsewhere",
              ("falls", MORE): "withdraw beyond redemptions, cash falls",
              ("falls", ONE): "pecking order",
              ("falls", LESS): "pecking order"}
SECTION = ("hoard", "hoarding suggestive", "cash kept, drawn from elsewhere",
           "withdraw beyond redemptions, not into cash")
WINSOR = 0.01                              # the check with the ratios winsorised at their 1st and 99th percentiles
BANDS = [-np.inf, 0.8, 0.9, 0.95, np.inf]
BAND_NAMES = ["below 80%", "80% to 90%", "90% to 95%", "95% or more"]
LEDGER_COLUMNS = ["market", "reserve", "token_type", "owner", "channel", "block_number", "transaction_index",
                  "log_index", "part", "hour_utc", "transaction_hash", "amount", "balance"]
NAN = float("nan")


# ---------------------------------------------------------------------------------------------- reading the data


def _utc(s) -> pd.Series:
    return pd.to_datetime(s, utc=True).astype("datetime64[ns, UTC]")


def _big(values) -> np.ndarray:
    """uint256 amounts held as strings, as floats (None as NaN)."""
    return np.array([float(x) if x is not None else NAN for x in values], dtype=float)


def _read(settings, table: str, levels: tuple, select: str, where: str = "", owners=None,
          columns=()) -> pd.DataFrame:
    """`select` from a Hive-partitioned table (empty, with `columns`, where it has no file); `owners`, a list of
    lower-case addresses registered as the table `owners` for `where` to use."""
    root = Path(settings.data_dir) / table
    pattern = "/".join([*(f"{lv}=*" for lv in levels), "part-0.parquet"])
    if not any(root.glob(pattern)) or (owners is not None and not len(owners)):
        return pd.DataFrame(columns=list(columns))
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    if owners is not None:
        con.register("owners", pd.DataFrame({"owner": pd.Series(sorted(set(owners)), dtype=object)}))
    path = str(root / pattern).replace("'", "''")
    q = f"SELECT {select} FROM read_parquet('{path}', union_by_name = true) t" + (f" WHERE {where}" if where else "")
    return con.execute(q).df()


def read_vaults(settings) -> pd.DataFrame:
    path = Path(settings.data_dir) / VAULTS
    if not path.is_file():
        raise SystemExit("R20 missing: run `ch1runs vault-flows` (docs/pipeline.md)")
    v = pd.read_parquet(path)
    for c in ("address", "asset"):
        v[c] = v[c].str.lower()
    v["first_event_utc"] = _utc(v["first_event_utc"])
    return v.reset_index(drop=True)


def _scale(vault: pd.Series, vaults: pd.DataFrame) -> np.ndarray:
    return 10.0 ** vault.map(vaults.set_index("address")["asset_decimals"]).astype(float).to_numpy()


def read_cash(settings, vaults: pd.DataFrame) -> pd.DataFrame:
    """Each vault's idle cash C and total assets TA at the end of each day, in its asset (R20_vault_cash)."""
    d = _read(settings, CASH, ("month",), "lower(t.vault) AS vault, t.day_utc AS day, t.cash, t.total_assets, "
              "t.cash_ok, t.total_ok", columns=["vault", "day", "cash", "total_assets", "cash_ok", "total_ok"])
    d["day"] = _utc(d["day"])
    scale = _scale(d["vault"], vaults)
    d["C"] = _big(d["cash"]) / scale
    d["TA"] = _big(d["total_assets"]) / scale
    d["ok"] = (d["cash_ok"].astype(bool) & d["total_ok"].astype(bool) & d["C"].notna() & d["TA"].notna())
    d = d[["vault", "day", "C", "TA", "ok"]].drop_duplicates(["vault", "day"])
    return d.sort_values(["vault", "day"]).reset_index(drop=True)


def read_flows(settings, vaults: pd.DataFrame) -> pd.DataFrame:
    """Each vault's redemptions R and deposits D by day, in its asset (R20_vault_flows)."""
    d = _read(settings, FLOWS, ("month",), "lower(t.vault) AS vault, t.hour_utc, t.kind, t.assets",
              columns=["vault", "hour_utc", "kind", "assets"])
    if d.empty:
        return pd.DataFrame({"vault": pd.Series(dtype=object), "day": pd.Series(dtype="datetime64[ns, UTC]"),
                             "R": pd.Series(dtype=float), "D": pd.Series(dtype=float)})
    d["day"] = _utc(d["hour_utc"]).dt.floor("D")
    d["amount"] = _big(d["assets"]) / _scale(d["vault"], vaults)
    p = d.pivot_table(index=["vault", "day"], columns="kind", values="amount", aggfunc="sum", fill_value=0.0)
    p = p.reindex(columns=["redemption", "deposit"], fill_value=0.0)
    p.columns = ["R", "D"]
    return p.reset_index()


def reserve_decimals(settings) -> pd.Series:
    """Each study asset's decimals, by its lower-case address (registry/reserves.parquet and comet_markets.parquet)."""
    out: dict[str, float] = {}
    root = Path(settings.data_dir) / "registry"
    if (root / "reserves.parquet").is_file():
        r = pd.read_parquet(root / "reserves.parquet", columns=["reserve", "decimals"])
        out.update(zip(r["reserve"].str.lower(), r["decimals"].astype(float), strict=True))
    if (root / "comet_markets.parquet").is_file():
        c = pd.read_parquet(root / "comet_markets.parquet", columns=["base_token", "base_decimals"])
        out.update(zip(c["base_token"].str.lower(), c["base_decimals"].astype(float), strict=True))
    return pd.Series(out, dtype=float)


def ledger(settings, owners: list[str]) -> pd.DataFrame:
    """D1's aToken and Compound v3 base rows of `owners` (lower case), in every market and month, with the change's
    amount and the balance after the transaction in whole tokens (scaled x index / 10^27, Compound v3: / 10^15, over
    10^decimals of the asset)."""
    d = _read(settings, LEDGER, ("market", "month"),
              "t.market, lower(t.reserve) AS reserve, t.token_type, lower(t.owner) AS owner, t.channel, "
              "t.block_number, t.transaction_index, t.log_index, t.part, t.hour_utc, t.transaction_hash, "
              "CAST(t.scaled_change AS DOUBLE) AS scaled_change, CAST(t.\"index\" AS DOUBLE) AS idx, "
              "CAST(t.balance_after_tx AS DOUBLE) AS bal",
              "lower(t.owner) IN (SELECT owner FROM owners) AND t.token_type IN ('atoken', 'base')", owners,
              columns=[*LEDGER_COLUMNS, "scaled_change", "idx", "bal"])
    unit = np.where(d["market"].astype(str).str.startswith("comet"), 1e15, 1e27)
    unit = unit * 10.0 ** d["reserve"].map(reserve_decimals(settings)).astype(float).to_numpy()
    d["amount"] = d["scaled_change"].astype(float).abs() * d["idx"].astype(float) / unit
    d["balance"] = d["bal"].astype(float) * d["idx"].astype(float) / unit
    d["hour_utc"] = _utc(d["hour_utc"])
    return d[LEDGER_COLUMNS].reset_index(drop=True)


def borrowers(settings, owners: list[str]) -> set[str]:
    """The owners with any debt in a study market: D1's variable or stable debt rows, or D1_comet_debt's."""
    sel, where = "DISTINCT lower(t.owner) AS owner", "lower(t.owner) IN (SELECT owner FROM owners)"
    a = _read(settings, LEDGER, ("market", "month"), sel, where + " AND t.token_type IN ('vdebt', 'sdebt')", owners,
              ["owner"])
    b = _read(settings, COMET_DEBT, ("market", "month"), sel, where, owners, ["owner"])
    return set(a["owner"]) | set(b["owner"])


def day_state(settings) -> pd.DataFrame:
    """Every pool's utilisation and its asset's oracle price at 00:00 UTC of each day (D6_state)."""
    d = _read(settings, STATE, ("market", "month"), "t.market, lower(t.reserve) AS reserve, t.hour_utc AS day, "
              "t.utilisation, t.price_usd", "extract(hour FROM t.hour_utc) = 0",
              columns=["market", "reserve", "day", "utilisation", "price_usd"])
    d["day"] = _utc(d["day"])
    for c in ("utilisation", "price_usd"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.drop_duplicates(["market", "reserve", "day"]).reset_index(drop=True)


def withdrawn_usd(settings, start: pd.Timestamp, end: pd.Timestamp) -> float:
    """Everything withdrawn from the study's pools in [start, end), in dollars (D6_state's `withdrawn`, net of
    same-transaction round trips, at the hour's oracle price)."""
    d = _read(settings, STATE, ("market", "month"), "sum(t.withdrawn * t.price_usd) AS usd",
              f"t.hour_utc >= TIMESTAMPTZ '{start.isoformat()}' AND t.hour_utc < TIMESTAMPTZ '{end.isoformat()}'",
              columns=["usd"])
    return float(d["usd"].iloc[0]) if len(d) and pd.notna(d["usd"].iloc[0]) else NAN


# ---------------------------------------------------------------------------------------------- the panel


def pool_flows(rows: pd.DataFrame, by=("owner",)) -> pd.DataFrame:
    """Withdrawals W and supplies S by `by` and day: each transaction's deposits and withdrawals in `rows` netted, a W
    where it took out more than it put in, an S where it put in more."""
    m = rows[rows["channel"].isin(["withdrawal", "deposit"])]
    keys = [*by, "transaction_hash"]
    if m.empty:
        return pd.DataFrame({**{c: pd.Series(dtype=object) for c in by}, "day": pd.Series(dtype="datetime64[ns, UTC]"),
                             "W": pd.Series(dtype=float), "S": pd.Series(dtype=float)})
    signed = np.where(m["channel"] == "withdrawal", m["amount"], -m["amount"])
    tx = (m.assign(signed=signed).groupby(keys, sort=False)
          .agg(net=("signed", "sum"), hour=("hour_utc", "first")).reset_index())
    tx["W"] = tx["net"].clip(lower=0.0)
    tx["S"] = (-tx["net"]).clip(lower=0.0)
    tx["day"] = tx["hour"].dt.floor("D")
    return tx.groupby([*by, "day"], sort=False)[["W", "S"]].sum().reset_index()


def positions(rows: pd.DataFrame, grid: pd.DataFrame) -> np.ndarray:
    """For each row of `grid` (owner, market, reserve, at), the owner's balance in the pool after its last
    transaction in an hour before `at` (zero before its first), in `grid`'s order."""
    last = (rows.sort_values(["block_number", "transaction_index", "log_index", "part"], kind="stable")
            .drop_duplicates(["owner", "market", "reserve", "token_type", "transaction_hash"], keep="last"))
    last = (last[["owner", "market", "reserve", "hour_utc", "balance"]].rename(columns={"hour_utc": "at"})
            .sort_values("at", kind="stable"))
    if last.empty or grid.empty:
        return np.zeros(len(grid))
    g = grid[["owner", "market", "reserve", "at"]].assign(_row=np.arange(len(grid))).sort_values("at", kind="stable")
    out = pd.merge_asof(g, last, on="at", by=["owner", "market", "reserve"], allow_exact_matches=False,
                        direction="backward")
    return out.sort_values("_row")["balance"].fillna(0.0).to_numpy()


def build(settings) -> dict:
    """The vault-day panel over all of R20 (every vault's days, its flows, cash, balances, exposure-weighted
    utilisation and price), the vaults with their classification, and the vaults that borrow."""
    v = read_vaults(settings)
    asset = v.set_index("address")["asset"]
    known = v[v["asset_decimals"].notna()]
    cash = read_cash(settings, known)
    flows = read_flows(settings, known)
    rows = ledger(settings, list(v["address"]))
    own = rows[rows["reserve"] == rows["owner"].map(asset)]
    state = day_state(settings)
    price = state.groupby(["reserve", "day"])["price_usd"].median().rename("price").reset_index()

    pools = own[["owner", "market", "reserve"]].drop_duplicates()
    grid = cash[["vault", "day"]].rename(columns={"vault": "owner"}).merge(pools, on="owner")
    grid["start"] = positions(own, grid.assign(at=grid["day"]))
    grid["end"] = positions(own, grid.assign(at=grid["day"] + DAY))
    grid = grid.merge(state[["market", "reserve", "day", "utilisation"]], on=["market", "reserve", "day"],
                      how="left")
    grid["bu"] = grid["start"] * grid["utilisation"]
    grid["b_u"] = grid["start"].where(grid["utilisation"].notna(), 0.0)
    held = (grid.groupby(["owner", "day"]).agg(B=("start", "sum"), B_end=("end", "sum"), BU=("bu", "sum"),
                                               B_U=("b_u", "sum")).reset_index().rename(columns={"owner": "vault"}))

    d = cash.copy()
    prev = d.groupby("vault")[["day", "C", "TA", "ok"]].shift(1)
    after = (d["day"] - prev["day"]) == DAY
    d["C_prev"] = prev["C"].where(after)
    d["TA_prev"] = prev["TA"].where(after)
    d["ok_prev"] = prev["ok"].where(after).fillna(False).astype(bool)
    d = d.merge(flows, on=["vault", "day"], how="left")
    d = d.merge(pool_flows(own).rename(columns={"owner": "vault"}), on=["vault", "day"], how="left")
    d = d.merge(held, on=["vault", "day"], how="left")
    for c in ("R", "D", "W", "S", "B", "B_end", "BU", "B_U"):
        d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0.0)
    d["U"] = (d["BU"] / d["B_U"]).where(d["B_U"] > 0)
    d["coverage"] = (d["B_U"] / d["B"]).where(d["B"] > 0)
    d["asset"] = d["vault"].map(asset)
    d = d.merge(price.rename(columns={"reserve": "asset"}), on=["asset", "day"], how="left")
    d["until"] = d["day"] + DAY
    d = ratios(d)
    vaults = classify(v, d, set(own["owner"]), set())
    debt = borrowers(settings, list(vaults.index[vaults["kind"] == "allocator"]))
    vaults["borrower"] = vaults.index.isin(debt)
    return {"days": d, "vaults": vaults, "borrowers": debt, "state": state}


def ratios(d: pd.DataFrame) -> pd.DataFrame:
    """The flows and the change in cash over the total assets at the end of the period before, u10 and r x u10."""
    ta = d["TA_prev"].where(d["TA_prev"] > 0)
    d["r"], d["dep"] = d["R"] / ta, d["D"] / ta
    d["w"], d["nw"] = d["W"] / ta, (d["W"] - d["S"]) / ta
    d["dc"] = (d["C"] - d["C_prev"]) / ta
    d["u10"] = 10 * d["U"]
    d["r_u"] = d["r"] * d["u10"]
    d["ta_prev_usd"] = d["TA_prev"] * d["price"]
    return d


def classify(v: pd.DataFrame, d: pd.DataFrame, own_pool: set, debt: set) -> pd.DataFrame:
    """Each vault's kind (`no decimals`, `no pool of its own asset`, `wrapper`, `allocator`) by the rules of the
    module's head, with what they read: the share of vault-days with idle cash below 0.1% of total assets, the median
    share of its study balances in its total assets, and with its idle cash; `closed`, `borrower`."""
    first = d["vault"].map(v.set_index("address")["first_event_utc"].dt.floor("D"))
    x = d[d["ok"] & (d["TA"] > 0) & (d["day"] >= first)]
    small = (x["C"] / x["TA"] < WRAPPER_CASH).groupby(x["vault"]).mean()
    in_pools = (x["B_end"] / x["TA"]).groupby(x["vault"]).median()
    held = ((x["B_end"] + x["C"]) / x["TA"]).groupby(x["vault"]).median()
    out = v.set_index("address")[["asset", "asset_decimals", "pools", "events", "detail"]].copy()
    out["idle below 0.1%, share of days"] = small.reindex(out.index)
    out["in its pools, median"] = in_pools.reindex(out.index)
    out["in its pools and cash, median"] = held.reindex(out.index)
    out["own pool"] = out.index.isin(own_pool)
    wrapper = ((pd.to_numeric(out["pools"], errors="coerce") == 1)
               & (out["idle below 0.1%, share of days"] >= WRAPPER_DAYS)
               & (out["in its pools, median"] >= WRAPPER_POOL))
    out["kind"] = np.select([out["asset_decimals"].isna(), ~out["own pool"], wrapper],
                            ["no decimals", "no pool of its own asset", "wrapper"], "allocator")
    out["closed"] = out["in its pools and cash, median"] >= CLOSED
    out["borrower"] = out.index.isin(debt)
    return out


def weekly(d: pd.DataFrame) -> pd.DataFrame:
    """The vault-weeks (Monday to Sunday, UTC) whose seven days are all read, with the day before: the week's flows,
    its change in cash, the total assets before it and U and the price at its start."""
    d = d.sort_values(["vault", "day"]).copy()
    d["week"] = d["day"] - pd.to_timedelta(d["day"].dt.weekday, unit="D")
    g = d.groupby(["vault", "week"], sort=False)
    sums = g[["R", "D", "W", "S"]].sum()
    n = g.size().rename("n")
    ok = g["ok"].all().rename("all_ok")
    first = g.head(1).set_index(["vault", "week"])[["C_prev", "TA_prev", "ok_prev", "U", "coverage", "price",
                                                     "asset"]]
    last = g.tail(1).set_index(["vault", "week"])[["C", "B"]]
    w = pd.concat([sums, n, ok, first, last], axis=1).reset_index()
    w = w[(w["n"] == 7) & w["all_ok"]].rename(columns={"week": "day"}).drop(columns=["n", "all_ok"])
    w["ok"] = True
    w["until"] = w["day"] + WEEK
    return ratios(w.reset_index(drop=True))


def sample(d: pd.DataFrame, kinds: pd.Series, start: pd.Timestamp, end: pd.Timestamp,
           min_usd: float = MIN_USD) -> pd.DataFrame:
    """The vault-days (or vault-weeks) the regressions keep (the module's head)."""
    keep = (d["vault"].map(kinds).eq("allocator") & d["ok"].astype(bool) & d["ok_prev"].astype(bool)
            & (d["TA_prev"] > 0) & (d["ta_prev_usd"] >= min_usd) & d["u10"].notna() & (d["r"] <= 1)
            & (d["dep"] <= 1) & d[["w", "nw", "dc"]].notna().all(axis=1) & (d["day"] >= start) & (d["until"] <= end))
    return d.loc[keep].reset_index(drop=True)


def attrition(d: pd.DataFrame, kinds: pd.Series, start: pd.Timestamp, end: pd.Timestamp,
              min_usd: float = MIN_USD) -> pd.DataFrame:
    """How the sample comes about: the allocators' vault-days in the window, then those left after each of `sample`'s
    rules in turn, with their vaults."""
    x = d[d["vault"].map(kinds).eq("allocator") & (d["day"] >= start) & (d["until"] <= end)]
    rules = [("the allocators' vault-days in the window", pd.Series(True, index=x.index)),
             ("both days read", x["ok"].astype(bool) & x["ok_prev"].astype(bool)),
             ("total assets above zero the day before", x["TA_prev"] > 0),
             (f"total assets of ${min_usd / 1e6:.0f}m or more the day before", x["ta_prev_usd"] >= min_usd),
             ("holds a pool of its asset, with a utilisation, at the day's start", x["u10"].notna()),
             ("own flows no larger than the vault", (x["r"] <= 1) & (x["dep"] <= 1))]
    keep = pd.Series(True, index=x.index)
    rows = []
    for name, m in rules:
        keep &= m.fillna(False).astype(bool)
        rows.append({"rule": name, "vault-days": int(keep.sum()), "vaults": int(x.loc[keep, "vault"].nunique())})
    return pd.DataFrame(rows).set_index("rule")


def winsorised(s: pd.DataFrame, q: float = WINSOR) -> pd.DataFrame:
    """The sample with r, dep, w, nw and dc each clipped at its q and 1 - q quantiles, and r x u10 again."""
    s = s.copy()
    for c in ("r", "dep", "w", "nw", "dc"):
        lo, hi = s[c].quantile([q, 1 - q])
        s[c] = s[c].clip(lo, hi)
    s["r_u"] = s["r"] * s["u10"]
    return s


# ---------------------------------------------------------------------------------------------- estimation


def _sums(codes: np.ndarray, V: np.ndarray, size: int) -> np.ndarray:
    return np.column_stack([np.bincount(codes, weights=V[:, j], minlength=size) for j in range(V.shape[1])])


@functools.lru_cache(maxsize=64)
def _critical(df: int) -> float:
    """The two-sided 95% critical value of Student's t with `df` degrees of freedom."""
    return inference.t_quantile(0.975, df)


@dataclass
class Clustered:
    """A regression with two sets of fixed effects and errors clustered by both."""
    table: pd.DataFrame              # coefficient, se, t; a row for every term (empty for one left out)
    cov: pd.DataFrame
    n: int
    clusters: dict                   # the clusters' counts, by dimension
    df: int                          # the fewer clusters, less one: t's degrees of freedom
    dropped: tuple = ()

    def stat(self, weights: dict, null: float = 0.0) -> dict:
        """A linear combination of the coefficients: value, standard error, t against `null`, 95% interval, p."""
        names = list(weights)
        if any(n not in self.cov.index for n in names):
            return {"value": NAN, "se": NAN, "t": NAN, "lower": NAN, "upper": NAN, "p": NAN, "against": null}
        w = np.array([weights[n] for n in names], dtype=float)
        value = float(w @ self.table.loc[names, "coefficient"].to_numpy(dtype=float))
        se = float(np.sqrt(max(0.0, w @ self.cov.loc[names, names].to_numpy() @ w)))
        cv = _critical(self.df)
        t = (value - null) / se if se > 0 else NAN
        return {"value": value, "se": se, "t": t, "lower": value - cv * se, "upper": value + cv * se,
                "p": common.t_p(t, self.df) if np.isfinite(t) else NAN, "against": null}


def fit(df: pd.DataFrame, y: str, terms=TERMS, fe=FE) -> Clustered:
    """Least squares of `y` on `terms` with the two sets of fixed effects `fe` taken out exactly
    (estimation.Projection), and Cameron, Gelbach and Miller's two-way clustered covariance by the same two
    dimensions: V_a + V_b - V_ab, each with G / (G - 1) x (n - 1) / (n - k), its negative eigenvalues set to zero."""
    terms = list(terms)
    counts = {f: int(df[f].nunique()) for f in fe}
    if min(counts.values(), default=0) < 2:
        raise ValueError(f"fewer than two clusters ({counts})")
    P = estimation.Projection(df, fe)
    Z = P(df[[y, *terms]].to_numpy(dtype=float))
    yd, X = Z[:, 0], Z[:, 1:]
    keep = estimation.independent(X, df[terms].to_numpy(dtype=float))
    if not keep.any():
        raise ValueError("no term has variation left once the fixed effects are out")
    used = [c for c, k in zip(terms, keep, strict=True) if k]
    X = X[:, keep]
    b, *_ = np.linalg.lstsq(X, yd, rcond=None)
    e = yd - X @ b
    A = np.linalg.inv(X.T @ X)
    n, k = X.shape
    scores = X * e[:, None]
    meat = -n / (n - k) * (scores.T @ scores)
    for f in fe:
        codes = pd.factorize(df[f])[0]
        g = counts[f]
        S = _sums(codes, scores, g)
        meat += g / (g - 1) * (n - 1) / (n - k) * (S.T @ S)
    V = A @ meat @ A
    vals, vecs = np.linalg.eigh((V + V.T) / 2)
    V = (vecs * np.clip(vals, 0.0, None)) @ vecs.T
    se = np.sqrt(np.diag(V))
    with np.errstate(divide="ignore", invalid="ignore"):
        t = b / se
    table = pd.DataFrame({"coefficient": b, "se": se, "t": t}, index=used).reindex(terms)
    return Clustered(table, pd.DataFrame(V, index=used, columns=used), n, counts, min(counts.values()) - 1,
                     tuple(c for c in terms if c not in used))


def estimate(s: pd.DataFrame, outcomes=("w", "dc")) -> dict:
    """The regressions of the module's head on the sample `s`, with the responses to redemptions at the sample's
    mean u10 and its 90th percentile (withdrawals against one, cash against zero)."""
    if s.empty or s["vault"].nunique() < 3:
        raise ValueError(f"too few vaults ({s['vault'].nunique() if len(s) else 0})")
    ubar, u90 = float(s["u10"].mean()), float(s["u10"].quantile(0.9))
    out = {"mean u10": ubar, "u10 p90": u90, "vault-days": len(s), "vaults": int(s["vault"].nunique()),
           "days": int(s["day"].nunique())}
    for y in outcomes:
        f = fit(s, y)
        null = 0.0 if y == "dc" else 1.0
        out[y] = {"fit": f, "theta at mean U": f.stat({"r": 1.0, "r_u": ubar}, null),
                  "theta at the 90th percentile of U": f.stat({"r": 1.0, "r_u": u90}, null),
                  "kappa (r x u10)": f.stat({"r_u": 1.0}), "gamma (u10)": f.stat({"u10": 1.0}),
                  "delta (dep)": f.stat({"dep": 1.0})}
    return out


# ---------------------------------------------------------------------------------------------- readings


def _side(st: dict, null: float = 0.0) -> str:
    lo, hi = st.get("lower", NAN), st.get("upper", NAN)
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "not estimable"
    return "above" if lo > null else "below" if hi < null else "within"


def reading(res: dict, weekly_res: dict | None = None, w: str = "w", paper: bool = True) -> dict:
    """The readings written before the run (the module's head), from `estimate`'s result; `weekly_res`, the weekly
    check's (None where it could not be estimated), for the paper's go."""
    cash = {"above": "rises", "below": "falls", "within": "no change"}.get(_side(res["dc"]["theta at mean U"]),
                                                                           "not estimable")
    out_ = {"above": "more than one for one", "below": "less than one for one", "within": "one for one"}.get(
        _side(res[w]["theta at mean U"], 1.0), "not estimable")
    allocators = "not estimable" if "not estimable" in (cash, out_) else ALLOCATORS[(cash, out_)]
    kc, kw = _side(res["dc"]["kappa (r x u10)"]), _side(res[w]["kappa (r x u10)"])
    prediction = ("holds" if kc == "above" else "reversed" if kc == "below" else "suggestive" if kw == "above"
                  else "not shown")
    pre = {"above": "cash built as the pools fill", "below": "cash run down as the pools fill"}.get(
        _side(res["dc"]["gamma (u10)"]), "neither")
    out = {"cash": cash, "withdrawals": out_, "allocators": allocators, "prediction": prediction,
           "as the pools fill": pre}
    if paper:
        week = (weekly_res is not None and weekly_res["dc"]["theta at mean U"]["value"] > 0
                and weekly_res["dc"]["kappa (r x u10)"]["value"] > 0)
        kept = res["dc"]["theta at the 90th percentile of U"]["value"]
        go = allocators == "hoard" and prediction == "holds" and week and bool(kept >= GO_CASH)
        section = (allocators in SECTION or prediction in ("holds", "suggestive")
                   or pre == "cash built as the pools fill")
        out["weekly check agrees"] = week
        out["cash kept per $1 redeemed, 90th percentile of U"] = kept
        out["for the paper"] = "go" if go else "no-go, but a section" if section else "no-go"
    return out


# ---------------------------------------------------------------------------------------------- tables


def table(res: dict, outcomes=("w", "dc")) -> pd.DataFrame:
    rows = {(EQUATIONS[y], k): res[y][k] for y in outcomes for k in STATS}
    return pd.DataFrame(rows).T[["value", "se", "t", "lower", "upper", "p", "against"]]


def _fmt(st: dict) -> str:
    return "n/a" if not np.isfinite(st["value"]) else f"{st['value']:.3f} ({st['lower']:.3f} to {st['upper']:.3f})"


def check_table(checks: dict) -> pd.DataFrame:
    """One row per check: the cash and withdrawal responses at mean U and their kappa (each with its 95% interval),
    the readings, and the sample."""
    rows = {}
    for name, r in checks.items():
        if "error" in r:
            rows[name] = {"note": r["error"]}
            continue
        w = "nw" if "nw" in r else "w"
        rd = reading(r, w=w, paper=False)
        rows[name] = {"cash per $1 redeemed (mean U)": _fmt(r["dc"]["theta at mean U"]),
                      "kappa_C": _fmt(r["dc"]["kappa (r x u10)"]),
                      "withdrawn per $1 redeemed (mean U)": _fmt(r[w]["theta at mean U"]),
                      "kappa_W": _fmt(r[w]["kappa (r x u10)"]), "allocators": rd["allocators"],
                      "prediction": rd["prediction"], "vault-days": r["vault-days"], "vaults": r["vaults"]}
    return pd.DataFrame(rows).T


def curve(res: dict, s: pd.DataFrame, points: int = 25) -> pd.DataFrame:
    """The cash kept (theta_C + kappa_C u10) and the extra withdrawn (theta_W + kappa_W u10 - 1) per dollar
    redeemed, with their 95% intervals, over u10 from the sample's 5th to its 95th percentile."""
    grid = np.linspace(s["u10"].quantile(0.05), s["u10"].quantile(0.95), points)
    out = []
    for u in grid:
        c = res["dc"]["fit"].stat({"r": 1.0, "r_u": u})
        w = res["w"]["fit"].stat({"r": 1.0, "r_u": u}, 1.0)
        out.append({"U": u / 10, "cash kept": c["value"], "cash lower": c["lower"], "cash upper": c["upper"],
                    "extra withdrawn": w["value"] - 1, "extra lower": w["lower"] - 1, "extra upper": w["upper"] - 1})
    return pd.DataFrame(out)


def kinds_table(vaults: pd.DataFrame, d: pd.DataFrame, s: pd.DataFrame, start, end) -> pd.DataFrame:
    """The vaults by kind: how many, how many in the sample, and their redemptions and withdrawals from the pools in
    the window, in $m (at the asset's price at the day's start)."""
    w = d[(d["day"] >= start) & (d["until"] <= end)]
    k = w["vault"].map(vaults["kind"])
    usd = w["price"]
    out = pd.DataFrame({"vaults": vaults["kind"].value_counts(),
                        "in the sample": s.groupby(s["vault"].map(vaults["kind"]))["vault"].nunique(),
                        "redeemed ($m)": (w["R"] * usd).groupby(k).sum() / 1e6,
                        "withdrawn from the pools ($m)": (w["W"] * usd).groupby(k).sum() / 1e6})
    out = out.reindex(["allocator", "wrapper", "no pool of its own asset", "no decimals"]).fillna(0)
    return out.astype({"vaults": int, "in the sample": int})


def largest(s: pd.DataFrame, vaults: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """The `n` allocators of the sample that redeemed the most dollars: their label, vault-days, what they redeemed
    and withdrew from the pools ($m), their median idle cash over total assets and whether they are closed."""
    usd = s["price"]
    g = s.assign(r_usd=s["R"] * usd, w_usd=s["W"] * usd, idle=s["C_prev"] / s["TA_prev"]).groupby("vault")
    t = pd.DataFrame({"vault-days": g.size(), "redeemed ($m)": g["r_usd"].sum() / 1e6,
                      "withdrawn from the pools ($m)": g["w_usd"].sum() / 1e6, "idle cash / total assets, median":
                      g["idle"].median()})
    t = t.join(vaults[["detail", "closed", "borrower"]]).sort_values("redeemed ($m)", ascending=False).head(n)
    return t[["detail", "vault-days", "redeemed ($m)", "withdrawn from the pools ($m)",
              "idle cash / total assets, median", "closed", "borrower"]]


def describe(s: pd.DataFrame, d: pd.DataFrame, all_usd: float, start, end) -> pd.Series:
    """The sample: its size, flows, idle cash and utilisation, and its withdrawals beside all the study's."""
    w = d[(d["day"] >= start) & (d["until"] <= end)]
    mine = float((s["W"] * s["price"]).sum())
    r20 = float((w["W"] * w["price"]).sum())
    return pd.Series({
        "vaults": s["vault"].nunique(), "vault-days": len(s), "days": s["day"].nunique(),
        "redeemed ($m)": (s["R"] * s["price"]).sum() / 1e6, "deposited ($m)": (s["D"] * s["price"]).sum() / 1e6,
        "withdrawn from the pools ($m)": mine / 1e6, "supplied to the pools ($m)": (s["S"] * s["price"]).sum() / 1e6,
        "vault-days with redemptions": (s["R"] > 0).mean(), "vault-days with withdrawals": (s["W"] > 0).mean(),
        "idle cash / total assets, median": (s["C_prev"] / s["TA_prev"]).median(),
        "U: mean": (s["u10"] / 10).mean(), "U: 10th percentile": (s["u10"] / 10).quantile(0.1),
        "U: 90th percentile": (s["u10"] / 10).quantile(0.9),
        "exposure with a utilisation, mean": s["coverage"].mean(),
        "the sample's withdrawals / all the study's": mine / all_usd if all_usd else NAN,
        "every R20 vault's withdrawals / all the study's": r20 / all_usd if all_usd else NAN})


def layers(settings, start: pd.Timestamp, end: pd.Timestamp, state: pd.DataFrame) -> pd.DataFrame:
    """The liquidity layers (R15's `liquidity_layer`), described apart: by layer and band of the pool's utilisation
    at the day's start, the pool-days held, the mean balance, what was withdrawn and supplied (each transaction's net
    in the pool), net withdrawals over balances, and the share of pool-days with a net withdrawal."""
    lab = _read(settings, LABELS, (), "DISTINCT lower(t.address) AS address, t.detail", "t.type = 'liquidity_layer'",
                columns=["address", "detail"])
    if lab.empty:
        return pd.DataFrame()
    names = lab.drop_duplicates("address").set_index("address")["detail"].fillna("").str.split(" — ").str[0]
    rows = ledger(settings, list(names.index))
    if rows.empty:
        return pd.DataFrame()
    by = ("owner", "market", "reserve")
    f = pool_flows(rows, by=by)
    pools = rows[list(by)].drop_duplicates()
    days = pd.DataFrame({"day": pd.date_range(start, end - DAY, freq="D")})
    days["day"] = _utc(days["day"])
    g = pools.merge(days, how="cross")
    g["B"] = positions(rows, g.assign(at=g["day"]))
    g = g.merge(f, on=[*by, "day"], how="left").merge(state, on=["market", "reserve", "day"], how="left")
    for c in ("W", "S"):
        g[c] = pd.to_numeric(g[c], errors="coerce").fillna(0.0)
    g = g[((g["B"] > 0) | (g["W"] > 0) | (g["S"] > 0)) & g["utilisation"].notna()].copy()
    g["band"] = pd.cut(g["utilisation"], BANDS, right=False, labels=BAND_NAMES)
    g["layer"] = g["owner"].map(names)
    p = g["price_usd"]
    g["b_usd"], g["w_usd"], g["s_usd"] = g["B"] * p, g["W"] * p, g["S"] * p
    t = g.groupby(["layer", "band"], observed=True).agg(
        **{"pool-days": ("B", "size"), "balance, mean ($m)": ("b_usd", "mean"), "withdrawn ($m)": ("w_usd", "sum"),
           "supplied ($m)": ("s_usd", "sum"), "_b": ("b_usd", "sum")})
    t["net withdrawn / balance, per day"] = (t["withdrawn ($m)"] - t["supplied ($m)"]) / t["_b"]
    t["pool-days with a net withdrawal"] = (g["W"] > g["S"]).groupby([g["layer"], g["band"]], observed=True).mean()
    for c in ("balance, mean ($m)", "withdrawn ($m)", "supplied ($m)"):
        t[c] = t[c] / 1e6
    return t.drop(columns="_b")


# ---------------------------------------------------------------------------------------------- the run


def run(settings, window: str = "confirmatory") -> dict:
    """The analysis on the window: the vaults by kind, the sample, the two regressions and their readings, the
    checks, the response curve, and the liquidity layers apart."""
    common.check_window(settings, window)
    start, end = data.windows(settings)[window]
    b = build(settings)
    d, vaults = b["days"], b["vaults"]
    s = sample(d, vaults["kind"], start, end)
    main = estimate(s)
    ws = sample(weekly(d), vaults["kind"], start, end)
    closed = set(vaults.index[vaults["closed"].fillna(False).astype(bool)])
    top = (s["R"] * s["price"]).groupby(s["vault"]).sum().idxmax()
    trials = {"net of supplies": lambda: {**estimate(s, ("nw",)), "dc": main["dc"]},
              "weekly": lambda: estimate(ws),
              "without borrowers": lambda: estimate(s[~s["vault"].isin(b["borrowers"])].reset_index(drop=True)),
              "closed vaults": lambda: estimate(s[s["vault"].isin(closed)].reset_index(drop=True)),
              "$10m or more": lambda: estimate(s[s["ta_prev_usd"] >= LARGE_USD].reset_index(drop=True)),
              "winsorised": lambda: estimate(winsorised(s)),
              "without the largest": lambda: estimate(s[s["vault"] != top].reset_index(drop=True))}
    checks = {}
    for name, trial in trials.items():
        try:
            checks[name] = trial()
        except ValueError as e:
            checks[name] = {"error": str(e)}
    weekly_res = None if "error" in checks["weekly"] else checks["weekly"]
    return {"window": window, "vaults": vaults, "kinds": kinds_table(vaults, d, s, start, end),
            "attrition": attrition(d, vaults["kind"], start, end),
            "describe": describe(s, d, withdrawn_usd(settings, start, end), start, end),
            "largest": largest(s, vaults), "sample": s,
            "main": main, "table": table(main), "reading": reading(main, weekly_res), "checks": checks,
            "check table": check_table(checks), "curve": curve(main, s), "layers": layers(settings, start, end,
                                                                                        b["state"])}
