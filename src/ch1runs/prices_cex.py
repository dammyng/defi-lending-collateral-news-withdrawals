"""Chunk 5: exchange prices (R10).

* Binance: the monthly files of 1-minute klines for spot pairs, from data.binance.vision. Each zip is
  checked against the SHA-256 Binance publishes beside it before it is read. Binance's spot files give
  times in milliseconds up to 2024 and in microseconds from 1 January 2025; both are stored as
  milliseconds.
* Coinbase: 60-second candles from the Exchange API, 300 a request. Coinbase publishes no candle for a
  minute without trades, so a thin market has gaps; Binance writes such minutes with zero volume.

One file per venue, symbol and month: raw/R10_cex_prices/venue=<venue>/symbol=<symbol>/month=YYYY-MM/.
Prices are floats: exchange prices are decimals with at most eight places and are never summed here.
`open_time` is the start of the minute (UTC); a bar covers [open_time, open_time + 60 s).
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import logging
import zipfile
from typing import Any

import pyarrow as pa

from ch1runs.http import HttpClient, NotFound
from ch1runs.util import iso, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.prices")

R10 = "raw/R10_cex_prices"
SCHEMA = pa.schema([
    pa.field("venue", pa.string()), pa.field("symbol", pa.string()),
    pa.field("open_time", pa.timestamp("ms", tz="UTC")),
    pa.field("open", pa.float64()), pa.field("high", pa.float64()), pa.field("low", pa.float64()),
    pa.field("close", pa.float64()), pa.field("volume", pa.float64()), pa.field("quote_volume", pa.float64()),
    pa.field("trades", pa.int64()),
])
BINANCE_PATH = "/data/spot/monthly/klines/{symbol}/1m/{symbol}-1m-{month}.zip"
COINBASE_CANDLES = 300
# A month whose file was missing is asked for again on later runs while it ended this recently: Binance
# publishes a month's file a few days after the month ends.
RECHECK_DAYS = 15


def _table(rows: dict[str, list]) -> pa.Table:
    return pa.table({f.name: pa.array(rows.get(f.name, []), f.type) for f in SCHEMA}, schema=SCHEMA)


def _empty() -> pa.Table:
    return _table({})


def _minutes(month: str) -> int:
    return (to_unix(next_month_start(month)) - to_unix(month_start(month))) // 60


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _month_finished(month: str) -> bool:
    return next_month_start(month) <= _now()


def _skip(store, path, venue: str, symbol: str, month: str) -> bool:
    """True if the month is already stored; a missing Binance file is asked for again for a while."""
    if not store.is_complete(path, {"venue": venue, "symbol": symbol, "month": month}):
        return False
    params = store.manifest(path).get("params", {})
    if params.get("status") != "no file":
        return True
    checked = dt.datetime.fromisoformat(str(params.get("checked_utc", "1970-01-01T00:00:00Z")).replace("Z", "+00:00"))
    return checked - next_month_start(month) >= dt.timedelta(days=RECHECK_DAYS)


# ---------------------------------------------------------------------------- Binance

def parse_binance_zip(data: bytes, month: str) -> tuple[dict[str, list], str, int]:
    """Columns of a monthly 1-minute kline zip, times in ms, in time order; the unit the file used ('ms' or
    'us'); and how many repeated lines were dropped. A minute written twice with the same values is kept once;
    written twice with different values, the file is refused."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected one CSV in the zip, found {names}")
        text = zf.read(names[0]).decode()
    lo, hi = to_unix(month_start(month)) * 1000, to_unix(next_month_start(month)) * 1000
    bars: dict[int, tuple] = {}
    units = set()
    repeated = 0
    for row in csv.reader(io.StringIO(text)):
        if not row or not row[0].strip().isdigit():
            continue  # a header line, if the file has one
        t = int(row[0])
        if t >= 10**14:  # microseconds (spot files from 2025)
            units.add("us")
            t //= 1000
        else:
            units.add("ms")
        if not (lo <= t < hi) or t % 60_000:
            raise ValueError(f"kline at {t} ms lies outside {month} or off the minute")
        bar = (*(float(row[i]) for i in range(1, 6)), float(row[7]), int(row[8]))
        if t in bars:
            if bars[t] != bar:
                raise ValueError(f"{month}: two different klines for {iso(t // 1000)}")
            repeated += 1
            continue
        bars[t] = bar
    if len(units) > 1:
        raise ValueError(f"{month}: mixed timestamp units {sorted(units)}")
    times = sorted(bars)
    cols: dict[str, list] = {"open_time": times}
    for i, k in enumerate(("open", "high", "low", "close", "volume", "quote_volume", "trades")):
        cols[k] = [bars[t][i] for t in times]
    return cols, (units.pop() if units else "ms"), repeated


