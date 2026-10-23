"""Chunk 6: governance actions (R18): every proposal, payload and executive spell of the study's protocols, with
its times, and who stood behind every change to a lending market's configuration.

Read on-chain, with topic filters, over the whole hour index (contracts in config/governance.yaml):

* Aave: Governance v2 (proposals to January 2024); Governance v3's core (proposals, and the payloads they send
  to each chain) and Ethereum's payloads controller (payloads created, queued, executed);
* Compound: GovernorBravo, and the Compound Governor that replaced it in February 2025 (same events);
* Sky: the pause (MCD_PAUSE), whose anonymous LogNote records each executive spell's scheduling (`plot`, with its
  earliest time) and casting (`exec`); Spark's StarGuard (from late 2025), through which Sky's spells release
  Spark's payloads.

Tables:

* source/governance_logs/contract=<key>/: those logs, as returned;
* R18_governance_events: one row per event, with its block time;
* R18_proposals: one row per proposal, payload or spell: created, queued (or scheduled), earliest execution,
  executed, cancelled; its title (Aave's from IPFS, Compound's from its description, a spell's from its
  `description()`); the transaction that executed it, and the markets and reserves whose configuration changed in
  it;
* R18_config_actions: one row per transaction that changed a lending market's configuration (R04, R06's
  configuration table, Compound's pauses), with the caller type: `vote` when the transaction executes a
  governance decision (a proposal, payload or spell executed in it), otherwise from its target or sender (R13)
  and the actors of config/governance.yaml: `steward`, `risk_oracle`, `guardian`, `automation`, `deployer`; else
  `unknown`;
* R18_incidents: the hand-coded incidents of config/incidents.yaml, with their first on-chain transaction read
  from the endpoint.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import re
import threading
import time
from collections import Counter, defaultdict
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ch1runs import __version__
from ch1runs.abi import DecodeError, EventRegistry, decode_log, decode_return, encode_call, selector
from ch1runs.logs import LogFetcher, normalise_topics
from ch1runs.rpc import ExecutionReverted, RpcError
from ch1runs.util import iso

log = logging.getLogger("ch1runs.governance")

SOURCE = "source/governance_logs"
TITLES = ("source", "governance_titles.parquet")
R18_EVENTS = "raw/R18_governance_events"
R18_PROPOSALS = "raw/R18_proposals"
R18_ACTIONS = "raw/R18_config_actions"
R18_INCIDENTS = "raw/R18_incidents"
BATCHES = ("source", "governance_batches.parquet")

# Declarations as written in each protocol's interface (sources in config/governance.yaml).
AAVE_V2 = [
    "ProposalCreated(uint256 id, address indexed creator, IExecutorWithTimelock indexed executor, address[] targets, uint256[] values, string[] signatures, bytes[] calldatas, bool[] withDelegatecalls, uint256 startBlock, uint256 endBlock, address strategy, bytes32 ipfsHash)",  # noqa: E501
    "ProposalCanceled(uint256 id)",
    "ProposalQueued(uint256 id, uint256 executionTime, address indexed initiatorQueueing)",
    "ProposalExecuted(uint256 id, address indexed initiatorExecution)",
]
AAVE_V3_CORE = [
    "ProposalCreated(uint256 indexed proposalId, address indexed creator, PayloadsControllerUtils.AccessControl indexed accessLevel, bytes32 ipfsHash)",  # noqa: E501
    "VotingActivated(uint256 indexed proposalId, bytes32 indexed snapshotBlockHash, uint24 votingDuration)",
    "ProposalQueued(uint256 indexed proposalId, uint128 votesFor, uint128 votesAgainst)",
    "ProposalExecuted(uint256 indexed proposalId)",
    "ProposalCanceled(uint256 indexed proposalId)",
    "ProposalFailed(uint256 indexed proposalId, uint128 votesFor, uint128 votesAgainst)",
    "PayloadSent(uint256 indexed proposalId, uint40 payloadId, address indexed payloadsController, uint256 indexed chainId, uint256 payloadNumberOnProposal, uint256 numberOfPayloadsOnProposal)",  # noqa: E501
]
AAVE_V3_PAYLOADS = [
    "PayloadCreated(uint40 indexed payloadId, address indexed creator, ExecutionAction[] actions, PayloadsControllerUtils.AccessControl indexed maximumAccessLevelRequired)",  # noqa: E501
    "PayloadQueued(uint40 payloadId)",
    "PayloadExecuted(uint40 payloadId)",
    "PayloadCancelled(uint40 payloadId)",
]
COMPOUND = [
    "ProposalCreated(uint id, address proposer, address[] targets, uint[] values, string[] signatures, bytes[] calldatas, uint startBlock, uint endBlock, string description)",  # noqa: E501
    "ProposalQueued(uint id, uint eta)",
    "ProposalExecuted(uint id)",
    "ProposalCanceled(uint id)",
]
STARGUARD = [
    "Plot(address indexed addr, bytes32 tag, uint256 deadline)",
    "Drop(address indexed addr)",
    "Exec(address indexed addr)",
]
ROLES = {"aave_v2_governance": AAVE_V2, "aave_v3_governance": AAVE_V3_CORE,
         "aave_v3_payloads_controller": AAVE_V3_PAYLOADS, "compound_governor_bravo": COMPOUND,
         "compound_governor": COMPOUND, "spark_starguard": STARGUARD}
EVENTS = EventRegistry(ROLES)
PROTOCOL = {"aave_v2_governance": "aave", "aave_v3_governance": "aave", "aave_v3_payloads_controller": "aave",
            "compound_governor_bravo": "compound", "compound_governor": "compound", "sky_pause": "sky",
            "spark_starguard": "spark"}
# The pause's DSNote: LogNote(bytes4 indexed sig, address indexed guy, bytes32 indexed foo, bytes32 indexed bar,
# uint256 wad, bytes fax) anonymous, emitted after the call; topic0 is the function's selector, left-aligned.
PAUSE_CALLS = {"plot": "plot(address,bytes32,bytes,uint256)", "exec": "exec(address,bytes32,bytes,uint256)",
               "drop": "drop(address,bytes32,bytes,uint256)"}
PAUSE_TOPICS = {"0x" + selector(sig).hex() + "00" * 28: name for name, sig in PAUSE_CALLS.items()}
# The events that execute a decision: a configuration change in the same transaction is a vote.
EXECUTIONS = {("aave_v2_governance", "ProposalExecuted"), ("aave_v3_payloads_controller", "PayloadExecuted"),
              ("compound_governor_bravo", "ProposalExecuted"), ("compound_governor", "ProposalExecuted"),
              ("sky_pause", "exec"), ("spark_starguard", "Exec")}
RATE_EVENTS = {"RateDataUpdate", "ReserveInterestRateStrategyChanged", "ReserveInterestRateDataChanged"}
LAUNCH_DAYS = 7  # a market's own admin contracts called directly within this many days of its first change: set-up
IPFS_GIVE_UP = 25  # IPFS documents failed in a row (every gateway tried) after which the rest wait for the next run
IPFS_TIMEOUT = 30.0  # seconds a gateway has to start answering (one that must fetch a text from the network is slow)
IPFS_WORKERS = 6  # IPFS documents read at a time
IPFS_PER_SECOND = 2.0  # requests a second to a gateway at first; halved at each 429
IPFS_MIN_PER_SECOND = 1 / 30  # and never slower than this
IPFS_DEFAULT_REST = 30  # seconds to rest a gateway whose 429 does not say how long
IPFS_MAX_REST = 900  # a gateway that asks for a longer rest is left out of the run
IPFS_TRIES = 6  # times a document is asked of a gateway that answers 429, each after its rest
IPFS_CONNECT_FAILS = 5  # failed connections in a row after which a gateway is left out of the run
IPFS_BUSY = 5.0  # seconds: a gateway whose next request is further off than this is asked after the others
IPFS_LOCAL = {"127.0.0.1", "localhost", "::1"}  # an IPFS node of one's own: no shared service to spare
IPFS_LOCAL_PER_SECOND = 20.0
IPFS_LOCAL_TIMEOUT = 120.0  # a node fetching a text from the network for the first time can take a while
IPFS_BLOCK = 262_144  # bytes in one block of a file added with IPFS's defaults
IPFS_MAX_BYTES = 4_000_000  # more than any proposal's text
SAVE_EVERY = 50  # titles read between saves (and progress lines)
PROGRESS_SECONDS = 30.0  # and a progress line at least this often

_TS = pa.timestamp("s", tz="UTC")


def topics_for(key: str) -> list[list[str]]:
    if key == "sky_pause":
        return [sorted(PAUSE_TOPICS)]
    return [sorted(s.topic0 for s in EVENTS.specs(key))]


def _json(values: dict[str, Any]) -> str:
    def conv(v):
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, int):
            return str(v)
        if isinstance(v, (list, tuple)):
            return [conv(x) for x in v]
        return v
    return json.dumps({k: conv(v) for k, v in values.items()}, sort_keys=True)


def _table(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


def _settings(settings):
    if settings.governance is None or not settings.governance.contracts:
        raise SystemExit("config/governance.yaml is missing or names no governance contract")
    return settings.governance


# ---------------------------------------------------------------------------- logs

def fetch_governance_logs(settings, client, store, hour_index, *, force: bool = False) -> list[dict[str, Any]]:
    """Each governance contract's logs over the whole hour index, one file a contract."""
    cfg = _settings(settings)
    lo, hi = hour_index.block_range(hour_index.first_unix, hour_index.last_unix)
    out = []
    for key, address in sorted(cfg.contracts.items()):
        if key not in PROTOCOL:
            raise SystemExit(f"config/governance.yaml: unknown governance contract {key!r}")
        topics = topics_for(key)
        path = store.partition(SOURCE, contract=key)
        expect = {"from_block": lo, "to_block": hi, "address": address, "topics": normalise_topics(topics)}
        if not force and store.is_complete(path, expect):
            out.append({"step": "logs", "contract": key, "status": "skipped (complete)"})
            continue
        fetcher = LogFetcher(client, settings.rpc.logs, label=f"governance {key}")
        table = fetcher.fetch_table([address], lo, hi, topics)
        store.write(table, path, name="source_governance_logs",
                    params={**expect, "contract": key, "requests": fetcher.requests, "rpc_host": client.host})
        log.info("governance logs %s: %d logs in blocks %d..%d (%d requests)", key, table.num_rows, lo, hi,
                 fetcher.requests)
        out.append({"step": "logs", "contract": key, "status": "built", "logs": table.num_rows})
    return out


