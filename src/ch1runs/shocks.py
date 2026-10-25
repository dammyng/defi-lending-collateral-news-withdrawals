"""Chunk 9: the panel's shocks (D6_shocks), kept apart from its outcomes for the blinding (docs/decisions.md,
25 October 2026): until gate G2 only the analysis loader joins this table with D6_outcomes, shifting it by the
secret number of days; no check reads both.

`derived/D6_shocks/market=<m>/month=YYYY-MM/part-0.parquet`, one row per pool and hour t, for the pools with state
that month (as in D6_state), all in per cent:

* `s1`: the design's S_jt = 100 x max(0, -sum_k s_jk,d * dlog(P_k,t / P_j,t)): the hour's adverse move in the
  value of the pool's collateral relative to its asset, weighted by the shares of the pool's debt each collateral
  backed at 00:00 that day (D4; debt backed by nothing moves with no price) and market prices (D5).
  `favourable`: the mirror image, the design's placebo. `s1_oracle`: the same with the oracles' returns (the
  design's check); `s1_w7`: with the shares of seven days earlier (A1's check). Where assets without a market
  return in the hour make up more than 5% of the pool's exposure, or the pool's own asset has none, the shocks
  are missing; otherwise the unpriced assets count as unmoved (`unpriced_share`; decided 24 October, row 4).
  `s1_fill`: the design's robustness check for them, each asset without a market return moved by its oracle's
  (missing only where an asset has neither and the 5% rule applies);
* `s2`: the design's S2, the share of the pool's debt pushed within 5% of liquidation during the hour (a health
  factor falling below 1.05), for the first time that day, positions held fixed from 00:00 at market prices
  (D4_near_liquidation, where an asset without a market return moves by its oracle's; decided 25 October),
  missing as S1 is; `s2_liq` and `s2_underwater` the debt pushed into liquidation (below 1) and underwater, its
  robustness checks; `s2_oracle` at the oracles' prices and returns (the design's check); `s2_fill` the same as
  `s2` where `s1_fill` exists (the 5% rule aside); `zone_share` and `liq_share` the debt within 5% of
  liquidation and open to it at the hour's start;
* `s1_prev24`: S1 summed over the 24 hours before (the design's control for clustered adverse hours);
  `vol24`: the exposure-weighted realised volatility of the 24 hours to the end of hour t, 100 x the root of the
  sum of the squared hourly relative moves;
* `own_depeg`: the pool's own asset's distance from its peg at the hour's start, for dollar stablecoins (D5);
* `adverse_bar`, `adverse_bar_move`: in an hour of adverse move, the 5-minute bar in which the exposure-weighted
  relative move was most adverse, and that move (the design's timing check; each asset's moves within the hour
  follow its exchange path, D5_five_minute). A staking token priced against ether moves with ether within the
  hour, so its move against ether is not timed: `timed_share` is the part of the hour's adverse move the bars
  account for, and the bar is left empty where it is below half.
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

from ch1runs.exposure import D4, D4_HOURLY, UNBACKED
from ch1runs.returns import BARS, D5, D5_FIVE
from ch1runs.util import iter_months, month_key, month_start, unix_seconds

log = logging.getLogger("ch1runs.shocks")

D6_SHOCKS = "derived/D6_shocks"
RULES = 3  # 2: S2 from market prices at 00:00, the fill versions, the timed share; 3: S2 the design's band
HOUR = 3600
DAY = 86400
UNPRICED_LIMIT = 0.05
TIMED_FLOOR = 0.5
LEAD_HOURS = 24
_TS = pa.timestamp("s", tz="UTC")
SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("reserve", pa.string(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    *[pa.field(c, pa.float64()) for c in ("s1", "favourable", "s1_oracle", "s1_w7", "s1_fill", "s2", "s2_liq",
                                          "s2_underwater", "s2_oracle", "s2_fill", "zone_share", "liq_share",
                                          "s1_prev24", "vol24", "own_depeg", "unpriced_share")],
    pa.field("adverse_bar", pa.int8()), pa.field("adverse_bar_move", pa.float64()),
    pa.field("timed_share", pa.float64()),
])


def _prev(month: str) -> str:
    return month_key(int(month_start(month).timestamp()) - 1)


class Prices:
    """D5's returns, paths and depegs by asset over a run of hours, and the 5-minute returns by path."""

    def __init__(self, store, months: list[str], hours: np.ndarray, five_months: list[str]):
        self.hours = hours
        n = len(hours)
        self.r: dict[str, np.ndarray] = {}
        self.o: dict[str, np.ndarray] = {}
        self.path: dict[str, np.ndarray] = {}
        self.depeg: dict[str, np.ndarray] = {}
        for m in months:
            p = store.partition(D5, month=m)
            if not p.is_file():
                continue
            t = store.read(p, columns=["asset", "hour_utc", "log_return", "oracle_return", "path", "own_depeg"])
            idx = np.searchsorted(hours, unix_seconds(t.column("hour_utc")))
            ok = (idx < n)
            ok[ok] &= hours[idx[ok]] == unix_seconds(t.column("hour_utc"))[ok]
            asset = np.asarray(t.column("asset").to_pylist(), dtype=object)
            r = t.column("log_return").to_numpy(zero_copy_only=False).astype(float)
            o = t.column("oracle_return").to_numpy(zero_copy_only=False).astype(float)
            dp = t.column("own_depeg").to_numpy(zero_copy_only=False).astype(float)
            path = np.asarray(t.column("path").to_pylist(), dtype=object)
            names, inv = np.unique(asset[ok], return_inverse=True)
            for i, a in enumerate(names):
                sel = np.flatnonzero(ok)[inv == i]
                for book, values in ((self.r, r), (self.o, o), (self.depeg, dp)):
                    arr = book.setdefault(a, np.full(n, np.nan))
                    arr[idx[sel]] = values[sel]
                pa_ = self.path.setdefault(a, np.full(n, None, dtype=object))
                pa_[idx[sel]] = path[sel]
        self.r5: dict[str, np.ndarray] = {}
        for m in five_months:
            p = store.partition(D5_FIVE, month=m)
            if not p.is_file():
                continue
            t = store.read(p, columns=["path", "hour_utc", "r5"])
            hrs = unix_seconds(t.column("hour_utc"))
            idx = np.searchsorted(hours, hrs)
            ok = idx < n
            ok[ok] &= hours[idx[ok]] == hrs[ok]
            flat = pc.list_flatten(t.column("r5")).to_numpy(zero_copy_only=False).astype(float).reshape(-1, BARS)
            path = np.asarray(t.column("path").to_pylist(), dtype=object)
            for pth in np.unique(path[ok]):
                sel = ok & (path == pth)
                arr = self.r5.setdefault(pth, np.full((n, BARS), np.nan))
                arr[idx[sel]] = flat[sel]

    def bars(self, asset: str) -> np.ndarray:
        """hours x 12: the asset's 5-minute returns along its path (NaN where none)."""
        n = len(self.hours)
        out = np.full((n, BARS), np.nan)
        path = self.path.get(asset)
        if path is None:
            return out
        for pth in set(x for x in path if x):
            sel = path == pth
            src = self.r5.get(pth)
            if src is not None:
                out[sel] = src[sel]
        return out


