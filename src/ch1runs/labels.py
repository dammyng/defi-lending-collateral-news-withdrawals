"""Chunk 6: wallet labels (R15): for every wallet that held a position in the studied markets, whether it was a
contract, and of what kind, over time.

The wallets are every owner in the ledger (D1: suppliers and borrowers in Aave Core, Aave Prime and SparkLend,
suppliers in Compound v3) and every account with a Compound v3 position in R06 (borrowers, collateral). The code
at each address is read at the start of every month from the month of its first event to the one after its last,
by one deployless eth_call per block for many addresses at once: a constructor that returns, for each address, its
EXTCODEHASH and the first 32 bytes of its code (nothing is deployed: the call runs on a copy of the state and is
discarded). A change between two month starts is found to the day, with the starts of that month's days read for
all the addresses that changed in it, and, where the address had events that day, to the event. Then each
contract is asked, at a block inside each stretch of unchanged code, the questions that name its kind (Multicall3):

* Safe: VERSION() is a Safe version and getThreshold() answers; masterCopy() is one of Safe's own singletons
  (documented) or another (inferred);
* EIP-7702 delegation: the code is a delegation designator, 0xef0100 and the delegate's address;
* proxy wallet: Maker's DSProxyFactory says isProxy, or Instadapp's InstaList gives an accountID;
* ERC-4337 account: entryPoint() is an EntryPoint;
* vault: asset() and totalAssets() answer as ERC-4626 says (inferred);

and, whatever the code: treasury (it received a market's treasury mints, D1), D3M and Spark's Liquidity Layer
(config/markets.yaml), and labels checked by hand (config/labels.yaml), which come first.

Tables:

* R15_universe: one row per address: first and last event, events, markets;
* R15_code_probes/month=YYYY-MM: the code at the month's start, for the addresses active around it;
* R15_code_changes/month=YYYY-MM: each change of code inside the month, located to the day or to the event;
* R15_interface_probes: each contract's answers, once per stretch of unchanged code;
* R15_probe_check: a sample of probes compared with eth_getCode;
* R15_wallet_labels: one row per address and stretch of time with one label.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import time
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from eth_abi import decode as abi_decode
from eth_utils import keccak

from ch1runs.abi import encode_call
from ch1runs.multicall import Call, run_multicalls
from ch1runs.rpc import CALLER, ArchiveStateMissing, RpcError, TransientRpcError
from ch1runs.util import from_unix, month_key, month_start, next_month_start, to_hex, to_unix

log = logging.getLogger("ch1runs.labels")

R15_UNIVERSE = "raw/R15_universe"
R15_PROBES = "raw/R15_code_probes"
R15_CHANGES = "raw/R15_code_changes"
R15_INTERFACES = "raw/R15_interface_probes"
R15_CHECK = "raw/R15_probe_check"
R15 = "raw/R15_wallet_labels"

ZERO = "0x" + "00" * 20
ZERO32 = "0x" + "00" * 32
EMPTY_HASH = "0x" + keccak(b"").hex()  # an account that exists and has no code
DESIGNATOR = "0xef0100"                 # EIP-7702: 0xef0100 followed by the delegate's address
EIP1167 = "0x363d3d373d3d3d363d73"      # a minimal proxy: this, then the implementation's address
SAFE_VERSIONS = {"1.0.0", "1.1.1", "1.2.0", "1.3.0", "1.4.1", "1.5.0"}
OVERRIDE_AT = "0x" + "c0de" * 10        # an empty address, where override mode places the probe's code
SAMPLE = 40                             # probes compared with eth_getCode

_TS = pa.timestamp("s", tz="UTC")


# ---------------------------------------------------------------------------- the probe

_OPS = {"ADD": 0x01, "SUB": 0x03, "DIV": 0x04, "LT": 0x10, "ISZERO": 0x15, "POP": 0x50, "MLOAD": 0x51,
        "MSTORE": 0x52, "JUMP": 0x56, "JUMPI": 0x57, "JUMPDEST": 0x5B, "CALLDATASIZE": 0x36, "CALLDATACOPY": 0x37,
        "CODESIZE": 0x38, "CODECOPY": 0x39, "EXTCODECOPY": 0x3C, "EXTCODEHASH": 0x3F, "RETURN": 0xF3,
        **{f"DUP{n}": 0x7F + n for n in range(1, 17)}, **{f"SWAP{n}": 0x8F + n for n in range(1, 17)}}


def _assemble(program: list) -> bytes:
    """Two passes: opcode names, ("PUSH1" | "PUSH2", value or label), ("LABEL", name)."""
    labels, pc_ = {}, 0
    for item in program:
        if isinstance(item, tuple) and item[0] == "LABEL":
            labels[item[1]] = pc_
        else:
            pc_ += 1 + (int(item[0][4:]) if isinstance(item, tuple) else 0)
    out = bytearray()
    for item in program:
        if isinstance(item, tuple):
            if item[0] != "LABEL":
                width = int(item[0][4:])
                value = labels[item[1]] if isinstance(item[1], str) else item[1]
                out += bytes([0x5F + width]) + int(value).to_bytes(width, "big")
        else:
            out.append(_OPS[item])
    return bytes(out)


def _program(prefix: int, *, runtime: bool) -> list:
    """The addresses, one 32-byte word each, follow the code (create mode) or are the call data (override mode).
    The answer is a 32-byte count, then for each address its EXTCODEHASH and the first 32 bytes of its code. Its
    first byte is therefore 0, so a create call's answer, taken as code, never meets EIP-3541."""
    if runtime:
        head = ["CALLDATASIZE", "DUP1", ("PUSH1", 0), ("PUSH1", 0), "CALLDATACOPY"]          # mem[0:len] = data
    else:
        head = [("PUSH2", prefix), "CODESIZE", "SUB", "DUP1", ("PUSH2", prefix), ("PUSH1", 0), "CODECOPY"]
    return [
        *head,
        ("PUSH1", 32), "DUP2", "DIV", "DUP2", "MSTORE",                        # mem[len] = n
        "DUP1", ("PUSH1", 32), "ADD", ("PUSH1", 0),                            # [a = 0, o = len + 32, end = len]
        ("LABEL", "loop"), "JUMPDEST",
        "DUP3", "DUP2", "LT", "ISZERO", ("PUSH2", "done"), "JUMPI",            # while a < end
        "DUP1", "MLOAD",                                                       # [address, a, o, end]
        "DUP1", "EXTCODEHASH", "DUP4", "MSTORE",                               # mem[o] = its code hash
        ("PUSH1", 32), ("PUSH1", 0), "DUP5", ("PUSH1", 32), "ADD", "DUP4", "EXTCODECOPY",  # mem[o + 32] = code[0:32]
        "POP", ("PUSH1", 32), "ADD", "SWAP1", ("PUSH1", 64), "ADD", "SWAP1",   # [a + 32, o + 64, end]
        ("PUSH2", "loop"), "JUMP",
        ("LABEL", "done"), "JUMPDEST",
        "POP", "DUP2", "SWAP1", "SUB", "SWAP1", "RETURN",                     # return mem[end : o]
    ]