# ---------------------------------------------------------------------------- events

R18_EVENTS_SCHEMA = pa.schema([
    pa.field("protocol", pa.string(), nullable=False),
    pa.field("contract_key", pa.string(), nullable=False),
    pa.field("contract", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_time_utc", _TS),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("event", pa.string(), nullable=False),
    pa.field("item_kind", pa.string(), nullable=False),
    pa.field("item_id", pa.string(), nullable=False),
    pa.field("creator", pa.string()),
    pa.field("ipfs_hash", pa.string()),
    pa.field("eta_utc", _TS),
    pa.field("deadline_utc", _TS),
    pa.field("chain_id", pa.int64()),
    pa.field("payload_id", pa.string()),
    pa.field("payloads_controller", pa.string()),
    pa.field("spell_action", pa.string()),
    pa.field("title", pa.string()),
    pa.field("args_json", pa.string()),
])


def _note_call(data: bytes) -> bytes:
    """The call data in a LogNote's data (wad, fax), found by its offset and length."""
    if len(data) < 96:
        raise DecodeError(f"LogNote data has {len(data)} bytes")
    offset = int.from_bytes(data[32:64], "big")
    if offset + 32 > len(data):
        raise DecodeError("LogNote's call data lies outside its data")
    length = int.from_bytes(data[offset:offset + 32], "big")
    if offset + 32 + length > len(data):
        raise DecodeError("LogNote's call data is cut short")
    return data[offset + 32:offset + 32 + length]


def _pause_row(base: dict[str, Any], name: str, topics: list[str | None], data: str) -> dict[str, Any]:
    """A pause LogNote: the spell is the caller (`guy`), the action its first argument (`foo`); the call data
    (`fax`) gives the plan's earliest execution time (eta).

    The call is plot, exec or drop(address usr, bytes32 tag, bytes fax, uint eta), whose usr, tag and eta are fixed
    words at the head, so they are read there. The call data is the spell's own, and some spells (36 of 236 from
    August 2022 on, all cast by December 2022) sent theirs with dirty padding after the inner `fax`, which a strict
    ABI decoder refuses."""
    spell, action = "0x" + topics[1][-40:], "0x" + topics[2][-40:]
    body = _note_call(bytes.fromhex(data[2:]))[4:]
    if len(body) < 128:
        raise DecodeError(f"pause {name}: call data has {len(body) + 4} bytes, too few for its head")
    usr, tag, eta = "0x" + body[12:32].hex(), body[32:64], int.from_bytes(body[96:128], "big")
    if usr != action:
        raise DecodeError(f"pause {name}: the call's usr {usr} is not the note's {action}")
    return {**base, "event": name, "item_kind": "spell", "item_id": spell, "spell_action": action, "eta_utc": eta,
            "args_json": _json({"spell": spell, "action": action, "tag": "0x" + tag.hex(), "eta": eta})}


def _event_row(base: dict[str, Any], key: str, name: str, v: dict[str, Any]) -> dict[str, Any]:
    row = {**base, "event": name, "args_json": _json(v)}
    if key == "spark_starguard":
        row.update(item_kind="star_payload", item_id=v["addr"],
                   deadline_utc=int(v["deadline"]) if "deadline" in v else None)
        return row
    if key == "aave_v3_payloads_controller":
        row.update(item_kind="payload", item_id=str(v["payloadId"]), creator=v.get("creator"))
        return row
    row.update(item_kind="proposal", item_id=str(v.get("id", v.get("proposalId"))),
               creator=v.get("creator") or v.get("proposer"))
    if name == "ProposalCreated":
        if "ipfsHash" in v:
            row["ipfs_hash"] = v["ipfsHash"]
        if "description" in v:
            row["title"] = description_title(v["description"])
    if name == "ProposalQueued" and ("executionTime" in v or "eta" in v):
        row["eta_utc"] = int(v.get("executionTime", v.get("eta")))
    if name == "PayloadSent":
        row.update(chain_id=int(v["chainId"]), payload_id=str(v["payloadId"]),
                   payloads_controller=v["payloadsController"])
    return row


def description_title(text: str | None) -> str | None:
    """A Compound proposal's title: the first line of its description that has text, without Markdown's #."""
    for line in (text or "").splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:300]
    return None


def decode_governance(settings, client, store, *, force: bool = False) -> dict[str, Any]:
    """R18_governance_events from the stored logs, with block times read from the endpoint."""
    cfg = _settings(settings)
    paths = {key: store.partition(SOURCE, contract=key) for key in sorted(cfg.contracts)}
    missing = [k for k, p in paths.items() if not store.is_complete(p)]
    if missing:
        raise SystemExit(f"governance logs missing for {missing[0]}: run `ch1runs governance`")
    out = store.partition(R18_EVENTS)
    expect = {"sources": {k: store.manifest(p).get("sha256") for k, p in paths.items()}}
    if not force and store.is_complete(out, expect):
        return {"step": "events", "status": "skipped (complete)"}
    rows, unknown, errors = [], Counter(), Counter()
    for key, path in paths.items():
        c = store.read(path).to_pydict()
        for i in range(len(c["block_number"])):
            topics = [c["topic0"][i], c["topic1"][i], c["topic2"][i], c["topic3"][i]]
            base = {"protocol": PROTOCOL[key], "contract_key": key, "contract": c["address"][i],
                    "block_number": c["block_number"][i], "transaction_hash": c["transaction_hash"][i],
                    "transaction_index": c["transaction_index"][i], "log_index": c["log_index"][i]}
            try:
                if key == "sky_pause":
                    name = PAUSE_TOPICS.get(topics[0])
                    if name is None or any(t is None for t in topics):
                        unknown[(key, topics[0])] += 1
                        continue
                    rows.append(_pause_row(base, name, topics, c["data"][i]))
                    continue
                spec = EVENTS.lookup(key, topics[0], sum(t is not None for t in topics))
                if spec is None:
                    unknown[(key, topics[0])] += 1
                    continue
                rows.append(_event_row(base, key, spec.name, decode_log(spec, topics, c["data"][i])))
            except (DecodeError, ValueError, OverflowError):
                errors[key] += 1
    times = client.block_timestamps(sorted({r["block_number"] for r in rows})) if rows else {}
    for r in rows:
        r["block_time_utc"] = times[r["block_number"]]
    rows.sort(key=lambda r: (r["block_number"], r["log_index"]))
    params = {**expect, "unknown_logs": sum(unknown.values()), "decode_errors": sum(errors.values()),
              "events": dict(Counter(f"{r['contract_key']} {r['event']}" for r in rows))}
    store.write(_table(rows, R18_EVENTS_SCHEMA), out, name="R18_governance_events", params=params,
                inputs=list(paths.values()))
    log.info("governance events: %d (%d unknown, %d decode errors)", len(rows), sum(unknown.values()),
             sum(errors.values()))
    return {"step": "events", "status": "built", "events": len(rows), "unknown": sum(unknown.values()),
            "errors": sum(errors.values())}


