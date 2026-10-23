"""Chunk 6, R18: governance logs on a fake chain (an Aave v3 proposal and its payload, a Compound proposal, a Sky
spell and a Spark payload through StarGuard), and configuration changes (R04, R06, written directly) with their
transactions (R13), classified by who made them."""

import dataclasses
import datetime as dt
import hashlib
import json
import time

import pytest
from eth_abi import encode

from ch1runs import governance
from ch1runs.abi import AAVE_EXECUTION_ACTION, parse_event, selector
from ch1runs.comet import R06, R06_CONFIG, R06_CONFIG_SCHEMA, R06_SCHEMA
from ch1runs.config import Incident, Source, _load_incidents
from ch1runs.decode import R04, R04_SCHEMA
from ch1runs.governance import (
    AAVE_V3_CORE,
    AAVE_V3_PAYLOADS,
    COMPOUND,
    FORWARD,
    PAUSE_CALLS,
    R18_ACTIONS,
    R18_EVENTS,
    R18_EVENTS_SCHEMA,
    R18_INCIDENTS,
    R18_PROPOSALS,
    STARGUARD,
    TITLES,
    TITLES_SCHEMA,
    IpfsError,
    IpfsReader,
    _pause_row,
    _table,
    _varint,
    build_governance,
    build_proposals,
    decode_multisend,
    description_title,
    fetch_titles,
    ipfs_cid,
    ipfs_title,
    unixfs_block,
    unixfs_file,
)
from ch1runs.qa_sources import qa_governance
from ch1runs.rpc import AllowanceExhausted
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.tx_meta import R13, R13_SCHEMA
from ch1runs.util import UTC, to_unix

from conftest import FakeChain, FakeClient, raw_log, utc, word

PC = "0xdabad81af85554e9ae636395611c58f7ec1aaec5"
CORE = "0x9aee0b04504cef83a65ac3f0e838d0593bcb2bc7"
BRAVO = "0xc0da02939e1441f497fd74f78ce7decb17b66529"
PAUSE = "0xbe286431454714f511008713973d3b053a2d38f3"
STAR = "0x6605aa120fe8b656482903e7757babf56947e45e"
COUNCIL = "0x47c71dfeb55ebaa431ae3fbf99ea50e0d3d30fa8"
REGISTRY = "0x6593c7de001fc8542bb1703532ee1e5aa0d458fd"
MULTISEND = "0x40a2accbd92bca938b02010e17a5b8929b49130d"  # Safe's MultiSendCallOnly 1.3.0
PROXY_ADMIN = "0x1ec63b5883c3481134fd50d5daebc83ecd2e8779"  # Compound's CometProxyAdmin
GUARDIAN = "0x2cfe3ec4d5a6811f4b8067f0de7e47dfa938aa30"
SPELL, ACTION, STAR_PAYLOAD = "0x" + "5e" * 20, "0x" + "ac" * 20, "0x" + "57" * 20
EOA, OTHER = "0x" + "e0" * 20, "0x" + "0e" * 20
USDC, WETH = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
DOC = b'{"title": "Raise USDC kink on Core"}'  # the proposal's IPFS document


def digest(body):
    """The on-chain ipfsHash of a one-block document: the SHA-256 of its dag-pb block."""
    return "0x" + hashlib.sha256(unixfs_block(body)).hexdigest()


IPFS = digest(DOC)


def ev(declarations, name):
    return next(parse_event(d) for d in declarations if d.startswith(name + "("))


def t(x):
    return "0x" + word(x)


def multisend(calls):
    """The input of multiSend(bytes) for calls [(to, data)]: each packed as operation, to, value, length, data."""
    packed = b"".join(b"\x00" + bytes.fromhex(to[2:]) + (0).to_bytes(32, "big") + len(data).to_bytes(32, "big") + data
                      for to, data in calls)
    return "0x" + (selector("multiSend(bytes)") + encode(["bytes"], [packed])).hex()


def tx(n):
    return "0x" + f"{n:064x}"


class Client(FakeClient):
    """The fake chain, answering eth_getTransactionByHash for the transactions it knows."""

    def __init__(self, chain, txs, inputs=None):
        super().__init__(chain)
        self.txs, self.inputs = txs, inputs or {}

    def batch(self, requests, *, allow_null=False):
        out = []
        for method, params in requests:
            assert method == "eth_getTransactionByHash"
            block = self.txs.get(params[0])
            out.append({"blockNumber": hex(block), "input": self.inputs.get(params[0], "0x")} if block else None)
        return out