def _create_code() -> bytes:
    size = len(_assemble(_program(0, runtime=False)))
    code = _assemble(_program(size, runtime=False))
    assert len(code) == size
    return code


PROBE_CREATE = _create_code()
PROBE_RUNTIME = _assemble(_program(0, runtime=True))


def _words(addresses: list[str]) -> bytes:
    return b"".join(bytes.fromhex(a[2:]).rjust(32, b"\0") for a in addresses)


def probe_request(mode: str, addresses: list[str], block: int) -> tuple[str, list[Any]]:
    """The eth_call that reads the code of `addresses` at `block`."""
    if mode == "create":
        return "eth_call", [{"from": CALLER, "data": "0x" + (PROBE_CREATE + _words(addresses)).hex()}, to_hex(block)]
    return "eth_call", [{"from": CALLER, "to": OVERRIDE_AT, "data": "0x" + _words(addresses).hex()}, to_hex(block),
                        {OVERRIDE_AT: {"code": "0x" + PROBE_RUNTIME.hex()}}]


class ProbeError(RpcError):
    """A probe's answer is not what the probe returns."""


def decode_probe(result: str, n: int) -> list[tuple[str, str]]:
    raw = bytes.fromhex(result[2:] if result.startswith("0x") else result)
    if len(raw) != 32 + 64 * n or int.from_bytes(raw[:32], "big") != n:
        raise ProbeError(f"a probe of {n} addresses answered {len(raw)} bytes")
    return [("0x" + raw[32 + 64 * i:64 + 64 * i].hex(), "0x" + raw[64 + 64 * i:96 + 64 * i].hex()) for i in range(n)]


def code_state(code_hash: str, first_word: str) -> str:
    """`none` (no code: an account without code, or no account), `designator` (EIP-7702) or `contract`."""
    if code_hash in (ZERO32, EMPTY_HASH):
        return "none"
    return "designator" if first_word.startswith(DESIGNATOR) else "contract"


def code_key(code_hash: str, first_word: str) -> tuple[str, ...]:
    """What a probe says of an address's code, for telling whether the code changed. EXTCODEHASH is 0 for an
    account that does not exist and keccak256("") for one that exists without code (an address once it has been
    sent anything, or has sent a transaction): that is no change of code, so both are one value."""
    return ("none",) if code_state(code_hash, first_word) == "none" else (code_hash, first_word)


# Months of R15_code_changes built before 0.6.6 counted an account coming into existence (EXTCODEHASH 0, then
# keccak256("")) as a change of code; 77% of their rows. They are rebuilt from their own rows, with no call.
NO_CODE = "EXTCODEHASH 0 and keccak256('') are both no code (0.6.6)"


class Prober:
    """Reads code with the probe, many addresses per eth_call, several eth_calls per JSON-RPC batch.

    With `keep(path)`, every answer is also written to `path` as it comes (block, address, code hash, first word),
    and the answers already there are taken without a call: a month stopped part way and run again asks for nothing
    it had. A progress line goes out at least every PROGRESS_SECONDS, saying what the probes are for (`stage`)."""

    FAILS_IN_A_ROW = 20  # single-address probes failed in a row, after which the endpoint is taken to refuse them
    PROGRESS_SECONDS = 60.0

    def __init__(self, client, mode: str, per_call: int):
        self.client, self.mode, self.per_call = client, mode, per_call
        self.calls = 0
        self.failed = 0
        self._fails_in_a_row = 0
        self.kept: dict[tuple[int, str], tuple[str, str]] = {}
        self._keep_file = None
        self.stage = ""
        self._since = time.monotonic()
        self._calls_since = 0
        self._logged = time.monotonic()

    def keep(self, path) -> int:
        """Keep answers in `path` (and take those it already holds); the number taken."""
        self.close()
        self.kept = {}
        if path.is_file():
            for line in path.read_text().splitlines():
                parts = line.split(",")
                if len(parts) == 4 and parts[0].isdigit():  # a line cut short by an interruption is left out
                    self.kept[(int(parts[0]), parts[1])] = (parts[2], parts[3])
        path.parent.mkdir(parents=True, exist_ok=True)
        self._keep_file = open(path, "a")  # noqa: SIM115 (closed by close(), at the end of the month)
        return len(self.kept)

    def close(self) -> None:
        if self._keep_file is not None:
            self._keep_file.close()
            self._keep_file = None
        self.kept = {}

    def begin(self, stage: str) -> None:
        """A new stage of work, for the progress lines: the pace is measured from here."""
        self.stage, self._since, self._calls_since, self._logged = stage, time.monotonic(), self.calls, time.monotonic()

    def _progress(self) -> None:
        now = time.monotonic()
        if now - self._logged < self.PROGRESS_SECONDS:
            return
        calls = self.calls - self._calls_since
        log.info("code probes: %s: %d calls so far (%.1f a second)", self.stage or "reading code", calls,
                 calls / max(1e-9, now - self._since))
        self._logged = now

    def probe(self, jobs: list[tuple[int, list[str]]]) -> dict[tuple[int, str], tuple[str, str] | None]:
        """{(block, address): (code hash, first word)}, or None for an address whose probe failed."""
        out: dict[tuple[int, str], tuple[str, str] | None] = {}
        todo = []
        for block, addresses in jobs:
            fresh = []
            for x in addresses:
                hit = self.kept.get((block, x))
                if hit is not None:
                    out[(block, x)] = hit
                else:
                    fresh.append(x)
            if fresh:
                todo.append((block, fresh))
        pieces = [(block, chunk) for block, addresses in todo
                  for chunk in (addresses[i:i + self.per_call] for i in range(0, len(addresses), self.per_call))]
        self._run(pieces, out)
        return out

    def _keep(self, rows: list[tuple[int, str, tuple[str, str]]]) -> None:
        for block, address, (h, w) in rows:
            self.kept[(block, address)] = (h, w)
        if self._keep_file is not None:
            self._keep_file.write("".join(f"{b},{a},{h},{w}\n" for b, a, (h, w) in rows))
            self._keep_file.flush()

    PER_BATCH = 10  # probe calls per JSON-RPC batch: each answer is up to 24 KB, each call a few million gas

    def _run(self, pieces: list[tuple[int, list[str]]], out: dict) -> None:
        if len(pieces) > self.PER_BATCH:
            for i in range(0, len(pieces), self.PER_BATCH):
                self._run(pieces[i:i + self.PER_BATCH], out)
            return
        if not pieces:
            return
        try:
            answers = self.client.batch([probe_request(self.mode, chunk, block) for block, chunk in pieces])
            self.calls += len(pieces)
            decoded = [decode_probe(a, len(chunk)) for a, (_b, chunk) in zip(answers, pieces, strict=True)]
        except ArchiveStateMissing:
            raise
        except RpcError as exc:
            # A batch or probe that fails is split, in case its size is the trouble; down to one address, a failure
            # that retrying could not fix (the endpoint busy or refusing, not this probe) stops the run rather than
            # being split into ever more calls, as does a run of single addresses that all fail.
            if len(pieces) > 1:
                for piece in pieces:
                    self._run([piece], out)
                return
            block, chunk = pieces[0]
            if len(chunk) == 1:
                if isinstance(exc, TransientRpcError):
                    raise
                log.warning("probe of %s at block %d failed: %s", chunk[0], block, exc)
                self.failed += 1
                self._fails_in_a_row += 1
                if self._fails_in_a_row >= self.FAILS_IN_A_ROW:
                    raise ProbeError(f"{self._fails_in_a_row} probes of one address failed in a row (the last: "
                                     f"{exc}): the endpoint refuses them, so the run stops here") from None
                out[(block, chunk[0])] = None
                return
            half = len(chunk) // 2
            self._run([(block, chunk[:half])], out)
            self._run([(block, chunk[half:])], out)
            return
        self._fails_in_a_row = 0
        got = []
        for (block, chunk), rows in zip(pieces, decoded, strict=True):
            for address, row in zip(chunk, rows, strict=True):
                out[(block, address)] = row
                got.append((block, address, row))
        self._keep(got)
        self._progress()


