"""Chunk 1, table R01: the block that ends each hour (the hour index).

For every boundary T on the grid (hourly by default), R01 stores B(T), the last
block whose timestamp is strictly before T, and the block after it. Then:

* a block b belongs to the hour starting at T_k when B(T_k) < b <= B(T_k+1);
* the state "at the start of hour T" is the state after block B(T).

So events never need their own timestamps to be placed in an hour, and the
whole window costs about five block headers per hour instead of every block.

Search: after the Merge, consecutive blocks are at least one 12-second slot
apart, so B(T) <= B(T_prev) + 1 + floor((T - 1 - ts(B(T_prev)+1)) / 12), and
any header read tightens the bounds further (see `_tighten`). Four headers
around the guess usually settle B(T); binary search is the fallback. Before the
Merge (Compound v3's first weeks, August and September 2022) blocks came at
irregular intervals, so each boundary is bracketed forward from the previous one
and found by interpolation search: about five headers per boundary as well.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import pyarrow as pa

from ch1runs.util import (
    MERGE_BLOCK,
    MERGE_TIMESTAMP,
    SLOT_SECONDS,
    from_unix,
    iso,
    iter_months,
    midnight_utc,
    month_start,
    next_month_start,
    to_unix,
)

log = logging.getLogger("ch1runs.timeindex")

TABLE = "raw/R01_hour_blocks"

SCHEMA = pa.schema(
    [
        pa.field("boundary_utc", pa.timestamp("s", tz="UTC"), nullable=False),
        pa.field("boundary_unix", pa.int64(), nullable=False),
        pa.field("last_block_before", pa.int64(), nullable=False),
        pa.field("last_block_timestamp", pa.int64(), nullable=False),
        pa.field("first_block_at_or_after", pa.int64(), nullable=False),
        pa.field("first_block_timestamp", pa.int64(), nullable=False),
        pa.field("blocks_since_previous_boundary", pa.int64()),
    ]
)


class BlockClock:
    """Block timestamps with a cache; fetches headers in JSON-RPC batches."""

    def __init__(self, fetch: Callable[[Sequence[int]], dict[int, int]], head: int):
        self._fetch = fetch
        self.head = head
        self.cache: dict[int, int] = {}
        self.headers_fetched = 0

    def load(self, numbers: Sequence[int]) -> None:
        missing = sorted({n for n in numbers if n not in self.cache and 0 <= n <= self.head})
        if missing:
            self.cache.update(self._fetch(missing))
            self.headers_fetched += len(missing)

    def ts(self, number: int) -> int:
        if number not in self.cache:
            self.load([number])
        return self.cache[number]

    def trim(self, below: int) -> None:
        """Forget headers below `below` to keep memory flat over long runs."""
        if len(self.cache) > 50_000:
            self.cache = {k: v for k, v in self.cache.items() if k >= below}


def last_block_before(clock: BlockClock, target: int, lo: int, hi: int) -> int:
    """Largest block b in [lo, hi) with ts(b) < target, given ts(lo) < target <= ts(hi)."""
    if not (clock.ts(lo) < target <= clock.ts(hi)):
        raise ValueError(f"bad bracket for {iso(target)}: [{lo}, {hi}]")
    while hi - lo > 1:
        # Interpolate first (blocks are nearly evenly spaced), then bisect if that stalls.
        span_t = clock.ts(hi) - clock.ts(lo)
        guess = lo + int((hi - lo) * (target - clock.ts(lo)) / span_t) if span_t > 0 else (lo + hi) // 2
        mid = min(max(guess, lo + 1), hi - 1)
        if hi - lo > 64 and (mid - lo < 4 or hi - mid < 4):
            mid = (lo + hi) // 2
        if clock.ts(mid) < target:
            lo = mid
        else:
            hi = mid
    return lo


def bracket(clock: BlockClock, target: int) -> tuple[int, int]:
    """A pair (lo, hi) with ts(lo) < target <= ts(hi), searched from the head backwards."""
    head_ts = clock.ts(clock.head)
    if target > head_ts:
        raise ValueError(f"{iso(target)} is after the finalised head")
    estimate = clock.head - (head_ts - target) // SLOT_SECONDS
    width = 4096
    while True:
        lo = max(MERGE_BLOCK if target > MERGE_TIMESTAMP else 0, estimate - width)
        hi = min(clock.head, estimate + width)
        clock.load([lo, hi])
        if clock.ts(lo) < target <= clock.ts(hi):
            return lo, hi
        if lo <= 0 and hi >= clock.head:
            raise ValueError(f"cannot bracket {iso(target)}")
        width *= 4


POW_BLOCK_SECONDS = 13  # average proof-of-work block interval in 2022, for the first guess only


def bracket_after(clock: BlockClock, target: int, prev: int) -> tuple[int, int]:
    """A pair (prev, hi) with ts(hi) >= target, searched forward from `prev` (which has ts(prev) < target).

    Proof-of-work timestamps rise strictly from block to block, so any such pair brackets B(target).
    """
    gap = max(1, (target - clock.ts(prev)) // POW_BLOCK_SECONDS)
    hi = min(clock.head, prev + gap + gap // 4 + 8)
    while clock.ts(hi) < target:
        if hi >= clock.head:
            raise ValueError(f"{iso(target)} is after the finalised head")
        hi = min(clock.head, prev + 2 * (hi - prev))
    return prev, hi


@dataclass
class Boundary:
    unix: int
    block: int
    block_ts: int
    next_ts: int


def _tighten(clock: BlockClock, target: int, probes: Sequence[int], lo: int, hi: int) -> tuple[int, int]:
    """Narrow [lo, hi], known to contain B(target), with the headers of `probes`.

    After the Merge consecutive blocks are at least one slot (12 s) apart, so a
    block p with ts(p) < T gives B(T) <= p + (T - 1 - ts(p)) // 12, and a block p
    with ts(p) >= T gives B(T) >= p - 1 - (ts(p) - T) // 12.
    """
    for p in probes:
        t = clock.ts(p)
        if t < target:
            lo = max(lo, p)
            hi = min(hi, p + (target - 1 - t) // SLOT_SECONDS)
        else:
            hi = min(hi, p - 1)
            lo = max(lo, p - 1 - (t - target) // SLOT_SECONDS)
    return lo, hi


def _next_boundary(clock: BlockClock, target: int, prev: int, expected_misses: int) -> tuple[int, int]:
    """B(target) for a target after the boundary whose block is `prev`; also returns the missed slots seen.

    Round 1 reads four headers around the slot-arithmetic guess; when the guess is off,
    the bounds it yields are usually tight enough that round 2 reads the rest directly.
    Typical cost: four to six headers per boundary.
    """
    nxt = prev + 1
    if clock.ts(nxt) >= target:
        return prev, 0  # no block between the two boundaries
    lo, hi = nxt, min(nxt + (target - 1 - clock.ts(nxt)) // SLOT_SECONDS, clock.head - 1)
    upper = hi
    guess = min(max(hi - expected_misses, lo), hi)
    probes = [p for p in range(guess - 1, guess + 3) if lo <= p <= hi + 1]
    clock.load(probes)
    lo, hi = _tighten(clock, target, probes, lo, hi)
    while lo < hi:
        if hi - lo <= 16:
            probes = list(range(lo, hi + 2))
            clock.load(probes)
            lo, hi = _tighten(clock, target, probes, lo, hi)
        else:  # rare: many missed slots; search the remaining range (ts(lo) < T <= ts(hi + 1))
            lo = hi = last_block_before(clock, target, lo, hi + 1)
    if lo != hi or lo < nxt:
        raise AssertionError(f"slot search failed at {iso(target)}")
    return lo, upper - lo


def find_boundaries(clock: BlockClock, targets: Sequence[int], first_block: int | None = None) -> list[Boundary]:
    """B(T) for sorted targets T, step by step from the previous boundary (post-Merge slot arithmetic).

    `first_block`, when known (the shared edge with the previous month), skips the
    initial search; it is still checked against the headers.
    """
    if not targets:
        return []
    if any(b <= a for a, b in pairwise(targets)):
        raise ValueError("targets must be strictly increasing")
    out: list[Boundary] = []
    if first_block is not None:
        clock.load([first_block, first_block + 1])
        if not (clock.ts(first_block) < targets[0] <= clock.ts(first_block + 1)):
            first_block = None
    if first_block is None:
        lo, hi = bracket(clock, targets[0])
        first_block = last_block_before(clock, targets[0], lo, hi)
    prev = first_block
    clock.load([prev, prev + 1])
    out.append(Boundary(targets[0], prev, clock.ts(prev), clock.ts(prev + 1)))
    miss_rate = 3.0  # moving average of missed slots per step; centres the first probe
    for target in targets[1:]:
        if target - 1 <= MERGE_TIMESTAMP or prev < MERGE_BLOCK:  # proof-of-work blocks have no slots
            lo, hi = bracket_after(clock, target, prev)
            block = last_block_before(clock, target, lo, hi)
        else:
            block, missed = _next_boundary(clock, target, prev, round(miss_rate))
            miss_rate = 0.7 * miss_rate + 0.3 * missed
        clock.load([block, block + 1])
        b_ts, n_ts = clock.ts(block), clock.ts(block + 1)
        if not (b_ts < target <= n_ts):
            raise AssertionError(f"boundary check failed at {iso(target)}: block {block}")
        out.append(Boundary(target, block, b_ts, n_ts))
        prev = block
        clock.trim(below=block - 1024)
    return out


def boundaries_table(rows: list[Boundary], previous_block: int | None = None) -> pa.Table:
    since = []
    last = previous_block
    for r in rows:
        since.append(None if last is None else r.block - last)
        last = r.block
    return pa.table(
        {
            "boundary_utc": pa.array([r.unix for r in rows], pa.timestamp("s", tz="UTC")),
            "boundary_unix": pa.array([r.unix for r in rows], pa.int64()),
            "last_block_before": pa.array([r.block for r in rows], pa.int64()),
            "last_block_timestamp": pa.array([r.block_ts for r in rows], pa.int64()),
            "first_block_at_or_after": pa.array([r.block + 1 for r in rows], pa.int64()),
            "first_block_timestamp": pa.array([r.next_ts for r in rows], pa.int64()),
            "blocks_since_previous_boundary": pa.array(since, pa.int64()),
        },
        schema=SCHEMA,
    )


def build_hour_blocks(settings, client, store, *, start=None, end=None, grid_minutes=None, force=False) -> dict:
    """Build R01 month by month.

    Each month file runs from the month's first boundary to the next month's first
    boundary inclusive, so neighbouring files share one edge row (HourIndex
    de-duplicates it). Months already complete are skipped unless `force`.
    """
    start = start or settings.index_start
    end = end or settings.extraction_end
    grid = int(grid_minutes or settings.grid_minutes)
    step = grid * 60
    head, head_ts = client.head(settings.finality)
    clock = BlockClock(client.block_timestamps, head)
    clock.cache[head] = head_ts
    table_name = TABLE if grid == 60 else f"{TABLE}_{grid}min"

    first_unix = to_unix(midnight_utc(start))
    wanted_stop = to_unix(midnight_utc(end) + dt.timedelta(days=1))  # boundary closing the last day
    stop_unix = min(wanted_stop, head_ts - head_ts % step)
    if stop_unix < wanted_stop:
        log.warning("extraction end %s is after the finalised head; stopping at %s", end, iso(stop_unix))
    if stop_unix <= first_unix:
        raise SystemExit("nothing to do: the window starts after the finalised head")

    months = iter_months(from_unix(first_unix).date(), from_unix(stop_unix - 1).date())
    summary = {"table": table_name, "months_built": 0, "months_skipped": 0, "boundaries": 0}
    before_edge: int | None = None  # B of the boundary one step before the month's first boundary
    edge: int | None = None         # B of the month's first boundary, when known
    for month in months:
        lo = max(to_unix(month_start(month)), first_unix)
        hi = min(to_unix(next_month_start(month)), stop_unix)
        targets = list(range(lo, hi + 1, step))
        path = store.partition(table_name, month=month)
        expect = {"first_boundary": targets[0], "last_boundary": targets[-1], "grid_minutes": grid}
        if not force and store.is_complete(path, expect):
            blocks = store.read(path, ["last_block_before"]).column(0).to_pylist()
            before_edge, edge = (blocks[-2] if len(blocks) > 1 else None), blocks[-1]
            summary["months_skipped"] += 1
            continue
        rows = find_boundaries(clock, targets, first_block=edge)
        store.write(
            boundaries_table(rows, before_edge),
            path,
            name="R01_hour_blocks",
            params={**expect, "finality": settings.finality, "rpc_host": client.host, "head_block": head},
        )
        before_edge, edge = (rows[-2].block if len(rows) > 1 else None), rows[-1].block
        summary["months_built"] += 1
        summary["boundaries"] += len(rows)
        log.info("R01 %s: %d boundaries, blocks %d..%d (%d headers read so far)",
                 month, len(rows), rows[0].block, rows[-1].block, clock.headers_fetched)
    summary["headers_fetched"] = clock.headers_fetched
    return summary


class HourIndex:
    """Maps blocks to hours and hours to blocks, from R01."""

    def __init__(self, boundaries: np.ndarray, blocks: np.ndarray):
        order = np.argsort(boundaries)
        self.times = boundaries[order].astype(np.int64)
        self.blocks = blocks[order].astype(np.int64)
        if len(self.times) and (np.any(np.diff(self.times) <= 0) or np.any(np.diff(self.blocks) < 0)):
            raise ValueError("R01 is not monotonic; rebuild it with `ch1runs hours --force`")
        self._pos = {int(t): i for i, t in enumerate(self.times)}

    @classmethod
    def from_store(cls, store, table: str = TABLE) -> HourIndex:
        tab = store.read_all(table, columns=["boundary_unix", "last_block_before"])
        if tab is None or tab.num_rows == 0:
            raise SystemExit("R01 (hour index) is missing: run `ch1runs hours` first (chunk 1).")
        uniq: dict[int, int] = {}
        for t, b in zip(tab.column(0).to_pylist(), tab.column(1).to_pylist(), strict=True):
            uniq[int(t)] = int(b)  # month files share their edge boundary
        keys = np.array(sorted(uniq), dtype=np.int64)
        return cls(keys, np.array([uniq[int(k)] for k in keys], dtype=np.int64))

    @property
    def first_unix(self) -> int:
        return int(self.times[0])

    @property
    def last_unix(self) -> int:
        return int(self.times[-1])

    def block_before(self, boundary_unix: int) -> int:
        """B(T): the block whose post-state is the state at boundary T."""
        try:
            return int(self.blocks[self._pos[int(boundary_unix)]])
        except KeyError:
            raise KeyError(f"no R01 boundary at {iso(boundary_unix)}") from None

    def hour_of(self, blocks: np.ndarray | Sequence[int]) -> np.ndarray:
        """Start (unix seconds) of the hour containing each block."""
        b = np.asarray(blocks, dtype=np.int64)
        k = np.searchsorted(self.blocks, b, side="left") - 1
        bad = (k < 0) | (b > self.blocks[-1])
        if np.any(bad):
            first_bad = int(b[bad][0])
            span = f"{self.blocks[0] + 1}..{self.blocks[-1]}"
            raise ValueError(f"block {first_bad} lies outside the hour index ({span})")
        return self.times[k]

    def block_range(self, start_unix: int, stop_unix: int) -> tuple[int, int]:
        """Blocks in [start, stop): (B(start) + 1, B(stop))."""
        return self.block_before(start_unix) + 1, self.block_before(stop_unix)

    def boundaries(self, start_unix: int, stop_unix: int) -> list[int]:
        """Boundaries T with start <= T < stop."""
        return [int(t) for t in self.times[(self.times >= start_unix) & (self.times < stop_unix)]]
