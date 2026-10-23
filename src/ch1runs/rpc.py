"""JSON-RPC client with batching, rate limiting, retries and error classes.

Works with any Ethereum endpoint (own Erigon or Geth node, Alchemy, Infura,
QuickNode...). Historical eth_call needs an archive node.
"""

from __future__ import annotations

import itertools
import json
import logging
import random
import re
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx

from ch1runs import __version__
from ch1runs.util import to_hex

log = logging.getLogger("ch1runs.rpc")

# Every eth_call is sent from the zero address. Most clients use it when `from` is left out (Geth, Erigon,
# Reth), not all (Nethermind does not); Balancer v3 answers its queries only in a static call, which it
# recognises by a zero tx.origin. Reads of view functions do not depend on the sender.
CALLER = "0x" + "00" * 20


class RpcError(Exception):
    """A JSON-RPC error that retrying will not fix."""

    def __init__(self, message: str, code: int | None = None, data: Any = None, method: str | None = None):
        super().__init__(message)
        self.code, self.data, self.method = code, data, method


class TransientRpcError(RpcError):
    """Rate limits, timeouts, 5xx: retried with backoff."""


class RequestTimedOut(TransientRpcError):
    """No answer within the timeout, for a request that asks to be split rather than sent again (eth_getLogs)."""


class LogRangeTooLarge(RpcError):
    """eth_getLogs asked for too many blocks or results; the caller splits the range."""

    def __init__(self, message: str, suggested: tuple[int, int] | None = None, **kw: Any):
        super().__init__(message, **kw)
        self.suggested = suggested


class ArchiveStateMissing(RpcError):
    """The endpoint has no state for the requested block: an archive node is needed."""


class HistoryUnavailable(ArchiveStateMissing):
    """The endpoint has dropped old blocks or receipts (history expiry, EIP-4444), typically before the Merge."""


class AllowanceExhausted(BaseException):
    """The endpoint's daily or monthly allowance (credits, compute units, requests) is used up: HTTP 402, or an error
    that says so. Retrying before it resets only waits, so the run stops at once; whatever it saved is kept, and
    running the same command again after the reset carries on from there.

    It derives from BaseException, as KeyboardInterrupt does, and not from RpcError: the code that records a failed
    read and carries on (`except RpcError`, `except Exception`) must not catch it, or every read after the allowance
    ran out would be stored as failed."""

    def __init__(self, message: str, code: int | None = None, data: Any = None, method: str | None = None):
        super().__init__(message)
        self.code, self.data, self.method = code, data, method


class ExecutionReverted(RpcError):
    """eth_call ran and the contract reverted: the chain's own answer, which no retry can change.

    `data` holds the revert data as the endpoint gave it (usually hex), or None.
    """


_RANGE = re.compile(
    r"more than \d+ results|query returned more than|log response size|block range|"
    r"range (is )?too (large|wide|big)|too many (logs|results|blocks)|limit the query|"
    r"exceed(s|ed)? (the )?(max|maximum|limit)|response (is )?too (big|large)|query timeout|"
    r"timed out|range too large|10,?000",
    re.I,
)
_RATE = re.compile(
    r"rate limit|too many requests|capacity|compute units|throughput|quota|request limit|"
    r"daily limit|credits|try again|temporarily unavailable|overloaded",
    re.I,
)
# An allowance used up (not a per-second throttle, which is retried): Infura's HTTP 402 "You have reached your daily
# credit limit", Alchemy's "Monthly capacity limit exceeded", and the like. Kept narrow: a throttle taken for an
# allowance used up would stop a run that only had to slow down.
_EXHAUSTED = re.compile(
    r"daily (credit|request|compute)[a-z ]*(limit|count|quota)|credit limit|(daily|monthly) (capacity|quota|allowance)|"
    r"out of (credits|compute units)|insufficient credits|credits? (are |is )?(exhausted|used up)|payment required",
    re.I,
)
_ARCHIVE = re.compile(r"missing trie node|header not found|state (is )?not available|pruned|historical state", re.I)
_HISTORY = re.compile(r"pruned history|history (has been |is )?(pruned|expired|unavailable)|pre-?merge", re.I)
_SUGGESTED = re.compile(r"\[\s*(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)\s*\]")