def world(settings, store, *, unknown_rate=False, incidents=None):
    s = dataclasses.replace(settings, comets={"comet_usdc": settings.comets["comet_usdc"]},
                            history_start=dt.date(2024, 3, 1), state_start=dt.date(2024, 3, 1),
                            extraction_end=dt.date(2024, 3, 3), comet_history_start=dt.date(2024, 3, 1))
    gov = dataclasses.replace(s.governance, contracts={k: v for k, v in s.governance.contracts.items()
                                                       if k in ("aave_v3_governance", "aave_v3_payloads_controller",
                                                                "compound_governor_bravo", "sky_pause",
                                                                "spark_starguard")})
    s = dataclasses.replace(s, governance=gov, incidents=incidents if incidents is not None else ())
    chain = FakeChain(utc(2024, 2, 29, 20), days=5)

    def blk(d, h):
        target = to_unix(utc(2024, 3, d, h))
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= target)

    b = {k: blk(*v) for k, v in {"created": (1, 2), "queued": (1, 5), "sent": (1, 6), "payload": (1, 1),
                                 "pq": (1, 7), "pexec": (2, 8), "council": (1, 9), "oracle": (1, 11),
                                 "deploy": (1, 3), "guardian": (2, 3), "bravo": (1, 4), "bravo_q": (1, 12),
                                 "bravo_x": (2, 13), "plot": (1, 14), "cast": (2, 15), "splot": (2, 16),
                                 "sexec": (3, 1), "unknown": (2, 20), "pause": (2, 21), "batch": (2, 5),
                                 "admin": (1, 10)}.items()}
    pc_created, pc_queued, pc_exec = (ev(AAVE_V3_PAYLOADS, n) for n in ("PayloadCreated", "PayloadQueued",
                                                                         "PayloadExecuted"))
    created, queued, executed, sent = (ev(AAVE_V3_CORE, n) for n in ("ProposalCreated", "ProposalQueued",
                                                                     "ProposalExecuted", "PayloadSent"))
    c_created, c_queued, c_exec = (ev(COMPOUND, n) for n in ("ProposalCreated", "ProposalQueued", "ProposalExecuted"))
    s_plot, s_exec = ev(STARGUARD, "Plot"), ev(STARGUARD, "Exec")
    actions = encode([AAVE_EXECUTION_ACTION + "[]"], [[(ACTION, True, 1, 0, "execute()", b"")]])
    eta = chain.timestamp(b["plot"]) + 16 * 3600
    tag = b"\x11" * 32

    def note(name, block, index, h):
        fax = selector(PAUSE_CALLS[name]) + encode(["address", "bytes32", "bytes", "uint256"],
                                                   [ACTION, tag, b"\x01", eta])
        topic0 = "0x" + selector(PAUSE_CALLS[name]).hex() + "00" * 28
        return raw_log(block, index, PAUSE, [topic0, t(SPELL), t(ACTION), "0x" + tag.hex()],
                       "0x" + encode(["uint256", "bytes"], [0, fax]).hex(), tx=h)

    description = "# Raise USDC's supply kink\nLonger text."
    compound_data = encode(["uint256", "address", "address[]", "uint256[]", "string[]", "bytes[]", "uint256",
                            "uint256", "string"], [300, EOA, [], [], [], [], 1, 2, description])
    logs = [
        raw_log(b["created"], 1, CORE, [created.topic0, t(10), t(EOA), t(1)], "0x" + IPFS[2:], tx=tx(1)),
        raw_log(b["queued"], 1, CORE, [queued.topic0, t(10)], "0x" + word(5) + word(0), tx=tx(2)),
        raw_log(b["sent"], 1, CORE, [executed.topic0, t(10)], "0x", tx=tx(3)),
        raw_log(b["sent"], 2, CORE, [sent.topic0, t(10), t(PC), t(1)], "0x" + word(5) + word(0) + word(1), tx=tx(3)),
        raw_log(b["payload"], 1, PC, [pc_created.topic0, t(5), t(EOA), t(1)], "0x" + actions.hex(), tx=tx(4)),
        raw_log(b["pq"], 1, PC, [pc_queued.topic0], "0x" + word(5), tx=tx(5)),
        raw_log(b["pexec"], 9, PC, [pc_exec.topic0], "0x" + word(5), tx=tx(11)),
        raw_log(b["bravo"], 1, BRAVO, [c_created.topic0], "0x" + compound_data.hex(), tx=tx(6)),
        raw_log(b["bravo_q"], 1, BRAVO, [c_queued.topic0], "0x" + word(300) + word(chain.timestamp(b["bravo_q"]) + 7200),
                tx=tx(7)),
        raw_log(b["bravo_x"], 9, BRAVO, [c_exec.topic0], "0x" + word(300), tx=tx(18)),
        note("plot", b["plot"], 1, tx(8)),
        note("exec", b["cast"], 9, tx(15)),
        raw_log(b["splot"], 1, STAR, [s_plot.topic0, t(STAR_PAYLOAD)],
                "0x" + "22" * 32 + word(chain.timestamp(b["splot"]) + 86400), tx=tx(9)),
        raw_log(b["sexec"], 9, STAR, [s_exec.topic0, t(STAR_PAYLOAD)], "0x", tx=tx(16)),
    ]
    exec_tx = selector("execTransaction(address,uint256,bytes,uint8,uint256,uint256,uint256,address,address,bytes)")
    client = Client(chain, {tx(14): b["deploy"], tx(22): b["batch"]},
                    {tx(22): multisend([(COUNCIL, exec_tx + b"\x01" * 40), (COUNCIL, exec_tx + b"\x02" * 40)])})
    client.logs = logs
    client.register(SPELL, selector("description()"),
                    lambda a, blk_: encode(["string"], ["2024-03-02 MakerDAO Executive Spell"]))
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)

    # configuration changes and their transactions (R04, R06, R13), written directly
    changes = [  # (tx, block, market, asset, event, parameter, sender, target)
        (tx(11), b["pexec"], "aave_core", USDC, "RateDataUpdate", "optimal_usage_ratio", EOA, PC),
        (tx(12), b["council"], "aave_core", WETH, "SupplyCapChanged", "supply_cap", EOA, COUNCIL),
        (tx(13), b["oracle"], "aave_prime", WETH, "RateDataUpdate", "variable_rate_slope2", EOA, REGISTRY),
        (tx(14), b["deploy"], "aave_core", USDC, "ReserveInitialized", None, EOA, None),
        (tx(15), b["cast"], "sparklend", USDC, "ReserveFrozen", "frozen", EOA, SPELL),
        (tx(16), b["sexec"], "sparklend", WETH, "SupplyCapChanged", "supply_cap", EOA, OTHER),
        (tx(17), b["guardian"], "aave_core", WETH, "ReserveFrozen", "frozen", EOA, GUARDIAN),
        (tx(22), b["batch"], "aave_core", USDC, "RateDataUpdate", "variable_rate_slope1", EOA, MULTISEND),
    ]
    if unknown_rate:
        changes.append((tx(19), b["unknown"], "aave_core", WETH, "RateDataUpdate", "base_variable_borrow_rate", EOA,
                        OTHER))
    hour = hidx.hour_of

    def common(h, block, market, contract, event, index=3):
        return {"market": market, "block_number": block, "hour_utc": int(hour([block])[0]), "transaction_hash": h,
                "transaction_index": 1, "log_index": index, "contract": contract, "event": event}

    r04 = [{**common(h, block, m, "0x" + "c1" * 20, e), "contract_role": "configurator", "asset": a, "parameter": p,
            "args_json": "{}"} for h, block, m, a, e, p, _f, _t in changes]
    by_market: dict[str, list] = {}
    for r in r04:
        by_market.setdefault(r["market"], []).append(r)
    for m, rows in by_market.items():
        store.write(table(rows, R04_SCHEMA), store.partition(R04, market=m, month="2024-03"), name="R04")
    store.write(table([{**common(tx(21), b["admin"], "comet_usdc", "0x" + "c3" * 20, "AdminChanged"),
                        "contract_role": "comet", "parameter": "admin",
                        "args_json": json.dumps({"newAdmin": PROXY_ADMIN, "previousAdmin": "0x" + "00" * 20})},
                       {**common(tx(18), b["bravo_x"], "comet_usdc", "0x" + "c3" * 20, "SetSupplyKink"),
                        "contract_role": "configurator", "parameter": "supply_kink", "args_json": "{}"}],
                      R06_CONFIG_SCHEMA), store.partition(R06_CONFIG, market="comet_usdc", month="2024-03"),
                name="R06_config")
    store.write(table([{**common(tx(20), b["pause"], "comet_usdc", "0x" + "c3" * 20, "PauseAction"),
                        "supply_paused": True}], R06_SCHEMA),
                store.partition(R06, market="comet_usdc", month="2024-03"), name="R06")
    meta = [(h, block, f, to) for h, block, _m, _a, _e, _p, f, to in changes] + [
        (tx(18), b["bravo_x"], EOA, BRAVO), (tx(20), b["pause"], EOA, OTHER), (tx(21), b["admin"], EOA, PROXY_ADMIN)]
    store.write(table([{"block_number": block, "block_timestamp": chain.timestamp(block), "transaction_index": 1,
                        "transaction_hash": h, "from_address": f, "to_address": to, "selector": "0x12345678",
                        "value_wei": 0, "gas_limit": 1, "effective_gas_price": 1, "base_fee_per_gas": 1, "gas_used": 1,
                        "status": 1, "transaction_type": 2, "lending_logs": [], "markets": [], "source": "bigquery"}
                       for h, block, f, to in meta], R13_SCHEMA), store.partition(R13, month="2024-03"), name="R13")
    return s, client, hidx, b


