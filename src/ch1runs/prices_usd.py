"""Dollar prices by asset and hour, from R10 and R11, and the protocols' oracle prices from R05 and R07.

Used by `qa prices` now and by D5 (chunk 9). The price at boundary T is the close of the minute that
ends at T (the bar opening at T - 60 s), or of the latest minute in the hour before T; on-chain prices
are read at B(T). An asset's market price comes, in this order, from:

1. an exchange (its Binance pair, else its Coinbase product), converted into dollars;
2. the DEX pool chosen for that hour (`chosen` in R11: the deepest a day earlier among those with a price)
   times the dollar price of the pool's reference token;
3. for a Pendle principal token, its price in the market's asset times that asset's dollar price;
4. for a yield token, its exchange rate times its underlying's dollar price; for a pegged token, its peg.

An hour with none of these has no market price (NaN); `qa prices` reports such hours, and chunk 9 settles
how D5 treats them (docs/decisions.md, Open questions).
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pyarrow.compute as pc

from ch1runs.prices_cex import R10
from ch1runs.prices_onchain import ASSETS_FILE, NATIVE, R11
from ch1runs.state import TABLE as R05
from ch1runs.util import unix_seconds

LOOKBACK_SECONDS = 3600


def _positions(times: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Index of each t in the sorted `times`, and whether it is there."""
    idx = np.searchsorted(times, t)
    ok = idx < len(times)
    ok[ok] &= times[idx[ok]] == t[ok]
    return idx, ok


class ExchangeCloses:
    """Minute bars of R10 turned into prices at hourly boundaries, read one month file at a time: only the
    hourly prices and the gap summary are kept, not the minutes."""

    def __init__(self, store, times: np.ndarray):
        self.store, self.times = store, np.asarray(times, dtype=np.int64)
        self._closes: dict[tuple[str, str], np.ndarray] = {}
        self._gaps: dict[tuple[str, str], dict] = {}

    def _scan(self, venue: str, symbol: str) -> None:
        base = self.store.root / R10 / f"venue={venue}" / f"symbol={symbol}"
        out = np.full(len(self.times), np.nan)
        bar_time = np.full(len(self.times), -1, dtype=np.int64)  # open time of the bar each price came from
        gaps = {"minutes": 0, "first": None, "last": None, "max_gap_minutes": 0, "gap_from": None}
        previous = None  # open time of the last bar seen so far
        for path in sorted(base.glob("month=*/part-0.parquet")):
            tab = self.store.read(path, columns=["open_time", "close"])
            if tab.num_rows == 0:
                continue
            t = unix_seconds(tab.column("open_time"))
            c = tab.column("close").to_numpy(zero_copy_only=False)
            order = np.argsort(t, kind="stable")
            t, c = t[order], c[order]
            # boundaries whose look-back window overlaps this file; the latest bar wins across files
            sel = np.flatnonzero((self.times - 60 >= t[0]) & (self.times - LOOKBACK_SECONDS <= t[-1]))
            if len(sel):
                want = self.times[sel]
                idx = np.searchsorted(t, want - 60, side="right") - 1
                ok = idx >= 0
                ok[ok] &= t[idx[ok]] >= want[ok] - LOOKBACK_SECONDS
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
    """Market prices in dollars at every boundary in `times`, by asset key (config/prices.yaml)."""

    def __init__(self, settings, store, times: np.ndarray):
        self.settings, self.store = settings, store
        self.times = np.asarray(times, dtype=np.int64)
        self.closes = ExchangeCloses(store, self.times)
        path = store.file(*ASSETS_FILE)
        self.assets = {r["key"]: r for r in store.read(path).to_pylist()} if path.is_file() else {}
        # R11 rows are matched to keys by address, so a key renamed in the config needs no rebuild of R11
        p = settings.prices
        self._key_of = {r["asset"]: k for k, r in self.assets.items()}
        self._key_of[NATIVE] = "ETH"
        self._key_of.update({address: k for k, (address, _dec) in p.references.items()})
        self._key_of.update({a.address: k for k, a in p.assets.items()})
        self._pool: dict[str, dict[str, np.ndarray]] = defaultdict(dict)  # key -> ref key -> price in ref units
        self._rate: dict[str, np.ndarray] = {}
        self._pt: dict[str, tuple[np.ndarray, str | None]] = {}
        self._load_r11()
        self._usd: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    def _series(self) -> np.ndarray:
        return np.full(len(self.times), np.nan)

    def _load_r11(self) -> None:
        cols = ["snapshot_utc", "asset", "asset_key", "kind", "venue", "ref", "ref_key", "value", "chosen"]
        for path in self.store.files(R11):
            tab = self.store.read(path, columns=cols)
            keep = pc.or_(pc.fill_null(tab.column("chosen"), False), pc.not_equal(tab.column("kind"), "pool"))
            tab = tab.filter(pc.and_(keep, pc.is_valid(tab.column("value"))))
            if tab.num_rows == 0:
                continue
            idx, ok = _positions(self.times, unix_seconds(tab.column("snapshot_utc")))
            value = tab.column("value").to_numpy(zero_copy_only=False)
            kind = np.asarray(tab.column("kind").to_pylist(), dtype=object)
            key = np.asarray([self._key_of.get(a, k) for a, k in zip(tab.column("asset").to_pylist(),
                                                                     tab.column("asset_key").to_pylist(), strict=True)],
                             dtype=object)
            ref = np.asarray([self._key_of.get(a, k) if a else k for a, k in zip(tab.column("ref").to_pylist(),
                                                                                tab.column("ref_key").to_pylist(),
                                                                                strict=True)], dtype=object)
            venue = np.asarray(tab.column("venue").to_pylist(), dtype=object)
            # Aave's adapter first, so that a call on the token itself overwrites it where both exist.
            order = np.argsort(np.where(venue == "token", 1, 0), kind="stable")
            for j in order[ok[order]]:
                k, i = key[j], idx[j]
                if kind[j] == "pool":
                    self._pool[k].setdefault(ref[j], self._series())[i] = value[j]
                elif kind[j] == "rate":
                    self._rate.setdefault(k, self._series())[i] = value[j]
                elif kind[j] == "pt":
                    series = self._pt[k][0] if k in self._pt else self._series()
                    series[i] = value[j]
                    self._pt[k] = (series, ref[j])

    def exchange(self, venue: str, symbol: str) -> np.ndarray:
        """Dollar price of a pair's base asset, through the configured conversion of its quote asset."""
        pair = self.settings.prices.pair(venue, symbol)
        price = self.closes.at_boundaries(venue, symbol)
        conv = self.settings.prices.dollar_conversion.get(pair.quote)
        if conv is None:
            return price
        return price * self.exchange(conv.venue, conv.symbol)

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
        for ref_key, rel in self._pool.get(key, {}).items():
            fill(rel * self.usd(ref_key, seen)[0], "dex")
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
        return price, method


