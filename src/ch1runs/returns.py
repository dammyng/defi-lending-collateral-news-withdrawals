"""Chunk 9: asset returns by hour (D5) and the episodes of oracle divergence.

D5 (`derived/D5_asset_hour_returns/month=YYYY-MM/part-0.parquet`) has one row per asset of the price universe
(registry/price_assets.parquet) and hour t = [T, T + 1 h), from the first hour of the price window
(config/prices.yaml `start`, plus the hour its first price needs) to the end of the extraction window:

* `price_usd`: the asset's market price at T, from `prices_usd` (an exchange, a DEX pool, a Pendle market, an
  exchange rate times the underlying's price, or a peg; `price_method`); `log_return` = log P(T + 1 h) - log P(T),
  and its adverse and favourable parts, max(0, -r) and max(0, r);
* `oracle_usd`: the lending protocols' oracle at B(T) (Aave Core where it lists the asset, else Aave Prime, else
  SparkLend, else the first Compound v3 market that lists it as collateral; `oracle_source`); `oracle_return` over
  the hour; `oracle_gap` = log(market / oracle) at T;
* `path`: the exchange series whose minutes trace the asset's moves within the hour: its own pair where an
  exchange set its price; otherwise, through the route that set it at T, the pool's reference token, the PT's
  asset, the underlying or the peg (a staking token priced against WETH moves with ether within the hour; its
  move against ether is not timed). The twelve 5-minute log returns of each series are in D5_five_minute
  (`derived/D5_five_minute/month=YYYY-MM/`), with `adverse_bar`, the 5-minute bar of the hour's largest fall
  (0 = T to T + 5 min; null when nothing fell): the design's 5-minute check, which times withdrawals by their
  blocks (docs/decisions.md, 25 October 2026);
* `own_depeg`: |log P(T)| for dollar stablecoins (class `stable`), the design's control in stablecoin pools;
* `supplied_usd`: dollars supplied in all markets at the day's midnight (Aave-family supply and Compound v3
  collateral, at oracle prices, as `qa prices` counts them); `material`: listed by an oracle and at least $25m
  supplied; `collateral`: usable as collateral at B(T) in some market (a reserve liquidation threshold above
  zero, an e-mode category that counts it as collateral with a threshold above zero, or a Compound v3 collateral
  with a liquidation factor above zero; `emode`); `below_oracle`: material, collateral and a market price at most
  95% of the oracle.

Each month is built from the files of the months it reads alone (R10, R11, R05, R07), with a day of lead-in for
the DEX ranking and the conversion rates, so a month gives the same rows whether it is built alone or with the
rest; it is rebuilt when any of those files, the price registries or config/prices.yaml change.

Episodes of oracle divergence (`derived/D5_episodes.parquet`), by the rule of 25 October 2026 (docs/decisions.md,
second table, row 16): a run of six or more consecutive hours in which an asset is `below_oracle` qualifies. Its
hours inside a named episode (config/episodes.yaml, padded by 24 hours) are absorbed into that episode; its hours
outside form an episode of their own, from the first such hour's day to the last's (padded like the others), runs
under 24 hours apart joined, whatever the asset. The table lists the named episodes, with the runs they absorbed,
and the episodes the rule adds; the analyses drop each in turn.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.emode import R04
from ch1runs.prices_cex import R10
from ch1runs.prices_onchain import ASSETS_FILE, POOLS_FILE, R11
from ch1runs.prices_usd import (
    CONVERSION_CARRY_SECONDS,
    LOOKBACK_SECONDS,
    ExchangeCloses,
    UsdPrices,
    carry_forward,
    comet_oracle,
    in_months,
    months_around,
    oracle_usd,
)
from ch1runs.state import TABLE as R05
from ch1runs.util import iso, iter_months, midnight_utc, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.returns")

D5 = "derived/D5_asset_hour_returns"
D5_FIVE = "derived/D5_five_minute"
EPISODES_FILE = ("derived", "D5_episodes.parquet")
RULES = 1
HOUR = 3600
DAY = 86400
LEAD_SECONDS = DAY            # the DEX ranking looks a day back; conversion rates are carried for 12 hours
BAR_SECONDS = 300             # the 5-minute bars of the design's timing check
BARS = HOUR // BAR_SECONDS
MATERIAL_USD = 25e6           # as `qa prices` counts it (qa.MATERIAL_USD)
GAP_BELOW = 0.95              # the episode rule: a market price 5% or more below the oracle ...
GAP_HOURS = 6                 # ... for six hours or more in a row ...
JOIN_SECONDS = 24 * HOUR      # ... runs less than 24 hours apart joined
ORACLE_MARKETS = ("aave_core", "aave_prime", "sparklend")
_TS = pa.timestamp("s", tz="UTC")

D5_SCHEMA = pa.schema([
    pa.field("asset", pa.string(), nullable=False),
    pa.field("key", pa.string(), nullable=False),
    pa.field("class", pa.string()),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("price_usd", pa.float64()),
    pa.field("price_method", pa.string()),
    pa.field("log_return", pa.float64()),
    pa.field("adverse", pa.float64()),
    pa.field("favourable", pa.float64()),
    pa.field("oracle_usd", pa.float64()),
    pa.field("oracle_source", pa.string()),
    pa.field("oracle_return", pa.float64()),
    pa.field("oracle_gap", pa.float64()),
    pa.field("path", pa.string()),
    pa.field("own_depeg", pa.float64()),
    pa.field("supplied_usd", pa.float64()),
    pa.field("material", pa.bool_(), nullable=False),
    pa.field("collateral", pa.bool_(), nullable=False),
    pa.field("below_oracle", pa.bool_(), nullable=False),
])
FIVE_SCHEMA = pa.schema([
    pa.field("path", pa.string(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("r5", pa.list_(pa.float64(), BARS)),
    pa.field("adverse_bar", pa.int8()),
])
EPISODE_SCHEMA = pa.schema([
    pa.field("episode", pa.string(), nullable=False),
    pa.field("source", pa.string(), nullable=False),
    pa.field("label", pa.string()),
    pa.field("first_day", pa.date32(), nullable=False),
    pa.field("last_day", pa.date32(), nullable=False),
    pa.field("start_utc", _TS, nullable=False),
    pa.field("end_utc", _TS, nullable=False),
    pa.field("assets", pa.list_(pa.string())),
    pa.field("first_flagged_utc", _TS),
    pa.field("last_flagged_utc", _TS),
    pa.field("flagged_hours", pa.int64()),
    pa.field("deepest_gap", pa.float64()),
    pa.field("absorbed", pa.string()),
])


# ---------------------------------------------------------------------------- months

def first_hour(settings) -> int:
    """The first hour D5 covers: its price at T needs the hour of minutes before T."""
    return to_unix(midnight_utc(settings.prices.start)) + HOUR


def d5_months(settings) -> list[str]:
    return iter_months(settings.prices.start, settings.extraction_end)


def _slice(settings, hour_index, month: str) -> tuple[list[int], np.ndarray]:
    """The month's hours (their starts T) and the boundaries the build reads: a day before the first hour to the
    end of the last (the next month's first boundary)."""
    lo = max(to_unix(month_start(month)), first_hour(settings), hour_index.first_unix)
    hi = to_unix(next_month_start(month))
    hours = hour_index.boundaries(lo, hi)
    start = max(lo - LEAD_SECONDS, hour_index.first_unix)
    times = np.asarray(hour_index.boundaries(start, hi + 1), dtype=np.int64)
    return hours, times


# ---------------------------------------------------------------------------- inputs

def _price_registries(store) -> list:
    from ch1runs.prices_balancer import BALANCER_FILE
    from ch1runs.prices_onchain import CHAINLINK_FILE, PENDLE_FILE
    from ch1runs.prices_uniswap_v4 import V4_POOLS_FILE

    files = [ASSETS_FILE, POOLS_FILE, PENDLE_FILE, CHAINLINK_FILE, BALANCER_FILE, V4_POOLS_FILE]
    return [store.file(*f) for f in files if store.file(*f).is_file()]


def month_inputs(settings, store, months: tuple[str, str], marks_months: tuple[str, str]) -> list:
    from ch1runs.comet import R07, R07_COLLATERAL
    from ch1runs.prices_balancer import R11_BALANCER
    from ch1runs.prices_uniswap_v4 import R11_UNISWAP_V4

    lo, hi = min(months[0], marks_months[0]), max(months[1], marks_months[1])
    paths = in_months(store.files(R10), (lo, hi))
    for table in (R11, R11_BALANCER, R11_UNISWAP_V4, R07, R07_COLLATERAL):
        paths += in_months(store.files(table), months)
    for market in ORACLE_MARKETS:
        paths += in_months(sorted((store.root / R05 / f"market={market}").glob("month=*/part-0.parquet")), months)
        # the e-mode categories' history up to the month (emode.py)
        paths += in_months(sorted((store.root / R04 / f"market={market}").glob("month=*/part-0.parquet")),
                           ("0000-00", months[1]))
    return paths + _price_registries(store)


def _config_digest(settings) -> str:
    """The price configuration as loaded (config/prices.yaml): a frozen dataclass, whose repr is stable."""
    return hashlib.sha256(repr(settings.prices).encode()).hexdigest()


def _digest(store, paths: list, extra: dict) -> str:
    items = sorted({store.relative(p): store.manifest(p).get("sha256") for p in paths}.items())
    text = json.dumps({"inputs": items, **extra}, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _rules() -> dict:
    return {"rules": RULES, "lead_seconds": LEAD_SECONDS, "bar_seconds": BAR_SECONDS, "material_usd": MATERIAL_USD,
            "gap_below": GAP_BELOW, "oracle_markets": list(ORACLE_MARKETS)}


# ---------------------------------------------------------------------------- oracles, supply, collateral

def oracle_prices(store, times: np.ndarray, months) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray],
                                                               dict[tuple[str, int], float]]:
    """Oracle price by asset address at every boundary, the market whose oracle gave it (aave_core, aave_prime,
    sparklend, compound_v3), and Compound v3's collateral supplied at each midnight (dollars)."""
    price: dict[str, np.ndarray] = {}
    source: dict[str, np.ndarray] = {}
    for market in ORACLE_MARKETS:
        for asset, series in oracle_usd(store, times, (market,), months=months).items():
            have = price.setdefault(asset, np.full(len(times), np.nan))
            src = source.setdefault(asset, np.full(len(times), None, dtype=object))
            take = np.isnan(have) & ~np.isnan(series)
            have[take], src[take] = series[take], market
    comet, supplied = comet_oracle(store, times, dict(price), months=months)
    for asset, series in comet.items():
        have = price.setdefault(asset, np.full(len(times), np.nan))
        src = source.setdefault(asset, np.full(len(times), None, dtype=object))
        take = np.isnan(have) & ~np.isnan(series)
        have[take], src[take] = series[take], "compound_v3"
    return price, source, supplied


