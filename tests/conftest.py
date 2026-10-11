"""Offline test helpers: a fake chain, a fake log provider and a fake contract world.

No test touches the network; every RPC method the pipeline uses is imitated here.
"""

from __future__ import annotations

import datetime as dt
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode

from ch1runs.config import load_settings
from ch1runs.rpc import ArchiveStateMissing, ExecutionReverted, LogRangeTooLarge, RpcError, TransientRpcError
from ch1runs.storage import Store
from ch1runs.util import MERGE_BLOCK, MERGE_TIMESTAMP, UTC, to_hex

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CH1RUNS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CH1RUNS_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("ETH_RPC_URL", "http://fake.invalid")
    return load_settings(REPO / "config", root=tmp_path)


@pytest.fixture()
def store(settings):
    return Store(settings.data_dir)


class FakeChain:
    """Post-Merge chain: 12-second slots with ~1% missed slots, from a start time."""

    def __init__(self, start: dt.datetime, days: float, first_block: int = 18_000_000, seed: int = 7,
                 miss_rate: float = 0.01, outage_every: int = 0, outage_slots: int = 0):
        rng = random.Random(seed)
        ts = int(start.timestamp())
        self.first = first_block
        self.ts: list[int] = []
        n_slots = int(days * 86400 / 12)
        outage_left = 0
        for slot in range(n_slots):
            ts += 12
            if outage_every and slot % outage_every == outage_every // 2:
                outage_left = outage_slots  # a run of consecutive missed slots
            if outage_left:
                outage_left -= 1
                continue
            if rng.random() < miss_rate:
                continue  # missed slot: no block
            self.ts.append(ts)
        self.head = first_block + len(self.ts) - 1
        self.header_requests = 0

    def timestamp(self, n: int) -> int:
        if n > self.head or n < 0:
            raise RpcError(f"block {n} outside fake chain")
        if n < self.first:  # history before the simulated stretch: one block per slot
            return self.ts[0] - 12 * (self.first - n)
        return self.ts[n - self.first]


class FakeMergeChain(FakeChain):
    """Proof-of-work blocks at irregular intervals (mean 13 s) up to the Merge, then 12-second slots.

    Block numbers and the Merge's timestamp are the real ones (block 15,537,394 at 06:42:59 UTC on
    15 September 2022).
    """

    def __init__(self, pow_days: float, pos_days: float, seed: int = 5, miss_rate: float = 0.01):
        rng = random.Random(seed)
        pos, ts = [MERGE_TIMESTAMP], MERGE_TIMESTAMP
        for _ in range(int(pos_days * 86400 / 12)):
            ts += 12
            if rng.random() >= miss_rate:
                pos.append(ts)
        pow_, ts = [], MERGE_TIMESTAMP - 17
        while ts > MERGE_TIMESTAMP - pow_days * 86400:
            pow_.append(ts)
            ts -= max(1, round(rng.expovariate(1 / 13)))
        pow_.reverse()
        self.first = MERGE_BLOCK - len(pow_)
        self.ts = pow_ + pos
        self.head = self.first + len(self.ts) - 1
        self.header_requests = 0


def topics_match(have: list[str], want: list | None) -> bool:
    """eth_getLogs topic semantics: None matches anything, a list matches any of its values."""
    for i, w in enumerate(want or []):
        if w is None:
            continue
        if i >= len(have):
            return False
        h = have[i].lower()
        if isinstance(w, list):
            if h not in {x.lower() for x in w}:
                return False
        elif h != w.lower():
            return False
    return True


class Revert(Exception):
    """A contract's own revert, with its return data (for example a 4-byte custom error)."""

    def __init__(self, data: bytes):
        super().__init__(data.hex())
        self.data = data


