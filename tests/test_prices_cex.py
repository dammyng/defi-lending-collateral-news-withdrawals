"""Chunk 5, exchange prices (R10): Binance monthly files and Coinbase candles, against a fake web server."""

import dataclasses
import datetime as dt
import hashlib
import io
import json
import zipfile

import numpy as np
import pytest

from ch1runs import prices_cex
from ch1runs.http import NotFound
from ch1runs.prices_cex import BINANCE_PATH, R10, build_cex_prices, parse_binance_zip
from ch1runs.prices_usd import ExchangeCloses
from ch1runs.util import month_start, next_month_start, to_unix


class FakeResponse:
    def __init__(self, content: bytes):
        self.content = content
        self.text = content.decode(errors="replace")

    def json(self):
        return json.loads(self.content)


class FakeWeb:
    """Binance files by URL, and Coinbase candles by product (newest first, at most 300 an answer)."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.candles: dict[str, list[list]] = {}
        self.requests: list[str] = []

    def get(self, url, params=None):
        self.requests.append(url)
        if url in self.files:
            return FakeResponse(self.files[url])
        if "/products/" in url and url.endswith("/candles"):
            product = url.split("/products/")[1].split("/")[0]
            if product not in self.candles:
                raise NotFound(f"{product}: not found", status=404)
            lo = to_unix(dt.datetime.fromisoformat(params["start"].replace("Z", "+00:00")))
            hi = to_unix(dt.datetime.fromisoformat(params["end"].replace("Z", "+00:00")))
            assert (hi - lo) // 60 + 1 <= 300, "asked for more than 300 candles"
            rows = [c for c in self.candles[product] if lo <= c[0] <= hi]
            return FakeResponse(json.dumps(sorted(rows, reverse=True)).encode())
        raise NotFound(f"{url}: not found", status=404)


def kline_zip(symbol: str, month: str, *, micro: bool = False, header: bool = False, skip: tuple[int, ...] = (),
              price=lambda i: 2000.0 + i * 0.01) -> bytes:
    start, stop = to_unix(month_start(month)), to_unix(next_month_start(month))
    lines = ["open_time,open,high,low,close,volume,close_time,quote_volume,count,tbbv,tbqv,ignore"] if header else []
    for i, t in enumerate(range(start, stop, 60)):
        if i in skip:
            continue
        ms = t * 1000 * (1000 if micro else 1)
        p = price(i)
        lines.append(f"{ms},{p:.2f},{p + 1:.2f},{p - 1:.2f},{p:.2f},1.5,{ms + 59_999},{p * 1.5:.2f},7,0.5,{p / 2:.2f},0")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{symbol}-1m-{month}.csv", "\n".join(lines) + "\n")
    return buf.getvalue()


def publish(web: FakeWeb, settings, symbol: str, month: str, data: bytes, checksum: str | None = None) -> None:
    url = settings.prices.binance_url + BINANCE_PATH.format(symbol=symbol, month=month)
    web.files[url] = data
    digest = checksum or hashlib.sha256(data).hexdigest()
    web.files[url + ".CHECKSUM"] = f"{digest}  {symbol}-1m-{month}.zip\n".encode()


def test_parse_binance_zip_milliseconds_microseconds_and_headers():
    cols, unit, repeated = parse_binance_zip(kline_zip("ETHUSDT", "2024-02", skip=(5,)), "2024-02")
    assert unit == "ms" and len(cols["open_time"]) == 29 * 1440 - 1 and repeated == 0
    assert cols["open_time"][0] == to_unix(month_start("2024-02")) * 1000 and cols["trades"][0] == 7
    cols, unit, _ = parse_binance_zip(kline_zip("ETHUSDT", "2025-01", micro=True, header=True), "2025-01")
    assert unit == "us" and cols["open_time"][0] == to_unix(month_start("2025-01")) * 1000
    with pytest.raises(ValueError, match="outside"):
        parse_binance_zip(kline_zip("ETHUSDT", "2025-01"), "2025-02")


def rezip(data: bytes, edit) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        (name,) = zf.namelist()
        lines = zf.read(name).decode().splitlines()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, "\n".join(edit(lines)) + "\n")
    return buf.getvalue()


def test_repeated_klines_are_dropped_and_conflicting_ones_refused():
    data = kline_zip("ETHUSDT", "2024-02")
    cols, _unit, repeated = parse_binance_zip(rezip(data, lambda ls: ls[:10] + ls[8:]), "2024-02")
    assert repeated == 2 and len(cols["open_time"]) == 29 * 1440
    assert all(b > a for a, b in zip(cols["open_time"], cols["open_time"][1:], strict=False))
    clash = rezip(data, lambda ls: [*ls, ls[3].replace(",1.5,", ",2.5,", 1)])
    with pytest.raises(ValueError, match="two different klines"):
        parse_binance_zip(clash, "2024-02")


def test_binance_months_checked_stored_and_skipped(settings, store, monkeypatch):
    s = dataclasses.replace(settings, prices=dataclasses.replace(
        settings.prices, pairs=tuple(p for p in settings.prices.pairs if p.symbol in ("ETHUSDT", "SKYUSDT"))))
    web = FakeWeb()
    publish(web, s, "ETHUSDT", "2024-12", kline_zip("ETHUSDT", "2024-12", skip=tuple(range(100, 160))))
    publish(web, s, "ETHUSDT", "2025-01", kline_zip("ETHUSDT", "2025-01", micro=True))
    out = build_cex_prices(s, store, ["2024-12", "2025-01"], venues=["binance"], http=web)
    by = {(o["symbol"], o["month"]): o for o in out}
    assert by[("ETHUSDT", "2024-12")]["status"] == "built" and by[("ETHUSDT", "2024-12")]["minutes_missing"] == 60
    assert by[("ETHUSDT", "2025-01")]["status"] == "built" and by[("SKYUSDT", "2024-12")]["status"] == "no file"
    path = store.partition(R10, venue="binance", symbol="ETHUSDT", month="2025-01")
    params = store.manifest(path)["params"]
    assert params["timestamp_unit"] == "us" and params["zip_sha256"] == hashlib.sha256(
        web.files[s.prices.binance_url + BINANCE_PATH.format(symbol="ETHUSDT", month="2025-01")]).hexdigest()
    tab = store.read(path)
    assert tab.num_rows == 31 * 1440 and str(tab.schema.field("open_time").type) == "timestamp[ms, tz=UTC]"
    # A second run asks for nothing: stored months and long-past missing files are skipped.
    web.requests.clear()
    out = build_cex_prices(s, store, ["2024-12", "2025-01"], venues=["binance"], http=web)
    assert all(o["status"] == "skipped (complete)" for o in out) and web.requests == []
    # A missing file for a month that has only just ended is asked for again.
    monkeypatch.setattr(prices_cex, "_now", lambda: dt.datetime(2025, 1, 5, tzinfo=dt.UTC))
    store.write(prices_cex._empty(), store.partition(R10, venue="binance", symbol="SKYUSDT", month="2024-12"),
                name="R10_cex_prices", params={"venue": "binance", "symbol": "SKYUSDT", "month": "2024-12",
                                               "status": "no file", "checked_utc": "2025-01-03T00:00:00Z"})
    out = build_cex_prices(s, store, ["2024-12"], venues=["binance"], symbols=["SKYUSDT"], http=web)
    assert out[0]["status"] == "no file" and any("SKYUSDT" in u for u in web.requests)


def test_binance_zip_that_never_matches_its_checksum_stops(settings, store):
    s = dataclasses.replace(settings, prices=dataclasses.replace(
        settings.prices, pairs=tuple(p for p in settings.prices.pairs if p.symbol == "ETHUSDT")))
    web = FakeWeb()
    publish(web, s, "ETHUSDT", "2024-03", kline_zip("ETHUSDT", "2024-03"), checksum="0" * 64)
    with pytest.raises(SystemExit, match="SHA-256"):
        build_cex_prices(s, store, ["2024-03"], venues=["binance"], http=web)
    assert not store.partition(R10, venue="binance", symbol="ETHUSDT", month="2024-03").exists()


def test_coinbase_candles_in_pages_and_closes_at_boundaries(settings, store):
    s = dataclasses.replace(settings, prices=dataclasses.replace(
        settings.prices, pairs=tuple(p for p in settings.prices.pairs if p.symbol in ("USDT-USD", "ETH-USD"))))
    web = FakeWeb()
    start, stop = to_unix(month_start("2024-02")), to_unix(next_month_start("2024-02"))
    # USDT trades every minute but 10:00-10:59 on 2 Feb; ETH-USD every minute
    quiet = range(start + 86400 + 10 * 3600, start + 86400 + 11 * 3600, 60)
    web.candles["USDT-USD"] = [[t, 0.999, 1.001, 1.0, 1.0002, 10.0] for t in range(start, stop, 60) if t not in quiet]
    web.candles["ETH-USD"] = [[t, 1999, 2001, 2000, 2000 + (t - start) / 3600, 3.0] for t in range(start, stop, 60)]
    out = build_cex_prices(s, store, ["2024-02"], venues=["coinbase"], http=web)
    assert {o["symbol"]: o["minutes_missing"] for o in out} == {"ETH-USD": 0, "USDT-USD": 60}
    pages = -(-29 * 1440 // 300)
    assert sum(1 for u in web.requests if "ETH-USD" in u) == pages
    times = np.array([start + 3600, start + 86400 + 11 * 3600, start + 86400 + 12 * 3600], dtype=np.int64)
    closes = ExchangeCloses(store, times)
    eth = closes.at_boundaries("coinbase", "ETH-USD")
    assert eth[0] == pytest.approx(2000 + (3600 - 60) / 3600)  # the minute that ends at the boundary
    usdt = closes.at_boundaries("coinbase", "USDT-USD")
    assert np.isnan(usdt[1]) and usdt[2] == pytest.approx(1.0002)  # nothing in the hour before 11:00
    with pytest.raises(SystemExit, match="not found"):
        s2 = dataclasses.replace(s, prices=dataclasses.replace(s.prices, pairs=(
            dataclasses.replace(s.prices.pairs[0], symbol="NOPE-USD"),)))
        build_cex_prices(s2, store, ["2024-02"], venues=["coinbase"], http=web)
