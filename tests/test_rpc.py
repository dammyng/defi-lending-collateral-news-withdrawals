import time

import pytest

from ch1runs.rpc import ArchiveStateMissing, LogRangeTooLarge, RateLimiter, TransientRpcError, classify, redact


def test_rate_limiter_counts_every_call_in_a_batch(monkeypatch):
    clock = [100.0]
    slept: list[float] = []

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", sleep)
    limiter = RateLimiter(10)  # 10 calls per second
    limiter.wait(50)           # a batch of 50 calls goes out at once...
    limiter.wait(1)            # ...and the next request waits for the 50 to be paid for
    assert slept == [pytest.approx(5.0)]


def test_error_classes():
    hint = {"code": -32602, "message": "Log response size exceeded. this block range should work: [0x10, 0x1f]"}
    exc = classify(hint, "eth_getLogs")
    assert isinstance(exc, LogRangeTooLarge) and exc.suggested == (16, 31)
    assert isinstance(classify({"code": 429, "message": "Too Many Requests"}, "eth_call"), TransientRpcError)
    assert isinstance(classify({"code": -32000, "message": "missing trie node abc"}, "eth_call"), ArchiveStateMissing)


def test_batch_probe(monkeypatch):
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid")
    monkeypatch.setattr(client, "_post", lambda payload: [{"id": 1, "result": "0x1"}, {"id": 2, "result": "0x2"}])
    assert client.batch_supported()
    monkeypatch.setattr(client, "_post", lambda payload: {"error": {"code": -32600, "message": "batch not allowed"}})
    assert not client.batch_supported()
    client.close()


def test_redact_keeps_only_scheme_and_host():
    assert redact("https://eth-mainnet.g.alchemy.com/v2/not-a-real-key") == "https://eth-mainnet.g.alchemy.com"
    assert redact("http://localhost:8545/?key=abc") == "http://localhost:8545"