# ---------------------------------------------------------------------------- titles

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _base58(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + out


def ipfs_cid(digest: str) -> str:
    """The IPFS CIDv0 of a SHA-256 digest (bytes32, as Aave's governance stores it): base58 of 0x1220 + digest."""
    return _base58(bytes.fromhex("1220" + digest[2:]))


def ipfs_title(body: bytes) -> str | None:
    """The title in an Aave proposal's IPFS document: JSON with a `title`, or Markdown with a front matter."""
    text = body.decode("utf-8", "replace")
    try:
        doc = json.loads(text)
        if isinstance(doc, dict) and doc.get("title"):
            return " ".join(str(doc["title"]).split())[:300]
    except ValueError:
        pass
    m = re.search(r"^title:\s*(.+)$", text, re.M)
    return " ".join(m.group(1).strip().strip("'\"").split())[:300] if m else None


TITLES_SCHEMA = pa.schema([pa.field("key", pa.string(), nullable=False), pa.field("title", pa.string()),
                           pa.field("status", pa.string(), nullable=False),
                           pa.field("fetched_utc", _TS, nullable=False)])


def _read_string(data: bytes) -> str | None:
    try:
        (text,) = decode_return(["string"], data)
    except Exception:
        return None
    return " ".join(str(text).split())[:300] or None


def _host(url: str) -> str:
    """A gateway's host (and port), as logged and reported: never its path or query."""
    parts = urlsplit(str(url))
    host = parts.hostname or str(url)
    return f"{host}:{parts.port}" if parts.port else host


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        low, n = n & 0x7F, n >> 7
        out.append(low | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _read_varint(buf: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while i < len(buf) and shift < 64:
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n, i
        shift += 7
    raise ValueError("a varint runs past the end of the block")


def _fields(buf: bytes):
    """The fields of a protobuf message, as (number, value): an int for a varint, bytes for a length-delimited one."""
    i = 0
    while i < len(buf):
        key, i = _read_varint(buf, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _read_varint(buf, i)
        elif wire == 2:
            size, i = _read_varint(buf, i)
            if i + size > len(buf):
                raise ValueError("a field runs past the end of the block")
            value, i = buf[i:i + size], i + size
        else:
            raise ValueError(f"protobuf wire type {wire} in a dag-pb block")
        yield number, value


def unixfs_block(content: bytes) -> bytes:
    """The block that `ipfs add` makes of a file of one block (up to 256 KiB, IPFS's default chunk; Aave's documents
    are far smaller): a dag-pb node whose data is UnixFS {type: file, data, filesize}. The SHA-256 of this block is
    the digest in the file's CIDv0, which is what Aave's governance stores."""
    data = b"\x08\x02" + ((b"\x12" + _varint(len(content)) + content) if content else b"") + b"\x18" + \
        _varint(len(content))
    return b"\x0a" + _varint(len(data)) + data


def unixfs_file(block: bytes) -> tuple[bytes, list[bytes]]:
    """A dag-pb block of a UnixFS file: the bytes it holds itself, and the CIDs (binary) of the blocks whose bytes
    follow them, in order."""
    data, links = b"", []
    for number, value in _fields(block):
        if number == 2 and isinstance(value, bytes):  # PBLink {Hash = 1, Name = 2, Tsize = 3}
            links.append(next((v for n, v in _fields(value) if n == 1 and isinstance(v, bytes)), b""))
        elif number == 1 and isinstance(value, bytes):  # Data
            data = value
    kind, content = None, b""
    for number, value in _fields(data):
        if number == 1 and isinstance(value, int):
            kind = value
        elif number == 2 and isinstance(value, bytes):
            content = value
    if kind not in (0, 2):  # UnixFS raw or file
        raise ValueError(f"not a file (UnixFS type {kind})")
    return content, links


def _link(cid: bytes) -> tuple[bytes, bool]:
    """(SHA-256 digest, raw block?) of a link's CID: v0 (dag-pb), or v1 (dag-pb or raw)."""
    if len(cid) == 34 and cid[:2] == b"\x12\x20":
        return cid[2:], False
    if len(cid) == 36 and cid[0] == 0x01 and cid[1] in (0x55, 0x70) and cid[2:4] == b"\x12\x20":
        return cid[4:], cid[1] == 0x55
    raise ValueError("a link that is not a SHA-256 CID")


def _cid_text(digest: bytes, raw: bool) -> str:
    if not raw:
        return _base58(b"\x12\x20" + digest)
    return "b" + base64.b32encode(b"\x01\x55\x12\x20" + digest).decode().lower().rstrip("=")


class IpfsError(Exception):
    """No configured gateway sent a document's bytes (each gateway's answer is in the message)."""


class NoGateway(IpfsError):
    """Every gateway is left out of the run: the document was not asked of any."""


class _Skip(Exception):
    """One gateway did not send a block: the next one is asked."""


# The names of the errors that mean a gateway could not be reached at all (httpx's, and Python's own).
_NO_CONNECTION = {"ConnectError", "ConnectTimeout", "ConnectionError", "ConnectionRefusedError", "gaierror"}


class _Gateway:
    """One gateway, and the pace of the requests that every worker sends it: at most `rate` a second, halved at
    each 429 (to one every 30 s at the slowest) and raised again by half after 20 answers in a row; a 429's
    Retry-After holds every request back for as long as it asks. It is left out of the run (`out`, with the
    reason) after IPFS_CONNECT_FAILS failed connections in a row, or when it asks for more than IPFS_MAX_REST. A
    node of one's own (IPFS_LOCAL) is sent more at a time, and given longer to answer."""

    def __init__(self, base: str, host: str, per_second: float):
        local = urlsplit(base).hostname in IPFS_LOCAL
        per_second = IPFS_LOCAL_PER_SECOND if local else per_second
        seconds = IPFS_LOCAL_TIMEOUT if local else IPFS_TIMEOUT
        self.base, self.host, self.top, self.rate = base, host, per_second, per_second
        self.timeout = (10.0, seconds, seconds, seconds)  # connect, read, write, pool
        self.next = self.hold_until = 0.0
        self.streak = self.connect_fails = 0
        self.out = ""
        self.lock = threading.Lock()

    def free_in(self) -> float:
        """Seconds until it may be sent the next request."""
        with self.lock:
            return max(0.0, self.next - time.monotonic(), self.hold_until - time.monotonic())

    def wait(self, stop: threading.Event) -> None:
        reserved = None
        while not stop.is_set():
            with self.lock:
                now = time.monotonic()
                if self.hold_until > now:  # a rest: no request goes out, and no slot is kept
                    delay, reserved = self.hold_until - now, None
                elif reserved is not None and reserved <= now:
                    return
                else:
                    reserved = max(now, self.next)
                    self.next = reserved + 1.0 / self.rate
                    delay = reserved - now
                    if delay <= 0:
                        return
            stop.wait(delay)  # an interrupted run does not sit out the pause

    def answered(self) -> None:
        with self.lock:
            self.connect_fails = 0
            self.streak += 1
            if self.streak % 20 == 0 and self.rate < self.top:
                self.rate = min(self.top, self.rate * 1.5)

    def refused(self, seconds: float) -> bool:
        """A 429: hold every request back `seconds` and halve the rate. False if it falls within a rest already
        begun (the other workers' requests sent before it), which neither lengthens the rest nor halves again."""
        with self.lock:
            self.streak = 0
            until = time.monotonic() + seconds
            if until <= max(self.hold_until, self.next) + 1.0:
                return False
            self.hold_until = self.next = until
            self.rate = max(IPFS_MIN_PER_SECOND, self.rate / 2)
            return True

    def unreachable(self) -> bool:
        """A failed connection; True when it is the one that leaves the gateway out."""
        with self.lock:
            self.connect_fails += 1
            if self.connect_fails < IPFS_CONNECT_FAILS or self.out:
                return False
            self.out = f"not reached {self.connect_fails} times in a row"
            return True

    def leave(self, reason: str) -> bool:
        with self.lock:
            if self.out:
                return False
            self.out = reason
            return True


def _retry_after(response) -> int:
    """The seconds a 429 asks to wait (Retry-After, in seconds or as a date); IPFS_DEFAULT_REST if it does not say."""
    value = str((getattr(response, "headers", None) or {}).get("retry-after", "")).strip()
    if value.isdigit():
        return int(value)
    if value:
        try:
            return max(0, int((parsedate_to_datetime(value) - dt.datetime.now(dt.UTC)).total_seconds()))
        except (TypeError, ValueError):
            pass
    return IPFS_DEFAULT_REST


class IpfsReader:
    """Reads an IPFS document by the SHA-256 digest that the chain holds (Aave's `ipfsHash`), from the configured
    gateways in turn, and keeps only bytes that hash to it, as the IPFS Foundation advises for clients that check
    what they get: it asks for the raw block (`?format=raw`, the trustless-gateway format) and accepts that block
    if its SHA-256 is the digest, or, from a gateway that sends the file instead, the file if its one-block encoding
    has that digest. No gateway has to be trusted: one that sends anything else is passed over.

    Each gateway is paced as `_Gateway` says, for every worker together. A document is asked of the gateways in
    the configured order, except that one whose next request is more than IPFS_BUSY seconds off (resting after a
    429, or slowed down) is asked last; a gateway that answers 429 is asked again after its rest, up to IPFS_TRIES
    times; any other failure moves on to the next gateway at once."""

    def __init__(self, http, gateways, *, per_second: float = 0.0):
        per_second = per_second or IPFS_PER_SECOND
        self.http = http
        self.gateways = [_Gateway(str(g).rstrip("/") + "/", _host(g), per_second) for g in gateways]
        self.stop = threading.Event()
        self.served: Counter = Counter()  # documents, by the gateway that sent their first block
        self._lock = threading.Lock()

    def document(self, digest: bytes) -> bytes:
        content, host = self._read(digest, False, 0)
        with self._lock:
            self.served[host] += 1
        return content

    def counts(self) -> dict[str, int]:
        """Documents so far, by the gateway that sent them, most first (safe while workers run)."""
        with self._lock:
            return dict(self.served.most_common())

    def left_out(self) -> dict[str, str]:
        return {g.host: g.out for g in self.gateways if g.out}

    def _order(self) -> list[_Gateway]:
        live = [g for g in self.gateways if not g.out]
        return sorted(live, key=lambda g: g.free_in() > IPFS_BUSY)  # stable: the configured order otherwise

    def _read(self, digest: bytes, raw: bool, depth: int) -> tuple[bytes, str]:
        cid, problems, asked = _cid_text(digest, raw), [], set()
        live = self._order()
        if not live:
            raise NoGateway("every gateway is left out: " + "; ".join(f"{h} {r}" for h, r in self.left_out().items()))
        for g in live:
            asked.add(g.host)
            try:
                body = self._get(g, cid)
            except _Skip as exc:
                problems.append(f"{g.host} {exc}")
                continue
            if hashlib.sha256(body).digest() == digest:  # the block itself
                return (body if raw else self._file(body, depth)), g.host
            if not raw and len(body) <= IPFS_BLOCK and hashlib.sha256(unixfs_block(body)).digest() == digest:
                return body, g.host  # the file, from a gateway that does not send blocks
            problems.append(f"{g.host} sent bytes that do not match the hash")
        problems += [f"{g.host} left out" for g in self.gateways if g.out and g.host not in asked]
        raise IpfsError("; ".join(problems) or "no gateway")

    def _file(self, block: bytes, depth: int) -> bytes:
        try:
            content, links = unixfs_file(block)
            parts, children = [content], [_link(c) for c in links]
        except ValueError as exc:
            raise IpfsError(str(exc)) from None
        if children and depth >= 8:
            raise IpfsError("a file nested deeper than a proposal's text can be")
        for digest, raw in children:  # a file of several blocks: its bytes follow in the order of the links
            parts.append(self._read(digest, raw, depth + 1)[0])
            if sum(map(len, parts)) > IPFS_MAX_BYTES:
                raise IpfsError("larger than a proposal's text can be")
        return b"".join(parts)

    def _get(self, g: _Gateway, cid: str) -> bytes:
        for _ in range(IPFS_TRIES):
            g.wait(self.stop)
            if self.stop.is_set():
                raise _Skip("stopped")
            if g.out:
                raise _Skip("left out")
            try:
                r = self.http.get(g.base + cid, params={"format": "raw"}, timeout=g.timeout)
            except Exception as exc:  # a timeout, a refused connection: the next gateway
                name = type(exc).__name__
                if name in _NO_CONNECTION and g.unreachable():
                    log.warning("governance titles: %s was not reached %d times in a row (%s), so it is left out of "
                                "this run", g.host, IPFS_CONNECT_FAILS, name)
                raise _Skip(name) from None
            status = getattr(r, "status_code", 200)
            if status == 429:
                rest = _retry_after(r)
                if rest > IPFS_MAX_REST:
                    if g.leave(f"asked for a rest of {rest // 60} min"):
                        log.warning("governance titles: %s asks for a rest of %d min, so it is left out of this run "
                                    "(it may be asked again after %s)", g.host, rest // 60,
                                    (dt.datetime.now() + dt.timedelta(seconds=rest)).strftime("%H:%M"))
                    raise _Skip("HTTP 429")
                if g.refused(rest):
                    log.info("governance titles: %s asks for fewer requests: it rests %d s, then gets one request "
                             "every %.1f s", g.host, rest, 1.0 / g.rate)
                continue
            g.answered()
            if status == 200 and r.content:
                if len(r.content) > IPFS_MAX_BYTES:
                    raise _Skip("sent more than a proposal's text can be")
                return r.content
            raise _Skip(f"HTTP {status}" if status != 200 else "sent nothing")
        raise _Skip("HTTP 429")


def fetch_titles(settings, client, store, http=None, *, retry_failed: bool = False) -> dict[str, Any]:
    """Titles that the events do not carry: a Sky spell's and a Spark payload's from their `description()`, then
    Aave's from IPFS (IpfsReader: several documents at a time, each from the first gateway that sends bytes whose
    hash is the one on chain). Kept in one file, saved as they come, and fetched once each (failures again with
    `retry_failed`). Progress is logged every SAVE_EVERY titles and at least every PROGRESS_SECONDS."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    cfg = _settings(settings)
    events = store.read(store.partition(R18_EVENTS)).to_pylist()
    path = store.file(*TITLES)
    have = {r["key"]: r for r in store.read(path).to_pylist()} if path.is_file() else {}
    wanted: dict[str, tuple[str, Any]] = {}
    for e in events:
        if e["event"] == "ProposalCreated" and e["ipfs_hash"] and int(e["ipfs_hash"], 16):
            wanted[f"ipfs:{e['ipfs_hash']}"] = ("ipfs", e["ipfs_hash"])
        elif e["item_kind"] in ("spell", "star_payload") and e["event"] in ("plot", "exec", "Plot", "Exec"):
            wanted.setdefault(f"description:{e['item_id']}", ("call", (e["item_id"], e["block_number"])))
    todo = {k: v for k, v in wanted.items()
            if k not in have or (retry_failed and have[k]["status"].startswith("failed"))}
    calls = sorted((k, v[1]) for k, v in todo.items() if v[0] == "call")
    ipfs = sorted((k, v[1]) for k, v in todo.items() if v[0] == "ipfs") if cfg.ipfs_gateways else []
    hosts = [_host(g) for g in cfg.ipfs_gateways]
    total = len(calls) + len(ipfs)
    if not total:
        return {"step": "titles", "status": "skipped (complete)"}
    log.info("governance titles: %d to read (%d descriptions; %d IPFS documents, from %s)", total, len(calls),
             len(ipfs), ", ".join(hosts) or "no gateway")
    now = int(dt.datetime.now(dt.UTC).timestamp())
    fetched: Counter = Counter()
    state = {"done": 0, "in_a_row": 0, "gave_up": False, "logged": time.monotonic(), "last_failure": "",
             "ipfs_done": 0, "ipfs_start": 0.0}
    reader = None

    def save() -> None:
        store.write(_table(sorted(have.values(), key=lambda r: r["key"]), TITLES_SCHEMA), path,
                    name="source_governance_titles",
                    params={"gateways": hosts, "titles": len(have),
                            "ipfs_check": "every IPFS title is from bytes whose SHA-256 is the on-chain ipfsHash"})

    def report() -> None:
        counts = reader.counts() if reader else {}
        served = f"; from {', '.join(f'{h} {n}' for h, n in counts.items())}" if counts else ""
        left = ""
        if state["ipfs_done"] >= 10 and state["ipfs_done"] < len(ipfs):
            per_minute = state["ipfs_done"] / max(1e-9, time.monotonic() - state["ipfs_start"]) * 60
            minutes = (len(ipfs) - state["ipfs_done"]) / per_minute
            when = f"about {minutes:.0f} min" if minutes >= 1 else "under a minute"
            left = f"; {when} left at {per_minute:.1f} a minute"
        log.info("governance titles: %d of %d read (%s%s)%s", state["done"], total,
                 ", ".join(f"{k} {n}" for k, n in sorted(fetched.items())), served, left)
        state["logged"], state["reported"] = time.monotonic(), state["done"]

    def record(key: str, title: str | None, status: str) -> None:
        have[key] = {"key": key, "title": title, "status": status, "fetched_utc": now}
        fetched[status.split(":")[0]] += 1
        state["done"] += 1
        if state["done"] % SAVE_EVERY == 0:
            save()  # an interrupted run keeps what it fetched
            report()

    owned = http is None and bool(ipfs)
    if owned:
        import httpx

        http = httpx.Client(timeout=httpx.Timeout(IPFS_TIMEOUT, connect=10.0), follow_redirects=True,
                            headers={"User-Agent": f"ch1runs/{__version__} (academic research)"})
    pool = None
    try:
        for key, (address, block) in calls:
            try:
                title = _read_string(bytes.fromhex(client.eth_call(
                    address, "0x" + encode_call("description()").hex(), block)[2:]))
                record(key, title, "ok" if title else "no description")
            except ExecutionReverted:
                record(key, None, "no description")  # the contract has none
            except RpcError as exc:
                record(key, None, f"failed: {type(exc).__name__}")
        if ipfs:
            reader = IpfsReader(http, cfg.ipfs_gateways)
            pool = ThreadPoolExecutor(max_workers=IPFS_WORKERS, thread_name_prefix="ipfs")
            state["ipfs_start"] = time.monotonic()
        pending = {pool.submit(reader.document, bytes.fromhex(arg[2:])): key for key, arg in ipfs} if pool else {}
        while pending:
            finished, _rest = wait(pending, timeout=PROGRESS_SECONDS, return_when=FIRST_COMPLETED)
            stop = None
            for f in finished:
                key, exc = pending.pop(f), f.exception()
                if exc is None:
                    state["ipfs_done"] += 1
                    title = ipfs_title(f.result())
                    record(key, title, "ok" if title else "no title")
                    state["in_a_row"] = 0
                elif isinstance(exc, NoGateway):
                    state["no_gateway"] = str(exc)  # not asked of any gateway: left for the next run, not failed
                elif isinstance(exc, Exception):
                    state["ipfs_done"] += 1
                    state["last_failure"] = f"failed: {exc}"[:240]
                    record(key, None, state["last_failure"])
                    state["in_a_row"] += 1
                else:
                    stop = stop or exc  # an interrupt raised in a worker: what came back is kept, then it stops
            if stop is not None:
                raise stop
            if time.monotonic() - state["logged"] >= PROGRESS_SECONDS:
                report()
            if state.get("no_gateway"):
                state["gave_up"] = True
                log.warning("governance titles: %s, so the other %d IPFS documents wait for the next run (`ch1runs "
                            "governance --retry-titles`)", state["no_gateway"], len(ipfs) - state["ipfs_done"])
                break
            if state["in_a_row"] >= IPFS_GIVE_UP and pending:
                state["gave_up"] = True
                log.warning("governance titles: %d IPFS documents failed in a row (the last: %s), so the other %d "
                            "wait for the next run (add a gateway to ipfs_gateways in config/governance.yaml, then "
                            "run `ch1runs governance --retry-titles`)", state["in_a_row"], state["last_failure"],
                            len(pending))
                break
    finally:
        if reader:
            reader.stop.set()  # workers waiting on a gateway's pace give up at once
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)
        if owned:
            http.close()
        if state["done"]:
            save()
            if state.get("reported") != state["done"]:
                report()
    out = {"step": "titles", "status": "built" if state["done"] else "skipped (complete)", **dict(fetched)}
    if reader and reader.counts():
        out["served_by"] = reader.counts()
    if reader and reader.left_out():
        out["left_out"] = reader.left_out()
    if state["gave_up"]:
        out["ipfs_gave_up"] = True
    return out


def _titles(store) -> dict[str, str | None]:
    path = store.file(*TITLES)
    return {r["key"]: r["title"] for r in store.read(path).to_pylist()} if path.is_file() else {}


# ---------------------------------------------------------------------------- configuration changes

def config_changes(store) -> dict[str, dict[str, Any]]:
    """Every transaction that changed a lending market's configuration: R04 (Aave Core, Aave Prime, SparkLend), R06's
    configuration table and Compound v3's pauses (R06), with the markets, reserves, events and parameters."""
    from ch1runs.comet import R06, R06_CONFIG
    from ch1runs.decode import R04

    txs: dict[str, dict[str, Any]] = {}

    def add(path, columns, event=None):
        tab = pq.read_table(path, columns=columns)
        if event is not None:
            tab = tab.filter(pc.equal(tab["event"], event))
        for r in tab.to_pylist():
            t = txs.setdefault(r["transaction_hash"], {"transaction_hash": r["transaction_hash"],
                                                       "block_number": r["block_number"], "hour_utc": r["hour_utc"],
                                                       "markets": set(), "reserves": set(), "events": Counter(),
                                                       "parameters": set(), "rows": 0})
            t["markets"].add(r["market"])
            if r.get("asset"):
                t["reserves"].add(f"{r['market']}:{r['asset']}")
            t["events"][r["event"]] += 1
            if r.get("parameter"):
                t["parameters"].add(r["parameter"])
            t["rows"] += 1

    cols = ["market", "block_number", "hour_utc", "transaction_hash", "event", "asset", "parameter"]
    for path in store.files(R04) + store.files(R06_CONFIG):
        add(path, cols)
    for path in store.files(R06):
        add(path, ["market", "block_number", "hour_utc", "transaction_hash", "event"], "PauseAction")
    return txs


def _tx_meta(store, hashes: set[str]) -> dict[str, dict[str, Any]]:
    """R13's sender, target, selector and time for the given transactions, read a month at a time."""
    from ch1runs.tx_meta import R13

    want = pa.array(sorted(hashes))
    out = {}
    for path in store.files(R13):
        tab = pq.read_table(path, columns=["transaction_hash", "block_timestamp", "from_address", "to_address",
                                           "selector"])
        tab = tab.filter(pc.is_in(tab["transaction_hash"], value_set=want))
        for r in tab.to_pylist():
            out[r["transaction_hash"]] = r
    return out


MULTI_SEND = selector("multiSend(bytes)")

BATCHES_SCHEMA = pa.schema([
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("batcher", pa.string(), nullable=False),
    pa.field("status", pa.string(), nullable=False),           # ok, not found, or not a multiSend
    pa.field("calls_json", pa.string()),                       # [{operation, to, value, selector}] in order
])


def decode_multisend(input_hex: str) -> list[dict[str, Any]] | None:
    """The calls in a call to Safe's multiSend(bytes): each packed as operation (1 byte), to (20), value (32),
    data length (32) and data. None if the input is not such a call."""
    raw = bytes.fromhex(input_hex[2:] if input_hex.startswith("0x") else input_hex)
    if raw[:4] != MULTI_SEND or len(raw) < 68:
        return None
    offset = int.from_bytes(raw[4:36], "big")
    if 4 + offset + 32 > len(raw):
        return None
    length = int.from_bytes(raw[4 + offset:36 + offset], "big")
    packed, calls, i = raw[36 + offset:36 + offset + length], [], 0
    while i < len(packed):
        if i + 85 > len(packed):
            return None
        size = int.from_bytes(packed[i + 53:i + 85], "big")
        data = packed[i + 85:i + 85 + size]
        if len(data) != size:
            return None
        calls.append({"operation": packed[i], "to": "0x" + packed[i + 1:i + 21].hex(),
                      "value": str(int.from_bytes(packed[i + 21:i + 53], "big")),
                      "selector": "0x" + data[:4].hex() if len(data) >= 4 else None})
        i += 85 + size
    return calls


def fetch_batches(settings, client, store, *, force: bool = False) -> dict[str, Any]:
    """The calls inside each configuration change's transaction that was sent to a batching contract (Safe's
    MultiSend): read from the transaction's input, once each."""
    cfg = _settings(settings)
    if not cfg.batchers:
        return {"step": "batches", "status": "no batchers configured"}
    txs = config_changes(store)
    meta = _tx_meta(store, set(txs))
    want = sorted(tx for tx, m in meta.items() if m["to_address"] in cfg.batchers)
    path = store.file(*BATCHES)
    have = {r["transaction_hash"]: r for r in store.read(path).to_pylist()} if path.is_file() and not force else {}
    todo = [tx for tx in want if tx not in have or have[tx]["status"] == "not found"]
    if not todo and path.is_file() and not force:
        return {"step": "batches", "status": "skipped (complete)", "transactions": len(want)}
    answers = client.batch([("eth_getTransactionByHash", [tx]) for tx in todo], allow_null=True) if todo else []
    for tx, a in zip(todo, answers, strict=True):
        batcher = meta[tx]["to_address"]
        calls = decode_multisend(a.get("input", "0x")) if a else None
        status = "not found" if not a else ("ok" if calls is not None else "not a multiSend")
        have[tx] = {"transaction_hash": tx, "batcher": batcher, "status": status,
                    "calls_json": json.dumps(calls) if calls is not None else None}
    rows = [have[tx] for tx in sorted(have)]
    store.write(_table(rows, BATCHES_SCHEMA), path, name="source_governance_batches",
                params={"transactions": len(rows), "batchers": sorted(cfg.batchers),
                        "status": dict(Counter(r["status"] for r in rows)), "rpc_host": client.host})
    return {"step": "batches", "status": "built", "transactions": len(rows), "read": len(todo)}


def _batches(store) -> dict[str, list[dict[str, Any]]]:
    path = store.file(*BATCHES)
    if not path.is_file():
        return {}
    return {r["transaction_hash"]: json.loads(r["calls_json"]) for r in store.read(path).to_pylist()
            if r["status"] == "ok"}


def is_rate_change(t: dict[str, Any]) -> bool:
    return bool(RATE_EVENTS & set(t["events"])) or any("interest_rate" in p or p.endswith("_kink")
                                                       for p in t["parameters"])


def classify(t: dict[str, Any], meta: dict[str, Any] | None, executions: dict[str, tuple], actors: dict,
             admin: dict[tuple[str, str], int], batches: dict[str, list[dict[str, Any]]] | None = None,
             batchers: dict[str, str] | None = None) -> tuple[str, str, str]:
    """(caller type, actor, evidence) for one transaction that changed a configuration."""
    tx = t["transaction_hash"]
    if tx in executions:
        key, kind, item = executions[tx]
        return "vote", f"{key} {kind} {item}", f"{kind} {item} executed in the transaction"
    if meta is None:
        return "unknown", "", "not in R13"
    to, frm = meta["to_address"], meta["from_address"]
    if to is None:
        return "deployer", frm, "a contract creation"
    batched = ""
    if batchers and to in batchers:
        calls = (batches or {}).get(tx)
        if calls is None:
            batched = f"; sent to {batchers[to]}, whose calls were not read"
        else:
            named = [(c["to"], actors[(c["to"], "to")]) for c in calls if (c["to"], "to") in actors]
            kinds = {a.type for _addr, a in named}
            if len(kinds) == 1:
                address, actor = named[0]
                return actor.type, actor.label, f"called by {batchers[to]}: {address} ({actor.source})"
            batched = (f"; sent to {batchers[to]}, which called {', '.join(sorted({c['to'] for c in calls}))}"
                       + ("" if not kinds else f" (named: {', '.join(sorted(kinds))})"))
    for address, match in ((to, "to"), (frm, "from")):
        actor = actors.get((address, match))
        if actor is not None:
            return actor.type, actor.label, f"{'target' if match == 'to' else 'sender'} {address} ({actor.source})"
    if any(t["block_number"] <= admin.get((m, to), -1) for m in t["markets"]):
        return "deployer", frm, f"the market's own admin contract {to} called directly at its launch"
    return "unknown", "", f"target {to}, sender {frm}{batched}"


R18_ACTIONS_SCHEMA = pa.schema([
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("block_time_utc", _TS),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("markets", pa.list_(pa.string()), nullable=False),
    pa.field("reserves", pa.list_(pa.string()), nullable=False),
    pa.field("events", pa.list_(pa.string()), nullable=False),
    pa.field("parameters", pa.list_(pa.string()), nullable=False),
    pa.field("changes", pa.int32(), nullable=False),
    pa.field("rate_change", pa.bool_(), nullable=False),
    pa.field("tx_from", pa.string()),
    pa.field("tx_to", pa.string()),
    pa.field("selector", pa.string()),
    pa.field("caller_type", pa.string(), nullable=False),
    pa.field("actor", pa.string()),
    pa.field("governance_contract", pa.string()),
    pa.field("governance_kind", pa.string()),
    pa.field("governance_id", pa.string()),
    pa.field("evidence", pa.string()),
    pa.field("inner_targets", pa.list_(pa.string()), nullable=False),  # a batched transaction's call targets
])


def _admin_contracts(settings, txs: dict[str, dict[str, Any]],
                     proxy_admins: dict[str, set[str]] | None = None) -> dict[tuple[str, str], int]:
    """(market, admin contract) -> the last block of the market's first LAUNCH_DAYS of configuration history: its
    addresses provider and configurator (Compound v3's configurator, which all its markets share, and the Comet's
    proxy admin) called directly before then were the deployer setting it up."""
    proxy_admins = proxy_admins or {}
    first: dict[str, int] = {}
    for t in txs.values():
        for m in t["markets"]:
            first[m] = min(first.get(m, t["block_number"]), t["block_number"])
    blocks = 7200 * LAUNCH_DAYS  # about 7,200 blocks a day after the Merge
    out = {}
    for key, m in settings.markets.items():
        if key in first:
            out[(key, m.pool_addresses_provider)] = out[(key, m.pool_configurator)] = first[key] + blocks
    for key, m in settings.comets.items():
        if key in first:
            out[(key, m.configurator)] = first[key] + blocks
            for admin in proxy_admins.get(key, ()):
                out[(key, admin)] = first[key] + blocks
    return out


def _comet_proxy_admins(store) -> dict[str, set[str]]:
    """Each Comet's proxy admin, from its proxy's AdminChanged events (R06's configuration table)."""
    from ch1runs.comet import R06_CONFIG

    out: dict[str, set[str]] = defaultdict(set)
    for path in store.files(R06_CONFIG):
        tab = pq.read_table(path, columns=["market", "event", "args_json"])
        tab = tab.filter(pc.equal(tab["event"], "AdminChanged"))
        for r in tab.to_pylist():
            new = json.loads(r["args_json"] or "{}").get("newAdmin")
            if new:
                out[r["market"]].add(new.lower())
    return out


def build_actions(settings, store, *, force: bool = False) -> dict[str, Any]:
    from ch1runs.tx_meta import R13

    cfg = _settings(settings)
    events_path = store.partition(R18_EVENTS)
    if not store.is_complete(events_path):
        raise SystemExit("R18's governance events are missing: run `ch1runs governance`")
    if not store.files(R13):
        raise SystemExit("R13 (transaction metadata) is missing: run `ch1runs tx-meta` (chunk 6) first")
    from ch1runs.comet import R06, R06_CONFIG
    from ch1runs.decode import R04

    batches_path = store.file(*BATCHES)
    inputs = [events_path, *store.files(R04), *store.files(R06_CONFIG), *store.files(R06), *store.files(R13)]
    inputs += [batches_path] if batches_path.is_file() else []
    expect = {"inputs_sha256": hashlib.sha256(",".join(str(store.manifest(p).get("sha256")) for p in inputs)
                                              .encode()).hexdigest(),
              "actors": [[a.address, a.match, a.type] for a in cfg.actors], "batchers": sorted(cfg.batchers)}
    out = store.partition(R18_ACTIONS)
    if not force and store.is_complete(out, expect):
        return {"step": "actions", "status": "skipped (complete)"}
    txs = config_changes(store)
    meta = _tx_meta(store, set(txs))
    executions = {}
    for e in store.read(events_path).to_pylist():
        if (e["contract_key"], e["event"]) in EXECUTIONS:
            executions[e["transaction_hash"]] = (e["contract_key"], e["item_kind"], e["item_id"])
    actors = {(a.address, a.match): a for a in cfg.actors}
    admin = _admin_contracts(settings, txs, _comet_proxy_admins(store))
    batches = _batches(store)
    rows = []
    for tx, t in sorted(txs.items(), key=lambda kv: (kv[1]["block_number"], kv[0])):
        m = meta.get(tx)
        caller, actor, evidence = classify(t, m, executions, actors, admin, batches, cfg.batchers)
        gov = executions.get(tx)
        rows.append({"block_number": t["block_number"], "block_time_utc": m["block_timestamp"] if m else None,
                     "hour_utc": t["hour_utc"], "transaction_hash": tx, "markets": sorted(t["markets"]),
                     "reserves": sorted(t["reserves"]), "events": sorted(t["events"]),
                     "parameters": sorted(t["parameters"]), "changes": t["rows"], "rate_change": is_rate_change(t),
                     "tx_from": m["from_address"] if m else None, "tx_to": m["to_address"] if m else None,
                     "selector": m["selector"] if m else None, "caller_type": caller, "actor": actor or None,
                     "governance_contract": gov[0] if gov else None, "governance_kind": gov[1] if gov else None,
                     "governance_id": gov[2] if gov else None, "evidence": evidence,
                     "inner_targets": sorted({c["to"] for c in batches.get(tx, [])})})
    counts = Counter(r["caller_type"] for r in rows)
    store.write(_table(rows, R18_ACTIONS_SCHEMA), out, name="R18_config_actions",
                params={**expect, "transactions": len(rows), "caller_types": dict(counts),
                        "not_in_r13": sum(1 for tx in txs if tx not in meta)},
                inputs=inputs)
    log.info("configuration actions: %d transactions; %s", len(rows), dict(counts))
    return {"step": "actions", "status": "built", "transactions": len(rows), **dict(counts)}


# ---------------------------------------------------------------------------- proposals

R18_PROPOSALS_SCHEMA = pa.schema([
    pa.field("protocol", pa.string(), nullable=False),
    pa.field("governor", pa.string(), nullable=False),
    pa.field("kind", pa.string(), nullable=False),
    pa.field("id", pa.string(), nullable=False),
    pa.field("title", pa.string()),
    pa.field("creator", pa.string()),
    pa.field("created_utc", _TS),
    pa.field("queued_utc", _TS),
    pa.field("eta_utc", _TS),
    pa.field("deadline_utc", _TS),
    pa.field("executed_utc", _TS),
    pa.field("cancelled_utc", _TS),
    pa.field("failed_utc", _TS),
    pa.field("created_tx", pa.string()),
    pa.field("executed_tx", pa.string()),
    pa.field("executed_block", pa.int64()),
    pa.field("linked", pa.list_(pa.string()), nullable=False),
    pa.field("markets_changed", pa.list_(pa.string()), nullable=False),
    pa.field("reserves_changed", pa.list_(pa.string()), nullable=False),
    pa.field("config_changes", pa.int32(), nullable=False),
    pa.field("ipfs_hash", pa.string()),
    pa.field("spell_action", pa.string()),
])

_QUEUE = {"ProposalQueued", "PayloadQueued", "plot", "Plot"}
_EXEC = {"ProposalExecuted", "PayloadExecuted", "exec", "Exec"}
_CANCEL = {"ProposalCanceled", "PayloadCancelled", "drop", "Drop"}
# Governance v2.5 (November 2023 to January 2024): an Aave v2 proposal sent its payloads to Governance v3's payloads
# controllers by calling this on the v3 core, with (chain, access level, payloads controller, payload id).
FORWARD = "forwardPayloadForExecution((uint256,uint8,address,uint40))"
LINK_RULES = "PayloadSent, v2.5 forwarding calls, queuing transaction (0.6.4)"  # a change rebuilds R18_proposals


def forwarded(args_json: str | None) -> list[tuple[int, str, str]]:
    """(chain, payloads controller, payload id) of every payload an Aave v2 proposal forwards (FORWARD), read from
    the calls it was created with: a call with a signature carries the arguments alone, one without carries the
    selector as well."""
    try:
        args = json.loads(args_json or "{}")
    except ValueError:
        return []
    out = []
    for sig, data in zip(args.get("signatures") or [], args.get("calldatas") or [], strict=False):
        try:
            raw = bytes.fromhex(str(data)[2:])
        except ValueError:
            continue
        if not str(sig).replace(" ", ""):
            if raw[:4] != selector(FORWARD):
                continue
            raw = raw[4:]
        elif str(sig).replace(" ", "") != FORWARD:
            continue
        if len(raw) >= 128:
            out.append((int.from_bytes(raw[:32], "big"), "0x" + raw[76:96].hex(), str(int.from_bytes(raw[96:128],
                                                                                                    "big"))))
    return out


def build_proposals(settings, store, *, force: bool = False) -> dict[str, Any]:
    events_path, actions_path = store.partition(R18_EVENTS), store.partition(R18_ACTIONS)
    titles_path = store.file(*TITLES)
    inputs = [p for p in (events_path, actions_path, titles_path) if p.is_file()]
    expect = {"inputs": {store.relative(p): store.manifest(p).get("sha256") for p in inputs},
              "links": LINK_RULES}
    out = store.partition(R18_PROPOSALS)
    if not force and store.is_complete(out, expect):
        return {"step": "proposals", "status": "skipped (complete)"}
    titles = _titles(store)
    actions = {r["transaction_hash"]: r for r in store.read(actions_path).to_pylist()} if actions_path.is_file() else {}
    items: dict[tuple[str, str, str], dict[str, Any]] = {}
    controller = (_settings(settings).contracts.get("aave_v3_payloads_controller") or "").lower()
    sent_by: dict[str, list[str]] = defaultdict(list)  # Ethereum payload id -> proposals that sent it
    sent_by_v2: dict[str, list[str]] = defaultdict(list)  # the same, for Aave v2 proposals (Governance v2.5)
    queued_in: dict[str, str] = {}  # Ethereum payload id -> the transaction that queued it
    executed_in: dict[str, list[tuple[str, str]]] = defaultdict(list)  # transaction -> Aave proposals executed in it
    for e in store.read(events_path).to_pylist():
        k = (e["contract_key"], e["item_kind"], e["item_id"])
        it = items.setdefault(k, {"protocol": e["protocol"], "governor": k[0], "kind": k[1], "id": k[2],
                                  "linked": set(), "markets_changed": set(), "reserves_changed": set(),
                                  "config_changes": 0})
        t, name = e["block_time_utc"], e["event"]
        if name in ("ProposalCreated", "PayloadCreated"):
            it.update(created_utc=t, created_tx=e["transaction_hash"], creator=e["creator"])
            if e["ipfs_hash"]:
                it["ipfs_hash"] = e["ipfs_hash"]
                it["title"] = titles.get(f"ipfs:{e['ipfs_hash']}")
            if e["title"]:
                it["title"] = e["title"]
            if e["contract_key"] == "aave_v2_governance":
                for chain, payloads_controller, payload in forwarded(e.get("args_json")):
                    it["linked"].add(f"payload {chain}:{payloads_controller}:{payload}")
                    if chain == 1 and payloads_controller == controller:
                        sent_by_v2[payload].append(e["item_id"])
        elif name in _QUEUE:
            it["queued_utc"] = t
            for f in ("eta_utc", "deadline_utc"):
                if e[f] is not None:
                    it[f] = e[f]
            if k[0] == "aave_v3_payloads_controller":
                queued_in[k[2]] = e["transaction_hash"]
        elif name in _EXEC:
            it.update(executed_utc=t, executed_tx=e["transaction_hash"], executed_block=e["block_number"])
            if k[0] in ("aave_v2_governance", "aave_v3_governance"):
                executed_in[e["transaction_hash"]].append((k[0], k[2]))
        elif name in _CANCEL:
            it["cancelled_utc"] = t
        elif name == "ProposalFailed":
            it["failed_utc"] = t
        elif name == "PayloadSent":
            it["linked"].add(f"payload {e['chain_id']}:{e['payloads_controller']}:{e['payload_id']}")
            if e["chain_id"] == 1 and e["payloads_controller"] == controller:
                sent_by[e["payload_id"]].append(e["item_id"])
        if e["spell_action"]:
            it["spell_action"] = e["spell_action"]
        if e["item_kind"] in ("spell", "star_payload") and not it.get("title"):
            it["title"] = titles.get(f"description:{e['item_id']}")
    # An Ethereum payload's proposals: those that sent it (PayloadSent; for a v2 proposal, its forwarding calls),
    # or, if none did, the one proposal executed in the transaction that queued it. On Ethereum the message needs
    # no bridge, so a payload is queued as its proposal executes; a v2 proposal whose forwarding call sits inside a
    # payload contract shows no call of its own. A transaction that executes several proposals links none this
    # way. The title is that of the proposal that executed the payload, if it is among them.
    senders: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for payload, ps in sent_by.items():
        senders[payload] |= {("aave_v3_governance", p) for p in ps}
    for payload, ps in sent_by_v2.items():
        senders[payload] |= {("aave_v2_governance", p) for p in ps}
    titles_of = {(k[0], k[2]): it.get("title") for k, it in items.items()
                 if k[0] in ("aave_v2_governance", "aave_v3_governance")}
    for (key, _kind, payload), it in items.items():
        if key != "aave_v3_payloads_controller":
            continue
        executing = set(executed_in.get(queued_in.get(payload, ""), []))
        found = senders.get(payload) or (executing if len(executing) == 1 else set())
        for governor, p in sorted(found, key=lambda gp: (gp not in executing, gp)):
            it["linked"].add(f"{'proposal' if governor == 'aave_v3_governance' else 'v2 proposal'} {p}")
            if not it.get("title"):
                it["title"] = titles_of.get((governor, p))
            sender = items.get((governor, "proposal", p))
            if sender is not None and controller:
                sender["linked"].add(f"payload 1:{controller}:{payload}")
    for it in items.values():
        a = actions.get(it.get("executed_tx"))
        if a is not None:
            it["markets_changed"].update(a["markets"])
            it["reserves_changed"].update(a["reserves"])
            it["config_changes"] = a["changes"]
    rows = []
    for it in sorted(items.values(), key=lambda r: (r.get("created_utc") or r.get("queued_utc")
                                                    or r.get("executed_utc") or dt.datetime.max.replace(tzinfo=dt.UTC),
                                                    r["governor"], r["id"])):
        rows.append({**it, "linked": sorted(it["linked"]), "markets_changed": sorted(it["markets_changed"]),
                     "reserves_changed": sorted(it["reserves_changed"])})
    store.write(_table(rows, R18_PROPOSALS_SCHEMA), out, name="R18_proposals",
                params={**expect, "items": dict(Counter(f"{r['governor']} {r['kind']}" for r in rows)),
                        "without_title": sum(1 for r in rows if not r.get("title"))}, inputs=inputs)
    return {"step": "proposals", "status": "built", "items": len(rows)}


# ---------------------------------------------------------------------------- incidents

R18_INCIDENTS_SCHEMA = pa.schema([
    pa.field("key", pa.string(), nullable=False),
    pa.field("title", pa.string(), nullable=False),
    pa.field("start_utc", _TS, nullable=False),
    pa.field("first_tx", pa.string()),
    pa.field("first_tx_block", pa.int64()),
    pa.field("first_tx_time_utc", _TS),
    pa.field("markets", pa.list_(pa.string()), nullable=False),
    pa.field("assets", pa.list_(pa.string()), nullable=False),
    pa.field("episode", pa.string()),
    pa.field("sources", pa.list_(pa.struct([pa.field("publisher", pa.string()), pa.field("title", pa.string()),
                                            pa.field("date", pa.date32()), pa.field("url", pa.string())])),
             nullable=False),
    pa.field("note", pa.string()),
])


def build_incidents(settings, client, store, *, force: bool = False) -> dict[str, Any]:
    """R18_incidents from config/incidents.yaml, each first transaction read from the endpoint (block, time)."""
    incidents = settings.incidents
    path = store.partition(R18_INCIDENTS)
    text = json.dumps([[i.key, i.title, iso(int(i.start.timestamp())), i.first_tx, list(i.markets), list(i.assets),
                        i.episode, [[s.publisher, s.title, str(s.date), s.url] for s in i.sources], i.note]
                       for i in incidents], sort_keys=True)
    expect = {"config_sha256": hashlib.sha256(text.encode()).hexdigest()}
    if not force and store.is_complete(path, expect):
        return {"step": "incidents", "status": "skipped (complete)"}
    found: dict[str, dict] = {}
    hashes = [i.first_tx for i in incidents if i.first_tx]
    if hashes:
        answers = client.batch([("eth_getTransactionByHash", [h]) for h in hashes], allow_null=True)
        blocks = {h: int(a["blockNumber"], 16) for h, a in zip(hashes, answers, strict=True)
                  if a and a.get("blockNumber")}
        times = client.block_timestamps(sorted(set(blocks.values()))) if blocks else {}
        found = {h: {"block": b, "time": times[b]} for h, b in blocks.items()}
    rows = [{"key": i.key, "title": i.title, "start_utc": i.start, "first_tx": i.first_tx,
             "first_tx_block": found.get(i.first_tx, {}).get("block"),
             "first_tx_time_utc": found.get(i.first_tx, {}).get("time"), "markets": list(i.markets),
             "assets": list(i.assets), "episode": i.episode,
             "sources": [{"publisher": s.publisher, "title": s.title, "date": s.date, "url": s.url} for s in i.sources],
             "note": i.note or None} for i in incidents]
    store.write(_table(rows, R18_INCIDENTS_SCHEMA), path, name="R18_incidents",
                params={**expect, "incidents": len(rows), "first_tx_not_found": sorted(set(hashes) - set(found)),
                        "rpc_host": client.host})
    return {"step": "incidents", "status": "built", "incidents": len(rows)}


# ---------------------------------------------------------------------------- the command

def build_governance(settings, client, store, hour_index, *, force: bool = False, titles: bool = True,
                     retry_titles: bool = False) -> list[dict[str, Any]]:
    out = fetch_governance_logs(settings, client, store, hour_index, force=force)
    out.append(decode_governance(settings, client, store, force=force))
    if titles:
        out.append(fetch_titles(settings, client, store, retry_failed=retry_titles))
    out.append(fetch_batches(settings, client, store, force=force))
    out.append(build_actions(settings, store, force=force))
    out.append(build_proposals(settings, store, force=force))
    out.append(build_incidents(settings, client, store, force=force))
    return out
