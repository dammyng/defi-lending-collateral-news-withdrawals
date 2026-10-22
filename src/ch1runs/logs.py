"""Chunk 2: raw event logs by market and month (data/source/logs).

eth_getLogs is asked for every address of a market at once, over block ranges
that adapt to the provider: a range that returns too many logs (or that the
provider refuses) is halved, a sparse one is widened. Logs are stored exactly
as returned, one Parquet file per market and month, before any decoding.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np
import pyarrow as pa

from ch1runs.rpc import LogRangeTooLarge
from ch1runs.storage import sha256_text
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import (
    chunked,
    hex_to_int,
    month_start,
    next_month_start,
    to_unix,
)

log = logging.getLogger("ch1runs.logs")

TABLE = "source/logs"

SCHEMA = pa.schema(
    [
        pa.field("block_number", pa.int64(), nullable=False),
        pa.field("block_hash", pa.string()),
        pa.field("transaction_hash", pa.string(), nullable=False),
        pa.field("transaction_index", pa.int32()),
        pa.field("log_index", pa.int32(), nullable=False),
        pa.field("address", pa.string(), nullable=False),
        pa.field("topic0", pa.string()),
        pa.field("topic1", pa.string()),
        pa.field("topic2", pa.string()),
        pa.field("topic3", pa.string()),
        pa.field("data", pa.string(), nullable=False),
    ]
)


def normalise_log(raw: dict[str, Any]) -> dict[str, Any]:
    if raw.get("removed"):
        raise ValueError(f"removed log in finalised range: {raw.get('transactionHash')}")
    topics = list(raw.get("topics") or [])
    topics = [t.lower() for t in topics] + [None] * (4 - len(topics))
    return {
        "block_number": hex_to_int(raw["blockNumber"]),
        "block_hash": (raw.get("blockHash") or "").lower() or None,
        "transaction_hash": raw["transactionHash"].lower(),
        "transaction_index": hex_to_int(raw.get("transactionIndex")),
        "log_index": hex_to_int(raw["logIndex"]),
        "address": raw["address"].lower(),
        "topic0": topics[0],
        "topic1": topics[1],
        "topic2": topics[2],
        "topic3": topics[3],
        "data": (raw.get("data") or "0x").lower(),
    }


def normalise_topics(topics: Sequence[Any] | None) -> list[Any] | None:
    """eth_getLogs topic filter with lower-case hex; trailing wildcards dropped."""
    if not topics:
        return None
    out: list[Any] = []
    for t in topics:
        if t is None:
            out.append(None)
        elif isinstance(t, (list, tuple)):
            out.append(sorted({x.lower() for x in t}))
        else:
            out.append(t.lower())
    while out and out[-1] is None:
        out.pop()
    return out or None


def matches_topics(row: dict[str, Any], topics: list[Any] | None) -> bool:
    for i, want in enumerate(topics or []):
        if want is None:
            continue
        have = row[f"topic{i}"]
        if (have not in want) if isinstance(want, list) else (have != want):
            return False
    return True


def merge_tables(tables: Sequence[pa.Table]) -> pa.Table:
    """Concatenate log tables, sort by (block, log index) and refuse duplicates."""
    table = pa.concat_tables(list(tables)) if tables else SCHEMA.empty_table()
    table = table.sort_by([("block_number", "ascending"), ("log_index", "ascending")])
    if table.num_rows > 1:
        key = table.column("block_number").to_numpy() * 1_000_000 + table.column("log_index").to_numpy()
        if np.any(np.diff(key) == 0):
            raise AssertionError("duplicate log (block, log index): the provider returned overlapping ranges")
    return table


PROGRESS_SECONDS = 120  # a long fetch reports how far it has got this often


class LogFetcher:
    """Adaptive eth_getLogs over a block range for a set of addresses (optionally filtered by topics). A fetch
    that runs for minutes says how far it has got every PROGRESS_SECONDS, under `label`."""

    def __init__(self, client, cfg, label: str = "eth_getLogs"):
        self.client = client
        self.cfg = cfg
        self.label = label
        self.span = cfg.initial_block_range
        self.ceiling = cfg.max_block_range  # lowered when the provider refuses a range
        self._streak = 0                    # successes since the ceiling last moved
        self.requests = 0
        self.refusals = 0
        self._reported = time.monotonic()

    def fetch_table(self, addresses: Sequence[str], from_block: int, to_block: int,
                    topics: Sequence[Any] | None = None) -> pa.Table:
        """All logs as an Arrow table sorted by (block, log index); pages are kept columnar to save memory."""
        addrs = sorted({a.lower() for a in addresses})
        flt = normalise_topics(topics)
        batches: list[pa.RecordBatch] = []
        for group in chunked(addrs, self.cfg.max_addresses_per_request):
            batches.extend(self._fetch_group(group, from_block, to_block, flt))
        return merge_tables([pa.Table.from_batches(batches, schema=SCHEMA)] if batches else [])

    def fetch(self, addresses: Sequence[str], from_block: int, to_block: int,
              topics: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        return self.fetch_table(addresses, from_block, to_block, topics).to_pylist()

    def _fetch_group(self, addrs: list[str], start: int, end: int,
                     topics: list[Any] | None = None) -> list[pa.RecordBatch]:
        out: list[pa.RecordBatch] = []
        wanted = set(addrs)
        cur = start
        while cur <= end:
            hi = min(end, cur + self.span - 1)
            try:
                raw = (self.client.get_logs(addrs, cur, hi, topics) if topics
                       else self.client.get_logs(addrs, cur, hi))
                self.requests += 1
            except LogRangeTooLarge as exc:
                self.requests += 1
                self.refusals += 1
                refused = hi - cur + 1
                self.ceiling = max(self.cfg.min_block_range, min(self.ceiling, refused - 1))
                self._streak = 0
                if exc.suggested and exc.suggested[0] == cur and cur <= exc.suggested[1] < hi:
                    self.span = exc.suggested[1] - cur + 1
                    self.ceiling = min(self.ceiling, self.span)
                elif hi > cur:
                    self.span = max(self.cfg.min_block_range, refused // 2)
                elif len(addrs) > 1:  # one block is too much for all addresses together: split them
                    half = len(addrs) // 2
                    out.extend(self._fetch_group(addrs[:half], cur, cur, topics))
                    out.extend(self._fetch_group(addrs[half:], cur, cur, topics))
                    cur += 1
                else:
                    raise RuntimeError(f"block {cur}: provider refuses even one block for {addrs[0]}") from exc
                continue
            page = []
            for item in raw:
                row = normalise_log(item)
                if (not (cur <= row["block_number"] <= hi) or row["address"] not in wanted
                        or not matches_topics(row, topics)):
                    raise AssertionError(f"provider returned a log outside the query: {row['transaction_hash']}")
                page.append(row)
            if page:
                out.append(pa.RecordBatch.from_pylist(page, schema=SCHEMA))
            cur = hi + 1
            if time.monotonic() - self._reported >= PROGRESS_SECONDS and cur <= end:
                self._reported = time.monotonic()
                log.info("%s: up to block %d of %d to %d (%.0f%%), %d logs so far, %d requests (%d refused)",
                         self.label, cur - 1, start, end, 100 * (cur - start) / max(1, end - start + 1),
                         sum(b.num_rows for b in out), self.requests, self.refusals)
            n = len(raw)
            self._streak += 1
            if self._streak >= 25 and self.ceiling < self.cfg.max_block_range:
                # Try a wider ceiling now and then: the refusal may have been a dense patch, not a hard cap.
                self.ceiling = min(self.cfg.max_block_range, self.ceiling * 2)
                self._streak = 0
            if n < self.cfg.target_logs_per_request // 4 and self.span < self.ceiling:
                self.span = min(self.ceiling, self.span * 2)
            elif n > self.cfg.target_logs_per_request and self.span > 1:
                self.span = max(self.cfg.min_block_range, self.span // 2)
        return out


def logs_table(rows: Iterable[dict[str, Any]]) -> pa.Table:
    rows = list(rows)
    return pa.table({f.name: pa.array([r[f.name] for r in rows], f.type) for f in SCHEMA}, schema=SCHEMA)


def month_block_range(hour_index, month: str, first_unix: int, stop_unix: int) -> tuple[int, int] | None:
    """Blocks of `month` clipped to [first_unix, stop_unix); None if the month is outside."""
    lo = max(to_unix(month_start(month)), first_unix)
    hi = min(to_unix(next_month_start(month)), stop_unix)
    if hi <= lo:
        return None
    return hour_index.block_range(lo, hi)


def extract_filtered_month(settings, client, store, hour_index, table: str, month: str, addresses: Sequence[str],
                           topics: Sequence[Any], *, name: str, start_block: int = 0, force: bool = False,
                           inputs: Iterable[Any] = ()) -> dict[str, Any]:
    """One month of the logs of a fixed set of contracts, filtered by topics (chunk 6: Morpho Blue, the
    stablecoins), stored exactly as returned in <table>/month=<month>. Blocks before `start_block` (a
    deployment) are not asked for."""
    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
    if rng is None:
        return {"month": month, "status": "outside hour index"}
    from_block, to_block = max(rng[0], start_block), rng[1]
    if to_block < from_block:
        return {"month": month, "status": "not deployed yet"}
    path = store.partition(table, month=month)
    addrs = sorted({a.lower() for a in addresses})
    flt = normalise_topics(topics)
    expect = {"from_block": from_block, "to_block": to_block, "addresses": addrs, "topics": flt}
    if not force and store.is_complete(path, expect):
        return {"month": month, "status": "skipped (complete)"}
    fetcher = LogFetcher(client, settings.rpc.logs, label=f"{name} {month}")
    table_ = fetcher.fetch_table(addrs, from_block, to_block, flt)
    store.write(table_, path, name=name,
                params={**expect, "month": month, "start_block": start_block, "requests": fetcher.requests,
                        "rpc_host": client.host},
                inputs=[store.partition(R01, month=month), *inputs])
    log.info("%s %s: %d logs, blocks %d..%d (%d requests, %d refused)", name, month, table_.num_rows, from_block,
             to_block, fetcher.requests, fetcher.refusals)
    return {"month": month, "status": "built", "logs": table_.num_rows}


def extract_market_month(
    settings, client, store, registry, hour_index, market: str, month: str, *, force: bool = False
) -> dict[str, Any]:
    first_unix, stop_unix = hour_index.first_unix, hour_index.last_unix
    rng = month_block_range(hour_index, month, first_unix, stop_unix)
    path = store.partition(TABLE, market=market, month=month)
    if rng is None:
        return {"market": market, "month": month, "status": "outside hour index"}
    from_block, to_block = rng
    registry.require_coverage(market, to_block)
    addresses = registry.addresses_for(market, up_to_block=to_block)
    if not addresses:
        return {"market": market, "month": month, "status": "market not deployed yet"}
    expect = {
        "from_block": from_block,
        "to_block": to_block,
        "addresses_sha256": sha256_text(",".join(sorted(addresses))),
    }
    if not force and store.is_complete(path, expect):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    fetcher = LogFetcher(client, settings.rpc.logs)
    table = fetcher.fetch_table(addresses, from_block, to_block)
    store.write(
        table,
        path,
        name="source_logs",
        params={**expect, "market": market, "month": month, "n_addresses": len(addresses),
                "requests": fetcher.requests, "rpc_host": client.host},
        inputs=[store.file("registry", "market_addresses.parquet"), store.partition(R01, month=month)],
    )
    log.info("logs %s %s: %d logs from %d addresses, blocks %d..%d (%d requests, %d refused)",
             market, month, table.num_rows, len(addresses), from_block, to_block, fetcher.requests,
             fetcher.refusals)
    return {"market": market, "month": month, "status": "built", "logs": table.num_rows}
