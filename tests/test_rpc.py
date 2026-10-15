import time

import pytest

from ch1runs.rpc import (
    ArchiveStateMissing,
    ExecutionReverted,
    HistoryUnavailable,
    LogRangeTooLarge,
    RateLimiter,
    TransientRpcError,
    classify,
    redact,
)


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
    # History expiry (EIP-4444): retried like missing state, then stops with a message about full history.
    for error in ({"code": 4444, "message": "pruned history unavailable"},
                  {"code": -32000, "message": "history has been pruned for this block"}):
        exc = classify(error, "eth_getLogs")
        assert isinstance(exc, HistoryUnavailable) and isinstance(exc, ArchiveStateMissing)
        assert "full history" in str(exc)


def test_reverts_are_told_apart_from_endpoint_faults():
    """An eth_call that reverted is the chain's answer, whatever its reason says ("try again" included)."""
    for error in ({"code": 3, "message": "execution reverted: try again later", "data": "0x08c379a0"},
                  {"code": -32000, "message": "execution reverted"},
                  {"code": -32000, "message": "Execution reverted", "data": "0x"},      # Besu
                  {"code": -32015, "message": "VM execution error.", "data": "revert"}):  # Nethermind
        exc = classify(error, "eth_call")
        assert isinstance(exc, ExecutionReverted) and exc.data == error.get("data")
    for error in ({"code": -32000, "message": "header not found"}, {"code": 429, "message": "Too Many Requests"},
                  {"code": -32015, "message": "VM execution error.", "data": "OutOfGas"}):
        assert not isinstance(classify(error, "eth_call"), ExecutionReverted)
    assert not isinstance(classify({"code": 3, "message": "execution reverted"}, "eth_getLogs"), ExecutionReverted)


def test_batch_probe(monkeypatch):
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid")
    monkeypatch.setattr(client, "_post", lambda payload: [{"id": 1, "result": "0x1"}, {"id": 2, "result": "0x2"}])
    assert client.batch_supported()
    monkeypatch.setattr(client, "_post", lambda payload: {"error": {"code": -32600, "message": "batch not allowed"}})
    assert not client.batch_supported()
    client.close()


def test_empty_results_are_retried(monkeypatch):
    """A server that is behind answers null; the call is repeated instead of failing or accepting it."""
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid", max_retries=3)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    answers = {"0x64": [None, None, {"number": "0x64", "timestamp": "0x10"}],
               "0x65": [{"number": "0x65", "timestamp": "0x1c"}]}

    def post(payload):
        if isinstance(payload, dict):
            payload = [payload]
        return [{"id": p["id"], "result": answers[p["params"][0]].pop(0)} for p in payload]

    monkeypatch.setattr(client, "_post", post)
    assert client.block_timestamps([100, 101]) == {100: 16, 101: 28}

    answers["0x66"] = [None] * 10  # never answered: stop with a clear error after the retries
    with pytest.raises(TransientRpcError):
        client.block_timestamps([102])
    answers["0x67"] = [None, {"number": "0x67", "timestamp": "0x2"}]
    assert client.call("eth_getBlockByNumber", ["0x67", False])["timestamp"] == "0x2"
    answers["finalized"] = [None]
    assert client.call("eth_getBlockByNumber", ["finalized", False], allow_null=True) is None
    client.close()


