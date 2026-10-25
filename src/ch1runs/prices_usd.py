"""Dollar prices by asset and hour, from R10 and R11, and the protocols' oracle prices from R05 and R07.

Used by `qa prices` now and by D5 (chunk 9). The price at boundary T is the close of the minute that
ends at T (the bar opening at T - 60 s), or of the latest minute in the hour before T; on-chain prices
are read at B(T). An asset's market price comes, in this order, from:

1. an exchange (its Binance pair, else its Coinbase product), converted into dollars; a conversion rate
   (USDT or BTC into dollars) is carried over a gap of at most 12 hours, the length of the exchange
   outages seen in the window;
2. one DEX pool (Uniswap v3 or v4, Curve or Balancer: R11 and its Balancer and Uniswap v4 tables), times
   the dollar price of the pool's reference token. A pool can set the price only if it holds both of its
   tokens (each side at least 0.01% of its value at its own price), at least $10,000 in all, and charges at
   most 1% a swap; among those, the one that held the most (in dollars) 24 hours earlier sets it, else the
   deepest now. Ranking on the day before keeps a pool that sellers are draining as the price source during
   a run; the tests keep out pools left at the edge of their price range, emptied, too small to trade, or so
   dear to trade in that arbitrage leaves their price far from the market (it corrects a pool's price only
   beyond its fee: Uniswap v4 has pools charging almost 100%, and one charging 40% would otherwise have priced
   rsETH at 0.77 ether for an hour on 29 June 2026, 28% below its other pool and its exchange rate);
3. for a Pendle principal token, its price in the market's asset times that asset's dollar price;
4. for a yield token, its exchange rate times its underlying's dollar price; for a pegged token, its peg.

An hour with none of these has no market price (NaN); `qa prices` reports such hours, and chunk 9 settles
how D5 treats them (docs/decisions.md, Open questions). For each asset and hour, `unassessed` tells whether
a pool of the asset could not be judged (a read failed, or its reference had no dollar price), and
`largest_pool_usd` gives the largest pool that held both of its tokens and charged at most 1%, whatever its
size: `qa prices` uses them to confirm hours declared without a market (config/prices.yaml, `no_market`).
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pyarrow.compute as pc

from ch1runs.prices_balancer import R11_BALANCER, REVERTED_SUFFIX
from ch1runs.prices_cex import R10
from ch1runs.prices_onchain import ASSETS_FILE, CHOICE_LAG_SECONDS, NATIVE, POOLS_FILE, R11, TWO_SIDED_SHARE
from ch1runs.prices_uniswap_v4 import R11_UNISWAP_V4
from ch1runs.state import TABLE as R05
from ch1runs.util import unix_seconds

LOOKBACK_SECONDS = 3600
MAX_FEE = 10_000  # millionths of a swap (1%): a pool charging more sets no price (added 22 Oct 2026, decisions)
MIN_POOL_USD = 10_000.0           # a pool smaller than this (both sides, at its own price) sets no price
CONVERSION_CARRY_SECONDS = 12 * 3600


def carry_forward(times: np.ndarray, x: np.ndarray, seconds: int) -> np.ndarray:
    """`x` with each missing value replaced by the last one before it, if that is at most `seconds` older."""
    valid = ~np.isnan(x)
    last = np.where(valid, np.arange(len(x)), -1)
    np.maximum.accumulate(last, out=last)
    fill = ~valid & (last >= 0)
    fill[fill] &= times[fill] - times[last[fill]] <= seconds
    out = x.copy()
    out[fill] = x[last[fill]]
    return out


def read_failed(failed_reads: str | None) -> bool:
    """A row whose reads failed: any reason but the pool's own refusal of a quote (Balancer's ':reverted')."""
    return any(f and not f.endswith(REVERTED_SUFFIX) for f in (failed_reads or "").split(","))


def _positions(times: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Index of each t in the sorted `times`, and whether it is there."""
    idx = np.searchsorted(times, t)
    ok = idx < len(times)
    ok[ok] &= times[idx[ok]] == t[ok]
    return idx, ok


