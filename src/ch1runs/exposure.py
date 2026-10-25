"""Chunk 9: exposure shares (D4) and the debt pushed near liquidation, the base of S2.

Every day at 00:00 UTC (the state at the end of B(T) for the day's first hour T; the design's "end of the previous
UTC day"), each borrower's positions in a market are read from D2 and valued at the protocol's oracle prices
then (R05; R07 for Compound v3), and held fixed for the day (docs/decisions.md, 25 October 2026):

* a borrower's collateral is what counts in its health factor: Aave-family reserves it uses as collateral, at the
  liquidation threshold that applies to it (the e-mode category's where the category counts the asset, else the
  reserve's; emode.py); in Compound v3, every collateral asset at its liquidation collateral factor;
* each borrower's debt in a pool is split across its collateral in proportion to value x liquidation threshold
  (the design's rule). Debt with no collateral that counts is backed by nothing (`collateral` ""): it is lost
  already and moves with no price;
* D4 (`derived/D4_exposure_daily/market=<m>/month=YYYY-MM/`), one row per pool (the debt asset), collateral
  and day: the pool's debt, the debt the collateral backs and its share of the pool's debt (the design's s), the
  part held by borrowers within 5% of liquidation (health factor below 1.05) and the number of borrowers;
* D4_near_liquidation (`derived/D4_near_liquidation/market=<m>/month=YYYY-MM/`), one row per pool and hour: the
  day's positions, valued at market prices at 00:00 (D5's price at the snapshot; the protocol's oracle where an
  asset has none) and moved from then by each asset's market log returns (D5; an hour without a return moves
  nothing, an hour without a market return moves by the oracle's: the design's robustness rule for assets without a
  market price, which keeps an unpriced asset from standing still in dollars while the rest move), give each
  borrower's health factor at every hour's start; `zone` is the share of the pool's debt
  within 5% of liquidation (the design's base of S2) at the hour's start, `zone_in` the share that enters that
  zone during the hour for the first time since 00:00 (debt whose price bounces out of the zone and back in counts
  once a day) and `zone_out` the share that leaves it. `liq*` does the same for debt open to
  liquidation (health factor below 1) and `under*` for debt whose collateral, at its value, is worth less than
  it (underwater). The `*_oracle` columns value the positions at the oracles' prices and move them by the
  oracles' returns, the design's check. S2 is built from them in the panel (D6), missing where assets without a
  market price make up more than 5% of a pool's exposure.

Health factors are those of the protocols: collateral at its threshold over all of the borrower's debt in the
market, then moved by returns. Interest over the day is left out. The market version starts from market prices
rather than the oracles' (corrected on 25 October 2026, docs/decisions.md): where an oracle holds an asset away
from its market (an exchange-rate oracle in a depeg), starting each day from the oracle would put the gap back to
zero at every midnight, and the same debt would be pushed into liquidation again each day. For the same reason
debt counts as entering a zone once a day: in a thin market a price that jumps for an hour and falls back would
otherwise push the same debt in again.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.emode import R04, EModes
from ch1runs.positions import D2
from ch1runs.returns import D5
from ch1runs.state import TABLE as R05
from ch1runs.util import iter_months, month_key, month_start, next_month_start, to_unix, unix_seconds

log = logging.getLogger("ch1runs.exposure")

D4 = "derived/D4_exposure_daily"
D4_HOURLY = "derived/D4_near_liquidation"
RULES = 2  # 2: from market prices at 00:00, unpriced hours moved by the oracle, entries once a day (25 Oct 2026)
NEAR_HF = 1.05
HOUR = 3600
DAY = 86400
RAY = 1e27
WAD = 1e18
COMET_INDEX = 1e15
_TS = pa.timestamp("s", tz="UTC")
UNBACKED = ""

D4_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("collateral", pa.string(), nullable=False),
    pa.field("day", pa.date32(), nullable=False),
    pa.field("snapshot_utc", _TS, nullable=False),
    pa.field("pool_debt_usd", pa.float64(), nullable=False),
    pa.field("backed_usd", pa.float64(), nullable=False),
    pa.field("share", pa.float64(), nullable=False),
    pa.field("near_liquidation_usd", pa.float64(), nullable=False),
    pa.field("borrowers", pa.int64(), nullable=False),
])
HOURLY_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("snapshot_utc", _TS, nullable=False),
    pa.field("pool_debt_usd", pa.float64(), nullable=False),
    pa.field("borrowers", pa.int64(), nullable=False),
    *[pa.field(f"{z}{part}{src}", pa.float64(), nullable=False)
      for src in ("", "_oracle") for z in ("zone", "liq", "under") for part in ("", "_in", "_out")],
])


# ---------------------------------------------------------------------------- inputs

def _floats(col) -> np.ndarray:
    """A decimal or string column of amounts as floats (null as 0)."""
    if pa.types.is_decimal(col.type) or pa.types.is_integer(col.type) or pa.types.is_floating(col.type):
        return pc.fill_null(pc.cast(col, pa.float64()), 0.0).to_numpy(zero_copy_only=False).astype(float)
    return np.array([float(x) if x is not None else 0.0 for x in col.to_pylist()])


def _at_snapshot(store, path, columns: list[str]) -> dict[int, pa.Table]:
    """A monthly state table's rows by boundary (unix seconds), for the boundaries at midnight."""
    if not path.is_file():
        return {}
    t = store.read(path, columns=["snapshot_utc", *columns])
    s = unix_seconds(t.column("snapshot_utc"))
    keep = s % DAY == 0
    t, s = t.filter(pa.array(keep)), s[keep]
    out = {}
    for day in np.unique(s):
        out[int(day)] = t.filter(pa.array(s == day))
    return out