def test_missing_state_gets_a_few_retries(monkeypatch):
    """A lagging server behind a load balancer reports missing state; another server may have it."""
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid", max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    missing = {"code": -32000, "message": "header not found"}
    answers = [{"id": 1, "error": missing}, {"id": 1, "result": "0xabcd"}]
    batches = []

    def post(payload):
        batches.append(payload)
        return [{**answers.pop(0), "id": payload[0]["id"]}]

    monkeypatch.setattr(client, "_post", post)
    assert client.eth_call_many([("0x" + "11" * 20, "0x", 17_000_000)]) == ["0xabcd"]
    assert all(b[0]["params"][0]["from"] == "0x" + "00" * 20 for b in batches)  # static calls (Balancer v3)

    sent = []

    def always_missing(payload):
        sent.append(payload)
        return {"jsonrpc": "2.0", "id": payload["id"], "error": missing}

    monkeypatch.setattr(client, "_post", always_missing)
    with pytest.raises(ArchiveStateMissing):
        client.eth_call("0x" + "11" * 20, "0x", 17_000_000)
    assert len(sent) == client.ARCHIVE_RETRIES + 1  # a few tries, not the full eight
    assert sent[0]["params"][0]["from"] == "0x" + "00" * 20  # a static call, as Balancer v3's queries need
    client.close()


def test_redact_keeps_only_scheme_and_host():
    assert redact("https://eth-mainnet.g.alchemy.com/v2/not-a-real-key") == "https://eth-mainnet.g.alchemy.com"
    assert redact("http://localhost:8545/?key=abc") == "http://localhost:8545"


def test_items_left_out_of_a_batch_are_asked_for_one_by_one(monkeypatch, caplog):
    """An endpoint that keeps dropping one item from batch answers (but answers it alone) does not stop the run."""
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid", max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    batches, singles = [], []

    def post(payload):
        if isinstance(payload, list):
            batches.append([p["id"] for p in payload])
            answered = [{"jsonrpc": "2.0", "id": p["id"], "result": hex(p["id"] * 100)} for p in payload
                        if p["params"] != ["0x2", False]]
            return [*answered, {"jsonrpc": "2.0", "id": None, "error": {"code": -32005, "message": "limit"}}]
        singles.append(payload["params"])
        return {"jsonrpc": "2.0", "id": payload["id"], "result": "0xfeed"}

    monkeypatch.setattr(client, "_post", post)
    out = client.batch([("eth_getBlockByNumber", [hex(n), False]) for n in (1, 2, 3)])
    assert out == ["0x64", "0xfeed", "0x12c"]
    assert batches[0] == [1, 2, 3]            # ids start at 1
    assert len(batches) == 2 and singles == [["0x2", False]]  # one more batch try, then on its own
    assert "left 1 of 3 calls out" in caplog.text and "limit" in caplog.text
    client.close()


def test_batch_ids_returned_as_text_still_match(monkeypatch):
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid")
    monkeypatch.setattr(client, "_post", lambda payload: [{"id": str(p["id"]), "result": "0x1"} for p in payload]
                        if isinstance(payload, list) else {"id": payload["id"], "result": "0x2"})
    assert client.batch([("eth_blockNumber", [])] * 3) == ["0x1"] * 3 and client.batches_usable
    client.close()


def test_unmatchable_batch_answers_switch_to_single_calls(monkeypatch, caplog):
    """An endpoint whose batch answers carry no usable ids: after two such answers, every call goes alone."""
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid", max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    batches, singles = [], []

    def post(payload):
        if isinstance(payload, list):
            batches.append(len(payload))
            return [{"jsonrpc": "2.0", "id": None, "result": "0xbad"} for _ in payload]
        singles.append(payload["params"][0])
        return {"jsonrpc": "2.0", "id": payload["id"], "result": payload["params"][0]}

    monkeypatch.setattr(client, "_post", post)
    first = client.batch([("eth_getBlockByNumber", [hex(n), False]) for n in range(3)])
    second = client.batch([("eth_getBlockByNumber", [hex(n), False]) for n in range(3, 5)])
    assert first == ["0x0", "0x1", "0x2"] and second == ["0x3", "0x4"]
    assert batches == [3, 3] and not client.batches_usable  # two unmatched answers, then never again
    assert singles == ["0x0", "0x1", "0x2", "0x3", "0x4"]   # each call answered once, alone
    assert "match none of the calls sent" in caplog.text and "[None, None, None]" in caplog.text
    client.close()


def test_logging_never_shows_request_urls():
    import logging

    from ch1runs.util import setup_logging

    setup_logging()
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