def month_of(path) -> str | None:
    """The month of a monthly partition (`.../month=YYYY-MM/part-0.parquet`), or None for a file without one."""
    for part in reversed(path.parts):
        if part.startswith("month="):
            return part[len("month="):]
    return None


def in_months(paths, months: tuple[str, str] | None) -> list:
    """The files whose month lies in the inclusive range `months` (all files when it is None); a file without a
    month partition is always kept."""
    if months is None:
        return list(paths)
    lo, hi = months
    return [p for p in paths if (m := month_of(p)) is None or lo <= m <= hi]


def months_around(times: np.ndarray, before_seconds: int = 0) -> tuple[str, str] | None:
    """The months a set of boundaries reads: from the month of the first boundary less `before_seconds` (a
    look-back) to the month of the last."""
    if not len(times):
        return None
    from ch1runs.util import month_key

    return month_key(int(times[0]) - before_seconds), month_key(int(times[-1]))


class ExchangeCloses:
    """Minute bars of R10 turned into prices at boundaries (hourly, or any grid), read one month file at a time:
    only the prices and the gap summary are kept, not the minutes. The price at a boundary is the close of the
    last minute bar ending by it, within `lookback` seconds; `months` limits the files read (for a slice of the
    window: the result is the same as long as the slice's look-back lies within it)."""

    def __init__(self, store, times: np.ndarray, *, lookback: int = LOOKBACK_SECONDS,
                 months: tuple[str, str] | None = None):
        self.store, self.times = store, np.asarray(times, dtype=np.int64)
        self.lookback, self.months = int(lookback), months
        self._closes: dict[tuple[str, str], np.ndarray] = {}
        self._gaps: dict[tuple[str, str], dict] = {}

    def _scan(self, venue: str, symbol: str) -> None:
        base = self.store.root / R10 / f"venue={venue}" / f"symbol={symbol}"
        out = np.full(len(self.times), np.nan)
        bar_time = np.full(len(self.times), -1, dtype=np.int64)  # open time of the bar each price came from
        gaps = {"minutes": 0, "first": None, "last": None, "max_gap_minutes": 0, "gap_from": None}
        previous = None  # open time of the last bar seen so far
        for path in in_months(sorted(base.glob("month=*/part-0.parquet")), self.months):
            tab = self.store.read(path, columns=["open_time", "close"])
            if tab.num_rows == 0:
                continue
            t = unix_seconds(tab.column("open_time"))
            c = tab.column("close").to_numpy(zero_copy_only=False)
            order = np.argsort(t, kind="stable")
            t, c = t[order], c[order]
            # boundaries whose look-back window overlaps this file; the latest bar wins across files
            sel = np.flatnonzero((self.times - 60 >= t[0]) & (self.times - self.lookback <= t[-1]))
            if len(sel):
                want = self.times[sel]
                idx = np.searchsorted(t, want - 60, side="right") - 1
                ok = idx >= 0
                ok[ok] &= t[idx[ok]] >= want[ok] - self.lookback
                sel, idx = sel[ok], idx[ok]
                newer = t[idx] > bar_time[sel]
                out[sel[newer]], bar_time[sel[newer]] = c[idx[newer]], t[idx[newer]]
            # gaps: within the file, and from the last bar of the files before it
            starts = np.concatenate(([previous], t)) if previous is not None else t
            if len(starts) > 1:
                between = np.diff(starts) // 60 - 1
                k = int(np.argmax(between))
                if between[k] > gaps["max_gap_minutes"]:
                    gaps["max_gap_minutes"], gaps["gap_from"] = int(between[k]), int(starts[k]) + 60
            gaps["minutes"] += len(t)
            gaps["first"] = int(t[0]) if gaps["first"] is None else gaps["first"]
            gaps["last"] = previous = int(t[-1])
        self._closes[(venue, symbol)], self._gaps[(venue, symbol)] = out, gaps

    def at_boundaries(self, venue: str, symbol: str) -> np.ndarray:
        """Close of the last minute bar ending by each boundary, within the hour before it; NaN otherwise."""
        if (venue, symbol) not in self._closes:
            self._scan(venue, symbol)
        return self._closes[(venue, symbol)]

    def gaps(self, venue: str, symbol: str) -> dict:
        """Minutes stored, first and last bar, and the longest run of minutes without a bar (and its start)."""
        if (venue, symbol) not in self._gaps:
            self._scan(venue, symbol)
        return self._gaps[(venue, symbol)]