def table(rows, schema):
    import pyarrow as pa

    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


def incident(first_tx, start):
    sources = (Source("Rekt", "A", dt.date(2024, 3, 1), "https://rekt.news/a"),
               Source("CoinDesk", "B", dt.date(2024, 3, 1), "https://www.coindesk.com/b"))
    return Incident("test_incident", "A test incident", start, sources, first_tx)


def check(report, text):
    return next(c for c in report["checks"] if text in c["check"])


class FakeHttp:
    def __init__(self, body):
        self.body = body
        self.urls = []

    def get(self, url, params=None, **kw):
        self.urls.append(url)
        return type("R", (), {"content": self.body})()


class Resp:
    def __init__(self, status, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}


class Gateway:
    """A fake IPFS gateway with these documents: each sent as the file (`mode="file"`), as its block (`"raw"`) or as
    other bytes (`"wrong"`); 404 for any other CID. `answer(n)` may replace the n-th answer (a Resp) or raise."""

    def __init__(self, docs, mode="file", answer=None):
        self.docs = {ipfs_cid(digest(b)): b for b in docs}
        self.mode, self.answer, self.urls = mode, answer, []

    def get(self, url, params=None, **kw):
        self.urls.append(url)
        if self.answer and (r := self.answer(len(self.urls))) is not None:
            return r
        body = self.docs.get(url.rsplit("/", 1)[1])
        if body is None:
            return Resp(404)
        return Resp(200, {"file": body, "raw": unixfs_block(body), "wrong": body + b" "}[self.mode])