def _from_get_code(code_hex: str) -> tuple[str, str]:
    code = bytes.fromhex(code_hex[2:] if code_hex.startswith("0x") else code_hex)
    if not code:
        return EMPTY_HASH, ZERO32
    return "0x" + keccak(code).hex(), "0x" + code[:32].ljust(32, b"\0").hex()


def agrees(probe: tuple[str, str] | None, code_hex: str) -> bool:
    """A probe and eth_getCode agree: both without code, or the same hash and first word."""
    if probe is None:
        return False
    expected = _from_get_code(code_hex)
    if expected[0] == EMPTY_HASH:
        return code_state(*probe) == "none" and probe[1] == ZERO32
    return probe == expected


def choose_mode(settings, client, block: int) -> str:
    """The probe mode the endpoint answers correctly: tried on a few known addresses against eth_getCode."""
    known = [settings.rpc.multicall.address, "0x000000000000000000000000000000000000dead"]
    known += [m.pool for m in list(settings.markets.values())[:1]]
    codes = {a: client.get_code(a, block) for a in known}
    tried = []
    for mode in ("create", "override"):
        try:
            got = Prober(client, mode, 10).probe([(block, known)])
        except RpcError as exc:
            tried.append(f"{mode}: {exc}")
            continue
        if all(agrees(got.get((block, a)), codes[a]) for a in known):
            return mode
        tried.append(f"{mode}: answers differ from eth_getCode")
    raise SystemExit("the endpoint runs neither form of the code probe (a deployless eth_call, or one with a state "
                     "override) as the chain says it should: " + "; ".join(tried))


# ---------------------------------------------------------------------------- the universe

R15_UNIVERSE_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("first_block", pa.int64(), nullable=False),
    pa.field("last_block", pa.int64(), nullable=False),
    pa.field("events", pa.int64(), nullable=False),
    pa.field("markets", pa.list_(pa.string()), nullable=False),
    pa.field("treasury_of", pa.list_(pa.string()), nullable=False),
])

# R06 events and the columns that name the account whose position they move.
_COMET_HOLDERS = {"to_address": {"Supply", "SupplyCollateral", "Transfer", "TransferCollateral"},
                  "from_address": {"Withdraw", "WithdrawCollateral", "Transfer", "TransferCollateral"},
                  "borrower": {"AbsorbDebt", "AbsorbCollateral"}}


def _inputs(store) -> list:
    from ch1runs.comet import R06
    from ch1runs.ledger import D1

    return store.files(D1) + store.files(R06)


def _sha(paths, store) -> str:
    return hashlib.sha256(",".join(f"{store.relative(p)}={store.manifest(p).get('sha256')}" for p in paths)
                          .encode()).hexdigest()


def _holders(tab: pa.Table) -> pa.Table:
    """(address, block_number) of every R06 event that moves a position."""
    parts = []
    for column, events in _COMET_HOLDERS.items():
        t = tab.filter(pc.is_in(tab["event"], value_set=pa.array(sorted(events))))
        parts.append(pa.table({"address": t[column], "block_number": t["block_number"]}))
    out = pa.concat_tables(parts)
    return out.filter(pc.and_(pc.is_valid(out["address"]), pc.not_equal(out["address"], ZERO)))


def build_universe(settings, store, *, force: bool = False) -> dict[str, Any]:
    from ch1runs.comet import R06
    from ch1runs.ledger import D1

    inputs = _inputs(store)
    if not store.files(D1):
        raise SystemExit("the ledger (D1) is missing: run chunk 7 (`ch1runs ledger`) first")
    path = store.partition(R15_UNIVERSE)
    expect = {"inputs_sha256": _sha(inputs, store)}
    if not force and store.is_complete(path, expect):
        return {"step": "universe", "status": "skipped (complete)"}
    comets = {c.comet for c in settings.comets.values()}
    first: dict[str, int] = {}
    last: dict[str, int] = {}
    events: Counter = Counter()
    markets: dict[str, set] = defaultdict(set)
    treasury: dict[str, set] = defaultdict(set)

    def add(t: pa.Table, market: str) -> None:
        g = t.group_by("address").aggregate([("block_number", "min"), ("block_number", "max"),
                                             ("block_number", "count")])
        for a, lo, hi, n in zip(*(g[c].to_pylist() for c in ("address", "block_number_min", "block_number_max",
                                                              "block_number_count")), strict=True):
            if a in comets:
                continue
            first[a] = min(first.get(a, lo), lo)
            last[a] = max(last.get(a, hi), hi)
            events[a] += n
            markets[a].add(market)

    for p in store.files(D1):
        t = pq.read_table(p, columns=["market", "owner", "block_number", "channel"])
        market = t["market"][0].as_py() if t.num_rows else ""
        add(pa.table({"address": t["owner"], "block_number": t["block_number"]}), market)
        for a in pc.unique(t.filter(pc.equal(t["channel"], "treasury_mint"))["owner"]).to_pylist():
            treasury[a].add(market)
    for p in store.files(R06):
        t = pq.read_table(p, columns=["market", "event", "block_number", "from_address", "to_address", "borrower"])
        if t.num_rows:
            add(_holders(t), t["market"][0].as_py())
    rows = [{"address": a, "first_block": first[a], "last_block": last[a], "events": events[a],
             "markets": sorted(markets[a]), "treasury_of": sorted(treasury.get(a, ()))} for a in sorted(first)]
    store.write(_table(rows, R15_UNIVERSE_SCHEMA), path, name="R15_universe",
                params={**expect, "addresses": len(rows), "from_ledger": len(store.files(D1)),
                        "from_comet_events": len(store.files(R06))}, inputs=inputs)
    log.info("wallet universe: %d addresses", len(rows))
    return {"step": "universe", "status": "built", "addresses": len(rows)}