class UsdPrices:
    """Market prices in dollars at every boundary in `times`, by asset key (config/prices.yaml). With `months`,
    only the R10 and R11 files of those months are read (for a slice of the window that starts a day or more
    after the price window: the DEX ranking looks a day back, and conversion rates are carried for 12 hours)."""

    def __init__(self, settings, store, times: np.ndarray, *, months: tuple[str, str] | None = None):
        self.settings, self.store = settings, store
        self.times = np.asarray(times, dtype=np.int64)
        self.months = months
        self.closes = ExchangeCloses(store, self.times, months=months)
        path = store.file(*ASSETS_FILE)
        self.assets = {r["key"]: r for r in store.read(path).to_pylist()} if path.is_file() else {}
        # R11 rows are matched to keys by address, so a key renamed in the config needs no rebuild of R11
        p = settings.prices
        self._key_of = {r["asset"]: k for k, r in self.assets.items()}
        self._key_of[NATIVE] = "ETH"
        self._key_of.update({address: k for k, (address, _dec) in p.references.items()})
        self._key_of.update({a.address: k for k, a in p.assets.items()})
        pools = store.file(*POOLS_FILE)
        self._metapool = {(r["pool"], r["asset"], r["ref_key"]): bool(r["underlying"]) for r in
                          (store.read(pools, columns=["pool", "asset", "ref_key", "underlying"]).to_pylist()
                           if pools.is_file() else [])}
        self._pools: dict[str, list[dict]] = defaultdict(list)  # key -> candidates, each with hourly arrays
        self._by_id: dict[tuple, dict] = {}
        self._rate: dict[str, np.ndarray] = {}
        self._pt: dict[str, tuple[np.ndarray, str | None]] = {}
        self._load_r11()
        self._usd: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._dex_detail: dict[str, tuple[list[dict], np.ndarray, np.ndarray]] = {}
        self._judged: dict[str, tuple[np.ndarray, np.ndarray]] = {}  # key -> (unassessed, largest pool in dollars)
        lagged = self.times - CHOICE_LAG_SECONDS
        j = np.searchsorted(self.times, lagged)
        has = j < len(self.times)
        has[has] &= self.times[j[has]] == lagged[has]
        self._lag_from, self._lag_to = j[has], np.flatnonzero(has)

    def _series(self) -> np.ndarray:
        return np.full(len(self.times), np.nan)

    def _key(self, address, stored):
        return self._key_of.get(address, stored) if address else stored

    def _load_r11(self) -> None:
        base = ["snapshot_utc", "asset", "asset_key", "kind", "venue", "source", "ref", "ref_key", "value",
                "depth_asset", "depth_ref", "failed_reads", "fee"]
        files = [(path, base) for path in in_months(self.store.files(R11), self.months)]
        if self.settings.prices.balancer is not None:  # Balancer's table, with the token held for the reference
            files += [(path, [*base, "ref_token"]) for path in in_months(self.store.files(R11_BALANCER), self.months)]
        if self.settings.prices.uniswap_v4 is not None:
            files += [(path, base) for path in in_months(self.store.files(R11_UNISWAP_V4), self.months)]
        index = self._by_id  # (pool, asset, reference key) -> its candidate
        for path, cols in files:
            tab = self.store.read(path, columns=cols)
            idx, ok = _positions(self.times, unix_seconds(tab.column("snapshot_utc")))
            if not ok.any():
                continue
            pos = np.flatnonzero(ok)
            col = {c: tab.column(c).to_pylist() for c in cols[1:]}
            value = tab.column("value").to_numpy(zero_copy_only=False).astype(float)
            d_asset = tab.column("depth_asset").to_numpy(zero_copy_only=False).astype(float)
            d_ref = tab.column("depth_ref").to_numpy(zero_copy_only=False).astype(float)
            fee = np.array([np.nan if f is None else float(f) for f in col["fee"]])  # millionths; Curve's: none
            kind = np.asarray(col["kind"], dtype=object)
            # pools: one candidate per (pool, asset, reference), every hour, priced or not
            pool_pos = pos[kind[pos] == "pool"]
            groups: dict[tuple, list[int]] = defaultdict(list)
            for j in pool_pos:
                groups[(col["source"][j], col["asset"][j], col["ref_key"][j])].append(j)
            for gkey, js in groups.items():
                cand = index.get(gkey)
                if cand is None:
                    j0 = js[0]
                    source, asset, ref_key = gkey
                    held = col["ref_token"][j0] if "ref_token" in col else None
                    cand = index[gkey] = {
                        "source": source, "venue": col["venue"][j0], "asset": asset,
                        "key": self._key(asset, col["asset_key"][j0]), "ref": self._key(col["ref"][j0], ref_key),
                        "metapool": self._metapool.get(gkey, False),
                        # a reference held as an ERC-4626 wrapper, valued at its exchange rate (Balancer)
                        "wrapper": held if held and held != col["ref"][j0] else None,
                        "price": self._series(), "depth_asset": self._series(), "depth_ref": self._series(),
                        "fee": self._series(),
                        "failed": np.zeros(len(self.times), dtype=bool), "seen": np.zeros(len(self.times), dtype=bool)}
                    self._pools[cand["key"]].append(cand)
                cand["failed"][idx[js]] = [read_failed(col["failed_reads"][j]) for j in js]
                cand["seen"][idx[js]] = True
                js = np.asarray(js)
                cand["price"][idx[js]] = value[js]
                cand["depth_asset"][idx[js]] = d_asset[js]
                cand["depth_ref"][idx[js]] = d_ref[js]
                cand["fee"][idx[js]] = fee[js]
            # exchange rates and PT prices
            other = pos[(kind[pos] != "pool") & ~np.isnan(value[pos])]
            venue = np.asarray(col["venue"], dtype=object)
            # Aave's adapter first, so that a call on the token itself overwrites it where both exist
            for j in other[np.argsort(np.where(venue[other] == "token", 1, 0), kind="stable")]:
                k = self._key(col["asset"][j], col["asset_key"][j])
                if kind[j] == "rate":
                    self._rate.setdefault(k, self._series())[idx[j]] = value[j]
                elif kind[j] == "pt":
                    series = self._pt[k][0] if k in self._pt else self._series()
                    series[idx[j]] = value[j]
                    self._pt[k] = (series, self._key(col["ref"][j], col["ref_key"][j]))

    def _dex(self, key: str, seen: frozenset) -> tuple[np.ndarray, list[dict], np.ndarray, np.ndarray,
                                                       np.ndarray, np.ndarray]:
        """The asset's DEX price in dollars each hour, the candidates, the one chosen each hour (-1: none), every
        candidate's dollar quote where it may set the price (NaN elsewhere); and, each hour, whether a candidate
        could not be judged (a failed read left its price or a depth empty, or it held both of its tokens but its
        reference had no dollar price) and the dollar value of the largest one holding both of its tokens."""
        cands = self._pools.get(key, [])
        n = len(self.times)
        if not cands:
            return self._series(), [], np.full(n, -1), np.empty((0, n)), np.zeros(n, dtype=bool), self._series()
        price = np.vstack([c["price"] for c in cands])
        depth_asset = np.vstack([c["depth_asset"] for c in cands])
        side_asset = depth_asset * price  # in units of the reference token
        side_ref = np.vstack([c["depth_asset"] * c["price"] if c["metapool"] else c["depth_ref"] for c in cands])
        ref_usd = np.vstack([self.usd(c["ref"], seen)[0] for c in cands])
        failed = np.vstack([c["failed"] for c in cands])
        held_ref = np.vstack([c["depth_asset"] if c["metapool"] else c["depth_ref"] for c in cands])
        # A pool charging more than MAX_FEE sets no price, whatever it holds (an unknown fee, Curve's, passes).
        cheap = ~(np.vstack([c["fee"] for c in cands]) > MAX_FEE)
        with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
            total = side_asset + side_ref
            ok = (price > 0) & (total > 0) & (np.minimum(side_asset, side_ref) >= TWO_SIDED_SHARE * total) & cheap
            value = total * ref_usd
            two_sided = ok & ~np.isnan(value)
            empty_side = (depth_asset == 0) | (held_ref == 0)  # cannot set a price, whatever the failed read
            unassessed = ((failed & (np.isnan(price) | np.isnan(side_asset) | np.isnan(side_ref)) & ~empty_side
                           & cheap) | (ok & np.isnan(ref_usd))).any(axis=0)
            largest = np.where(two_sided, value, -np.inf).max(axis=0)
            largest[~np.isfinite(largest)] = np.nan
            ok &= value >= MIN_POOL_USD
            quote = np.where(ok, price * ref_usd, np.nan)
        now = np.where(ok, value, -np.inf)
        before = np.full(now.shape, -np.inf)
        before[:, self._lag_to] = now[:, self._lag_from]
        before = np.where(ok, before, -np.inf)  # ranked on the day before only if it may set the price now
        has_before = np.isfinite(before).any(axis=0)
        pick = np.where(has_before, np.argmax(before, axis=0), np.argmax(now, axis=0))
        chosen = np.where(ok.any(axis=0), pick, -1)
        cols = np.arange(n)
        out = np.where(chosen >= 0, quote[np.maximum(chosen, 0), cols], np.nan)
        return out, cands, chosen, quote, unassessed, largest

    def exchange(self, venue: str, symbol: str) -> np.ndarray:
        """Dollar price of a pair's base asset, through the configured conversion of its quote asset (carried
        over gaps of up to 12 hours)."""
        pair = self.settings.prices.pair(venue, symbol)
        price = self.closes.at_boundaries(venue, symbol)
        conv = self.settings.prices.dollar_conversion.get(pair.quote)
        if conv is None:
            return price
        return price * carry_forward(self.times, self.exchange(conv.venue, conv.symbol), CONVERSION_CARRY_SECONDS)

    def usd(self, key: str, _visiting: frozenset = frozenset()) -> tuple[np.ndarray, np.ndarray]:
        """(dollar price, method) at every boundary; method is '' where there is no market price."""
        if key == "ETH":  # native ether in Curve pools: priced as WETH
            key = "WETH"
        if key in self._usd:
            return self._usd[key]
        price, method = self._series(), np.full(len(self.times), "", dtype=object)
        if key in _visiting:
            return price, method
        seen = _visiting | {key}

        def fill(values: np.ndarray, how: str) -> None:
            take = np.isnan(price) & ~np.isnan(values)
            price[take] = values[take]
            method[take] = how

        cfg = self.settings.prices.assets.get(key)
        row = self.assets.get(key, {})
        if cfg and cfg.binance:
            fill(self.exchange("binance", cfg.binance), "exchange")
        if cfg and cfg.coinbase:
            fill(self.exchange("coinbase", cfg.coinbase), "exchange")
        dex, cands, chosen, quote, unassessed, largest = self._dex(key, seen)
        fill(dex, "dex")
        if key in self._pt:
            rel, ref_key = self._pt[key]
            if ref_key:
                fill(rel * self.usd(ref_key, seen)[0], "pt")
        underlying = (cfg.underlying if cfg else None) or row.get("underlying")
        if underlying and key in self._rate:
            fill(self._rate[key] * self.usd(underlying, seen)[0], "rate")
        peg = (cfg.peg if cfg else None) or row.get("peg")
        if peg:
            fill(self.usd(peg, seen)[0], "peg")
        if not _visiting:  # memoise only complete answers (a cycle cut short is not one)
            self._usd[key] = (price, method)
            self._dex_detail[key] = (cands, chosen, quote)
            self._judged[key] = (unassessed, largest)
        return price, method

    def dex_detail(self, key: str) -> tuple[list[dict], np.ndarray, np.ndarray]:
        """The asset's pool candidates, the one that set its DEX price each hour (-1: none), and each
        candidate's dollar quote where it may set the price."""
        self.usd(key)
        return self._dex_detail.get(key, ([], np.full(len(self.times), -1), np.empty((0, len(self.times)))))

    def unassessed(self, key: str) -> np.ndarray:
        """Hours in which a pool of the asset could not be judged: a failed read left its price or a depth empty,
        or it held both of its tokens but its reference had no dollar price."""
        self.usd(key)
        return self._judged.get(key, (np.zeros(len(self.times), dtype=bool), None))[0]

    def rows_seen(self, source: str, asset: str, ref_key: str) -> np.ndarray | None:
        """Hours in which the pool candidate (pool, asset, reference key) has a row in R11 or its tables; None
        if it has none at all."""
        cand = self._by_id.get((source, asset, ref_key))
        return None if cand is None else cand["seen"]

    def largest_pool_usd(self, key: str) -> np.ndarray:
        """Dollar value, each hour, of the asset's largest pool holding both of its tokens (NaN: none)."""
        self.usd(key)
        return self._judged.get(key, (None, self._series()))[1]

    def market_quotes(self, key: str) -> np.ndarray:
        """Every market quote for the asset each hour, in dollars: its exchange prices and the pools that may set
        its price (rows; NaN where a source has none)."""
        cfg = self.settings.prices.assets.get(key)
        rows = [self.exchange(v, sym) for v, sym in (("binance", cfg.binance if cfg else None),
                                                       ("coinbase", cfg.coinbase if cfg else None)) if sym]
        _c, _chosen, quote = self.dex_detail(key)
        return np.vstack([*rows, quote]) if rows or len(quote) else np.empty((0, len(self.times)))