def oracle_usd(store, times: np.ndarray, markets: tuple[str, ...] = ("aave_core", "aave_prime", "sparklend")
               ) -> dict[str, np.ndarray]:
    """The lending protocols' oracle price in dollars, by reserve address, at every boundary: Aave Core's where
    it lists the asset, else Aave Prime's, else SparkLend's."""
    times = np.asarray(times, dtype=np.int64)
    out: dict[str, np.ndarray] = {}
    for market in markets:
        for path in sorted((store.root / R05 / f"market={market}").glob("month=*/part-0.parquet")):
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


def comet_oracle(store, times: np.ndarray, aave: dict[str, np.ndarray]
                 ) -> tuple[dict[str, np.ndarray], dict[tuple[str, int], float]]:
    """Compound v3's collateral prices in dollars, by asset address, at every boundary (the first market that
    lists the asset, in market order), and the dollar value of each collateral supplied at each midnight
    (summed over the markets).

    A Comet market quotes every price (`getPrice`, 8 decimals) in its own unit (dollars in the USDC market,
    ether in the WETH market). The unit is turned into dollars through the market's base token: its price in
    the unit (R07 `base_price`) and Aave's dollar price for it (R05), so the result stays an oracle price.
    """
    from ch1runs.comet import R07, R07_COLLATERAL

    times = np.asarray(times, dtype=np.int64)
    unit_usd: dict[str, np.ndarray] = {}  # market -> dollars per unit of its prices
    for path in store.files(R07):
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
    for path in store.files(R07_COLLATERAL):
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
