import time

import pytest

from ch1runs.rpc import (
    AllowanceExhausted,
    ArchiveStateMissing,
    ExecutionReverted,
    HistoryUnavailable,
    LogRangeTooLarge,
    RateLimiter,
    RpcClient,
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
    monkeypatch.setattr(client, "_post", lambda payload, **kw: [{"id": 1, "result": "0x1"}, {"id": 2, "result": "0x2"}])
    assert client.batch_supported()
    monkeypatch.setattr(client, "_post", lambda payload, **kw: {"error": {"code": -32600, "message": "batch not allowed"}})
    assert not client.batch_supported()
    client.close()


def test_empty_results_are_retried(monkeypatch):
    """A server that is behind answers null; the call is repeated instead of failing or accepting it."""
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid", max_retries=3)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    answers = {"0x64": [None, None, {"number": "0x64", "timestamp": "0x10"}],
               "0x65": [{"number": "0x65", "timestamp": "0x1c"}]}

    def post(payload, **kw):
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

    def post(payload, **kw):
        batches.append(payload)
        return [{**answers.pop(0), "id": payload[0]["id"]}]

    monkeypatch.setattr(client, "_post", post)
    assert client.eth_call_many([("0x" + "11" * 20, "0x", 17_000_000)]) == ["0xabcd"]
    assert all(b[0]["params"][0]["from"] == "0x" + "00" * 20 for b in batches)  # static calls (Balancer v3)

    sent = []

    def always_missing(payload, **kw):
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
    """An endpoint that keeps dropping one item from batch answers (but answers it alone) does not stop the run;
    an error it adds for the item, saying it was asked too fast, slows the pace (and is logged only in detail)."""
    import logging

    from ch1runs.rpc import RpcClient

    caplog.set_level(logging.DEBUG, logger="ch1runs.rpc")
    client = RpcClient("http://fake.invalid", max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    batches, singles = [], []

    def post(payload, **kw):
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
    assert "asks for fewer calls" in caplog.text and client._limiter.per_second == pytest.approx(2.5)  # two answers
    client.close()


def test_batch_ids_returned_as_text_still_match(monkeypatch):
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid")
    monkeypatch.setattr(client, "_post", lambda payload, **kw: [{"id": str(p["id"]), "result": "0x1"} for p in payload]
                        if isinstance(payload, list) else {"id": payload["id"], "result": "0x2"})
    assert client.batch([("eth_blockNumber", [])] * 3) == ["0x1"] * 3 and client.batches_usable
    client.close()


def test_unmatchable_batch_answers_switch_to_single_calls(monkeypatch, caplog):
    """An endpoint whose batch answers carry no usable ids: after two such answers, every call goes alone."""
    from ch1runs.rpc import RpcClient

    client = RpcClient("http://fake.invalid", max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    batches, singles = [], []

    def post(payload, **kw):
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


def test_an_allowance_used_up_stops_at_once():
    """Infura's daily credit limit (HTTP 402) and the like stop the run; a per-second throttle is still retried."""
    for error in ({"code": -32005, "message": "You have reached your daily credit limit."},
                  {"code": 429, "message": "Monthly capacity limit exceeded. Visit the dashboard to upgrade your "
                                           "scaling policy for continued service."},
                  {"code": 402, "message": "Payment required"}):
        for method in ("eth_getLogs", "eth_call", "batch"):
            assert isinstance(classify(error, method), AllowanceExhausted)
    for error in ({"code": 429, "message": "Too Many Requests"},
                  {"code": 429, "message": "Your app has exceeded its compute units per second capacity"}):
        assert isinstance(classify(error, "eth_getLogs"), TransientRpcError)


def test_http_402_is_not_retried(monkeypatch):
    class Reply:
        status_code = 402
        text = "You have reached your daily credit limit."

        def json(self):
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": self.text}}

    client = RpcClient("http://fake.invalid", max_rps=1000)
    posts = []
    monkeypatch.setattr(client._http, "post", lambda url, content: posts.append(content) or Reply())
    with pytest.raises(AllowanceExhausted, match="daily credit limit"):
        client.get_logs(["0x" + "11" * 20], 1, 2)  # not taken for a range too wide
    assert len(posts) == 1


def test_http_429_is_retried_unless_it_says_the_allowance_is_used_up(monkeypatch):
    class Reply:
        def __init__(self, status, message):
            self.status_code, self.text = status, message

        def json(self):
            if self.status_code == 200:
                return {"jsonrpc": "2.0", "id": 1, "result": "0x1"}
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": 429, "message": self.text}}

    client = RpcClient("http://fake.invalid", max_rps=1000)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    replies = [Reply(429, "Your app has exceeded its compute units per second capacity"), Reply(200, "")]
    monkeypatch.setattr(client._http, "post", lambda url, content: replies.pop(0))
    assert client.call("eth_chainId", []) == "0x1"  # a throttle: sent again

    replies = [Reply(429, "Monthly capacity limit exceeded. Visit the dashboard to upgrade your scaling policy.")]
    with pytest.raises(AllowanceExhausted, match="Monthly capacity"):
        client.call("eth_chainId", [])
    assert not replies


def test_a_used_up_allowance_is_never_recorded_as_a_failed_read(monkeypatch):
    """Multicall splits a chunk that fails and records the calls that still fail on their own; a used-up allowance
    must pass through that (and any `except RpcError` or `except Exception`) and stop the run instead."""
    from ch1runs.multicall import Call, run_multicall
    from ch1runs.registry import _call_address

    assert not issubclass(AllowanceExhausted, Exception)

    class Spent:
        sent = 0

        def eth_call_many(self, requests):
            self.sent += 1
            raise AllowanceExhausted("HTTP 402: You have reached your daily credit limit.", code=402)

        def eth_call(self, to, data, block):
            self.sent += 1
            raise AllowanceExhausted("HTTP 402: You have reached your daily credit limit.", code=402)

    client = Spent()
    calls = [Call("0x" + "11" * 20, b"\x01", i) for i in range(8)]
    with pytest.raises(AllowanceExhausted):
        run_multicall(client, "0x" + "ca" * 20, calls, 17_000_000, 2)
    assert client.sent == 1  # not split into ever smaller pieces
    with pytest.raises(AllowanceExhausted):
        _call_address(client, "0x" + "11" * 20, "getPriceOracle()", 17_000_000)

    # A batch answer whose only error is attached to no request (some endpoints answer so) stops it too.
    class Reply:
        status_code = 200
        text = ""

        def json(self):
            return [{"jsonrpc": "2.0", "id": None,
                     "error": {"code": -32005, "message": "daily request count exceeded, request rate limited"}}]

    rpc = RpcClient("http://fake.invalid", max_rps=1000)
    monkeypatch.setattr(rpc._http, "post", lambda url, content: Reply())
    with pytest.raises(AllowanceExhausted):
        rpc.batch([("eth_chainId", []), ("eth_blockNumber", [])])


def test_a_log_query_that_times_out_is_split_not_sent_again(monkeypatch):
    """A read timeout on a range that can be split costs one try; one that cannot be split, a connection that
    cannot be made, and calls other than eth_getLogs are retried as before."""
    import httpx

    one, two = "0x" + "11" * 20, "0x" + "22" * 20
    client = RpcClient("http://fake.invalid", max_rps=1000, max_retries=3)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    posts = []

    def failing(error):
        def post(url, content):
            posts.append(content)
            raise error("no answer")
        return post

    def tries(error, request, expected):
        posts.clear()
        monkeypatch.setattr(client._http, "post", failing(error))
        with pytest.raises(expected):
            request()
        return len(posts)

    assert tries(httpx.ReadTimeout, lambda: client.get_logs([one], 1, 20_000), LogRangeTooLarge) == 1
    assert tries(httpx.ReadTimeout, lambda: client.get_logs([one, two], 7, 7), LogRangeTooLarge) == 1
    assert tries(httpx.ReadTimeout, lambda: client.get_logs([one], 7, 7), LogRangeTooLarge) == 4
    assert tries(httpx.ConnectTimeout, lambda: client.get_logs([one], 1, 20_000), LogRangeTooLarge) == 4
    assert tries(httpx.ReadTimeout, lambda: client.eth_call(one, "0x", 7), TransientRpcError) == 4


def test_a_batch_refused_as_too_fast_is_slowed_and_sent_again(monkeypatch, caplog):
    """Infura, over its credits a second, answers a whole batch with bare error objects (no id, no envelope): the
    pace halves and the batch goes again; it is not taken for an endpoint whose batches cannot be matched."""
    import logging

    caplog.set_level(logging.INFO)
    client = RpcClient("http://fake.invalid", max_rps=10, max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    refusal = {"code": -32005, "data": {"see": "https://infura.io/dashboard"}, "message": "project ID request rate "
               "exceeded"}
    answers = [[refusal]]

    def post(payload, **kw):
        if answers:
            return answers.pop(0)
        return [{"jsonrpc": "2.0", "id": p["id"], "result": hex(p["id"])} for p in payload]

    monkeypatch.setattr(client, "_post", post)
    assert client.batch([("eth_blockNumber", [])] * 3) == ["0x1", "0x2", "0x3"]
    assert client.batches_usable and client._limiter.per_second == pytest.approx(5.0)
    assert "asks for fewer calls" in caplog.text and "match none" not in caplog.text
    client.close()


def test_a_bare_answer_that_the_allowance_is_used_up_stops_at_once(monkeypatch):
    client = RpcClient("http://fake.invalid")
    monkeypatch.setattr(client, "_post", lambda payload, **kw: [{"code": -32005, "message": "daily request count exceeded, "
                                                                                     "request rate limited"}])
    with pytest.raises(AllowanceExhausted):
        client.batch([("eth_blockNumber", [])] * 2)
    client.close()


def test_a_single_call_answered_with_a_bare_error_is_retried(monkeypatch):
    client = RpcClient("http://fake.invalid", max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    answers = [{"code": -32005, "message": "Too Many Requests"}, {"jsonrpc": "2.0", "id": 2, "result": "0x2a"}]
    monkeypatch.setattr(client, "_post", lambda payload, **kw: answers.pop(0))
    assert client.call("eth_blockNumber", []) == "0x2a"
    client.close()


def test_the_pace_halves_when_asked_and_recovers_slowly():
    limiter = RateLimiter(10)
    assert limiter.slow() and limiter.per_second == pytest.approx(5.0)
    while limiter.slow():
        pass
    assert limiter.per_second == pytest.approx(1 / RateLimiter.SLOWEST)
    for _ in range(RateLimiter.CALM):
        limiter._next = 0.0  # no sleeping: only the count of calls matters here
        limiter.wait(1)
    assert limiter.per_second == pytest.approx(0.5 * 1.25)


def test_answers_in_log_lines_hide_anything_like_a_key():
    from ch1runs.rpc import _sample

    text = _sample({"message": "project 0123456789abcdef0123456789abcdef exceeded", "tx": "0x" + "ab" * 32})
    assert "0123456789abcdef0123456789abcdef" not in text and "<redacted>" in text and "0x" + "ab" * 32 in text


def test_a_request_carries_no_more_than_a_second_of_calls(monkeypatch):
    """Infura counts a batch's calls at once against its credits a second: a request never carries more calls than
    the pace allows in a second, and fewer once the pace has halved."""
    client = RpcClient("http://fake.invalid", max_rps=5, max_batch=50)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    sizes = []

    def post(payload, **kw):
        sizes.append(len(payload))
        return [{"jsonrpc": "2.0", "id": p["id"], "result": "0x1"} for p in payload]

    monkeypatch.setattr(client, "_post", post)
    client.batch([("eth_call", [])] * 12)
    assert sizes == [5, 5, 2]
    client._limiter.slow()
    sizes.clear()
    client.batch([("eth_call", [])] * 5)
    assert sizes == [2, 2, 1]
    client.close()


def test_a_batch_refused_with_http_429_is_sent_again_in_smaller_requests(monkeypatch):
    """A batch that costs more than the endpoint allows a second is refused however long one waits: it is not sent
    again whole but split at the slower pace (before 0.6.7 it was resent whole until the pace hit its floor)."""
    import httpx

    client = RpcClient("http://fake.invalid", max_rps=10, max_batch=50, max_retries=8)
    monkeypatch.setattr(client, "_backoff", lambda attempt: None)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    sizes = []

    def post(url, content):
        payload = __import__("json").loads(content)
        sizes.append(len(payload))
        if len(payload) > 5:  # more than 400 credits at once: refused
            return httpx.Response(429, json={"jsonrpc": "2.0", "id": None, "error": {"code": -32005,
                                                                                    "message": "Too Many Requests"}})
        return httpx.Response(200, json=[{"jsonrpc": "2.0", "id": p["id"], "result": "0x1"} for p in payload])

    monkeypatch.setattr(client._http, "post", post)
    assert client.batch([("eth_call", [])] * 10) == ["0x1"] * 10
    assert sizes == [10, 5, 5] and client._limiter.per_second == pytest.approx(5.0)
    client.close()