def redact(url: str) -> str:
    """Keep scheme and host only; API keys often sit in the path or query."""
    parts = urlsplit(url)
    host = parts.hostname or "?"
    return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")


def _is_revert(code: Any, message: str, data: Any) -> bool:
    """A revert as geth, Erigon, Besu (code 3 or "execution reverted") and Nethermind ("VM execution error",
    data "revert") report it. Checked first: a revert reason is the contract's text and may contain anything,
    "try again" included."""
    if code == 3 or re.match(r"\s*(execution )?reverted", message, re.I):
        return True
    return bool(re.match(r"\s*vm execution error", message, re.I)) and "revert" in str(data).lower()


def classify(error: dict[str, Any], method: str) -> RpcError | AllowanceExhausted:
    code = error.get("code")
    message = str(error.get("message", ""))
    data = error.get("data")
    text = f"{message} {data if data is not None else ''}"
    if method == "eth_call" and _is_revert(code, message, data):
        return ExecutionReverted(message, code=code, data=data, method=method)
    if code == 402 or _EXHAUSTED.search(text):
        return AllowanceExhausted(message, code=code, data=data, method=method)
    if method == "eth_getLogs" and _RANGE.search(text):
        hint = _SUGGESTED.search(text)
        suggested = (int(hint.group(1), 16), int(hint.group(2), 16)) if hint else None
        return LogRangeTooLarge(message, suggested=suggested, code=code, data=data, method=method)
    if code == 429 or _RATE.search(text) or (code == -32005 and "result" not in text.lower()):
        return TransientRpcError(message, code=code, data=data, method=method)
    if code == 4444 or _HISTORY.search(text):
        return HistoryUnavailable(
            f"{message} (the endpoint has dropped this part of the chain's history; the hour index and Compound "
            "v3 logs need blocks and receipts from August 2022: use an endpoint that keeps full history)",
            code=code, data=data, method=method,
        )
    if _ARCHIVE.search(text):
        return ArchiveStateMissing(
            f"{message} (the endpoint has no state for that block; use an archive node)",
            code=code, data=data, method=method,
        )
    if code in (-32603, -32000) and re.search(r"internal|unavailable|timeout|busy", text, re.I):
        return TransientRpcError(message, code=code, data=data, method=method)
    return RpcError(message, code=code, data=data, method=method)


def _bare_error(item: Any) -> dict[str, Any] | None:
    """An error object sent on its own, outside the JSON-RPC envelope: `{"code": ..., "message": ..., "data": ...}`
    with no `result`, `error` or `id`. Infura answers so, for a whole batch, when it throttles."""
    if isinstance(item, dict) and not {"result", "error", "id"} & item.keys() and {"code", "message"} & item.keys():
        return item
    return None


_TOKEN = re.compile(r"\b(?!0x)[A-Za-z0-9_-]{28,}\b")