def supplied_at_midnights(store, months, extra: dict[tuple[str, int], float]) -> dict[tuple[str, int], float]:
    """Dollars supplied of each asset at each midnight, all markets together: Aave-family supply (R05) plus
    `extra` (Compound v3 collateral). As `qa prices` counts it (qa._supplied_by_day), for the months read."""
    by_day: dict[tuple[str, int], float] = defaultdict(float, extra or {})
    cols = ["snapshot_utc", "reserve", "decimals", "scaled_a_token_supply", "normalized_income", "price",
            "base_currency_unit"]
    from ch1runs.util import unix_seconds

    for market in ORACLE_MARKETS:
        for path in in_months(sorted((store.root / R05 / f"market={market}").glob("month=*/part-0.parquet")), months):
            tab = store.read(path, columns=cols)
            t = unix_seconds(tab.column("snapshot_utc"))
            keep = t % DAY == 0
            if not keep.any():
                continue
            tab = tab.filter(pa.array(keep))
            for r, day in zip(tab.to_pylist(), t[keep], strict=True):
                if None in (r["scaled_a_token_supply"], r["normalized_income"], r["price"], r["base_currency_unit"],
                            r["decimals"]) or not int(r["base_currency_unit"]):
                    continue
                usd = (int(r["scaled_a_token_supply"]) * int(r["normalized_income"]) / 1e27 / 10 ** r["decimals"]
                       * int(r["price"]) / int(r["base_currency_unit"]))
                by_day[(r["reserve"].lower(), int(day))] += usd
    return dict(by_day)