def _table(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


# ---------------------------------------------------------------------------- code at each month's start

R15_PROBES_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("code_hash", pa.string()),
    pa.field("first_word", pa.string()),
])


def _months(store, hour_index) -> tuple[list[str], dict[str, tuple[int, int]], pa.Table]:
    """The months with a start to probe, and each address's span as (first month, month after the last), by index
    into that list."""
    u = store.read(store.partition(R15_UNIVERSE))
    if u.num_rows == 0:
        return [], {}, u
    first_m = [month_key(int(t)) for t in hour_index.hour_of(u["first_block"].to_numpy())]
    last_m = [month_key(int(t)) for t in hour_index.hour_of(u["last_block"].to_numpy())]
    lo, hi = min(first_m), max(last_m)
    months, m = [], lo
    end = month_key(to_unix(next_month_start(hi)))
    while m <= end:
        months.append(m)
        m = month_key(to_unix(next_month_start(m)))
    index = {m: i for i, m in enumerate(months)}
    spans = {a: (index[f], index[la] + 1) for a, f, la in zip(u["address"].to_pylist(), first_m, last_m, strict=True)}
    return months, spans, u


def _boundary(hour_index, unix: int) -> int:
    """B(T), or the last boundary of the index for a T beyond it (the month after the window's last)."""
    return hour_index.block_before(min(unix, hour_index.last_unix))


def build_month_probes(settings, client, store, hour_index, prober_factory, *, force: bool = False):
    months, spans, _u = _months(store, hour_index)
    if not months:
        return [{"step": "month probes", "status": "no wallets"}]
    starts = np.array([s for s, _e in spans.values()])
    ends = np.array([e for _s, e in spans.values()])
    addresses = np.array(list(spans))
    out, prober = [], None
    for k, month in enumerate(months):
        chosen = sorted(addresses[(starts <= k) & (ends >= k)].tolist())
        if not chosen:
            continue
        unix = to_unix(month_start(month))
        block = _boundary(hour_index, unix)
        path = store.partition(R15_PROBES, month=month)
        expect = {"block": block, "addresses_sha256": hashlib.sha256(",".join(chosen).encode()).hexdigest()}
        if not force and store.is_complete(path, expect):
            out.append({"step": "month probes", "month": month, "status": "skipped (complete)"})
            continue
        prober = prober or prober_factory()
        got = prober.probe([(block, chosen)])
        rows = [{"address": a, "block_number": block, "code_hash": (got.get((block, a)) or (None, None))[0],
                 "first_word": (got.get((block, a)) or (None, None))[1]} for a in chosen]
        failed = sum(1 for r in rows if r["code_hash"] is None)
        store.write(_table(rows, R15_PROBES_SCHEMA), path, name="R15_code_probes",
                    params={**expect, "month": month, "boundary_utc": from_unix(unix).isoformat(),
                            "addresses": len(rows), "failed": failed, "mode": prober.mode,
                            "rpc_host": client.host})
        log.info("code probes %s: %d addresses at block %d (%d failed)", month, len(rows), block, failed)
        out.append({"step": "month probes", "month": month, "status": "built", "addresses": len(rows),
                    "failed": failed})
    return out


# ---------------------------------------------------------------------------- changes inside a month

R15_CHANGES_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("last_old_block", pa.int64(), nullable=False),    # the last block read with the old code
    pa.field("first_new_block", pa.int64(), nullable=False),   # the first block read with the new code
    pa.field("old_hash", pa.string()),
    pa.field("old_word", pa.string()),
    pa.field("new_hash", pa.string()),
    pa.field("new_word", pa.string()),
    pa.field("precision", pa.string(), nullable=False),        # day, or event
    pa.field("events_that_day", pa.int32(), nullable=False),
])


def _event_blocks(store, month: str, addresses: set[str]) -> dict[str, list[int]]:
    """Each address's event blocks in the month (D1 and R06)."""
    from ch1runs.comet import R06
    from ch1runs.ledger import D1

    want = pa.array(sorted(addresses))
    out: dict[str, set] = defaultdict(set)
    for p in store.files(D1) + store.files(R06):
        if f"month={month}" not in str(p):
            continue
        if D1 in str(p).replace("\\", "/"):
            t = pq.read_table(p, columns=["owner", "block_number"])
            t = pa.table({"address": t["owner"], "block_number": t["block_number"]})
        else:
            t = _holders(pq.read_table(p, columns=["event", "block_number", "from_address", "to_address",
                                                   "borrower"]))
        t = t.filter(pc.is_in(t["address"], value_set=want))
        for a, b in zip(t["address"].to_pylist(), t["block_number"].to_pylist(), strict=True):
            out[a].add(b)
    return {a: sorted(v) for a, v in out.items()}


def _days(month: str) -> list[int]:
    """Unix times of the day starts strictly inside the month."""
    start, stop = month_start(month), next_month_start(month)
    out, day = [], start + dt.timedelta(days=1)
    while day < stop:
        out.append(to_unix(day))
        day += dt.timedelta(days=1)
    return out


def _kept_path(store, month: str):
    """Where a month's probe answers are kept while its changes are located (removed once the month is written)."""
    return store.file("source", "R15_probe_answers", f"month={month}.csv")