def _sample(item: Any) -> str:
    """An endpoint's answer for a log line: short, and with anything that could be a key (a long token that is not a
    0x hash or address) blanked."""
    try:
        text = json.dumps(item, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = str(item)
    return _TOKEN.sub("<redacted>", text)[:300]


def _throttle(exc: BaseException) -> bool:
    """The endpoint said it was asked too fast (not that the allowance is used up, which stops the run)."""
    if not isinstance(exc, TransientRpcError):
        return False
    return exc.code in (429, -32005) or bool(_RATE.search(f"{exc} {exc.data if exc.data is not None else ''}"))


def _reason(response) -> str:
    """The error message of a refused HTTP request, from its JSON-RPC body if it has one."""
    try:
        body = response.json()
        error = (body[0] if isinstance(body, list) and body else body).get("error") or {}
        return str(error.get("message") or body)[:300]
    except Exception:
        return response.text[:300]


def _request_id(value: Any) -> Any:
    """A response id as the integer we sent, when an endpoint returns it as a string ("7" or "0x7") or a float."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text, 16) if text.lower().startswith("0x") else int(text)
        except ValueError:
            return value
    return value


class RateLimiter:
    """Spaces requests so that, on average, at most `per_second` calls go out.

    A JSON-RPC batch of n calls counts as n, because hosted providers meter
    each call in a batch separately (compute units, credits or requests).
    """

    SLOWEST = 2.0  # seconds a call, after the endpoint has asked for fewer again and again
    CALM = 100  # calls without being asked to slow down, after which the pace rises by a quarter (to the start)

    def __init__(self, per_second: float):
        self.interval = 1.0 / per_second if per_second > 0 else 0.0
        self.start = self.interval
        self._next = 0.0
        self._calm = 0

    @property
    def per_second(self) -> float:
        return 1.0 / self.interval if self.interval else float("inf")

    def burst(self, most: int) -> int:
        """The most calls one request may carry: no more than a second's worth at the current pace, since an
        endpoint that meters calls a second (Infura: credits a second) counts a batch's calls at once."""
        return most if not self.interval else max(1, min(most, int(self.per_second)))

    def wait(self, calls: int = 1) -> None:
        self._calm += max(1, calls)
        if self.interval > self.start and self._calm >= self.CALM:
            self.interval, self._calm = max(self.start, self.interval / 1.25), 0
        if not self.interval:
            return
        now = time.monotonic()
        if now < self._next:
            time.sleep(self._next - now)
            now = self._next
        self._next = now + self.interval * max(1, calls)

    def slow(self) -> bool:
        """Halve the pace (to one call every SLOWEST seconds at most); False if it is that slow already."""
        self._calm = 0
        if self.interval >= self.SLOWEST:
            return False
        self.interval = min(self.SLOWEST, self.interval * 2 if self.interval else 0.1)
        return True


class RpcClient:
    def __init__(
        self,
        url: str | None,
        *,
        max_rps: float = 10.0,
        max_batch: int = 50,
        timeout: float = 90.0,
        max_retries: int = 8,
    ):
        if not url:
            raise SystemExit("ETH_RPC_URL is not set: copy .env.example to .env and add an archive endpoint.")
        self.url = url
        self.host = redact(url)
        self.max_batch = max(1, int(max_batch))
        self.max_retries = int(max_retries)
        self._http = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=30.0),
            headers={"Content-Type": "application/json", "User-Agent": f"ch1runs/{__version__}"},
        )
        self._limiter = RateLimiter(max_rps)
        self._ids = itertools.count(1)
        self.requests_sent = 0
        self.calls_made = 0
        # False once the endpoint's batch answers cannot be matched to our requests: calls then go one by one
        self.batches_usable = True
        self._unmatched_batches = 0

    @classmethod
    def from_settings(cls, settings: Any) -> RpcClient:
        r = settings.rpc
        return cls(r.url, max_rps=r.max_requests_per_second, max_batch=r.max_batch_size,
                   timeout=r.timeout_seconds, max_retries=r.max_retries)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> RpcClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ transport
    def _backoff(self, attempt: int) -> None:
        time.sleep(min(60.0, 2.0 ** attempt) * (0.5 + random.random()))

    def _throttled(self, exc: BaseException) -> None:
        """The endpoint asked for fewer calls: halve the pace for every request from now on."""
        if _throttle(exc) and self._limiter.slow():
            log.info("the endpoint asks for fewer calls (%s): from now on at most %.1f a second (RPC_MAX_RPS sets "
                     "the pace to start from)", str(exc)[:120], self._limiter.per_second)

    def _post(self, payload: Any, *, split_on_timeout: bool = False, split_on_429: bool = False) -> Any:
        """POST with retries. With `split_on_timeout`, a request the endpoint does not answer in time (a read
        timeout) is not sent again: the caller splits it, since an eth_getLogs range too slow for the endpoint stays
        too slow and each try costs up to `timeout` seconds. A connection that cannot be made is retried as usual.
        With `split_on_429`, a request refused as too fast is not sent again whole either: a batch that costs more
        than the endpoint allows a second is refused however long one waits, so the caller sends it again in the
        smaller pieces that the slower pace allows."""
        err: RpcError | None = None
        weight = len(payload) if isinstance(payload, list) else 1
        for attempt in range(self.max_retries + 1):
            self._limiter.wait(weight)
            self.requests_sent += 1
            try:
                response = self._http.post(self.url, content=json.dumps(payload))
            except httpx.ReadTimeout as exc:
                if split_on_timeout:
                    raise RequestTimedOut(f"no answer within the timeout ({type(exc).__name__})") from None
                err = TransientRpcError(f"transport error: {type(exc).__name__}")
            except httpx.TransportError as exc:
                err = TransientRpcError(f"transport error: {type(exc).__name__}")
            else:
                if response.status_code == 402:  # payment required: the allowance is used up until it resets
                    raise AllowanceExhausted(f"HTTP 402: {_reason(response)}", code=402)
                if response.status_code == 429 and _EXHAUSTED.search(reason := _reason(response)):
                    raise AllowanceExhausted(f"HTTP 429: {reason}", code=429)  # a monthly cap some endpoints send so
                if response.status_code == 429 or response.status_code >= 500:
                    err = TransientRpcError(f"HTTP {response.status_code}", code=response.status_code)
                    self._throttled(err)
                    if split_on_429 and response.status_code == 429:
                        raise err
                else:
                    try:
                        return response.json()
                    except ValueError:
                        if response.status_code >= 400:
                            raise RpcError(f"HTTP {response.status_code}: {response.text[:300]}") from None
                        err = TransientRpcError("response was not JSON")
            if attempt < self.max_retries:
                log.debug("retrying after %s (attempt %d)", err, attempt + 1)
                self._backoff(attempt)
        assert err is not None
        raise err

    # ------------------------------------------------------------------ calls
    # An empty (null) result is retried rather than accepted: none of the calls the pipeline makes
    # has a legitimate null answer, and public endpoints that balance requests over many servers
    # return null when a request lands on a server that is behind. A retry usually reaches another.
    _NULL_HINT = "the endpoint returned an empty result (one of its servers may be out of sync)"
    # "Missing state" is permanent on a single node but can come from one lagging server behind a
    # load balancer, so it gets a few retries before the run stops.
    ARCHIVE_RETRIES = 3

    def _retryable(self, exc: RpcError | AllowanceExhausted, attempt: int) -> bool:
        if isinstance(exc, TransientRpcError):
            return attempt < self.max_retries
        return isinstance(exc, ArchiveStateMissing) and attempt < self.ARCHIVE_RETRIES

    def call(self, method: str, params: list[Any], *, allow_null: bool = False, split_on_timeout: bool = False) -> Any:
        for attempt in range(self.max_retries + 1):
            payload = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
            response = self._post(payload, split_on_timeout=True) if split_on_timeout else self._post(payload)
            if isinstance(response, list):
                response = response[0] if response else {}
            self.calls_made += 1
            error = response.get("error") or _bare_error(response)
            if error:
                exc = classify(error if isinstance(error, dict) else {"message": str(error)}, method)
                self._throttled(exc)
                if self._retryable(exc, attempt):
                    self._backoff(attempt)
                    continue
                raise exc
            result = response.get("result")
            if result is None and not allow_null:
                if attempt < self.max_retries:
                    log.debug("%s: %s; retrying", method, self._NULL_HINT)
                    self._backoff(attempt)
                    continue
                raise TransientRpcError(f"{method}: {self._NULL_HINT}, {self.max_retries + 1} times")
            return result
        raise TransientRpcError(f"{method}: retries exhausted")

    # An item left out of a batch answer twice is asked for on its own: some endpoints drop items from a
    # batch (a per-request limit, a proxy that splits batches) while answering them singly.
    MISSING_BEFORE_SINGLE = 2

    # After this many batch answers in a row that match none of our requests, calls go one by one.
    UNMATCHED_BATCHES_BEFORE_SINGLE = 2

    def batch(self, requests: Sequence[tuple[str, list[Any]]], *, allow_null: bool = False) -> list[Any]:
        """Send many calls as JSON-RPC batches; results come back in request order."""
        if not self.batches_usable:
            return [self.call(method, params, allow_null=allow_null) for method, params in requests]
        results: list[Any] = [None] * len(requests)
        pending = list(range(len(requests)))
        last_error: RpcError | None = None
        missing: dict[int, int] = {}
        for attempt in range(self.max_retries + 1):
            retry: list[int] = []
            queue = list(pending)
            while queue:
                # a request carries at most a second's worth of calls at the current pace, which may have just halved
                size = self._limiter.burst(self.max_batch)
                group, queue = queue[:size], queue[size:]
                if not self.batches_usable:
                    for i in group:
                        results[i] = self.call(*requests[i], allow_null=allow_null)
                    continue
                # ids start at 1: an id of 0 is valid JSON-RPC, but some proxies treat it as absent
                payload = [{"jsonrpc": "2.0", "id": i + 1, "method": requests[i][0], "params": requests[i][1]}
                           for i in group]
                try:
                    response = self._post(payload, split_on_429=len(group) > 1)
                except TransientRpcError as exc:
                    if exc.code != 429:
                        raise
                    retry.extend(group)  # sent again at the slower pace, and so in smaller requests
                    last_error = exc
                    continue
                self.calls_made += len(group)
                items = [response] if isinstance(response, dict) else [x for x in response if isinstance(x, dict)]
                refusals = [r for r in ((x.get("error") if x.get("id") is None else None) or _bare_error(x)
                                        for x in items) if r]
                if isinstance(response, dict) or (items and len(refusals) == len(items)):
                    # The endpoint refused the batch as a whole: too fast, too large or unsupported.
                    error = refusals[0] if refusals else {}
                    exc = classify(error if isinstance(error, dict) else {"message": str(error)}, "batch")
                    if isinstance(exc, AllowanceExhausted):
                        raise exc
                    if isinstance(exc, TransientRpcError):
                        # too fast, usually: tried again at a slower pace, and a call refused twice goes alone
                        self._throttled(exc)
                        last_error = exc
                        for i in group:
                            missing[i] = missing.get(i, 0) + 1
                            if missing[i] >= self.MISSING_BEFORE_SINGLE:
                                results[i] = self.call(*requests[i], allow_null=allow_null)
                            else:
                                retry.append(i)
                        continue
                    log.warning("the endpoint refused a batch of %d calls (it answered %s): asking for them one by "
                                "one", len(group), _sample(items[0] if items else response))
                    for i in group:
                        results[i] = self.call(*requests[i], allow_null=allow_null)
                    continue
                by_id = {_request_id(item.get("id")): item for item in items}
                sent = {i + 1 for i in group}
                # errors the endpoint attached to no request of ours (a limit on part of the batch, usually), with
                # or without the JSON-RPC envelope
                stray_errors = [item.get("error") or item for item in items
                                if _request_id(item.get("id")) not in sent and (item.get("error") or _bare_error(item))]
                throttles = []
                for error in stray_errors:
                    exc = classify(error, "batch") if isinstance(error, dict) else None
                    if isinstance(exc, AllowanceExhausted):
                        raise exc
                    if exc is not None and _throttle(exc):
                        throttles.append(exc)
                if throttles:
                    self._throttled(throttles[0])  # once for the answer, however many of its calls were refused
                throttled = bool(stray_errors) and len(throttles) == len(stray_errors)
                stray = [_sample(error) for error in stray_errors]
                dropped = []
                for i in group:
                    item = by_id.get(i + 1)
                    if item is None:
                        missing[i] = missing.get(i, 0) + 1
                        dropped.append(i)
                    elif item.get("error"):
                        exc = classify(item["error"], requests[i][0])
                        if self._retryable(exc, attempt):
                            retry.append(i)
                            last_error = exc
                        else:
                            raise exc
                    elif item.get("result") is None and not allow_null:
                        retry.append(i)
                        last_error = TransientRpcError(f"{requests[i][0]}: {self._NULL_HINT}")
                    else:
                        results[i] = item.get("result")
                if not dropped:
                    self._unmatched_batches = 0
                    continue
                note = f"; it also answered: {stray[0]}" if stray else ""
                if len(dropped) == len(group) and items:
                    self._unmatched_batches += 1
                    if self._unmatched_batches >= self.UNMATCHED_BATCHES_BEFORE_SINGLE:
                        self.batches_usable = False
                        log.warning(
                            "the endpoint's batch answers match none of the calls sent (it answered ids %s; "
                            "fields %s; the first: %s)%s. Sending calls one by one from now on: slower, but no call "
                            "is sent twice.", [item.get("id") for item in items[:3]], sorted(items[0]),
                            _sample(items[0]), note)
                        for i in dropped:
                            results[i] = self.call(*requests[i], allow_null=allow_null)
                        continue
                (log.debug if throttled else log.warning)(
                    "the endpoint left %d of %d calls out of a batch answer (%d items returned)%s",
                    len(dropped), len(group), len(items), note)
                last_error = TransientRpcError(f"the endpoint left calls out of a batch answer{note}")
                for i in dropped:
                    if missing[i] >= self.MISSING_BEFORE_SINGLE:
                        results[i] = self.call(*requests[i], allow_null=allow_null)
                    else:
                        retry.append(i)
            if not retry:
                return results
            log.debug("retrying %d of %d calls (%s)", len(retry), len(requests), last_error)
            pending = retry
            if attempt < self.max_retries:
                self._backoff(attempt)
        raise last_error or TransientRpcError("batch retries exhausted")

    # ------------------------------------------------------------------ helpers
    def chain_id(self) -> int:
        return int(self.call("eth_chainId", []), 16)

    def head(self, tag: str = "finalized") -> tuple[int, int]:
        """(number, timestamp) of the block at `tag`; falls back to latest - 64 if the tag is unsupported."""
        try:
            header = self.call("eth_getBlockByNumber", [tag, False], allow_null=True)
        except RpcError:
            header = None
        if not header:
            latest = int(self.call("eth_blockNumber", []), 16) - 64
            log.warning("the endpoint does not support the %r block tag; using latest - 64 (block %d)", tag, latest)
            header = self.call("eth_getBlockByNumber", [to_hex(latest), False])
        return int(header["number"], 16), int(header["timestamp"], 16)

    def batch_supported(self) -> bool:
        """True if the endpoint answers a two-call JSON-RPC batch with a list of two results."""
        payload = [{"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []},
                   {"jsonrpc": "2.0", "id": 2, "method": "eth_blockNumber", "params": []}]
        response = self._post(payload)
        return (isinstance(response, list) and len(response) == 2
                and all(isinstance(r, dict) and "result" in r for r in response)
                and {_request_id(r.get("id")) for r in response} == {1, 2})

    def block_timestamps(self, numbers: Sequence[int]) -> dict[int, int]:
        reqs = [("eth_getBlockByNumber", [to_hex(n), False]) for n in numbers]
        out: dict[int, int] = {}
        for n, header in zip(numbers, self.batch(reqs), strict=True):
            if not header:
                raise RpcError(f"block {n} not found (beyond the head?)")
            out[n] = int(header["timestamp"], 16)
        return out

    def get_logs(
        self, addresses: Sequence[str], from_block: int, to_block: int, topics: Sequence[Any] | None = None
    ) -> list[dict[str, Any]]:
        """Logs of `addresses` in [from_block, to_block]. `topics` follows eth_getLogs: one entry per
        position, None for any value, a list for any of several values."""
        query: dict[str, Any] = {"address": list(addresses), "fromBlock": to_hex(from_block),
                                 "toBlock": to_hex(to_block)}
        if topics:
            query["topics"] = list(topics)
        params = [query]
        # A range the endpoint cannot answer in time is split at once (see _post). One block for one address cannot
        # be split, so a timeout there is retried like any other request.
        splittable = to_block > from_block or len(addresses) > 1
        try:
            return self.call("eth_getLogs", params, split_on_timeout=splittable) or []
        except TransientRpcError as exc:
            # A query that keeps timing out is almost always too wide.
            raise LogRangeTooLarge(f"eth_getLogs kept failing ({exc}); splitting the range") from exc

    def eth_call(self, to: str, data: str, block: int) -> str:
        return self.call("eth_call", [{"from": CALLER, "to": to, "data": data}, to_hex(block)])

    def eth_call_many(self, calls: Sequence[tuple[str, str, int]]) -> list[str]:
        return self.batch([("eth_call", [{"from": CALLER, "to": to, "data": data}, to_hex(block)])
                           for to, data, block in calls])

    def get_code(self, address: str, block: int) -> str:
        return self.call("eth_getCode", [address, to_hex(block)])