def oracle_usd(store, times: np.ndarray, markets: tuple[str, ...] = ("aave_core", "aave_prime", "sparklend"),
               months: tuple[str, str] | None = None) -> dict[str, np.ndarray]:
    """The lending protocols' oracle price in dollars, by reserve address, at every boundary: Aave Core's where
    it lists the asset, else Aave Prime's, else SparkLend's (`months` limits the files read)."""
    times = np.asarray(times, dtype=np.int64)
    out: dict[str, np.ndarray] = {}
    for market in markets:
        for path in in_months(sorted((store.root / R05 / f"market={market}").glob("month=*/part-0.parquet")), months):
            tab = store.read(path, columns=["snapshot_utc", "reserve", "price", "base_currency_unit"])
            tab = tab.filter(pc.and_(pc.is_valid(tab.column("price")), pc.is_valid(tab.column("base_currency_unit"))))
            if tab.num_rows == 0:
                continue
            idx, ok = _positions(times, unix_seconds(tab.column("snapshot_utc")))
            reserve = np.asarray([r.lower() for r in tab.column("reserve").to_pylist()], dtype=object)
            price = np.array([int(p) / int(u) if int(u) else np.nan for p, u in
                              zip(tab.column("price").to_pylist(), tab.column("base_currency_unit").to_pylist(),
                                  strict=True)])
            for r in np.unique(reserve[ok]):
                sel = ok & (reserve == r)
                series = out.setdefault(r, np.full(len(times), np.nan))
                empty = np.isnan(series[idx[sel]])
                series[idx[sel][empty]] = price[sel][empty]
    return out