class Returns:
    """D5's hourly log returns (market and oracle) of the month, by asset, and its market prices at midnight."""

    def __init__(self, store, month: str):
        path = store.partition(D5, month=month)
        self.path = path if path.is_file() else None
        self.market: dict[str, dict[int, float]] = defaultdict(dict)
        self.oracle: dict[str, dict[int, float]] = defaultdict(dict)
        self.midnight: dict[str, dict[int, float]] = defaultdict(dict)
        if self.path is None:
            return
        t = store.read(path, columns=["asset", "hour_utc", "log_return", "oracle_return", "price_usd"])
        assets = t.column("asset").to_pylist()
        hours = unix_seconds(t.column("hour_utc")).tolist()
        r = t.column("log_return").to_numpy(zero_copy_only=False).astype(float)
        o = t.column("oracle_return").to_numpy(zero_copy_only=False).astype(float)
        p = t.column("price_usd").to_numpy(zero_copy_only=False).astype(float)
        for a, h, x, y, q in zip(assets, hours, r, o, p, strict=True):
            if not np.isnan(x):
                self.market[a][h] = float(x)
            if not np.isnan(y):
                self.oracle[a][h] = float(y)
            if h % DAY == 0 and np.isfinite(q) and q > 0:
                self.midnight[a][h] = float(q)

    def cumulative(self, assets: list[str], start: int, hours: int, oracle: bool = False,
                   fill: bool = False) -> np.ndarray:
        """assets x (hours + 1): the log move of each asset from `start` to each of the next boundaries (an hour
        without a return moves nothing; with `fill`, an hour without a market return moves by the oracle's)."""
        book = self.oracle if oracle else self.market
        out = np.zeros((len(assets), hours + 1))
        for i, a in enumerate(assets):
            r = book.get(a, {})
            o = self.oracle.get(a, {}) if fill and not oracle else {}
            if r or o:
                steps = np.array([r.get(t, o.get(t, 0.0)) for t in range(start, start + hours * HOUR, HOUR)])
                out[i, 1:] = np.cumsum(steps)
        return out

    def to_market(self, assets: list[str], day: int, used: np.ndarray) -> tuple[np.ndarray, int]:
        """Per asset, its market price at `day` (00:00) over the dollar price the snapshot used (the protocol's
        oracle), 1 where either is missing; and how many are missing."""
        f = np.ones(len(assets))
        missing = 0
        for i, a in enumerate(assets):
            q = self.midnight.get(a, {}).get(day)
            if q is not None and np.isfinite(used[i]) and used[i] > 0:
                f[i] = q / used[i]
            else:
                missing += 1
        return f, missing


