import bisect
import datetime as dt

import numpy as np

from ch1runs.qa import qa_hours
from ch1runs.timeindex import BlockClock, HourIndex, build_hour_blocks, find_boundaries
from ch1runs.util import MERGE_TIMESTAMP, to_unix

from conftest import FakeChain, FakeClient, FakeMergeChain, utc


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


def test_find_boundaries_across_the_merge():
    """Proof-of-work hours (irregular blocks) up to 15 Sep 2022, slots after; checked against brute force."""
    for seed in (5, 6):
        chain = FakeMergeChain(pow_days=3, pos_days=2, seed=seed)
        clock = BlockClock(lambda ns, c=chain: {n: c.timestamp(n) for n in ns}, chain.head)
        start = (MERGE_TIMESTAMP - 2 * 86400) // 3600 * 3600
        targets = list(range(start, MERGE_TIMESTAMP + 36 * 3600, 3600))
        rows = find_boundaries(clock, targets)
        assert [r.block for r in rows] == [brute_force(chain, t) for t in targets], seed
        assert clock.headers_fetched < 10 * len(targets)


def test_hour_index_across_the_merge_passes_its_checks(settings, store):
    client = FakeClient(FakeMergeChain(pow_days=4, pos_days=3))
    summary = build_hour_blocks(settings, client, store, start=dt.date(2022, 9, 13), end=dt.date(2022, 9, 16))
    assert summary["months_built"] == 1
    assert qa_hours(settings, store)
    idx = HourIndex.from_store(store)
    lo, hi = idx.block_range(idx.first_unix, idx.last_unix)
    blocks = np.arange(lo, hi + 1)
    expect = np.array([client.chain.timestamp(int(b)) // 3600 * 3600 for b in blocks])
    assert np.array_equal(idx.hour_of(blocks), expect)


def test_extending_the_index_backwards_keeps_existing_months(settings, store):
    """As when 0.2.0 adds August to December 2022 to an index built from January 2023."""
    from ch1runs.logs import month_block_range
    from ch1runs.timeindex import TABLE

    client = FakeClient(FakeChain(utc(2023, 9, 27), days=8))
    build_hour_blocks(settings, client, store, start=dt.date(2023, 10, 1), end=dt.date(2023, 10, 2))
    october = store.partition(TABLE, month="2023-10")
    sha = store.manifest(october)["sha256"]
    idx = HourIndex.from_store(store)
    before = month_block_range(idx, "2023-10", idx.first_unix, idx.last_unix)
    summary = build_hour_blocks(settings, client, store, start=dt.date(2023, 9, 28), end=dt.date(2023, 10, 2))
    assert summary["months_built"] == 1 and summary["months_skipped"] == 1
    assert store.manifest(october)["sha256"] == sha
    idx = HourIndex.from_store(store)
    assert idx.first_unix == to_unix(utc(2023, 9, 28))
    # the block range of a month already extracted (what chunk 2 keys its raw logs on) is unchanged
    assert month_block_range(idx, "2023-10", idx.first_unix, idx.last_unix) == before