def collateral_hours(store, times: np.ndarray, months, blocks: np.ndarray) -> dict[str, np.ndarray]:
    """By asset address: whether some market lets it back a loan at each boundary: an Aave-family liquidation
    threshold above zero, an e-mode category with a threshold above zero that counts it as collateral (from
    v3.2; some assets back loans only that way), or a Compound v3 collateral listed with a liquidation factor
    above zero. `blocks` holds B(T) for each boundary."""
    from ch1runs.comet import R07_COLLATERAL
    from ch1runs.emode import EModes
    from ch1runs.prices_usd import _positions
    from ch1runs.util import unix_seconds

    out: dict[str, np.ndarray] = {}
    for market in ORACLE_MARKETS:
        modes = EModes(store, market)
        for asset, spans in modes.collateral_spans().items():
            for first, last, cat in spans:
                sel = np.flatnonzero((blocks >= first) & ((blocks < last) if last is not None else True))
                live = [i for i in sel if modes.category_lt(cat, int(blocks[i])) > 0]
                if live:
                    out.setdefault(asset, np.zeros(len(times), dtype=bool))[live] = True
    for market in ORACLE_MARKETS:
        for path in in_months(sorted((store.root / R05 / f"market={market}").glob("month=*/part-0.parquet")), months):
            tab = store.read(path, columns=["snapshot_utc", "reserve", "liquidation_threshold_bps"])
            tab = tab.filter(pc.greater(pc.fill_null(tab.column("liquidation_threshold_bps"), 0), 0))
            if tab.num_rows == 0:
                continue
            idx, ok = _positions(times, unix_seconds(tab.column("snapshot_utc")))
            reserve = np.asarray([r.lower() for r in tab.column("reserve").to_pylist()], dtype=object)
            for r in np.unique(reserve[ok]):
                out.setdefault(r, np.zeros(len(times), dtype=bool))[idx[ok & (reserve == r)]] = True
    for path in in_months(store.files(R07_COLLATERAL), months):
        tab = store.read(path, columns=["snapshot_utc", "asset", "listed", "liquidate_collateral_factor"])
        factor = np.array([int(x) if x is not None else 0
                           for x in tab.column("liquidate_collateral_factor").to_pylist()])
        listed = np.asarray(pc.fill_null(tab.column("listed"), False).to_numpy(zero_copy_only=False), dtype=bool)
        keep = listed & (factor > 0)
        if not keep.any():
            continue
        idx, ok = _positions(times, unix_seconds(tab.column("snapshot_utc")))
        ok &= keep
        asset = np.asarray([a.lower() for a in tab.column("asset").to_pylist()], dtype=object)
        for a in np.unique(asset[ok]):
            out.setdefault(a, np.zeros(len(times), dtype=bool))[idx[ok & (asset == a)]] = True
    return out