def locate_changes(settings, client, store, hour_index, prober_factory, *, force: bool = False):
    months, _spans, _u = _months(store, hour_index)
    out, prober = [], None
    universe_sha = store.manifest(store.partition(R15_UNIVERSE)).get("sha256")
    left = [m for k, m in enumerate(months[:-1]) if store.partition(R15_PROBES, month=m).is_file()
            and store.partition(R15_PROBES, month=months[k + 1]).is_file()
            and (force or not store.is_complete(store.partition(R15_CHANGES, month=m), {"no_code": NO_CODE}))]
    if left:
        log.info("code changes: %d months to locate (%s to %s)", len(left), left[0], left[-1])
    for k in range(len(months) - 1):
        month, nxt = months[k], months[k + 1]
        a_path, b_path = store.partition(R15_PROBES, month=month), store.partition(R15_PROBES, month=nxt)
        if not (a_path.is_file() and b_path.is_file()):
            continue
        path = store.partition(R15_CHANGES, month=month)
        earlier = {"probes": [store.manifest(a_path).get("sha256"), store.manifest(b_path).get("sha256")],
                   "universe": universe_sha}
        expect = {**earlier, "no_code": NO_CODE}
        if not force and store.is_complete(path, expect):
            out.append({"step": "changes", "month": month, "status": "skipped (complete)"})
            continue
        a, b = store.read(a_path), store.read(b_path)
        before = {r["address"]: (r["code_hash"], r["first_word"], r["block_number"]) for r in a.to_pylist()}
        after = {r["address"]: (r["code_hash"], r["first_word"], r["block_number"]) for r in b.to_pylist()}
        changed = sorted(x for x in before.keys() & after.keys()
                         if before[x][0] is not None and after[x][0] is not None
                         and code_key(*before[x][:2]) != code_key(*after[x][:2]))
        if not force and store.is_complete(path, earlier):
            out.append(_rebuild_changes(store, path, month, changed, expect, client))
            if month in left:
                left.remove(month)
            continue
        rows: list[dict[str, Any]] = []
        failed = calls = 0
        started = time.monotonic()
        if changed:
            prober = prober or prober_factory()
            failed_before, calls_before = prober.failed, prober.calls
            taken = prober.keep(_kept_path(store, month))
            if taken:
                log.info("code changes %s: %d answers kept from a run stopped part way are used again", month, taken)
            try:
                rows = _locate(prober, store, hour_index, month, changed, before, after)
            finally:
                prober.close()
            failed, calls = prober.failed - failed_before, prober.calls - calls_before
        store.write(_table(rows, R15_CHANGES_SCHEMA), path, name="R15_code_changes",
                    params={**expect, "month": month, "changed": len(changed), "changes": len(rows),
                            "failed": failed, "probe_calls": prober.calls if prober else 0, "rpc_host": client.host})
        _kept_path(store, month).unlink(missing_ok=True)
        if month in left:
            left.remove(month)
        log.info("code changes %s: %d changes of %d wallets (%d placed between events), %d calls in %.0f min; %d "
                 "months left", month, len(rows), len(changed), sum(r["precision"] == "event" for r in rows), calls,
                 (time.monotonic() - started) / 60, len(left))
        out.append({"step": "changes", "month": month, "status": "built", "changed": len(changed),
                    "changes": len(rows)})
    return out


def _rebuild_changes(store, path, month: str, changed: list[str], expect: dict, client) -> dict[str, Any]:
    """A month built before 0.6.6, rebuilt from its own rows with no call: the rows of the addresses whose code did
    change, less those from no code to no code. Each row was placed by its own search, so those kept stand as they
    are, and the table is what a build from scratch gives."""
    keep = set(changed)
    old = store.read(path).to_pylist()
    rows = [r for r in old if r["address"] in keep
            and code_key(r["old_hash"], r["old_word"]) != code_key(r["new_hash"], r["new_word"])]
    params = store.manifest(path).get("params", {})
    store.write(_table(rows, R15_CHANGES_SCHEMA), path, name="R15_code_changes",
                params={**expect, "month": month, "changed": len(changed), "changes": len(rows),
                        "failed": params.get("failed", 0), "probe_calls": params.get("probe_calls", 0),
                        "rebuilt_from_rows": len(old), "rpc_host": params.get("rpc_host", client.host)})
    log.info("code changes %s: %d of %d rows kept (the others were addresses coming into existence, not changes of "
             "code)", month, len(rows), len(old))
    return {"step": "changes", "month": month, "status": "rebuilt from its rows", "changed": len(changed),
            "changes": len(rows), "dropped": len(old) - len(rows)}


def _locate(prober, store, hour_index, month, changed, before, after) -> list[dict[str, Any]]:
    """Find each change to the day (all the month's day starts, read for every changed address), then, where
    the address had events that day, to the event."""
    grid = [before[changed[0]][2]] + [_boundary(hour_index, t) for t in _days(month)] + [after[changed[0]][2]]
    per_day = -(-len(changed) // prober.per_call)
    log.info("code changes %s: %d wallets changed; reading them at %d day starts (%d calls)", month, len(changed),
             len(grid) - 2, per_day * (len(grid) - 2))
    prober.begin(f"{month}, day starts")
    got = prober.probe([(blk, changed) for blk in grid[1:-1]])
    events = _event_blocks(store, month, set(changed))
    rows: list[dict[str, Any]] = []
    search: list[dict[str, Any]] = []
    for x in changed:
        states = [before[x][:2]] + [got.get((blk, x)) for blk in grid[1:-1]] + [after[x][:2]]
        # a failed read is taken as the previous state, so a change is placed at or after it
        for i in range(1, len(states)):
            if states[i] is None:
                states[i] = states[i - 1]
        for i in range(1, len(grid)):
            if code_key(*states[i]) == code_key(*states[i - 1]):
                continue
            lo, hi = grid[i - 1], grid[i]
            day = [e for e in events.get(x, []) if lo < e <= hi]
            row = {"address": x, "last_old_block": lo, "first_new_block": hi, "old_hash": states[i - 1][0],
                   "old_word": states[i - 1][1], "new_hash": states[i][0], "new_word": states[i][1],
                   "precision": "day", "events_that_day": len(day)}
            rows.append(row)
            if day:
                search.append({"row": row, "events": day, "lo": -1, "hi": len(day)})  # indexes into events
    # Binary search over each changed day's events: the first event read with the new code. All searches move a
    # step at a time, so each round is one JSON-RPC batch.
    steps = sum(max(1, (len(s["events"])).bit_length()) for s in search)
    log.info("code changes %s: placing %d changes between the events of their day (about %d calls, one a step)",
             month, len(search), steps)
    rounds = 0
    while True:
        jobs, pending = [], []
        for s in search:
            if s["hi"] - s["lo"] > 1:
                mid = (s["lo"] + s["hi"]) // 2
                pending.append((s, mid))
                jobs.append((s["events"][mid], [s["row"]["address"]]))
        if not jobs:
            break
        rounds += 1
        prober.begin(f"{month}, step {rounds} of the searches between events ({len(jobs)} wallets)")
        got = prober.probe(jobs)
        for s, mid in pending:
            state = got.get((s["events"][mid], s["row"]["address"]))
            new = (s["row"]["new_hash"], s["row"]["new_word"])
            if state is not None and code_key(*state) == code_key(*new):
                s["hi"] = mid
            else:
                s["lo"] = mid
    for s in search:
        row, ev = s["row"], s["events"]
        if s["lo"] >= 0:
            row["last_old_block"] = ev[s["lo"]]
        if s["hi"] < len(ev):
            row["first_new_block"] = ev[s["hi"]]
        row["precision"] = "event"
    return rows


# ---------------------------------------------------------------------------- what each contract is

_ASK = {"version": "VERSION()", "threshold": "getThreshold()", "master": "masterCopy()",
        "entry": "entryPoint()", "asset": "asset()", "total": "totalAssets()"}

R15_INTERFACES_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("code_hash", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("safe_version", pa.string()),
    pa.field("safe_threshold", pa.int64()),
    pa.field("master_copy", pa.string()),
    pa.field("entry_point", pa.string()),
    pa.field("vault_asset", pa.string()),
    pa.field("is_dsproxy", pa.bool_()),
    pa.field("dsa_id", pa.int64()),
    pa.field("answers_json", pa.string()),
])