def _shares(store, market: str, months: list[str]) -> dict[str, dict[int, dict[str, float]]]:
    """D4's shares: pool -> day (unix seconds) -> collateral -> share."""
    out: dict[str, dict[int, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    for m in months:
        p = store.partition(D4, market=market, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["reserve", "collateral", "snapshot_utc", "share"])
        for r, k, d, s in zip(t.column("reserve").to_pylist(), t.column("collateral").to_pylist(),
                              unix_seconds(t.column("snapshot_utc")).tolist(), t.column("share").to_pylist(),
                              strict=True):
            out[r][int(d)][k] = s
    return out


def _near(store, market: str, month: str) -> dict[str, dict[str, np.ndarray]]:
    p = store.partition(D4_HOURLY, market=market, month=month)
    out: dict[str, dict[str, np.ndarray]] = {}
    if not p.is_file():
        return out
    cols = ["zone", "liq", "zone_in", "liq_in", "under_in", "zone_in_oracle"]
    t = store.read(p, columns=["reserve", "hour_utc", *cols])
    res = np.asarray(t.column("reserve").to_pylist(), dtype=object)
    hrs = unix_seconds(t.column("hour_utc"))
    vals = {c: t.column(c).to_numpy(zero_copy_only=False).astype(float) for c in cols}
    for r in np.unique(res):
        sel = res == r
        out[r] = {"hour": hrs[sel], **{c: v[sel] for c, v in vals.items()}}
    return out


def pool_shocks(asset: str, collateral: list[str], share_by_day: dict[int, dict[str, float]], prices: Prices,
                hours: np.ndarray, lead: int, near: dict[str, np.ndarray] | None,
                market_days: set[int] | None = None) -> dict[str, np.ndarray]:
    """The shocks of one pool over `hours` (the first `lead` are the look-back only). A day on which the market has
    shares (`market_days`) but the pool none had no debt in the pool: nothing to move. A day on which the market
    has none (no borrower anywhere in it, or no snapshot) leaves the shocks missing."""
    market_days = market_days or set()
    n = len(hours)
    K = len(collateral)
    days = hours - hours % DAY
    S = np.zeros((n, K))
    S7 = np.zeros((n, K))
    known = np.array([d in share_by_day or d in market_days for d in days.tolist()], dtype=bool)
    known7 = np.array([d - 7 * DAY in share_by_day or d - 7 * DAY in market_days for d in days.tolist()], dtype=bool)
    for i, d in enumerate(days.tolist()):
        cur = share_by_day.get(d)
        if cur is not None:
            S[i] = [cur.get(k, 0.0) for k in collateral]
        old = share_by_day.get(d - 7 * DAY)
        if old is not None:
            S7[i] = [old.get(k, 0.0) for k in collateral]
    out: dict[str, np.ndarray] = {}

    def move(book: dict[str, np.ndarray], weights: np.ndarray, ok: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        own = book.get(asset, np.full(n, np.nan))
        R = np.vstack([book.get(k, np.full(n, np.nan)) for k in collateral]).T if K else np.zeros((n, 0))
        priced = ~np.isnan(R)
        rel = np.where(priced, R - own[:, None], 0.0)
        x = (weights * rel).sum(axis=1) if K else np.zeros(n)
        unpriced = (weights * ~priced).sum(axis=1) if K else np.zeros(n)
        bad = np.isnan(own) | (unpriced > UNPRICED_LIMIT) | ~ok
        return np.where(bad, np.nan, x), unpriced

    x, unpriced = move(prices.r, S, known)
    xo, _ = move(prices.o, S, known)
    x7, _ = move(prices.r, S7, known7)
    filled = {a: np.where(np.isnan(r), prices.o.get(a, np.full(n, np.nan)), r) for a, r in prices.r.items()}
    xf, _ = move(filled, S, known)
    out["s1"] = 100 * np.maximum(0.0, -x)
    out["favourable"] = 100 * np.maximum(0.0, x)
    out["s1_oracle"] = 100 * np.maximum(0.0, -xo)
    out["s1_w7"] = 100 * np.maximum(0.0, -x7)
    out["s1_fill"] = 100 * np.maximum(0.0, -xf)
    out["unpriced_share"] = unpriced
    s1 = out["s1"]
    cs = np.concatenate([[0.0], np.cumsum(np.nan_to_num(s1))])
    seen = np.concatenate([[0], np.cumsum(~np.isnan(s1))])
    idx = np.arange(n)
    lo = np.maximum(idx - 24, 0)
    out["s1_prev24"] = np.where(seen[idx] - seen[lo] > 0, cs[idx] - cs[lo], np.nan)
    sq = np.concatenate([[0.0], np.cumsum(np.nan_to_num(x) ** 2)])
    seen_x = np.concatenate([[0], np.cumsum(~np.isnan(x))])
    lo23 = np.maximum(idx - 23, 0)
    out["vol24"] = np.where(seen_x[idx + 1] - seen_x[lo23] > 0, 100 * np.sqrt(sq[idx + 1] - sq[lo23]), np.nan)
    dep = prices.depeg.get(asset)
    out["own_depeg"] = 100 * dep if dep is not None else np.full(n, np.nan)
    # S2: the hour's crossings, from D4_near_liquidation; nothing to cross where the pool had no debt
    for c, col, base in (("s2", "zone_in", x), ("s2_liq", "liq_in", x), ("s2_underwater", "under_in", x),
                         ("s2_oracle", "zone_in_oracle", x), ("s2_fill", "zone_in", xf), ("zone_share", "zone", x),
                         ("liq_share", "liq", x)):
        v = np.zeros(n)
        if near is not None:
            k = np.searchsorted(hours, near["hour"])
            ok = (k < n)
            ok[ok] &= hours[k[ok]] == near["hour"][ok]
            v[k[ok]] = near[col][ok]
        out[c] = np.where(np.isnan(base), np.nan, 100 * v)
    # the 5-minute bar of the most adverse exposure-weighted move, in hours of adverse move whose bars account for
    # at least half of it
    out["adverse_bar"] = np.full(n, -1)
    out["adverse_bar_move"] = np.full(n, np.nan)
    out["timed_share"] = np.full(n, np.nan)
    if K:
        own5 = prices.bars(asset)
        x5 = np.zeros((n, BARS))
        for j, k in enumerate(collateral):
            rel = prices.bars(k) - own5
            x5 += np.nan_to_num(S[:, j])[:, None] * np.nan_to_num(rel)
        bar = np.argmin(x5, axis=1)
        low = x5[np.arange(n), bar]
        adverse = ~np.isnan(x) & (x < 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            timed = np.where(adverse, np.maximum(0.0, x5.sum(axis=1) / x), np.nan)
        keep = adverse & (low < 0) & (timed >= TIMED_FLOOR)
        out["adverse_bar"] = np.where(keep, bar, -1)
        out["adverse_bar_move"] = np.where(keep, 100 * low, np.nan)
        out["timed_share"] = timed
    return {k: v[lead:] for k, v in out.items()}


def month_inputs(store, market: str, month: str) -> list:
    prev = _prev(month)
    paths = [store.partition(D4, market=market, month=m) for m in (prev, month)]
    paths += [store.partition(D4_HOURLY, market=market, month=month)]
    paths += [store.partition(D5, month=m) for m in (prev, month)] + [store.partition(D5_FIVE, month=month)]
    return [p for p in paths if p.is_file()]


def month_digest(store, market: str, month: str, pools, paths: list | None = None) -> str:
    """What a market-month of D6_shocks is built from: its inputs' hashes and the rules."""
    paths = month_inputs(store, market, month) if paths is None else paths
    items = sorted({store.relative(p): store.manifest(p).get("sha256") for p in paths}.items())
    return hashlib.sha256(json.dumps({"inputs": items, "rules": RULES, "market": market, "month": month,
                                      "pools": sorted(pools), "unpriced_limit": UNPRICED_LIMIT,
                                      "timed_floor": TIMED_FLOOR}, sort_keys=True).encode()).hexdigest()


def pools_of(settings, store) -> dict[str, dict[str, str]]:
    """The pools of each market, as the panel has them (panel.borrowable; Compound v3: the base asset)."""
    from ch1runs.panel import borrowable

    out = {m: borrowable(settings, store, m) for m in settings.markets}
    if settings.comets:
        from ch1runs.comet import MARKETS_FILE, CometRegistry

        if store.file(*MARKETS_FILE).is_file():
            reg = CometRegistry.from_store(store)
            for m in settings.comets:
                row = reg.market(m)
                if row is not None:
                    out[m] = {row["base_token"].lower(): row["base_symbol"]}
    return out


def build_month(settings, store, hour_index, market: str, month: str, pools: dict[str, str], *,
                force: bool = False) -> dict[str, Any]:
    from ch1runs.panel import Frame, present

    frame = Frame(settings, hour_index, month)
    if not frame.H:
        return {"market": market, "month": month, "status": "no hours"}
    paths = month_inputs(store, market, month)
    digest = month_digest(store, market, month, pools, paths)
    out_path = store.partition(D6_SHOCKS, market=market, month=month)
    if not force and store.is_complete(out_path, {"digest": digest}):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    lead = LEAD_HOURS
    hours = np.concatenate([frame.hours[0] - HOUR * np.arange(lead, 0, -1), frame.hours]).astype(np.int64)
    prices = Prices(store, [_prev(month), month], hours, [month])
    shares = _shares(store, market, [_prev(month), month])
    market_days = {d for by_day in shares.values() for d in by_day}
    near = _near(store, market, month)
    cols: dict[str, list] = defaultdict(list)
    stats: Counter = Counter()
    for r in present(store, market, frame, pools, market not in settings.markets):
        by_day = shares.get(r, {})
        collateral = sorted({k for d in by_day.values() for k in d if k != UNBACKED})
        sh = pool_shocks(r, collateral, by_day, prices, hours, lead, near.get(r), market_days)
        n = frame.H
        cols["market"] += [market] * n
        cols["reserve"] += [r] * n
        cols["hour_utc"].append(frame.hours)
        for c, v in sh.items():
            cols[c].append(v)
        stats["pool_hours"] += n
        stats["missing_s1"] += int(np.isnan(sh["s1"]).sum())
        stats["missing_s1_fill"] += int(np.isnan(sh["s1_fill"]).sum())
    data = {"market": pa.array(cols["market"], pa.string()), "reserve": pa.array(cols["reserve"], pa.string()),
            "hour_utc": pa.array(np.concatenate(cols["hour_utc"]) if cols["hour_utc"] else [], pa.int64()).cast(_TS)}
    for f in SCHEMA:
        if f.name in data:
            continue
        x = np.concatenate(cols[f.name]) if cols[f.name] else np.zeros(0)
        if f.name == "adverse_bar":
            data[f.name] = pa.array(np.where(x >= 0, x, 0).astype(np.int8), pa.int8(), mask=x < 0)
        else:
            x = x.astype(float)
            data[f.name] = pa.array(x, pa.float64(), mask=~np.isfinite(x))
    table = pa.table(data, schema=SCHEMA)
    params = {"market": market, "month": month, "digest": digest, "rules": RULES, "unpriced_limit": UNPRICED_LIMIT,
              "timed_floor": TIMED_FLOOR, "rows": table.num_rows, "stats": dict(sorted(stats.items()))}
    store.write(table, out_path, name="D6_shocks", params=params, inputs=paths)
    log.info("D6_shocks %s %s: %d pools", market, month, len(pools))
    return {"market": market, "month": month, "status": "built", "rows": table.num_rows}


def build_shocks(settings, store, hour_index, *, markets: list[str] | None = None, months: list[str] | None = None,
                 force: bool = False) -> list[dict[str, Any]]:
    from ch1runs.positions import market_months

    names = list(settings.markets) + list(settings.comets)
    every = pools_of(settings, store)
    out = []
    for market in markets or names:
        pools = every.get(market)
        if pools is None:
            continue
        have = set(market_months(settings, store, market))
        for month in months or iter_months(settings.state_start, settings.extraction_end):
            if month in have:
                out.append(build_month(settings, store, hour_index, market, month, pools, force=force))
    return out