class Web:
    """Several fake gateways, by host."""

    def __init__(self, **gateways):
        self.gateways = gateways

    def get(self, url, params=None, **kw):
        return self.gateways[url.split("/")[2]].get(url, params, **kw)


def fast(monkeypatch):
    monkeypatch.setattr(governance, "IPFS_PER_SECOND", 1000.0)  # no pacing in tests


def test_helpers():
    # the CIDv0 of a known digest, as IPFS computes it (sha256 of the empty file)
    assert ipfs_cid("0xe3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == \
        "QmdfTbBqBPQ7VNxZEYEj14VmRuZBkqFbiwReogJgS1zR1n"
    assert ipfs_title(b'{"title": "  Raise   caps ", "author": "x"}') == "Raise caps"
    assert ipfs_title(b"---\ntitle: Freeze CRV\nauthor: y\n---\nbody") == "Freeze CRV"
    assert ipfs_title(b"not json") is None
    assert description_title("\n\n# Title one\nbody") == "Title one"


def test_documents_are_encoded_as_ipfs_encodes_them():
    # the CIDs that `ipfs add` gives these files (IPFS's own examples)
    assert ipfs_cid(digest(b"hello world\n")) == "QmT78zSuBmuS4z925WZfrqQ1qHaJ56DQaTfyMUF7F8ff5o"
    assert ipfs_cid(digest(b"")) == "QmbFMke1KXqnYyBBWxB74N4c5SBnJMVAiMNRcGu6x1AwQH"
    # Aave v3 proposal 300 (Ethereum): its ipfsHash on chain, and the CID of its text in BGD's governance cache
    assert ipfs_cid("0x2ca79386fa0a3522378c246e869033e49c153e99b23d4519a3f90e8efef9e191") == \
        "QmRLxrTbNk91gQQv65DDJsCkXNbuBQJwUfLaGxFekg8Ezk"
    assert unixfs_file(unixfs_block(b"abc")) == (b"abc", [])
    assert governance._cid_text(b"\x00" * 32, True).startswith("bafkrei")  # CIDv1, raw, SHA-256, base32
    with pytest.raises(ValueError, match="not a file"):
        unixfs_file(b"\x0a\x02\x08\x01")  # a directory


def test_the_reader_keeps_only_bytes_that_match_the_hash(monkeypatch):
    fast(monkeypatch)
    one, two = b'{"title": "One"}', b"---\ntitle: Two\n---\nbody"
    web = Web(**{"a.example": Gateway([one, two], "wrong"), "b.example": Gateway([one], "raw"),
                 "c.example": Gateway([one, two])})
    reader = IpfsReader(web, ["https://a.example/ipfs/", "https://b.example/ipfs", "https://c.example/ipfs/"])
    assert reader.document(bytes.fromhex(digest(one)[2:])) == one  # a sends other bytes; b's block matches
    assert reader.document(bytes.fromhex(digest(two)[2:])) == two  # b has none; c sends the file, which matches
    assert reader.served == {"b.example": 1, "c.example": 1}
    with pytest.raises(IpfsError, match=r"^a\.example HTTP 404; b\.example HTTP 404; c\.example HTTP 404$"):
        reader.document(bytes.fromhex(digest(b"three")[2:]))

    def down(n):
        raise TimeoutError

    reader = IpfsReader(Web(**{"a.example": Gateway([one], answer=down), "b.example": Gateway([one], "wrong")}),
                        ["https://a.example/ipfs/", "https://b.example/ipfs/"])
    with pytest.raises(IpfsError, match=r"^a\.example TimeoutError; b\.example sent bytes that do not match"):
        reader.document(bytes.fromhex(digest(one)[2:]))


def test_the_reader_joins_a_file_of_several_blocks(monkeypatch):
    fast(monkeypatch)
    leaf1, leaf2 = unixfs_block(b"first half, "), b"second half"  # a dag-pb leaf, and a raw one (CIDv1)
    d1, d2 = hashlib.sha256(leaf1).digest(), hashlib.sha256(leaf2).digest()

    def link(cid, size):
        body = b"\x0a" + _varint(len(cid)) + cid + b"\x12\x00\x18" + _varint(size)
        return b"\x12" + _varint(len(body)) + body

    data = b"\x08\x02\x18" + _varint(23) + b"\x20" + _varint(12) + b"\x20" + _varint(11)
    root = link(b"\x12\x20" + d1, len(leaf1)) + link(b"\x01\x55\x12\x20" + d2, len(leaf2)) + \
        b"\x0a" + _varint(len(data)) + data
    d0 = hashlib.sha256(root).digest()
    blocks = {governance._cid_text(d0, False): root, governance._cid_text(d1, False): leaf1,
              governance._cid_text(d2, True): leaf2}

    class Blocks:
        def get(self, url, params=None, **kw):
            assert params == {"format": "raw"}
            block = blocks.get(url.rsplit("/", 1)[1])
            return Resp(200, block) if block else Resp(404)

    assert IpfsReader(Blocks(), ["https://blocks.example/ipfs/"]).document(d0) == b"first half, second half"


def test_the_reader_rests_a_gateway_that_asks_for_fewer_requests(monkeypatch):
    fast(monkeypatch)
    one = b'{"title": "One"}'
    busy = Gateway([one], answer=lambda n: Resp(429, headers={"retry-after": "0"}) if n == 1 else None)
    assert IpfsReader(busy, ["https://busy.example/ipfs/"]).document(bytes.fromhex(digest(one)[2:])) == one
    assert len(busy.urls) == 2
    always = Gateway([one], answer=lambda n: Resp(429, headers={"retry-after": "0"}))
    with pytest.raises(IpfsError, match="HTTP 429"):
        IpfsReader(always, ["https://busy.example/ipfs/"]).document(bytes.fromhex(digest(one)[2:]))
    assert len(always.urls) == governance.IPFS_TRIES  # asked after each rest, then left for the next gateway


def test_a_node_of_ones_own_is_given_more():
    local = governance._Gateway("http://127.0.0.1:8080/ipfs/", "127.0.0.1:8080", 2.0)
    public = governance._Gateway("https://g.example/ipfs/", "g.example", 2.0)
    assert (local.rate, local.timeout[1]) == (governance.IPFS_LOCAL_PER_SECOND, governance.IPFS_LOCAL_TIMEOUT)
    assert (public.rate, public.timeout[1]) == (2.0, governance.IPFS_TIMEOUT)


def test_a_gateway_is_slowed_at_each_429_and_sped_up_again():
    g = governance._Gateway("https://g.example/ipfs/", "g.example", 2.0)
    assert g.refused(30) and g.rate == 1.0 and 29 < g.free_in() <= 30  # rests as long as it asks, then half as fast
    assert not g.refused(30) and g.rate == 1.0  # another worker's 429 within the same rest: no second halving
    assert g.refused(60) and g.rate == 0.5  # a longer rest asked for: halved again
    for _ in range(20):
        g.answered()
    assert g.rate == 0.75  # 20 answers in a row: half as fast again, up to where it started
    for _ in range(10):
        g.refused(1e6 + _)
    assert g.rate == governance.IPFS_MIN_PER_SECOND


def test_the_reader_leaves_out_gateways_it_cannot_reach_or_that_ask_for_long_rests(monkeypatch):
    fast(monkeypatch)
    docs = [b'{"title": "Doc %d"}' % i for i in range(8)]

    def refuse(n):
        raise ConnectionError("no route")

    down = Gateway(docs, answer=refuse)
    banned = Gateway(docs, answer=lambda n: Resp(429, headers={"retry-after": "3600"}))
    good = Gateway(docs)
    reader = IpfsReader(Web(**{"down.example": down, "banned.example": banned, "good.example": good}),
                        ["https://down.example/ipfs/", "https://banned.example/ipfs/", "https://good.example/ipfs/"])
    for body in docs:
        assert reader.document(bytes.fromhex(digest(body)[2:])) == body
    assert len(down.urls) == governance.IPFS_CONNECT_FAILS and len(banned.urls) == 1  # then left out
    assert reader.left_out() == {"down.example": "not reached 5 times in a row",
                                 "banned.example": "asked for a rest of 60 min"}
    assert reader.counts() == {"good.example": 8}
    with pytest.raises(IpfsError, match=r"^good\.example HTTP 404; down\.example left out; banned\.example left out$"):
        reader.document(bytes.fromhex(digest(b"none")[2:]))


def test_the_reader_asks_a_resting_gateway_last(monkeypatch):
    fast(monkeypatch)
    one = b'{"title": "One"}'
    first, second = Gateway([one]), Gateway([one])
    reader = IpfsReader(Web(**{"first.example": first, "second.example": second}),
                        ["https://first.example/ipfs/", "https://second.example/ipfs/"])
    reader.gateways[0].refused(120)  # resting for two minutes
    assert reader.document(bytes.fromhex(digest(one)[2:])) == one
    assert (len(first.urls), len(second.urls)) == (0, 1)


def test_governance_offline(settings, store):
    s, client, hidx, b = world(settings, store)
    start = dt.datetime.fromtimestamp(client.chain.timestamp(b["deploy"]), UTC)
    s = dataclasses.replace(s, incidents=(incident(tx(14), start),))
    out = build_governance(s, client, store, hidx, titles=False)
    assert all(o["status"] == "built" for o in out), out
    events = store.read(store.partition(R18_EVENTS)).to_pylist()
    assert len(events) == 14
    note = next(e for e in events if e["event"] == "plot")
    assert (note["item_id"], note["spell_action"], note["item_kind"]) == (SPELL, ACTION, "spell")

    http = FakeHttp(b'{"title": "Raise USDC kink on Core"}')
    assert fetch_titles(s, client, store, http)["ok"] == 2  # the proposal's IPFS document and the spell's description
    assert http.urls == ["http://127.0.0.1:8080/ipfs/" + ipfs_cid(IPFS)]  # the first gateway: a node of one's own
    out = build_governance(s, client, store, hidx, titles=False)
    assert [o["status"] for o in out if o["step"] == "proposals"] == ["built"]

    props = {(p["governor"], p["id"]): p for p in store.read(store.partition(R18_PROPOSALS)).to_pylist()}
    payload = props[("aave_v3_payloads_controller", "5")]
    assert payload["linked"] == ["proposal 10"] and payload["title"] == "Raise USDC kink on Core"
    assert (payload["markets_changed"], payload["reserves_changed"], payload["config_changes"]) == \
        (["aave_core"], [f"aave_core:{USDC}"], 1)
    proposal = props[("aave_v3_governance", "10")]
    assert proposal["linked"] == [f"payload 1:{PC}:5"] and proposal["created_utc"] < proposal["queued_utc"]
    bravo = props[("compound_governor_bravo", "300")]
    assert (bravo["title"], bravo["markets_changed"]) == ("Raise USDC's supply kink", ["comet_usdc"])
    assert bravo["executed_utc"] > bravo["eta_utc"]
    spell = props[("sky_pause", SPELL)]
    assert (spell["title"], spell["spell_action"]) == ("2024-03-02 MakerDAO Executive Spell", ACTION)
    assert spell["queued_utc"] < spell["eta_utc"] < spell["executed_utc"]
    star = props[("spark_starguard", STAR_PAYLOAD)]
    assert star["executed_utc"] < star["deadline_utc"] and star["markets_changed"] == ["sparklend"]

    actions = {a["transaction_hash"]: a for a in store.read(store.partition(R18_ACTIONS)).to_pylist()}
    caller = {h: (a["caller_type"], a["governance_contract"]) for h, a in actions.items()}
    assert caller == {tx(11): ("vote", "aave_v3_payloads_controller"), tx(12): ("steward", None),
                      tx(13): ("risk_oracle", None), tx(14): ("deployer", None), tx(15): ("vote", "sky_pause"),
                      tx(16): ("vote", "spark_starguard"), tx(17): ("guardian", None),
                      tx(18): ("vote", "compound_governor_bravo"), tx(20): ("unknown", None),
                      tx(21): ("deployer", None), tx(22): ("steward", None)}
    assert actions[tx(22)]["inner_targets"] == [COUNCIL] and "multi_send_call_only_1_3_0" in actions[tx(22)]["evidence"]
    assert "admin contract" in actions[tx(21)]["evidence"]
    assert actions[tx(12)]["actor"].startswith("Aave Risk Council")
    assert actions[tx(18)]["rate_change"] and actions[tx(13)]["rate_change"] and not actions[tx(12)]["rate_change"]
    assert actions[tx(20)]["events"] == ["PauseAction"]

    inc = store.read(store.partition(R18_INCIDENTS)).to_pylist()
    assert inc[0]["first_tx_block"] == b["deploy"] and len(inc[0]["sources"]) == 2
    assert qa_governance(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_governance.json").read_text())
    assert check(report, "rate parameters")["detail"].startswith("0 of 4 rate changes")
    assert report["tables"]["Unidentified callers"][0]["target"] == OTHER
    assert all(o["status"] == "skipped (complete)" for o in build_governance(s, client, store, hidx, titles=False))


def test_governance_check_wants_every_rate_change_identified(settings, store):
    s, client, hidx, b = world(settings, store, unknown_rate=True)
    start = dt.datetime.fromtimestamp(client.chain.timestamp(b["deploy"]) + 7200, UTC)  # two hours off
    s = dataclasses.replace(s, incidents=(incident(tx(14), start),))
    build_governance(s, client, store, hidx, titles=False)
    assert not qa_governance(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_governance.json").read_text())
    failed = [c["check"] for c in report["checks"] if not c["pass"]]
    assert failed == [check(report, "rate parameters")["check"], check(report, "every incident")["check"]]
    assert report["tables"]["Unidentified callers"][0]["rate_changes"] == 1


def test_the_incident_list_loads(settings):
    incidents = {i.key: i for i in settings.incidents}
    assert len(incidents) == 8 and all(len(i.sources) >= 2 for i in incidents.values())
    assert [i.start for i in settings.incidents] == sorted(i.start for i in settings.incidents)
    assert {i.episode for i in incidents.values()} <= {e.key for e in settings.episodes}
    rs = incidents["rseth_kelp_2026_04_18"]
    assert rs.start == dt.datetime(2026, 4, 18, 17, 35, tzinfo=dt.UTC)
    assert rs.first_tx == "0x1ae232da212c45f35c1525f851e4c41d529bf18af862d9ce9fd40bf709db4222"
    assert incidents["radiant_2024_10_16"].first_tx is None and incidents["radiant_2024_10_16"].sources[0].date is None
    assert {k for k, i in incidents.items() if i.first_tx} == {"bybit_hack_2025_02_21", "balancer_v2_2025_11_03",
                                                              "wsteth_capo_2026_03_10", "rseth_kelp_2026_04_18"}


def test_incident_rules(settings):
    ep = settings.episodes
    src = {"publisher": "a", "url": "https://a.example", "date": "2026-04-18"}
    one = {"title": "t", "start": "2026-04-18T17:35:00Z", "sources": [src]}
    with pytest.raises(SystemExit, match="at least two sources"):
        _load_incidents({"incidents": {"x": one}}, ep)
    two = {**one, "sources": [src, src]}
    with pytest.raises(SystemExit, match="not a market"):
        _load_incidents({"incidents": {"x": {**two, "markets": ["aave_cor"]}}}, ep, {"aave_core"})
    with pytest.raises(SystemExit, match=r"not in config/episodes\.yaml"):
        _load_incidents({"incidents": {"x": {**two, "episode": "nope"}}}, ep)
    with pytest.raises(SystemExit, match="transaction hash"):
        _load_incidents({"incidents": {"x": {**two, "first_tx": "0x12"}}}, ep)
    with pytest.raises(SystemExit, match="UTC time"):
        _load_incidents({"incidents": {"x": {**two, "start": "18 April"}}}, ep)
    (i,) = _load_incidents({"incidents": {"x": {**two, "sources": [{"publisher": "a", "url": "u"}] * 2}}}, ep)
    assert i.sources[0].date is None and i.start == dt.datetime(2026, 4, 18, 17, 35, tzinfo=dt.UTC)


def _proposals(store, n):
    docs = [b'{"title": "Proposal %d"}' % i for i in range(n)]
    rows = [{"protocol": "aave", "contract_key": "aave_v3_governance", "contract": CORE, "block_number": 100 + i,
             "block_time_utc": dt.datetime(2024, 3, 1, tzinfo=dt.UTC), "transaction_hash": f"0x{i:064x}",
             "transaction_index": 0, "log_index": 0, "event": "ProposalCreated", "item_kind": "proposal",
             "item_id": str(i), "ipfs_hash": digest(docs[i])} for i in range(n)]
    store.write(_table(rows, R18_EVENTS_SCHEMA), store.partition(R18_EVENTS), name="R18_governance_events")
    return docs


def _one_gateway(settings):
    return dataclasses.replace(settings, governance=dataclasses.replace(settings.governance,
                                                                        ipfs_gateways=("https://gw.example/ipfs/",)))


def test_titles_leave_failing_gateways_and_keep_what_they_fetched(settings, store, monkeypatch):
    fast(monkeypatch)
    monkeypatch.setattr(governance, "IPFS_WORKERS", 1)  # one at a time, so that the count is known
    s, docs = _one_gateway(settings), _proposals(store, 40)

    def timing_out(n):
        time.sleep(0.01)
        return Resp(504)

    out = fetch_titles(s, None, store, Gateway(docs, answer=timing_out))
    titles = store.read(store.file(*TITLES)).to_pylist()
    assert out["ipfs_gave_up"] and 25 <= len(titles) <= 27 and out["failed"] == len(titles)
    assert {t["status"] for t in titles} == {"failed: gw.example HTTP 504"}
    monkeypatch.setattr(governance, "IPFS_WORKERS", 4)
    out = fetch_titles(s, None, store, Gateway(docs))
    assert out["ok"] == 40 - len(titles) and out["served_by"] == {"gw.example": 40 - len(titles)}  # those not tried
    assert fetch_titles(s, None, store, Gateway(docs, "raw"), retry_failed=True)["ok"] == len(titles)
    final = store.read(store.file(*TITLES)).to_pylist()
    assert {t["status"] for t in final} == {"ok"} and {t["title"] for t in final} == {f"Proposal {i}" for i in range(40)}
    assert fetch_titles(s, None, store, Gateway(docs)) == {"step": "titles", "status": "skipped (complete)"}


def test_titles_stop_once_every_gateway_is_left_out(settings, store, monkeypatch):
    fast(monkeypatch)
    monkeypatch.setattr(governance, "IPFS_WORKERS", 1)
    s, docs = _one_gateway(settings), _proposals(store, 40)

    def refuse(n):
        raise ConnectionError("no route")

    out = fetch_titles(s, None, store, Gateway(docs, answer=refuse))
    assert out["ipfs_gave_up"] and out["left_out"] == {"gw.example": "not reached 5 times in a row"}
    titles = store.read(store.file(*TITLES)).to_pylist()
    assert len(titles) == governance.IPFS_CONNECT_FAILS  # the others are left untried for the next run, not failed
    assert fetch_titles(s, None, store, Gateway(docs), retry_failed=True)["ok"] == 40


def test_titles_are_kept_when_a_run_stops(settings, store, monkeypatch):
    fast(monkeypatch)
    monkeypatch.setattr(governance, "IPFS_WORKERS", 1)
    s, docs = _one_gateway(settings), _proposals(store, 10)

    def runs_out(n):
        if n > 3:
            raise AllowanceExhausted("HTTP 402", code=402)  # not an Exception, as an interrupt is not

    with pytest.raises(AllowanceExhausted):
        fetch_titles(s, None, store, Gateway(docs, answer=runs_out))
    titles = store.read(store.file(*TITLES)).to_pylist()
    assert len(titles) == 3 and {t["status"] for t in titles} == {"ok"}  # kept when stopped


def test_aave_v2_proposals_are_linked_to_the_payloads_they_forwarded(settings, store):
    """Governance v2.5 (November 2023 to January 2024): a v2 proposal forwards its payloads by its own calls, or by
    a payload contract's; on Ethereum the payload is queued in the transaction that executes the proposal."""
    poly = "0x401b5d0294e23637c18fcc38b1bca814cda2637c"  # Polygon's payloads controller

    def fwd(chain, controller, payload):
        return "0x" + encode(["uint256", "uint8", "address", "uint40"], [chain, 1, controller, payload]).hex()

    def row(key, event, kind, item, n, block, **kw):
        return {"protocol": "aave", "contract_key": key, "contract": CORE, "block_number": block,
                "block_time_utc": dt.datetime(2023, 11, 1, tzinfo=dt.UTC) + dt.timedelta(hours=block),
                "transaction_hash": tx(n), "transaction_index": 0, "log_index": block, "event": event,
                "item_kind": kind, "item_id": item, **kw}

    own = json.dumps({"targets": [CORE, CORE], "signatures": [FORWARD, ""],
                      "calldatas": [fwd(1, PC, 7), "0x" + selector(FORWARD).hex() + fwd(137, poly, 3)[2:]]})
    nested = json.dumps({"targets": [OTHER], "signatures": ["execute()"], "calldatas": ["0x"]})
    v2, pc = "aave_v2_governance", "aave_v3_payloads_controller"
    rows = [row(v2, "ProposalCreated", "proposal", "356", 31, 1, args_json=own, ipfs_hash=IPFS),
            *[row(v2, "ProposalCreated", "proposal", p, 31 + i, 1 + i, args_json=nested)
              for i, p in enumerate(("416", "417", "418"), start=1)],
            *[row(pc, "PayloadCreated", "payload", p, 35 + i, 5 + i) for i, p in enumerate(("7", "8", "9"))],
            row(v2, "ProposalExecuted", "proposal", "356", 40, 10), row(pc, "PayloadQueued", "payload", "7", 40, 10),
            row(v2, "ProposalExecuted", "proposal", "416", 41, 11), row(pc, "PayloadQueued", "payload", "8", 41, 11),
            row(v2, "ProposalExecuted", "proposal", "417", 42, 12), row(v2, "ProposalExecuted", "proposal", "418", 42, 12),
            row(pc, "PayloadQueued", "payload", "9", 42, 12)]
    store.write(_table(rows, R18_EVENTS_SCHEMA), store.partition(R18_EVENTS), name="R18_governance_events")
    store.write(_table([{"key": f"ipfs:{IPFS}", "title": "Forward payload 7", "status": "ok",
                         "fetched_utc": dt.datetime(2026, 10, 23, tzinfo=dt.UTC)}], TITLES_SCHEMA),
                store.file(*TITLES), name="source_governance_titles")
    assert build_proposals(settings, store)["status"] == "built"
    props = {(p["governor"], p["id"]): p for p in store.read(store.partition(R18_PROPOSALS)).to_pylist()}
    assert props[(v2, "356")]["linked"] == [f"payload 137:{poly}:3", f"payload 1:{PC}:7"]  # both its calls
    assert (props[(pc, "7")]["linked"], props[(pc, "7")]["title"]) == (["v2 proposal 356"], "Forward payload 7")
    assert props[(pc, "8")]["linked"] == ["v2 proposal 416"]  # by the transaction that queued it
    assert props[(v2, "416")]["linked"] == [f"payload 1:{PC}:8"]
    assert props[(pc, "9")]["linked"] == []  # two proposals executed in that transaction: neither is taken


def test_a_spell_call_with_dirty_padding_still_gives_its_time():
    """As 36 of the real pause notes from August 2022: the spell's call data pads its 4-byte inner `fax`
    (execute()) with bytes of code, not zeros. A strict ABI decoder refuses it; the head's words still hold."""
    from eth_abi import decode as abi_decode

    eta, tag = 1_700_000_000, b"\x22" * 32
    head = encode(["address", "bytes32", "uint256", "uint256"], [ACTION, tag, 128, eta])
    junk = bytes.fromhex("5234801561001057600080fd5b506004361061008857600035600035")[:28]  # code, where 0s belong
    inner = (4).to_bytes(32, "big") + selector("execute()") + junk
    fax = selector(PAUSE_CALLS["plot"]) + head + inner
    with pytest.raises(Exception, match=r"[Pp]adding"):
        abi_decode(["address", "bytes32", "bytes", "uint256"], fax[4:])
    topic0 = "0x" + selector(PAUSE_CALLS["plot"]).hex() + "00" * 28
    row = _pause_row({}, "plot", [topic0, t(SPELL), t(ACTION), "0x" + tag.hex()],
                     "0x" + encode(["uint256", "bytes"], [0, fax]).hex())
    assert row["eta_utc"] == eta and row["item_id"] == SPELL and row["spell_action"] == ACTION
    assert json.loads(row["args_json"])["tag"] == "0x" + tag.hex()


def test_multisend_calls_are_read():
    calls = decode_multisend(multisend([(COUNCIL, b"\x6a\x76\x12\x02" + b"\x00" * 8), (GUARDIAN, b"")]))
    assert [(c["to"], c["selector"], c["operation"]) for c in calls] == [(COUNCIL, "0x6a761202", 0), (GUARDIAN, None, 0)]
    assert decode_multisend("0x12345678") is None
    assert decode_multisend(multisend([(COUNCIL, b"\x01\x02")])[:-24]) is None  # cut into the call itself
