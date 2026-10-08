import bisect
import datetime as dt

import numpy as np

from ch1runs.timeindex import BlockClock, HourIndex, build_hour_blocks, find_boundaries
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, utc


def brute_force(chain: FakeChain, target: int) -> int:
    i = bisect.bisect_left(chain.ts, target)  # first index with ts >= target
    return chain.first + i - 1


def test_find_boundaries_matches_brute_force():
    chain = FakeChain(utc(2023, 9, 25), days=6)
    clock = BlockClock(lambda ns: {n: chain.timestamp(n) for n in ns}, chain.head)
    targets = list(range(to_unix(utc(2023, 9, 27)), to_unix(utc(2023, 9, 30)) + 1, 3600))
    rows = find_boundaries(clock, targets)
    assert [r.block for r in rows] == [brute_force(chain, t) for t in targets]
    # A handful of headers per boundary, against ~300 blocks per hour.
    assert clock.headers_fetched < 7 * len(targets)


def test_find_boundaries_survives_outages_and_high_miss_rates():
    # 5% missed slots plus a run of 150 consecutive missed slots (30 minutes) every 1,000 slots.
    for seed, miss_rate, every, run in ((3, 0.05, 0, 0), (5, 0.01, 1000, 150), (9, 0.2, 700, 400)):
        chain = FakeChain(utc(2023, 9, 25), days=4, seed=seed, miss_rate=miss_rate,
                          outage_every=every, outage_slots=run)
        clock = BlockClock(lambda ns, c=chain: {n: c.timestamp(n) for n in ns}, chain.head)
        for step in (3600, 300):
            targets = list(range(to_unix(utc(2023, 9, 26)), to_unix(utc(2023, 9, 28)) + 1, step))
            rows = find_boundaries(clock, targets)
            assert [r.block for r in rows] == [brute_force(chain, t) for t in targets], (seed, step)


def test_five_minute_grid():
    chain = FakeChain(utc(2023, 9, 25), days=3, seed=11)
    clock = BlockClock(lambda ns: {n: chain.timestamp(n) for n in ns}, chain.head)
    targets = list(range(to_unix(utc(2023, 9, 26)), to_unix(utc(2023, 9, 26, 6)) + 1, 300))
    rows = find_boundaries(clock, targets)
    assert [r.block for r in rows] == [brute_force(chain, t) for t in targets]


def test_build_hour_blocks_and_index(settings, store, monkeypatch):
    chain = FakeChain(utc(2023, 9, 27), days=8)
    client = FakeClient(chain)
    s = settings
    summary = build_hour_blocks(s, client, store, start=dt.date(2023, 9, 29), end=dt.date(2023, 10, 2))
    assert summary["months_built"] == 2  # September and October files
    idx = HourIndex.from_store(store)
    assert idx.first_unix == to_unix(utc(2023, 9, 29)) and idx.last_unix == to_unix(utc(2023, 10, 3))
    # Every block inside the window maps to the hour it belongs to.
    lo, hi = idx.block_range(idx.first_unix, idx.last_unix)
    blocks = np.arange(lo, hi + 1)
    hours = idx.hour_of(blocks)
    expect = np.array([chain.timestamp(int(b)) // 3600 * 3600 for b in blocks])
    assert np.array_equal(hours, expect)
    # A second run skips complete months.
    again = build_hour_blocks(s, client, store, start=dt.date(2023, 9, 29), end=dt.date(2023, 10, 2))
    assert again["months_skipped"] == 2 and again["months_built"] == 0