class FakeClient:
    host = "fake://chain"

    def __init__(self, chain: FakeChain | None = None):
        self.chain = chain
        self.contracts: dict[tuple[str, bytes], Callable[[bytes, int], bytes]] = {}
        self.logs: list[dict[str, Any]] = []
        self.max_logs = 10_000
        self.max_range = 10**9
        self.suggest = False
        self.get_logs_calls = 0
        self.archive_from = 0
        self.code_from: dict[str, int] = {}

    # --- chain
    def head(self, tag: str = "finalized"):
        return self.chain.head, self.chain.timestamp(self.chain.head)

    def block_timestamps(self, numbers):
        self.chain.header_requests += len(numbers)
        return {n: self.chain.timestamp(n) for n in numbers}

    # --- logs
    def get_logs(self, addresses, from_block, to_block, topics=None):
        self.get_logs_calls += 1
        if to_block - from_block + 1 > self.max_range:
            hint = f" this block range should work: [{to_hex(from_block)}, {to_hex(from_block + self.max_range - 1)}]" \
                if self.suggest else ""
            raise LogRangeTooLarge("block range too wide." + hint,
                                   suggested=(from_block, from_block + self.max_range - 1) if self.suggest else None)
        wanted = {a.lower() for a in addresses}
        out = [item for item in self.logs if from_block <= int(item["blockNumber"], 16) <= to_block
               and item["address"].lower() in wanted and topics_match(item["topics"], topics)]
        if len(out) > self.max_logs:
            raise LogRangeTooLarge("query returned more than 10000 results")
        return out

    # --- calls (Multicall3 imitation)
    def register(self, target: str, signature_selector: bytes, fn: Callable[[bytes, int], bytes]) -> None:
        self.contracts[(target.lower(), signature_selector)] = fn

    def _dispatch(self, target: str, data: bytes, block: int) -> tuple[bool, bytes]:
        fn = self.contracts.get((target.lower(), data[:4]))
        if fn is None:
            return False, b""
        try:
            return True, fn(data[4:], block)
        except Revert as exc:  # the contract answered with a revert
            return False, exc.data
        except Exception:      # the request did not complete
            return False, b""

    def eth_call_many(self, calls):
        out = []
        for _to, data_hex, block in calls:
            if block < self.archive_from:
                raise ArchiveStateMissing("missing trie node")
            raw = bytes.fromhex(data_hex[2:])
            (items,) = abi_decode(["(address,bool,bytes)[]"], raw[4:])
            results = [self._dispatch(t, bytes(d), block) for t, _allow, d in items]
            out.append("0x" + abi_encode(["(bool,bytes)[]"], [results]).hex())
        return out

    def eth_call(self, to, data_hex, block):
        """A single eth_call, answered as a node would: a revert (with its data, possibly none) is an
        "execution reverted" error; a request that does not complete is a transient error."""
        data = bytes.fromhex(data_hex[2:])
        fn = self.contracts.get((to.lower(), data[:4]))
        if fn is None:  # no such function: the contract's fallback reverts without data
            raise ExecutionReverted("execution reverted", code=3, data="0x")
        try:
            return "0x" + fn(data[4:], block).hex()
        except Revert as exc:
            raise ExecutionReverted("execution reverted", code=3, data="0x" + exc.data.hex()) from None
        except Exception as exc:
            raise TransientRpcError(f"request did not complete ({exc})") from None

    def get_code(self, address, block):
        start = self.code_from.get(address.lower())
        return "0x6080" if start is not None and block >= start else "0x"


def utc(y, m, d, h=0) -> dt.datetime:
    return dt.datetime(y, m, d, h, tzinfo=UTC)


def raw_log(block: int, index: int, address: str, topics: list[str], data: str, tx: str | None = None) -> dict:
    return {
        "blockNumber": to_hex(block), "blockHash": "0x" + "ab" * 32,
        "transactionHash": tx or "0x" + f"{block:032x}{index:032x}",
        "transactionIndex": to_hex(index % 50), "logIndex": to_hex(index), "address": address,
        "topics": topics, "data": data, "removed": False,
    }


def word(value: int | str | bool) -> str:
    """32-byte topic/data word in hex (no 0x) for ints, bools and addresses."""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, str):
        return value[2:].rjust(64, "0")
    return f"{value:064x}"