# ---------------------------------------------------------------------------- one snapshot

def _live(t: pa.Table, block: int) -> pa.Table:
    """D2 rows open at the end of `block`."""
    vf, vt = t.column("valid_from_block"), t.column("valid_to_block")
    return t.filter(pc.and_(pc.less_equal(vf, block), pc.or_kleene(pc.is_null(vt), pc.greater(vt, block))))


def aave_snapshot(rows: pa.Table, r05: pa.Table, modes: EModes, block: int, stats: Counter):
    """(reserves, owners' collateral at threshold x value, owners' debt, both in dollars by reserve, and each
    reserve's oracle price in dollars a token) for the borrowers of an Aave-family market at the end of `block`."""
    f = {r["reserve"].lower(): r for r in r05.to_pylist()}
    reserve = np.asarray(rows.column("reserve").to_pylist(), dtype=object)
    owner = np.asarray(rows.column("owner").to_pylist(), dtype=object)
    kind = np.asarray(rows.column("kind").to_pylist(), dtype=object)
    sel = kind == "reserve"
    reserve, owner = reserve[sel], owner[sel]
    supply = _floats(rows.column("supply").filter(pa.array(sel)))
    vdebt = _floats(rows.column("variable_debt").filter(pa.array(sel)))
    sdebt = _floats(rows.column("stable_debt").filter(pa.array(sel)))
    coll_on = np.asarray(pc.fill_null(rows.column("collateral_on").filter(pa.array(sel)), False)
                         .to_numpy(zero_copy_only=False), dtype=bool)
    emode = np.asarray(pc.fill_null(rows.column("emode").filter(pa.array(sel)), 0).to_numpy(zero_copy_only=False),
                       dtype=np.int64)
    names = sorted(set(reserve.tolist()))
    k_of = {r: i for i, r in enumerate(names)}
    rk = np.array([k_of[r] for r in reserve], dtype=np.int64)
    ni, nvd, usd, lt, legacy = (np.zeros(len(names)) for _ in range(5))
    priced = np.zeros(len(names), dtype=bool)
    for r, i in k_of.items():
        x = f.get(r)
        if x is None or x["price"] is None or not x["base_currency_unit"] or not int(x["base_currency_unit"]) or \
                x["decimals"] is None:
            continue
        priced[i] = True
        usd[i] = int(x["price"]) / int(x["base_currency_unit"]) / 10 ** int(x["decimals"])
        ni[i] = int(x["normalized_income"]) / RAY if x["normalized_income"] is not None else 1.0
        nvd[i] = int(x["normalized_variable_debt"]) / RAY if x["normalized_variable_debt"] is not None else 1.0
        lt[i] = x["liquidation_threshold_bps"] or 0
        legacy[i] = x["emode_category_legacy"] or 0
    unpriced = ~priced[rk]
    if unpriced.any():
        stats["positions_without_a_price"] += int(unpriced.sum())
    debt_usd = np.where(priced[rk], (vdebt * nvd[rk] + sdebt) * usd[rk], 0.0)
    supply_usd = np.where(priced[rk], supply * ni[rk] * usd[rk], 0.0)
    # the threshold that applies, once per (category, reserve)
    thr = np.zeros(len(rk))
    use = coll_on & (supply > 0) & priced[rk]
    for cat, k in set(zip(emode[use].tolist(), rk[use].tolist(), strict=True)):
        value = modes.threshold(cat, names[k], block, int(lt[k]), legacy=int(legacy[k]))
        thr[use & (emode == cat) & (rk == k)] = value / 1e4
    weighted = np.where(use, supply_usd * thr, 0.0)
    raw = np.where(use & (thr > 0), supply_usd, 0.0)
    borrowers = sorted(set(owner[debt_usd > 0].tolist()))
    unit = np.array([usd[i] * 10 ** int(f[r]["decimals"]) if priced[i] else np.nan for r, i in k_of.items()])
    return names, owner, rk, weighted, raw, debt_usd, borrowers, unit


