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

import datetime as dt
import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from eth_abi import decode as abi_decode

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
IPFS_GIVE_UP = 10  # failures in a row after which the gateway is left alone until the next run
SAVE_EVERY = 100  # titles fetched between saves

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


def _pause_row(base: dict[str, Any], name: str, topics: list[str | None], data: str) -> dict[str, Any]:
    """A pause LogNote: the spell is the caller (`guy`), the action its first argument (`foo`); the call data
    (`fax`) gives the plan's earliest execution time (eta)."""
    spell, action = "0x" + topics[1][-40:], "0x" + topics[2][-40:]
    _wad, fax = abi_decode(["uint256", "bytes"], bytes.fromhex(data[2:]))
    _usr, tag, _inner, eta = abi_decode(["address", "bytes32", "bytes", "uint256"], bytes(fax)[4:])
    return {**base, "event": name, "item_kind": "spell", "item_id": spell, "spell_action": action, "eta_utc": int(eta),
            "args_json": _json({"spell": spell, "action": action, "tag": "0x" + bytes(tag).hex(), "eta": int(eta)})}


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


def ipfs_cid(digest: str) -> str:
    """The IPFS CIDv0 of a SHA-256 digest (bytes32, as Aave's governance stores it): base58 of 0x1220 + digest."""
    raw = bytes.fromhex("1220" + digest[2:])
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + out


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


def fetch_titles(settings, client, store, http=None, *, retry_failed: bool = False) -> dict[str, Any]:
    """Titles that the events do not carry: Aave's from IPFS (through the configured gateway), a Sky spell's and a
    Spark payload's from their `description()`. Kept in one file and fetched once each (failures again with
    `retry_failed`)."""
    cfg = _settings(settings)
    events = store.read(store.partition(R18_EVENTS)).to_pylist()
    path = store.file(*TITLES)
    have = {r["key"]: r for r in store.read(path).to_pylist()} if path.is_file() else {}
    wanted: dict[str, tuple[str, Any]] = {}
    for e in events:
        if e["event"] == "ProposalCreated" and e["ipfs_hash"]:
            wanted[f"ipfs:{e['ipfs_hash']}"] = ("ipfs", e["ipfs_hash"])
        elif e["item_kind"] in ("spell", "star_payload") and e["event"] in ("plot", "exec", "Plot", "Exec"):
            wanted.setdefault(f"description:{e['item_id']}", ("call", (e["item_id"], e["block_number"])))
    todo = {k: v for k, v in wanted.items() if k not in have or (retry_failed and have[k]["status"] != "ok")}
    now = int(dt.datetime.now(dt.UTC).timestamp())
    fetched = Counter()
    owned = http is None and cfg.ipfs_gateway and any(kind == "ipfs" for kind, _ in todo.values())
    if owned:
        from ch1runs.http import HttpClient

        http = HttpClient(per_second=2.0, timeout=30.0, max_retries=3)

    def save() -> None:
        store.write(_table(sorted(have.values(), key=lambda r: r["key"]), TITLES_SCHEMA), path,
                    name="source_governance_titles", params={"gateway": cfg.ipfs_gateway, "titles": len(have)})

    done, in_a_row, gave_up = 0, 0, False
    try:
        for key, (kind, arg) in sorted(todo.items()):
            title, status = None, "ok"
            if kind == "ipfs":
                if not cfg.ipfs_gateway or http is None or gave_up:
                    continue
                try:
                    title = ipfs_title(http.get(cfg.ipfs_gateway.rstrip("/") + "/" + ipfs_cid(arg)).content)
                    status = "ok" if title else "no title"
                except Exception as exc:  # a gateway that fails is recorded, never fatal
                    status = f"failed: {type(exc).__name__}"
                in_a_row = in_a_row + 1 if status.startswith("failed") else 0
                if in_a_row >= IPFS_GIVE_UP:
                    gave_up = True
                    log.warning("the IPFS gateway %s failed %d times in a row: the remaining titles are left for the "
                                "next run (set ipfs_gateway in config/governance.yaml to another gateway, and use "
                                "--retry-titles for the failed ones)", cfg.ipfs_gateway, in_a_row)
            else:
                address, block = arg
                try:
                    title = _read_string(bytes.fromhex(client.eth_call(
                        address, "0x" + encode_call("description()").hex(), block)[2:]))
                    status = "ok" if title else "no description"
                except ExecutionReverted:
                    status = "no description"  # the contract has none
                except RpcError as exc:
                    status = f"failed: {type(exc).__name__}"
            have[key] = {"key": key, "title": title, "status": status, "fetched_utc": now}
            fetched[status.split(":")[0]] += 1
            done += 1
            if done % SAVE_EVERY == 0:
                save()  # an interrupted run keeps what it fetched
    finally:
        if owned:
            http.close()
        if done:
            save()
    out = {"step": "titles", "status": "built" if done else "skipped (complete)", **dict(fetched)}
    if gave_up:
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


