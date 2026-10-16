import random

import pytest

from ch1runs.config import LogsConfig
from ch1runs.logs import LogFetcher, normalise_topics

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


def test_topic_filters_reach_the_provider_and_are_checked():
    client = FakeClient()
    other = "0x" + "11" * 32
    for i in range(30):
        client.logs.append(raw_log(100 + i, 0, A, [TRANSFER if i % 3 else other, "0x" + "00" * 32], "0x"))
    fetcher = LogFetcher(client, LogsConfig())
    rows = fetcher.fetch([A], 1, 1_000, topics=[TRANSFER.upper().replace("0X", "0x"), None])
    assert len(rows) == 20 and {r["topic0"] for r in rows} == {TRANSFER}
    assert normalise_topics([None, None]) is None and normalise_topics([[B, A], None]) == [[A, B]]

    class Careless(FakeClient):  # a provider that ignores the filter
        def get_logs(self, addresses, from_block, to_block, topics=None):
            return super().get_logs(addresses, from_block, to_block)

    careless = Careless()
    careless.logs = client.logs
    with pytest.raises(AssertionError, match="outside the query"):
        LogFetcher(careless, LogsConfig()).fetch([A], 1, 1_000, topics=[TRANSFER])


def test_a_long_fetch_reports_how_far_it_has_got(monkeypatch, caplog):
    import logging

    from ch1runs import logs as logs_module
    from ch1runs.config import LogsConfig

    class Endpoint:
        host = "fake"

        def get_logs(self, addresses, from_block, to_block, topics=None):
            return []

    monkeypatch.setattr(logs_module, "PROGRESS_SECONDS", 0)
    fetcher = logs_module.LogFetcher(Endpoint(), LogsConfig(initial_block_range=100, max_block_range=100),
                                     label="test events")
    with caplog.at_level(logging.INFO, logger="ch1runs.logs"):
        fetcher.fetch_table(["0x" + "11" * 20], 1, 300)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("test events")]
    assert lines and "up to block 100 of 1 to 300 (33%)" in lines[0]