def comet_snapshot(rows: pa.Table, r07: pa.Table, collateral: pa.Table, base: str, base_decimals: int,
                   base_usd: float | None, stats: Counter):
    """The same for a Compound v3 market: the base asset and its collateral, in dollars (the market's prices,
    turned into dollars through the base asset's Aave oracle price)."""
    s = r07.to_pylist()[0] if r07.num_rows else None
    if s is None or s["base_borrow_index"] is None or not s["base_price"]:
        stats["snapshots_without_state"] += 1
        return [], np.array([]), np.array([], dtype=np.int64), np.array([]), np.array([]), np.array([]), [], \
            np.array([])
    unit_usd = (base_usd / (int(s["base_price"]) / 1e8)) if base_usd else None
    if unit_usd is None:
        stats["snapshots_without_a_dollar_price"] += 1
        unit_usd = 1.0
    reserve = np.asarray(rows.column("reserve").to_pylist(), dtype=object)
    owner = np.asarray(rows.column("owner").to_pylist(), dtype=object)
    kind = np.asarray(rows.column("kind").to_pylist(), dtype=object)
    supply = _floats(rows.column("supply"))
    vdebt = _floats(rows.column("variable_debt"))
    params = {r["asset"].lower(): r for r in collateral.to_pylist()}
    names = sorted({base, *[r for r, k in zip(reserve, kind, strict=True) if k == "collateral"]})
    k_of = {r: i for i, r in enumerate(names)}
    rk = np.array([k_of.get(r, -1) for r in reserve], dtype=np.int64)
    debt_usd = np.where(kind == "base", vdebt * (int(s["base_borrow_index"]) / COMET_INDEX) / 10**base_decimals
                        * (int(s["base_price"]) / 1e8) * unit_usd, 0.0)
    weighted, raw = np.zeros(len(rk)), np.zeros(len(rk))
    unit = np.full(len(names), np.nan)
    unit[k_of[base]] = int(s["base_price"]) / 1e8 * unit_usd
    for r, i in k_of.items():
        if r == base:
            continue
        p = params.get(r)
        sel = (rk == i) & (kind == "collateral")
        if p is None or p["price"] is None or not p["scale"]:
            if sel.any():
                stats["positions_without_a_price"] += int(sel.sum())
            continue
        factor = int(p["liquidate_collateral_factor"] or 0) / WAD
        price = int(p["price"]) / 1e8 * unit_usd / int(p["scale"])
        unit[i] = int(p["price"]) / 1e8 * unit_usd
        weighted[sel] = supply[sel] * price * factor
        if factor > 0:
            raw[sel] = supply[sel] * price
    borrowers = sorted(set(owner[debt_usd > 0].tolist()))
    return names, owner, rk, weighted, raw, debt_usd, borrowers, unit


def shares(names, owner, rk, weighted, raw, debt_usd, borrowers):
    """Matrices for the borrowers, borrowers x reserves, in dollars: collateral at its threshold (C), collateral at
    its value (V; what counts as collateral only) and debt (D)."""
    b_of = {o: i for i, o in enumerate(borrowers)}
    bi = np.array([b_of.get(o, -1) for o in owner], dtype=np.int64)
    n_b, n_r = len(borrowers), len(names)
    C, V, D = np.zeros((n_b, n_r)), np.zeros((n_b, n_r)), np.zeros((n_b, n_r))
    ok = (bi >= 0) & (rk >= 0)
    np.add.at(C, (bi[ok], rk[ok]), weighted[ok])
    np.add.at(V, (bi[ok], rk[ok]), raw[ok])
    np.add.at(D, (bi[ok], rk[ok]), debt_usd[ok])
    return C, V, D