# ---------------------------------------------------------------------------- within the hour

class Paths:
    """Which exchange series traces each asset's moves within the hour, and the series' 5-minute returns."""

    def __init__(self, settings, store, usd: UsdPrices):
        self.settings, self.store, self.usd = settings, store, usd
        self._memo: dict[str, np.ndarray] = {}

    def own(self, key: str) -> np.ndarray:
        """The asset's own exchange series at each boundary where an exchange set its price."""
        cfg = self.settings.prices.assets.get(key)
        n = len(self.usd.times)
        out = np.full(n, None, dtype=object)
        if cfg is None:
            return out
        for venue, symbol in (("binance", cfg.binance), ("coinbase", cfg.coinbase)):
            if symbol:
                has = ~np.isnan(self.usd.exchange(venue, symbol))
                take = has & (out == None)  # noqa: E711 (an object array)
                out[take] = f"{venue}:{symbol}"
        return out

    def of(self, key: str, _visiting: frozenset = frozenset()) -> np.ndarray:
        """The series (`venue:symbol`) tracing `key` at each boundary, None where none does."""
        if key == "ETH":
            key = "WETH"
        if key in self._memo:
            return self._memo[key]
        n = len(self.usd.times)
        out = np.full(n, None, dtype=object)
        if key in _visiting:
            return out
        seen = _visiting | {key}
        _price, method = self.usd.usd(key)
        own = self.own(key)
        sel = method == "exchange"
        out[sel] = own[sel]
        dex = np.flatnonzero(method == "dex")
        if len(dex):
            cands, chosen, _quote = self.usd.dex_detail(key)
            refs = defaultdict(list)
            for i in dex:
                if chosen[i] >= 0:
                    refs[cands[chosen[i]]["ref"]].append(i)
            for ref, idx in refs.items():
                out[idx] = self.of(ref, seen)[idx]
        pt = method == "pt"
        if pt.any() and key in self.usd._pt:
            ref = self.usd._pt[key][1]
            if ref:
                out[pt] = self.of(ref, seen)[pt]
        cfg = self.settings.prices.assets.get(key)
        row = self.usd.assets.get(key, {})
        for how, target in (("rate", (cfg.underlying if cfg else None) or row.get("underlying")),
                            ("peg", (cfg.peg if cfg else None) or row.get("peg"))):
            sel = method == how
            if sel.any() and target:
                out[sel] = self.of(target, seen)[sel]
        if not _visiting:
            self._memo[key] = out
        return out