def _address_answer(ok: bool, data: bytes) -> str | None:
    if not ok or len(data) != 32 or data[:12] != b"\0" * 12:
        return None
    a = "0x" + data[12:].hex()
    return a if a != ZERO else None


def _uint_answer(ok: bool, data: bytes) -> int | None:
    return int.from_bytes(data, "big") if ok and len(data) == 32 else None


def _string_answer(ok: bool, data: bytes) -> str | None:
    if not ok or len(data) < 64:
        return None
    try:
        (text,) = abi_decode(["string"], data)
    except Exception:
        return None
    return " ".join(str(text).split())[:40] or None


def interface_answers(answers: dict[str, tuple[bool, bytes]]) -> dict[str, Any]:
    """The decoded answers of one contract."""
    version = _string_answer(*answers.get("version", (False, b"")))
    total = _uint_answer(*answers.get("total", (False, b"")))
    dsa = _uint_answer(*answers.get("dsa", (False, b"")))
    proxy = _uint_answer(*answers.get("dsproxy", (False, b"")))
    return {"safe_version": version if version in SAFE_VERSIONS else None,
            "safe_threshold": _uint_answer(*answers.get("threshold", (False, b""))),
            "master_copy": _address_answer(*answers.get("master", (False, b""))),
            "entry_point": _address_answer(*answers.get("entry", (False, b""))),
            "vault_asset": _address_answer(*answers.get("asset", (False, b""))) if total is not None else None,
            "is_dsproxy": bool(proxy) if proxy is not None else None,
            "dsa_id": dsa or None}


def _contract_rows(t: pa.Table) -> pa.Table:
    """Rows of a probe table whose code is a contract's (not none, not a designator)."""
    ok = pc.is_valid(t["code_hash"])
    has = pc.invert(pc.is_in(t["code_hash"], value_set=pa.array([ZERO32, EMPTY_HASH])))
    contract = pc.invert(pc.starts_with(t["first_word"], DESIGNATOR))
    return t.filter(pc.and_(ok, pc.and_(has, contract)))


def _contract_intervals(store) -> dict[tuple[str, str], int]:
    """(address, code hash) of every stretch of contract code -> the last block it was read at."""
    seen: dict[tuple[str, str], int] = {}
    for p in store.files(R15_PROBES):
        t = _contract_rows(pq.read_table(p, columns=["address", "block_number", "code_hash", "first_word"]))
        for a, b, h in zip(*(t[c].to_pylist() for c in ("address", "block_number", "code_hash")), strict=True):
            seen[(a, h)] = max(seen.get((a, h), b), b)
    for p in store.files(R15_CHANGES):
        for r in pq.read_table(p).to_pylist():
            if r["new_hash"] is not None and code_state(r["new_hash"], r["new_word"]) == "contract":
                key = (r["address"], r["new_hash"])
                seen[key] = max(seen.get(key, r["first_new_block"]), r["first_new_block"])
    return seen


def probe_interfaces(settings, client, store, *, force: bool = False) -> dict[str, Any]:
    cfg = settings.labels
    wanted = _contract_intervals(store)
    path = store.partition(R15_INTERFACES)
    digest = hashlib.sha256(json.dumps(sorted([a, h, b] for (a, h), b in wanted.items())).encode()).hexdigest()
    expect = {"intervals_sha256": digest, "registries": [cfg.dsproxy_factory, cfg.instadapp_list]}
    if not force and store.is_complete(path, expect):
        return {"step": "interfaces", "status": "skipped (complete)"}
    old = {}
    if path.is_file() and not force:  # answers already read for the same code at the same block are kept
        old = {(r["address"], r["code_hash"], r["block_number"]): r for r in store.read(path).to_pylist()}
    jobs: dict[int, list[Call]] = defaultdict(list)
    rows = []
    for (a, h), b in sorted(wanted.items()):
        if (a, h, b) in old:
            rows.append(old[(a, h, b)])
            continue
        for key, sig in _ASK.items():
            jobs[b].append(Call(a, encode_call(sig), key=(a, h, key)))
        if cfg.dsproxy_factory:
            jobs[b].append(Call(cfg.dsproxy_factory, encode_call("isProxy(address)", a), key=(a, h, "dsproxy")))
        if cfg.instadapp_list:
            jobs[b].append(Call(cfg.instadapp_list, encode_call("accountID(address)", a), key=(a, h, "dsa")))
    blocks = sorted(jobs)
    results = run_multicalls(client, settings.rpc.multicall.address, [(b, jobs[b]) for b in blocks],
                             settings.rpc.multicall.max_calls_per_multicall) if blocks else []
    answers: dict[tuple[str, str, int], dict[str, tuple[bool, bytes]]] = defaultdict(dict)
    for b, res in zip(blocks, results, strict=True):
        for r in res:
            a, h, key = r.key
            answers[(a, h, b)][key] = (r.success, r.data)
    for (a, h, b), ans in sorted(answers.items()):
        rows.append({"address": a, "code_hash": h, "block_number": b, **interface_answers(ans),
                     "answers_json": json.dumps({k: [ok, "0x" + d.hex()] for k, (ok, d) in sorted(ans.items())})})
    rows.sort(key=lambda r: (r["address"], r["block_number"]))
    store.write(_table(rows, R15_INTERFACES_SCHEMA), path, name="R15_interface_probes",
                params={**expect, "contracts": len(rows), "read": len(answers), "kept": len(rows) - len(answers),
                        "rpc_host": client.host})
    return {"step": "interfaces", "status": "built", "contracts": len(rows), "read": len(answers)}


# ---------------------------------------------------------------------------- the sample check

R15_CHECK_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("code_hash", pa.string()),
    pa.field("first_word", pa.string()),
    pa.field("get_code_hash", pa.string()),
    pa.field("get_code_word", pa.string()),
    pa.field("agrees", pa.bool_(), nullable=False),
])