def day_rows(market: str, names: list[str], C: np.ndarray, D: np.ndarray, day: int):
    """D4's rows for one market and day."""
    c, d = C.sum(axis=1), D.sum(axis=1)
    backed = c > 0
    W = np.zeros_like(C)
    W[backed] = C[backed] / c[backed, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        hf = np.where(d > 0, c / d, np.inf)
    near = hf < NEAR_HF
    B = D.T @ W
    Bn = (D * near[:, None]).T @ W
    counts = (D > 0).T.astype(float) @ (W > 0).astype(float)
    pool = D.sum(axis=0)
    rows = []
    date = np.datetime64(day, "s").astype("datetime64[D]").astype(object)
    for j in np.flatnonzero(pool > 0):
        for k in np.flatnonzero(B[j] > 0):
            rows.append((market, names[j], names[k], date, day, float(pool[j]), float(B[j, k]),
                         float(B[j, k] / pool[j]), float(Bn[j, k]), round(counts[j, k])))
        lost = D[~backed, j].sum()
        if lost > 0:
            rows.append((market, names[j], UNBACKED, date, day, float(pool[j]), float(lost), float(lost / pool[j]),
                         float(D[~backed & near, j].sum()), int(((D[:, j] > 0) & ~backed).sum())))
    return rows


ZONES = ("zone", "liq", "under")  # within 5% of liquidation; liquidatable; collateral worth less than the debt


def hour_rows(market: str, names: list[str], C: np.ndarray, V: np.ndarray, D: np.ndarray, day: int, hours: int,
              returns: Returns, to_market: np.ndarray | None = None) -> list[tuple]:
    """D4_near_liquidation's rows for one market and day: for each pool and hour, the share of its debt held by
    borrowers within 5% of liquidation (health factor below 1.05) at the hour's start, and the shares that enter
    that zone in the hour for the first time since 00:00 (a borrower whose price bounces out of the zone and back
    counts once a day) and that leave it, as the day's positions are moved by the returns; the same for borrowers
    open to liquidation (below 1) and for those whose collateral is worth less than their debt (underwater:
    collateral at its value, no threshold). Market prices and returns first (`to_market`: each reserve's market
    price over the oracle price C, V and D are valued at; an hour without a market return moves by the oracle's),
    then the oracles'. The shares are of the pool's debt at the oracles' prices."""
    pool = D.sum(axis=0)
    pools = np.flatnonzero(pool > 0)
    if not len(pools) or not hours:
        return []
    f = np.ones(len(names)) if to_market is None else to_market
    cols = []
    for oracle in (False, True):
        start = (C, V, D) if oracle else (C * f, V * f, D * f)
        G = np.exp(returns.cumulative(names, day, hours, oracle=oracle, fill=not oracle))
        c, v, d = (x @ G for x in start)                                    # borrowers x (hours + 1)
        with np.errstate(divide="ignore", invalid="ignore"):
            hf, cover = np.where(d > 0, c / d, np.inf), np.where(d > 0, v / d, np.inf)
        for z in (hf < NEAR_HF, hf < 1.0, cover < 1.0):
            ever = np.logical_or.accumulate(z, axis=1)                      # in the zone at some point since 00:00
            enter = z[:, 1:] & ~ever[:, :-1]                                # entering for the first time that day
            leave = ~z[:, 1:] & z[:, :-1]
            cols += [(D.T @ z[:, :-1])[pools] / pool[pools, None], (D.T @ enter)[pools] / pool[pools, None],
                     (D.T @ leave)[pools] / pool[pools, None]]
    n = (D > 0).sum(axis=0)
    rows = []
    for a, j in enumerate(pools):
        for h in range(hours):
            rows.append((market, names[j], day + h * HOUR, day, float(pool[j]), int(n[j]),
                         *(float(x[a, h]) for x in cols)))
    return rows


def _table(rows: list[tuple], schema: pa.Schema, ts: tuple[str, ...]) -> pa.Table:
    cols = list(zip(*rows, strict=True)) if rows else [[] for _ in schema]
    data = {}
    for f, values in zip(schema, cols, strict=True):
        if f.name in ts:
            data[f.name] = pa.array(list(values), pa.int64()).cast(_TS)
        else:
            data[f.name] = pa.array(list(values), f.type)
    return pa.table(data, schema=schema)


# ---------------------------------------------------------------------------- one market-month

_D2_COLUMNS = ["owner", "reserve", "kind", "valid_from_block", "valid_to_block", "supply", "variable_debt",
               "stable_debt", "collateral_on", "emode"]
_R05_COLUMNS = ["reserve", "price", "base_currency_unit", "decimals", "normalized_income",
                "normalized_variable_debt", "liquidation_threshold_bps", "emode_category_legacy"]


def _days(settings, hour_index, month: str) -> list[int]:
    lo = max(to_unix(month_start(month)), to_unix_date(settings.state_start), hour_index.first_unix)
    hi = min(to_unix(next_month_start(month)), to_unix_date(settings.extraction_end) + DAY)
    return [t for t in hour_index.boundaries(lo, hi) if t % DAY == 0]


def to_unix_date(day) -> int:
    from ch1runs.util import midnight_utc

    return to_unix(midnight_utc(day))


def month_inputs(settings, store, market: str, month: str, comet: dict | None) -> list:
    prev = month_key(to_unix(month_start(month)) - 1)
    paths = [store.partition(D2, market=market, month=m) for m in (prev, month)]
    paths.append(store.partition(D5, month=month))
    if comet is None:
        paths.append(store.partition(R05, market=market, month=month))
        paths += [p for p in sorted((store.root / R04 / f"market={market}").glob("month=*/part-0.parquet"))
                  if p.parent.name.split("=")[1] <= month]
        paths.append(store.file("registry", "reserves.parquet"))
    else:
        from ch1runs.comet import MARKETS_FILE, R07, R07_COLLATERAL

        paths += [store.partition(R07, month=month), store.partition(R07_COLLATERAL, month=month),
                  store.file(*MARKETS_FILE)]
        paths += [store.partition(R05, market=m, month=month) for m in ("aave_core", "sparklend", "aave_prime")]
    return [p for p in paths if p.is_file()]


def _digest(store, paths: list, extra: dict) -> str:
    items = sorted({store.relative(p): store.manifest(p).get("sha256") for p in paths}.items())
    return hashlib.sha256(json.dumps({"inputs": items, **extra}, sort_keys=True, default=str).encode()).hexdigest()


def _rules() -> dict:
    return {"rules": RULES, "near_hf": NEAR_HF}


def _base_usd(store, month: str, base: str) -> dict[int, float]:
    """The base asset's dollar price at each midnight: Aave Core's oracle, else SparkLend's, else Aave Prime's."""
    out: dict[int, float] = {}
    for m in ("aave_core", "sparklend", "aave_prime"):
        for day, t in _at_snapshot(store, store.partition(R05, market=m, month=month),
                                   ["reserve", "price", "base_currency_unit"]).items():
            if day in out:
                continue
            for r in t.to_pylist():
                if r["reserve"].lower() == base and r["price"] and r["base_currency_unit"]:
                    out[day] = int(r["price"]) / int(r["base_currency_unit"])
    return out


def build_month(settings, store, hour_index, market: str, month: str, *, comet: dict | None = None,
                modes: EModes | None = None, force: bool = False) -> dict[str, Any]:
    days = _days(settings, hour_index, month)
    if not days:
        return {"market": market, "month": month, "status": "no days"}
    paths = month_inputs(settings, store, market, month, comet)
    digest = _digest(store, paths, {**_rules(), "market": market, "month": month})
    out_daily, out_hourly = store.partition(D4, market=market, month=month), store.partition(D4_HOURLY, market=market,
                                                                                            month=month)
    if not force and all(store.is_complete(p, {"digest": digest}) for p in (out_daily, out_hourly)):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    if not store.partition(D5, month=month).is_file():
        raise SystemExit(f"D5 for {month} is missing: run `ch1runs returns` first")
    d2 = {}
    for m in {month_key(d - 1) for d in days}:
        p = store.partition(D2, market=market, month=m)
        d2[m] = store.read(p, columns=_D2_COLUMNS) if p.is_file() else None
    returns = Returns(store, month)
    stats: Counter = Counter()
    if comet is None:
        r05 = _at_snapshot(store, store.partition(R05, market=market, month=month), _R05_COLUMNS)
    else:
        from ch1runs.comet import R07, R07_COLLATERAL

        r07 = _at_snapshot(store, store.partition(R07, month=month), ["market", "base_borrow_index", "base_price"])
        coll = _at_snapshot(store, store.partition(R07_COLLATERAL, month=month),
                            ["market", "asset", "price", "scale", "liquidate_collateral_factor"])
        base_usd = _base_usd(store, month, comet["base_token"].lower())
    daily, hourly = [], []
    month_end = to_unix(next_month_start(month))
    for day in days:
        table = d2.get(month_key(day - 1))
        if table is None:
            stats["days_without_d2"] += 1
            continue
        block = hour_index.block_before(day)
        rows = _live(table, block)
        if comet is None:
            state = r05.get(day)
            if state is None:
                stats["days_without_state"] += 1
                continue
            names, owner, rk, weighted, raw, debt_usd, borrowers, unit = aave_snapshot(rows, state, modes, block,
                                                                                       stats)
        else:
            s7 = r07.get(day)
            c7 = coll.get(day)
            if s7 is None or c7 is None:
                stats["days_without_state"] += 1
                continue
            s7 = s7.filter(pc.equal(s7.column("market"), market))
            c7 = c7.filter(pc.equal(c7.column("market"), market))
            names, owner, rk, weighted, raw, debt_usd, borrowers, unit = comet_snapshot(
                rows, s7, c7, comet["base_token"].lower(), int(comet["base_decimals"]), base_usd.get(day), stats)
        if not borrowers:
            continue
        C, V, D = shares(names, owner, rk, weighted, raw, debt_usd, borrowers)
        daily += day_rows(market, names, C, D, day)
        hours = sum(1 for h in range(24) if day + h * HOUR < month_end and day + (h + 1) * HOUR <= hour_index.last_unix)
        to_market, at_oracle = returns.to_market(names, day, unit)
        stats["reserve_days_valued_at_the_oracle_for_want_of_a_market_price"] += at_oracle
        hourly += hour_rows(market, names, C, V, D, day, hours, returns, to_market)
        stats["borrower_days"] += len(borrowers)
    t1 = _table(daily, D4_SCHEMA, ("snapshot_utc",))
    t2 = _table(hourly, HOURLY_SCHEMA, ("hour_utc", "snapshot_utc"))
    params = {"market": market, "month": month, "digest": digest, **_rules(), "days": len(days), "rows": t1.num_rows,
              "hourly_rows": t2.num_rows, "stats": dict(sorted(stats.items()))}
    store.write(t1, out_daily, name="D4_exposure_daily", params=params, inputs=paths)
    store.write(t2, out_hourly, name="D4_near_liquidation", params=params, inputs=paths)
    log.info("D4 %s %s: %d pool-collateral-days, %d pool-hours", market, month, t1.num_rows, t2.num_rows)
    return {"market": market, "month": month, "status": "built", "rows": t1.num_rows, "hourly_rows": t2.num_rows}


def build_exposure(settings, store, hour_index, *, markets: list[str] | None = None, months: list[str] | None = None,
                   force: bool = False) -> list[dict[str, Any]]:
    from ch1runs.positions import market_months

    names = list(settings.markets) + list(settings.comets)
    chosen = markets or names
    comets = {}
    if any(m in settings.comets for m in chosen):
        from ch1runs.comet import CometRegistry

        reg = CometRegistry.from_store(store)
        comets = {m: reg.market(m) for m in chosen if m in settings.comets}
    every = iter_months(settings.state_start, settings.extraction_end)
    out = []
    for market in chosen:
        have = set(market_months(settings, store, market))
        modes = EModes(store, market) if market in settings.markets else None
        for month in months or every:
            if month not in have:
                continue
            out.append(build_month(settings, store, hour_index, market, month, comet=comets.get(market), modes=modes,
                                   force=force))
    return out