def comet_oracle(store, times: np.ndarray, aave: dict[str, np.ndarray], months: tuple[str, str] | None = None
                 ) -> tuple[dict[str, np.ndarray], dict[tuple[str, int], float]]:
    """Compound v3's collateral prices in dollars, by asset address, at every boundary (the first market that
    lists the asset, in market order), and the dollar value of each collateral supplied at each midnight
    (summed over the markets); `months` limits the files read.

    A Comet market quotes every price (`getPrice`, 8 decimals) in its own unit (dollars in the USDC market,
    ether in the WETH market). The unit is turned into dollars through the market's base token: its price in
    the unit (R07 `base_price`) and Aave's dollar price for it (R05), so the result stays an oracle price.
    """
    from ch1runs.comet import R07, R07_COLLATERAL

    times = np.asarray(times, dtype=np.int64)
    unit_usd: dict[str, np.ndarray] = {}  # market -> dollars per unit of its prices
    for path in in_months(store.files(R07), months):
        tab = store.read(path, columns=["market", "snapshot_utc", "base_token", "base_price"])
        tab = tab.filter(pc.is_valid(tab.column("base_price")))
        if tab.num_rows == 0:
            continue
        idx, ok = _positions(times, unix_seconds(tab.column("snapshot_utc")))
        market = np.asarray(tab.column("market").to_pylist(), dtype=object)
        base = np.asarray([b.lower() for b in tab.column("base_token").to_pylist()], dtype=object)
        base_price = np.array([int(x) / 1e8 for x in tab.column("base_price").to_pylist()])
        for m in np.unique(market[ok]):
            sel = np.flatnonzero(ok & (market == m))
            for b in np.unique(base[sel]):
                rows = sel[base[sel] == b]
                if b not in aave:
                    continue
                with np.errstate(divide="ignore", invalid="ignore"):
                    value = np.where(base_price[rows] > 0, aave[b][idx[rows]] / base_price[rows], np.nan)
                unit_usd.setdefault(m, np.full(len(times), np.nan))[idx[rows]] = value
    prices: dict[str, np.ndarray] = {}
    supplied: dict[tuple[str, int], float] = defaultdict(float)
    for path in in_months(store.files(R07_COLLATERAL), months):
        tab = store.read(path, columns=["market", "snapshot_utc", "asset", "price", "total_supply_asset", "scale"])
        tab = tab.filter(pc.is_valid(tab.column("price")))
        if tab.num_rows == 0:
            continue
        t = unix_seconds(tab.column("snapshot_utc"))
        idx, ok = _positions(times, t)
        market = np.asarray(tab.column("market").to_pylist(), dtype=object)
        asset = np.asarray([a.lower() for a in tab.column("asset").to_pylist()], dtype=object)
        price = np.array([int(x) / 1e8 for x in tab.column("price").to_pylist()])
        amount = np.array([int(q) / int(sc) if q is not None and sc and int(sc) else np.nan for q, sc in
                           zip(tab.column("total_supply_asset").to_pylist(), tab.column("scale").to_pylist(),
                               strict=True)])
        usd = np.full(len(t), np.nan)
        for m in np.unique(market[ok]):
            if m in unit_usd:
                sel = np.flatnonzero(ok & (market == m))
                usd[sel] = price[sel] * unit_usd[m][idx[sel]]
        for m in sorted(set(market[ok])):
            sel = np.flatnonzero(ok & (market == m) & ~np.isnan(usd))
            for a in np.unique(asset[sel]):
                rows = sel[asset[sel] == a]
                series = prices.setdefault(a, np.full(len(times), np.nan))
                empty = np.isnan(series[idx[rows]])
                series[idx[rows][empty]] = usd[rows][empty]
        midnight = np.flatnonzero(ok & (t % 86400 == 0) & ~np.isnan(usd) & ~np.isnan(amount))
        for j in midnight:
            supplied[(asset[j], int(t[j]))] += float(amount[j] * usd[j])
    return prices, dict(supplied)