def five_minute_returns(settings, store, series: list[str], hours: list[int]) -> dict[str, tuple[np.ndarray,
                                                                                                 np.ndarray]]:
    """For each exchange series, its twelve 5-minute log returns in each hour (hours x 12, NaN where a mark has
    no price) and the bar of the hour's largest fall (-1 where none fell). A mark's price is the close of the last
    minute ending by it within 5 minutes, in dollars through the configured conversion (carried for up to 12
    hours, as for the hourly prices)."""
    if not hours or not series:
        return {}
    lo, hi = hours[0], hours[-1] + HOUR
    marks = np.arange(lo - CONVERSION_CARRY_SECONDS, hi + 1, BAR_SECONDS, dtype=np.int64)
    months = months_around(marks, BAR_SECONDS)
    closes = ExchangeCloses(store, marks, lookback=BAR_SECONDS, months=months)
    prices = settings.prices

    def dollars(venue: str, symbol: str, depth: int = 0) -> np.ndarray:
        pair = prices.pair(venue, symbol)
        p = closes.at_boundaries(venue, symbol)
        conv = prices.dollar_conversion.get(pair.quote)
        if conv is None or depth > 3:
            return p
        return p * carry_forward(marks, dollars(conv.venue, conv.symbol, depth + 1), CONVERSION_CARRY_SECONDS)

    at = np.searchsorted(marks, np.asarray(hours, dtype=np.int64))[:, None] + np.arange(BARS + 1)[None, :]
    out = {}
    for name in series:
        venue, symbol = name.split(":", 1)
        p = dollars(venue, symbol)
        with np.errstate(invalid="ignore", divide="ignore"):
            lp = np.where(p > 0, np.log(p), np.nan)
        r5 = np.diff(lp[at], axis=1)
        filled = np.where(np.isnan(r5), np.inf, r5)
        bar = np.argmin(filled, axis=1)
        low = filled[np.arange(len(hours)), bar]
        out[name] = (r5, np.where(np.isfinite(low) & (low < 0), bar, -1))
    return out


# ---------------------------------------------------------------------------- one month

def month_digest(settings, store, hour_index, month: str) -> tuple[str | None, list, list[int], np.ndarray]:
    """The digest a month's D5 must carry, its input files, its hours and the boundaries it reads."""
    hours, times = _slice(settings, hour_index, month)
    if not hours:
        return None, [], hours, times
    months = months_around(times, LOOKBACK_SECONDS)
    marks_months = months_around(np.array([hours[0] - CONVERSION_CARRY_SECONDS, hours[-1] + HOUR]), BAR_SECONDS)
    inputs = month_inputs(settings, store, months, marks_months)
    return _digest(store, inputs, {**_rules(), "config": _config_digest(settings), "month": month}), inputs, hours, \
        times


