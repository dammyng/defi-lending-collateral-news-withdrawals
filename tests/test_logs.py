import random

from ch1runs.config import LogsConfig
from ch1runs.logs import LogFetcher

from conftest import FakeClient, raw_log

A = "0x" + "aa" * 20
B = "0x" + "bb" * 20
C = "0x" + "cc" * 20
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _client_with_logs(n=3000, seed=3):
    rng = random.Random(seed)
    client = FakeClient()
    blocks = sorted(rng.randint(1_000, 60_000) for _ in range(n))
    per_block = {}
    for b in blocks:
        i = per_block.get(b, 0)
        per_block[b] = i + 1
        client.logs.append(raw_log(b, i, rng.choice([A, B, C]), [TRANSFER], "0x" + "00" * 32))
    return client


def _expected(client, addrs, lo, hi):
    return sorted((int(x["blockNumber"], 16), int(x["logIndex"], 16)) for x in client.logs
                  if x["address"] in addrs and lo <= int(x["blockNumber"], 16) <= hi)


def test_adaptive_ranges_return_every_log_once():
    client = _client_with_logs()
    client.max_logs = 40          # forces many splits
    client.max_range = 5_000      # and a block-range cap
    fetcher = LogFetcher(client, LogsConfig(initial_block_range=20_000, max_block_range=50_000,
                                            target_logs_per_request=30))
    rows = fetcher.fetch([A, B], 1, 60_000)
    assert [(r["block_number"], r["log_index"]) for r in rows] == _expected(client, {A, B}, 1, 60_000)


def test_provider_suggested_range_is_used():
    client = _client_with_logs(n=200)
    client.max_range = 777
    client.suggest = True
    fetcher = LogFetcher(client, LogsConfig(initial_block_range=10_000, max_block_range=10_000))
    rows = fetcher.fetch([A, B, C], 1, 60_000)
    assert len(rows) == 200
    ideal = 60_000 // 777 + 1
    assert fetcher.requests < ideal * 1.25  # learnt the cap; only occasional probes above it
    assert fetcher.span <= 777 * 2


def test_addresses_are_split_into_groups():
    client = _client_with_logs(n=500)
    fetcher = LogFetcher(client, LogsConfig(max_addresses_per_request=1))
    rows = fetcher.fetch([A, B, C], 1, 60_000)
    assert len(rows) == 500