def check_probes(settings, client, store, *, force: bool = False) -> dict[str, Any]:
    """Probes compared with eth_getCode: the month-start probes with the smallest SHA-256 of address and block, half
    with code and half without, and the first block with new code of up to two changes a month."""
    def rank(r, block="block_number"):
        return hashlib.sha256(f"{r['address']}|{r[block]}".encode()).hexdigest()

    best: dict[bool, list[tuple[str, dict]]] = {True: [], False: []}  # with code, without: the smallest ranks
    for p in store.files(R15_PROBES):
        c = pq.read_table(p).to_pydict()
        for i in range(len(c["address"])):
            if c["code_hash"][i] is None:
                continue
            r = {k: c[k][i] for k in c}
            key = code_state(r["code_hash"], r["first_word"]) != "none"
            best[key].append((rank(r), r))
        for key in best:
            best[key] = sorted(best[key], key=lambda x: x[0])[:SAMPLE]
    if not best[True] and not best[False]:
        return {"step": "check", "status": "no probes"}
    with_code = [r for _k, r in best[True]]
    sample = with_code[:SAMPLE // 2] + [r for _k, r in best[False]][:SAMPLE - min(len(with_code), SAMPLE // 2)]
    for p in store.files(R15_CHANGES):
        for r in sorted(pq.read_table(p).to_pylist(), key=lambda r: rank(r, "first_new_block"))[:2]:
            sample.append({"address": r["address"], "block_number": r["first_new_block"], "code_hash": r["new_hash"],
                           "first_word": r["new_word"]})
    path = store.partition(R15_CHECK)
    expect = {"sample_sha256": hashlib.sha256(json.dumps(sorted([s["address"], s["block_number"], s["code_hash"],
                                                                 s["first_word"]] for s in sample)).encode())
              .hexdigest()}
    if not force and store.is_complete(path, expect):
        return {"step": "check", "status": "skipped (complete)"}
    out = []
    for s in sample:
        code = client.get_code(s["address"], s["block_number"])
        h, w = _from_get_code(code)
        out.append({**s, "get_code_hash": h, "get_code_word": w,
                    "agrees": agrees((s["code_hash"], s["first_word"]), code)})
    store.write(_table(out, R15_CHECK_SCHEMA), path, name="R15_probe_check",
                params={**expect, "compared": len(out), "disagree": sum(not r["agrees"] for r in out),
                        "rpc_host": client.host})
    return {"step": "check", "status": "built", "compared": len(out), "disagree": sum(not r["agrees"] for r in out)}


# ---------------------------------------------------------------------------- the labels

R15_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("interval", pa.int32(), nullable=False),
    pa.field("valid_from_block", pa.int64()),        # null: held from before the first read
    pa.field("observed_from_block", pa.int64(), nullable=False),
    pa.field("valid_to_block", pa.int64(), nullable=False),
    pa.field("still_valid", pa.bool_(), nullable=False),
    pa.field("valid_from_utc", _TS),
    pa.field("valid_to_utc", _TS),
    pa.field("from_precision", pa.string(), nullable=False),
    pa.field("is_contract", pa.bool_(), nullable=False),
    pa.field("type", pa.string(), nullable=False),
    pa.field("detail", pa.string()),
    pa.field("code_hash", pa.string()),
    pa.field("delegate", pa.string()),
    pa.field("implementation", pa.string()),
    pa.field("source", pa.string(), nullable=False),
    pa.field("confidence", pa.string(), nullable=False),
])


def _configured(settings) -> dict[str, tuple[str, str, str]]:
    """Addresses whose type the configuration gives: {address: (type, detail, source)}."""
    out: dict[str, tuple[str, str, str]] = {}
    if settings.sky is not None:
        d3m = {i.urn for i in settings.sky.ilks if i.kind == "d3m"}
        for urn in sorted(d3m):
            name = next(i.ilk for i in settings.sky.ilks if i.urn == urn)
            out[urn] = ("d3m", f"Sky's D3M pool for {name}", "config/markets.yaml sky.ilks (Sky's chainlog)")
        for label, a in settings.sky.holders.items():
            if a not in d3m:
                out[a] = ("liquidity_layer", f"Spark Liquidity Layer ({label})",
                          "config/markets.yaml sky.holders (spark-address-registry)")
    return out


def _code_label(cfg, state: str, h: str | None, w: str | None, ans: dict[str, Any] | None):
    """(type, detail, delegate, implementation, source, confidence) from the code and the contract's answers."""
    if state == "none":
        return "plain", None, None, None, "no code at the address", "documented"
    if state == "designator":
        delegate = "0x" + w[8:48]
        return ("eip7702_delegated", f"delegates to {delegate}", delegate, None,
                "EIP-7702 delegation designator in the code", "documented")
    impl = "0x" + w[22:62] if w and w.startswith(EIP1167) else None
    ans = ans or {}
    if ans.get("safe_version") and ans.get("safe_threshold"):
        master = ans.get("master_copy")
        if master and master in cfg.safe_singletons:
            return ("safe", f"Safe {cfg.safe_singletons[master]} (singleton {master})", None, impl,
                    "masterCopy() is a Safe singleton (safe-deployments)", "documented")
        return ("safe", f"Safe {ans['safe_version']}" + (f" (singleton {master})" if master else ""), None, impl,
                "VERSION() and getThreshold() answer as a Safe's", "inferred")
    if ans.get("is_dsproxy"):
        return "proxy_wallet", "DSProxy", None, impl, "Maker's DSProxyFactory: isProxy", "documented"
    if ans.get("dsa_id"):
        return ("proxy_wallet", f"Instadapp DSA {ans['dsa_id']}", None, impl, "Instadapp's InstaList: accountID",
                "documented")
    entry = ans.get("entry_point")
    if entry and entry in cfg.entry_points:
        return ("erc4337_account", f"ERC-4337 account (EntryPoint v{cfg.entry_points[entry]})", None, impl,
                "entryPoint() is an EntryPoint (viem)", "documented")
    if ans.get("vault_asset"):
        return ("vault", f"ERC-4626 vault of {ans['vault_asset']}", None, impl,
                "asset() and totalAssets() answer as ERC-4626's", "inferred")
    return ("contract", f"minimal proxy of {impl}" if impl else None, None, impl,
            "contract code of no kind named here", "documented")


OWNER_TYPES = {"exchange", "treasury", "d3m", "liquidity_layer"}  # who owns an address, whatever its code
CONTRACT_KINDS = {"contract", "vault", "proxy_wallet", "safe", "erc4337_account"}  # kinds of contract code