def build_month(settings, store, hour_index, month: str, *, force: bool = False) -> dict[str, Any]:
    out_path, five_path = store.partition(D5, month=month), store.partition(D5_FIVE, month=month)
    digest, inputs, hours, times = month_digest(settings, store, hour_index, month)
    if not hours:
        return {"month": month, "status": "no hours"}
    months = months_around(times, LOOKBACK_SECONDS)
    if not force and all(store.is_complete(p, {"digest": digest}) for p in (out_path, five_path)):
        return {"month": month, "status": "skipped (complete)"}
    usd = UsdPrices(settings, store, times, months=months)
    if not usd.assets:
        raise SystemExit("price sources missing: run `ch1runs price-sources` first")
    paths = Paths(settings, store, usd)
    oracle, source, comet_supplied = oracle_prices(store, times, months)
    supplied = supplied_at_midnights(store, months, comet_supplied)
    collateral = collateral_hours(store, times, months, np.array([hour_index.block_before(int(t)) for t in times]))
    h = np.asarray(hours, dtype=np.int64)
    idx = np.searchsorted(times, h)
    nxt = np.searchsorted(times, h + HOUR)
    has_next = (nxt < len(times))
    has_next[has_next] &= times[nxt[has_next]] == h[has_next] + HOUR
    nxt = np.minimum(nxt, len(times) - 1)
    days = h - h % DAY
    n = len(hours)
    cols: dict[str, list] = defaultdict(list)
    used_paths: set[str] = set()
    stats: Counter = Counter()
    for key in sorted(usd.assets):
        row = usd.assets[key]
        cls = row.get("class")
        if cls is None:
            continue
        asset = row["asset"].lower()
        price, method = usd.usd(key)
        p0 = price[idx]
        p1 = np.where(has_next, price[nxt], np.nan)
        with np.errstate(invalid="ignore", divide="ignore"):
            r = np.where((p0 > 0) & (p1 > 0), np.log(p1 / p0), np.nan)
        o = oracle.get(asset)
        o0 = o[idx] if o is not None else np.full(n, np.nan)
        o1 = np.where(has_next, o[nxt], np.nan) if o is not None else np.full(n, np.nan)
        with np.errstate(invalid="ignore", divide="ignore"):
            orr = np.where((o0 > 0) & (o1 > 0), np.log(o1 / o0), np.nan)
            gap = np.where((p0 > 0) & (o0 > 0), np.log(p0 / o0), np.nan)
            depeg = np.abs(np.log(p0)) if cls == "stable" else np.full(n, np.nan)
        src = source.get(asset)
        sup = np.array([supplied.get((asset, int(d)), 0.0) for d in days])
        listed = ~np.isnan(o0)
        material = listed & (sup >= MATERIAL_USD)
        coll = collateral[asset][idx] if asset in collateral else np.zeros(n, dtype=bool)
        below = material & coll & (p0 > 0) & (o0 > 0) & (p0 <= GAP_BELOW * o0)
        path = paths.of(key)[idx]
        used_paths |= {x for x in path if x}
        stats["asset_hours"] += n
        stats["priced_hours"] += int((~np.isnan(p0)).sum())
        stats["material_hours"] += int(material.sum())
        stats["below_oracle_hours"] += int(below.sum())
        cols["asset"] += [asset] * n
        cols["key"] += [key] * n
        cols["class"] += [cls] * n
        cols["hour_utc"].append(h)
        cols["price_usd"].append(p0)
        cols["price_method"] += [m or None for m in method[idx]]
        cols["log_return"].append(r)
        cols["adverse"].append(np.where(np.isnan(r), np.nan, np.maximum(0.0, -r)))
        cols["favourable"].append(np.where(np.isnan(r), np.nan, np.maximum(0.0, r)))
        cols["oracle_usd"].append(o0)
        cols["oracle_source"] += list(src[idx]) if src is not None else [None] * n
        cols["oracle_return"].append(orr)
        cols["oracle_gap"].append(gap)
        cols["path"] += list(path)
        cols["own_depeg"].append(depeg)
        cols["supplied_usd"].append(sup)
        cols["material"].append(material)
        cols["collateral"].append(coll)
        cols["below_oracle"].append(below)

    def floats(name: str) -> pa.Array:
        x = np.concatenate(cols[name]) if cols[name] else np.array([], dtype=float)
        return pa.array(x, pa.float64(), mask=np.isnan(x))

    table = pa.table({
        "asset": pa.array(cols["asset"], pa.string()), "key": pa.array(cols["key"], pa.string()),
        "class": pa.array(cols["class"], pa.string()),
        "hour_utc": pa.array(np.concatenate(cols["hour_utc"]) if cols["hour_utc"] else [], pa.int64()).cast(_TS),
        "price_usd": floats("price_usd"), "price_method": pa.array(cols["price_method"], pa.string()),
        "log_return": floats("log_return"), "adverse": floats("adverse"), "favourable": floats("favourable"),
        "oracle_usd": floats("oracle_usd"), "oracle_source": pa.array(cols["oracle_source"], pa.string()),
        "oracle_return": floats("oracle_return"), "oracle_gap": floats("oracle_gap"),
        "path": pa.array(cols["path"], pa.string()), "own_depeg": floats("own_depeg"),
        "supplied_usd": floats("supplied_usd"),
        **{c: pa.array(np.concatenate(cols[c]) if cols[c] else [], pa.bool_())
           for c in ("material", "collateral", "below_oracle")},
    }, schema=D5_SCHEMA)
    five = five_minute_returns(settings, store, sorted(used_paths), hours)
    names = sorted(five)
    r5 = np.concatenate([five[nm][0] for nm in names]) if names else np.zeros((0, BARS))
    bars = np.concatenate([five[nm][1] for nm in names]) if names else np.zeros(0, dtype=int)
    flat = pa.array(r5.ravel(), pa.float64(), mask=np.isnan(r5.ravel()))
    five_table = pa.table({
        "path": pa.array([nm for nm in names for _ in hours], pa.string()),
        "hour_utc": pa.array(np.tile(h, len(names)), pa.int64()).cast(_TS),
        "r5": pa.FixedSizeListArray.from_arrays(flat, BARS),
        "adverse_bar": pa.array(np.where(bars >= 0, bars, 0).astype(np.int8), pa.int8(), mask=bars < 0),
    }, schema=FIVE_SCHEMA)
    params = {"month": month, "digest": digest, **_rules(), "rows": table.num_rows, "hours": n,
              "assets": table.num_rows // n if n else 0, "paths": len(names), "stats": dict(sorted(stats.items()))}
    store.write(table, out_path, name="D5_asset_hour_returns", params=params, inputs=inputs)
    store.write(five_table, five_path, name="D5_five_minute",
                params={"month": month, "digest": digest, **_rules(), "rows": five_table.num_rows},
                inputs=[p for p in inputs if R10 in str(p)])
    log.info("D5 %s: %d assets x %d hours; %d material asset-hours, %d below the oracle by 5%% or more", month,
             params["assets"], n, stats["material_hours"], stats["below_oracle_hours"])
    return {"month": month, "status": "built", "rows": table.num_rows, "below_oracle_hours":
            stats["below_oracle_hours"]}


# ---------------------------------------------------------------------------- episodes

def _named(settings) -> list[dict[str, Any]]:
    return [{"episode": e.key, "label": e.label, "start": to_unix(e.start), "end": to_unix(e.end)}
            for e in settings.episodes]


def _runs(hours: np.ndarray) -> list[tuple[int, int]]:
    """Index ranges [lo, hi] of consecutive hours."""
    if not len(hours):
        return []
    breaks = np.flatnonzero(np.diff(hours) != HOUR)
    return list(zip(np.r_[0, breaks + 1].tolist(), np.r_[breaks, len(hours) - 1].tolist(), strict=True))


def find_episodes(settings, flagged: pa.Table) -> list[dict[str, Any]]:
    """The episodes table's rows from D5's flagged hours (key, hour_utc, oracle_gap where `below_oracle`)."""
    from ch1runs.util import unix_seconds

    named = _named(settings)
    absorbed: dict[str, list[str]] = defaultdict(list)
    outside: list[dict[str, Any]] = []
    keys = np.asarray(flagged.column("key").to_pylist(), dtype=object)
    t_all = unix_seconds(flagged.column("hour_utc")) if flagged.num_rows else np.zeros(0, dtype=np.int64)
    g_all = flagged.column("oracle_gap").to_numpy(zero_copy_only=False).astype(float) if flagged.num_rows else \
        np.zeros(0)
    for key in sorted(set(keys.tolist())):
        sel = keys == key
        order = np.argsort(t_all[sel], kind="stable")
        t, g = t_all[sel][order], g_all[sel][order]
        for lo, hi in _runs(t):
            if hi - lo + 1 < GAP_HOURS:
                continue
            rt, rg = t[lo : hi + 1], g[lo : hi + 1]
            inside = np.zeros(len(rt), dtype=bool)
            for e in named:
                within = (rt >= e["start"]) & (rt < e["end"])
                if within.any():
                    inside |= within
                    k = np.flatnonzero(within)
                    absorbed[e["episode"]].append(
                        f"{key}: {iso(int(rt[k[0]]))} to {iso(int(rt[k[-1]]))}, {len(k)} hours, deepest "
                        f"{math.expm1(float(rg[k].min())):.1%}")
            for a, b in _runs(rt[~inside]):
                part_t, part_g = rt[~inside][a : b + 1], rg[~inside][a : b + 1]
                outside.append({"assets": {key}, "first": int(part_t[0]), "last": int(part_t[-1]),
                                "hours": len(part_t), "deepest": float(part_g.min())})
    outside.sort(key=lambda x: x["first"])
    joined: list[dict[str, Any]] = []
    for part in outside:
        if joined and part["first"] - (joined[-1]["last"] + HOUR) < JOIN_SECONDS:
            j = joined[-1]
            j["assets"] |= part["assets"]
            j["last"] = max(j["last"], part["last"])
            j["hours"] += part["hours"]
            j["deepest"] = min(j["deepest"], part["deepest"])
        else:
            joined.append(dict(part, assets=set(part["assets"])))
    pad = settings.episode_pad_hours * HOUR
    rows = []
    for e in settings.episodes:
        last_day = (e.end - dt.timedelta(seconds=pad) - dt.timedelta(days=1)).date()
        rows.append({"episode": e.key, "source": "named", "label": e.label, "first_day": e.start.date(),
                     "last_day": last_day, "start_utc": to_unix(e.start), "end_utc": to_unix(e.end), "assets": None,
                     "first_flagged_utc": None, "last_flagged_utc": None, "flagged_hours": None, "deepest_gap": None,
                     "absorbed": "; ".join(absorbed.get(e.key, [])) or None})
    for j in joined:
        first_day = dt.datetime.fromtimestamp(j["first"], dt.UTC).date()
        last_day = dt.datetime.fromtimestamp(j["last"], dt.UTC).date()
        assets = sorted(j["assets"], key=str.lower)
        key = "oracle_gap_" + "_".join(a.lower().replace("-", "_").replace(".", "_") for a in assets) \
              + first_day.strftime("_%Y_%m_%d")
        start = to_unix(midnight_utc(first_day))
        end = to_unix(midnight_utc(last_day)) + DAY + pad
        rows.append({"episode": key, "source": "rule",
                     "label": f"{', '.join(assets)} {math.expm1(j['deepest']):.0%} at worst below the oracle "
                              f"(market price at most {GAP_BELOW:.0%} of it for {GAP_HOURS} hours or more)",
                     "first_day": first_day, "last_day": last_day, "start_utc": start, "end_utc": end,
                     "assets": assets, "first_flagged_utc": j["first"], "last_flagged_utc": j["last"],
                     "flagged_hours": j["hours"], "deepest_gap": j["deepest"], "absorbed": None})
    rows.sort(key=lambda r: (r["start_utc"], r["episode"]))
    return rows


def episodes_table(rows: list[dict[str, Any]]) -> pa.Table:
    def ts(name: str) -> pa.Array:
        return pa.array([r[name] for r in rows], pa.int64()).cast(_TS)

    return pa.table({
        "episode": [r["episode"] for r in rows], "source": [r["source"] for r in rows],
        "label": [r["label"] for r in rows],
        "first_day": pa.array([r["first_day"] for r in rows], pa.date32()),
        "last_day": pa.array([r["last_day"] for r in rows], pa.date32()),
        "start_utc": ts("start_utc"), "end_utc": ts("end_utc"),
        "assets": pa.array([r["assets"] for r in rows], pa.list_(pa.string())),
        "first_flagged_utc": ts("first_flagged_utc"), "last_flagged_utc": ts("last_flagged_utc"),
        "flagged_hours": pa.array([r["flagged_hours"] for r in rows], pa.int64()),
        "deepest_gap": pa.array([r["deepest_gap"] for r in rows], pa.float64()),
        "absorbed": pa.array([r["absorbed"] for r in rows], pa.string()),
    }, schema=EPISODE_SCHEMA)


def episodes_digest(settings, store, months: list[str]) -> tuple[str, list, dict]:
    paths = [store.partition(D5, month=m) for m in months if store.partition(D5, month=m).is_file()]
    extra = {"rules": RULES, "gap_below": GAP_BELOW, "gap_hours": GAP_HOURS, "join_seconds": JOIN_SECONDS,
             "episodes": hashlib.sha256(repr((settings.episodes, settings.episode_pad_hours)).encode()).hexdigest()}
    return _digest(store, paths, extra), paths, extra


def build_episodes(settings, store, months: list[str], *, force: bool = False) -> dict[str, Any]:
    digest, paths, extra = episodes_digest(settings, store, months)
    if not paths:
        raise SystemExit("D5 is missing: run `ch1runs returns` first")
    out = store.file(*EPISODES_FILE)
    if not force and store.is_complete(out, {"digest": digest}):
        return {"table": "D5_episodes", "status": "skipped (complete)"}
    parts = []
    for p in paths:
        t = store.read(p, columns=["key", "hour_utc", "oracle_gap", "below_oracle"])
        parts.append(t.filter(t.column("below_oracle")).select(["key", "hour_utc", "oracle_gap"]))
    flagged = pa.concat_tables(parts) if parts else pa.table({"key": [], "hour_utc": [], "oracle_gap": []})
    rows = find_episodes(settings, flagged)
    table = episodes_table(rows)
    rule = [r for r in rows if r["source"] == "rule"]
    params = {"digest": digest, **extra, "months": len(paths), "flagged_hours": flagged.num_rows,
              "named": len(rows) - len(rule), "added_by_rule": len(rule),
              "named_with_absorbed_runs": sum(1 for r in rows if r["source"] == "named" and r["absorbed"])}
    store.write(table, out, name="D5_episodes", params=params, inputs=paths)
    log.info("episodes: %d named, %d added by the oracle-divergence rule", params["named"], len(rule))
    return {"table": "D5_episodes", "status": "built", "named": params["named"], "added_by_rule": len(rule),
            "flagged_hours": flagged.num_rows}


def load_episodes(store) -> list[dict[str, Any]]:
    """Every episode (named and added by the rule): key, source, start and end (unix seconds, end padded)."""
    from ch1runs.util import unix_seconds

    path = store.file(*EPISODES_FILE)
    if not path.is_file():
        raise SystemExit("the episodes table is missing: run `ch1runs returns` first")
    t = store.read(path, columns=["episode", "source", "start_utc", "end_utc"])
    s, e = unix_seconds(t.column("start_utc")), unix_seconds(t.column("end_utc"))
    return [{"episode": k, "source": src, "start": int(a), "end": int(b)} for k, src, a, b in
            zip(t.column("episode").to_pylist(), t.column("source").to_pylist(), s, e, strict=True)]


# ---------------------------------------------------------------------------- the build

def build_returns(settings, store, hour_index, *, months: list[str] | None = None,
                  force: bool = False) -> list[dict[str, Any]]:
    if settings.prices is None:
        raise SystemExit("config/prices.yaml is missing")
    if not store.file(*ASSETS_FILE).is_file():
        raise SystemExit("price sources missing: run `ch1runs price-sources` first")
    every = d5_months(settings)
    chosen = months or every
    unknown = [m for m in chosen if m not in every]
    if unknown:
        raise SystemExit(f"{unknown[0]} lies outside the price window ({every[0]} to {every[-1]})")
    out = [build_month(settings, store, hour_index, m, force=force) for m in chosen]
    if all(store.partition(D5, month=m).is_file() for m in every):
        out.append(build_episodes(settings, store, every, force=force))
    else:
        out.append({"table": "D5_episodes", "status": "not built: it needs every month of D5"})
    return out