def is_rate_change(t: dict[str, Any]) -> bool:
    return bool(RATE_EVENTS & set(t["events"])) or any("interest_rate" in p or p.endswith("_kink")
                                                       for p in t["parameters"])


def classify(t: dict[str, Any], meta: dict[str, Any] | None, executions: dict[str, tuple], actors: dict,
             admin: dict[tuple[str, str], int]) -> tuple[str, str, str]:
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
    for address, match in ((to, "to"), (frm, "from")):
        actor = actors.get((address, match))
        if actor is not None:
            return actor.type, actor.label, f"{'target' if match == 'to' else 'sender'} {address} ({actor.source})"
    if any(t["block_number"] <= admin.get((m, to), -1) for m in t["markets"]):
        return "deployer", frm, f"the market's own admin contract {to} called directly at its launch"
    return "unknown", "", f"target {to}, sender {frm}"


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
])


def _admin_contracts(settings, txs: dict[str, dict[str, Any]]) -> dict[tuple[str, str], int]:
    """(market, admin contract) -> the last block of the market's first LAUNCH_DAYS of configuration history: its
    addresses provider and configurator (Compound v3's configurator, which all its markets share) called directly
    before then were the deployer setting it up."""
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

    inputs = [events_path, *store.files(R04), *store.files(R06_CONFIG), *store.files(R06), *store.files(R13)]
    expect = {"inputs_sha256": hashlib.sha256(",".join(str(store.manifest(p).get("sha256")) for p in inputs)
                                              .encode()).hexdigest(),
              "actors": [[a.address, a.match, a.type] for a in cfg.actors]}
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
    admin = _admin_contracts(settings, txs)
    rows = []
    for tx, t in sorted(txs.items(), key=lambda kv: (kv[1]["block_number"], kv[0])):
        m = meta.get(tx)
        caller, actor, evidence = classify(t, m, executions, actors, admin)
        gov = executions.get(tx)
        rows.append({"block_number": t["block_number"], "block_time_utc": m["block_timestamp"] if m else None,
                     "hour_utc": t["hour_utc"], "transaction_hash": tx, "markets": sorted(t["markets"]),
                     "reserves": sorted(t["reserves"]), "events": sorted(t["events"]),
                     "parameters": sorted(t["parameters"]), "changes": t["rows"], "rate_change": is_rate_change(t),
                     "tx_from": m["from_address"] if m else None, "tx_to": m["to_address"] if m else None,
                     "selector": m["selector"] if m else None, "caller_type": caller, "actor": actor or None,
                     "governance_contract": gov[0] if gov else None, "governance_kind": gov[1] if gov else None,
                     "governance_id": gov[2] if gov else None, "evidence": evidence})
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


def build_proposals(settings, store, *, force: bool = False) -> dict[str, Any]:
    events_path, actions_path = store.partition(R18_EVENTS), store.partition(R18_ACTIONS)
    titles_path = store.file(*TITLES)
    inputs = [p for p in (events_path, actions_path, titles_path) if p.is_file()]
    expect = {"inputs": {store.relative(p): store.manifest(p).get("sha256") for p in inputs}}
    out = store.partition(R18_PROPOSALS)
    if not force and store.is_complete(out, expect):
        return {"step": "proposals", "status": "skipped (complete)"}
    titles = _titles(store)
    actions = {r["transaction_hash"]: r for r in store.read(actions_path).to_pylist()} if actions_path.is_file() else {}
    items: dict[tuple[str, str, str], dict[str, Any]] = {}
    controller = (_settings(settings).contracts.get("aave_v3_payloads_controller") or "").lower()
    sent_by: dict[str, list[str]] = defaultdict(list)  # Ethereum payload id -> proposals that sent it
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
        elif name in _QUEUE:
            it["queued_utc"] = t
            for f in ("eta_utc", "deadline_utc"):
                if e[f] is not None:
                    it[f] = e[f]
        elif name in _EXEC:
            it.update(executed_utc=t, executed_tx=e["transaction_hash"], executed_block=e["block_number"])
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
    proposal_titles = {it["id"]: it.get("title") for k, it in items.items() if k[0] == "aave_v3_governance"}
    for (key, _kind, item), it in items.items():
        if key == "aave_v3_payloads_controller":
            for p in sent_by.get(item, []):
                it["linked"].add(f"proposal {p}")
                it.setdefault("title", None)
                if not it["title"]:
                    it["title"] = proposal_titles.get(p)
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
    out.append(build_actions(settings, store, force=force))
    out.append(build_proposals(settings, store, force=force))
    out.append(build_incidents(settings, client, store, force=force))
    return out