def build_labels(settings, store, hour_index, *, force: bool = False) -> dict[str, Any]:
    cfg = settings.labels
    universe = store.read(store.partition(R15_UNIVERSE)).to_pylist()
    inputs = [store.partition(R15_UNIVERSE), store.partition(R15_INTERFACES), *store.files(R15_PROBES),
              *store.files(R15_CHANGES)]
    inputs = [p for p in inputs if p.is_file()]
    path = store.partition(R15)
    configured = _configured(settings)
    expect = {"inputs_sha256": _sha(inputs, store),
              "config": [[m.address, m.type, m.detail, m.source] for m in cfg.manual]
              + [[a, *v] for a, v in sorted(configured.items())]}
    if not force and store.is_complete(path, expect):
        return {"step": "labels", "status": "skipped (complete)"}
    first_read: dict[str, tuple[int, str, str]] = {}  # the first successful read of each address, and its last
    last_read: dict[str, int] = {}
    for p in store.files(R15_PROBES):  # months in order
        t = pq.read_table(p, columns=["address", "block_number", "code_hash", "first_word"])
        t = t.filter(pc.is_valid(t["code_hash"]))
        for a, b, h, w in zip(*(t[c].to_pylist() for c in ("address", "block_number", "code_hash", "first_word")),
                              strict=True):
            if a not in first_read or b < first_read[a][0]:
                first_read[a] = (b, h, w)
            last_read[a] = max(last_read.get(a, b), b)
    changes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in store.files(R15_CHANGES):
        for r in pq.read_table(p).to_pylist():
            changes[r["address"]].append(r)
    answers = {}
    if store.partition(R15_INTERFACES).is_file():
        answers = {(r["address"], r["code_hash"]): r for r in store.read(store.partition(R15_INTERFACES)).to_pylist()}
    manual = {m.address: m for m in cfg.manual}
    rows = []
    blocks = set()
    for u in universe:
        a = u["address"]
        if a not in first_read:
            continue
        b0, h0, w0 = first_read[a]
        # stretches of unchanged code: the first read, then each located change in block order
        stretches = [{"from": None, "observed": b0, "hash": h0, "word": w0, "precision": "first_read"}]
        for c in sorted(changes.get(a, []), key=lambda r: r["first_new_block"]):
            stretches[-1]["to"] = c["last_old_block"]
            stretches.append({"from": c["last_old_block"] + 1, "observed": c["first_new_block"], "hash": c["new_hash"],
                              "word": c["new_word"], "precision": c["precision"]})
        stretches[-1]["to"], stretches[-1]["open"] = last_read[a], True
        for i, s in enumerate(stretches):
            state = code_state(s["hash"], s["word"])
            kind, detail, delegate, impl, source, confidence = _code_label(cfg, state, s["hash"], s["word"],
                                                                           answers.get((a, s["hash"])))
            if a in manual:
                # A hand label names the owner. It sets the type for every stretch when the type is an owner's kind
                # (an exchange's or a treasury's wallet, whatever its code), and for a stretch of contract code when
                # it is a kind of contract; it never overrides what the code says of a stretch without code or with
                # an EIP-7702 delegation. Its detail comes first, the code's own after it.
                m = manual[a]
                if m.type in OWNER_TYPES or (state == "contract" and m.type in CONTRACT_KINDS):
                    kind = m.type
                detail = "; ".join(x for x in (m.detail, detail) if x)
                source, confidence = m.source, "manual"
            elif a in configured:
                kind, extra, source = configured[a]
                detail, confidence = extra + (f"; {detail}" if detail else ""), "documented"
            elif u["treasury_of"]:
                kind = "treasury"
                detail = f"receives the treasury mints of {', '.join(u['treasury_of'])}" + (f"; {detail}" if detail
                                                                                            else "")
                source, confidence = "MintedToTreasury recipient (D1, channel treasury_mint)", "documented"
            rows.append({"address": a, "interval": i, "valid_from_block": s["from"],
                         "observed_from_block": s["observed"], "valid_to_block": s["to"],
                         "still_valid": bool(s.get("open")), "from_precision": s["precision"],
                         "is_contract": state == "contract", "type": kind,
                         "detail": detail, "code_hash": s["hash"], "delegate": delegate, "implementation": impl,
                         "source": source, "confidence": confidence})
            blocks.update(x for x in (s["from"], s["to"]) if x is not None)
    times = _block_times(hour_index, sorted(blocks))
    for r in rows:
        r["valid_from_utc"] = times.get(r["valid_from_block"])
        r["valid_to_utc"] = times.get(r["valid_to_block"])
    store.write(_table(rows, R15_SCHEMA), path, name="R15_wallet_labels",
                params={**expect, "addresses": len({r["address"] for r in rows}), "rows": len(rows),
                        "types": dict(Counter(r["type"] for r in rows))}, inputs=inputs)
    return {"step": "labels", "status": "built", "rows": len(rows)}


def _block_times(hour_index, blocks: list[int]) -> dict[int, dt.datetime]:
    """The start of each block's hour (R01): enough to place a label in time without reading block headers."""
    if not blocks:
        return {}
    hours = hour_index.hour_of(np.array(blocks, dtype=np.int64))
    return {b: from_unix(int(h)) for b, h in zip(blocks, hours, strict=True)}


# ---------------------------------------------------------------------------- the command

def build_wallet_labels(settings, client, store, hour_index, *, force: bool = False) -> list[dict[str, Any]]:
    if settings.labels is None:
        raise SystemExit("config/labels.yaml is missing")
    out = [build_universe(settings, store, force=force)]
    state: dict[str, Prober] = {}

    def prober() -> Prober:
        if "p" not in state:
            block = hour_index.block_before(hour_index.last_unix)
            mode = choose_mode(settings, client, block)
            per = settings.labels.per_call if mode == "create" else settings.labels.per_call_override
            log.info("code probe: %s mode, %d addresses a call", mode, per)
            state["p"] = Prober(client, mode, per)
        return state["p"]

    out += build_month_probes(settings, client, store, hour_index, prober, force=force)
    out += locate_changes(settings, client, store, hour_index, prober, force=force)
    out.append(probe_interfaces(settings, client, store, force=force))
    out.append(check_probes(settings, client, store, force=force))
    out.append(build_labels(settings, store, hour_index, force=force))
    return out


def label_at(labels: pa.Table, address: str, block: int) -> dict[str, Any] | None:
    """The label of `address` at `block` (a helper for checks and analysis)."""
    t = labels.filter(pc.equal(labels["address"], address))
    for r in sorted(t.to_pylist(), key=lambda r: r["interval"]):
        if (r["valid_from_block"] is None or r["valid_from_block"] <= block) and block <= r["valid_to_block"]:
            return r
    rows = t.to_pylist()
    return max(rows, key=lambda r: r["interval"]) if rows and block > max(r["valid_to_block"] for r in rows) else None


__all__ = ["PROBE_CREATE", "PROBE_RUNTIME", "R15", "R15_CHANGES", "R15_CHECK", "R15_INTERFACES", "R15_PROBES",
           "R15_UNIVERSE", "Prober", "build_wallet_labels", "code_state", "decode_probe", "interface_answers",
           "label_at", "probe_request"]