def binance_month(settings, http: HttpClient, store, symbol: str, month: str, *, force: bool = False) -> dict:
    path = store.partition(R10, venue="binance", symbol=symbol, month=month)
    if not force and _skip(store, path, "binance", symbol, month):
        return {"venue": "binance", "symbol": symbol, "month": month, "status": "skipped (complete)"}
    if not _month_finished(month):
        return {"venue": "binance", "symbol": symbol, "month": month, "status": "month not over"}
    url = settings.prices.binance_url + BINANCE_PATH.format(symbol=symbol, month=month)
    base = {"venue": "binance", "symbol": symbol, "month": month, "url": url,
            "checked_utc": _now().strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        checksum = http.get(url + ".CHECKSUM").text.split()[0].lower()
    except NotFound:
        store.write(_empty(), path, name="R10_cex_prices", params={**base, "status": "no file", "rows": 0})
        return {"venue": "binance", "symbol": symbol, "month": month, "status": "no file"}
    for attempt in (1, 2):
        data = http.get(url).content
        digest = hashlib.sha256(data).hexdigest()
        if digest == checksum:
            break
        log.warning("binance %s %s: the zip does not match its published checksum (attempt %d)", symbol, month,
                    attempt)
    else:
        raise SystemExit(f"binance {symbol} {month}: the zip's SHA-256 differs from {url}.CHECKSUM twice")
    cols, unit, repeated = parse_binance_zip(data, month)
    n = len(cols["open_time"])
    if repeated:
        log.warning("binance %s %s: %d repeated klines (identical) dropped", symbol, month, repeated)
    table = _table({**cols, "venue": ["binance"] * n, "symbol": [symbol] * n})
    params = {**base, "status": "built", "zip_sha256": digest, "timestamp_unit": unit, "rows": n,
              "minutes_missing": _minutes(month) - n, "repeated_dropped": repeated}
    store.write(table, path, name="R10_cex_prices", params=params)
    log.info("binance %s %s: %d minutes (%d missing), times in %s", symbol, month, n, _minutes(month) - n, unit)
    return {"venue": "binance", "symbol": symbol, "month": month, "status": "built", "rows": n,
            "minutes_missing": _minutes(month) - n}


# ---------------------------------------------------------------------------- Coinbase

def coinbase_month(settings, http: HttpClient, store, product: str, month: str, *, force: bool = False) -> dict:
    path = store.partition(R10, venue="coinbase", symbol=product, month=month)
    if not force and _skip(store, path, "coinbase", product, month):
        return {"venue": "coinbase", "symbol": product, "month": month, "status": "skipped (complete)"}
    if not _month_finished(month):
        return {"venue": "coinbase", "symbol": product, "month": month, "status": "month not over"}
    start, stop = to_unix(month_start(month)), to_unix(next_month_start(month))
    url = f"{settings.prices.coinbase_url}/products/{product}/candles"
    bars: dict[int, list[float]] = {}
    requests = 0
    for lo in range(start, stop, COINBASE_CANDLES * 60):
        hi = min(lo + (COINBASE_CANDLES - 1) * 60, stop - 60)
        try:
            payload = http.get(url, params={"granularity": 60, "start": iso(lo), "end": iso(hi)}).json()
        except NotFound:
            raise SystemExit(f"coinbase: product {product} not found; check config/prices.yaml") from None
        requests += 1
        if not isinstance(payload, list):
            raise SystemExit(f"coinbase {product} {month}: unexpected answer {str(payload)[:200]}")
        for item in payload:
            t = int(item[0])
            if lo <= t <= hi:
                bars[t] = [float(x) for x in item[1:6]]  # low, high, open, close, volume
    times = sorted(bars)
    n = len(times)
    table = _table({
        "venue": ["coinbase"] * n, "symbol": [product] * n, "open_time": [t * 1000 for t in times],
        "open": [bars[t][2] for t in times], "high": [bars[t][1] for t in times], "low": [bars[t][0] for t in times],
        "close": [bars[t][3] for t in times], "volume": [bars[t][4] for t in times],
        "quote_volume": [None] * n, "trades": [None] * n,
    })
    params = {"venue": "coinbase", "symbol": product, "month": month, "status": "built", "url": url,
              "requests": requests, "rows": n, "minutes_missing": _minutes(month) - n,
              "checked_utc": _now().strftime("%Y-%m-%dT%H:%M:%SZ")}
    store.write(table, path, name="R10_cex_prices", params=params)
    log.info("coinbase %s %s: %d minutes (%d without trades), %d requests", product, month, n,
             _minutes(month) - n, requests)
    return {"venue": "coinbase", "symbol": product, "month": month, "status": "built", "rows": n,
            "minutes_missing": _minutes(month) - n}


def build_cex_prices(settings, store, months: list[str], *, venues: list[str] | None = None,
                     symbols: list[str] | None = None, force: bool = False, http: HttpClient | None = None
                     ) -> list[dict[str, Any]]:
    """Every configured pair for every month, Binance first (fast), then Coinbase (rate-limited)."""
    if settings.prices is None:
        raise SystemExit("config/prices.yaml is missing")
    pairs = [p for p in settings.prices.pairs if (not venues or p.venue in venues)
             and (not symbols or p.symbol in symbols)]
    if symbols:
        unknown = set(symbols) - {p.symbol for p in settings.prices.pairs}
        if unknown:
            raise SystemExit(f"not in config/prices.yaml: {', '.join(sorted(unknown))}")
    out: list[dict[str, Any]] = []
    for venue, fetch, rps in (("binance", binance_month, 10.0), ("coinbase", coinbase_month,
                                                                  settings.prices.coinbase_rps)):
        chosen = [p for p in pairs if p.venue == venue]
        if not chosen:
            continue
        client = http or HttpClient(per_second=rps)
        try:
            for p in chosen:
                for month in months:
                    out.append(fetch(settings, client, store, p.symbol, month, force=force))
        finally:
            if http is None:
                client.close()
    return out
