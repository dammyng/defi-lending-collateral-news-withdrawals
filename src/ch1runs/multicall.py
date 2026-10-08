"""Multicall3 (aggregate3): many contract reads in one eth_call, at a given block.

Every sub-call is sent with allowFailure = true, so one reverting read (a
function that did not exist yet, for example) cannot void the others; the
failure is recorded instead.
"""

from __future__ import annotations

import logging
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode

from ch1runs.abi import selector
from ch1runs.rpc import ArchiveStateMissing, RpcError
from ch1runs.util import chunked

log = logging.getLogger("ch1runs.multicall")

AGGREGATE3 = selector("aggregate3((address,bool,bytes)[])")


@dataclass(frozen=True)
class Call:
    target: str
    data: bytes
    key: Hashable = field(default=None, compare=False)


@dataclass(frozen=True)
class Result:
    key: Hashable
    success: bool
    data: bytes


def encode_aggregate3(calls: Sequence[Call]) -> str:
    payload = abi_encode(["(address,bool,bytes)[]"], [[(c.target, True, c.data) for c in calls]])
    return "0x" + (AGGREGATE3 + payload).hex()


def decode_aggregate3(result_hex: str) -> list[tuple[bool, bytes]]:
    raw = bytes.fromhex(result_hex[2:] if result_hex.startswith("0x") else result_hex)
    (items,) = abi_decode(["(bool,bytes)[]"], raw)
    return [(bool(ok), bytes(data)) for ok, data in items]


def run_multicall(client, multicall_address: str, calls: Sequence[Call], block: int, max_calls: int) -> list[Result]:
    """Run calls at one block, splitting into several aggregate3 calls of at most `max_calls`."""
    return run_multicalls(client, multicall_address, [(block, list(calls))], max_calls)[0]


def run_multicalls(
    client, multicall_address: str, jobs: Sequence[tuple[int, list[Call]]], max_calls: int
) -> list[list[Result]]:
    """Several (block, calls) jobs at once: every aggregate3 chunk goes into one JSON-RPC batch.

    A chunk that fails as a whole (out of gas, node limits) is split in half and retried.
    """
    pieces: list[tuple[int, int, list[Call]]] = []  # (job index, block, chunk)
    for j, (block, calls) in enumerate(jobs):
        for chunk in chunked(list(calls), max(1, max_calls)):
            pieces.append((j, block, chunk))
    results: list[list[Result]] = [[] for _ in jobs]
    outputs = _run_pieces(client, multicall_address, pieces)
    for (j, _block, chunk), decoded in zip(pieces, outputs, strict=True):
        results[j].extend(Result(c.key, ok, data) for c, (ok, data) in zip(chunk, decoded, strict=True))
    return results


def _run_pieces(client, address: str, pieces: list[tuple[int, int, list[Call]]]) -> list[list[tuple[bool, bytes]]]:
    if not pieces:
        return []
    requests = [(address, encode_aggregate3(chunk), block) for _j, block, chunk in pieces]
    try:
        raw = client.eth_call_many(requests)
        return [decode_aggregate3(r) for r in raw]
    except ArchiveStateMissing:
        raise  # splitting cannot help: the node has no state for that block
    except RpcError as exc:
        if len(pieces) > 1:
            out: list[list[tuple[bool, bytes]]] = []
            for piece in pieces:  # isolate the failing piece
                out.extend(_run_pieces(client, address, [piece]))
            return out
        j, block, chunk = pieces[0]
        if len(chunk) == 1:
            log.warning("call to %s failed at block %d: %s", chunk[0].target, block, exc)
            return [[(False, b"")]]
        half = len(chunk) // 2
        left = _run_pieces(client, address, [(j, block, chunk[:half])])[0]
        right = _run_pieces(client, address, [(j, block, chunk[half:])])[0]
        return [left + right]
