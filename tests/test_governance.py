"""Chunk 6, R18: governance logs on a fake chain (an Aave v3 proposal and its payload, a Compound proposal, a Sky
spell and a Spark payload through StarGuard), and configuration changes (R04, R06, written directly) with their
transactions (R13), classified by who made them."""

import dataclasses
import datetime as dt
import json

import pytest
from eth_abi import encode

from ch1runs.abi import AAVE_EXECUTION_ACTION, parse_event, selector
from ch1runs.comet import R06, R06_CONFIG, R06_CONFIG_SCHEMA, R06_SCHEMA
from ch1runs.config import Incident, Source, _load_incidents
from ch1runs.decode import R04, R04_SCHEMA
from ch1runs.governance import (
    AAVE_V3_CORE,
    AAVE_V3_PAYLOADS,
    COMPOUND,
    PAUSE_CALLS,
    R18_ACTIONS,
    R18_EVENTS,
    R18_EVENTS_SCHEMA,
    R18_INCIDENTS,
    R18_PROPOSALS,
    STARGUARD,
    TITLES,
    _table,
    build_governance,
    description_title,
    fetch_titles,
    ipfs_cid,
    ipfs_title,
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
GUARDIAN = "0x2cfe3ec4d5a6811f4b8067f0de7e47dfa938aa30"
SPELL, ACTION, STAR_PAYLOAD = "0x" + "5e" * 20, "0x" + "ac" * 20, "0x" + "57" * 20
EOA, OTHER = "0x" + "e0" * 20, "0x" + "0e" * 20
USDC, WETH = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
IPFS = "0x" + "1c" * 32


def ev(declarations, name):
    return next(parse_event(d) for d in declarations if d.startswith(name + "("))


def t(x):
    return "0x" + word(x)


def tx(n):
    return "0x" + f"{n:064x}"


class Client(FakeClient):
    """The fake chain, answering eth_getTransactionByHash for the transactions it knows."""

    def __init__(self, chain, txs):
        super().__init__(chain)
        self.txs = txs

    def batch(self, requests, *, allow_null=False):
        out = []
        for method, params in requests:
            assert method == "eth_getTransactionByHash"
            block = self.txs.get(params[0])
            out.append({"blockNumber": hex(block)} if block else None)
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
                                 "sexec": (3, 1), "unknown": (2, 20), "pause": (2, 21)}.items()}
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
    client = Client(chain, {tx(14): b["deploy"]})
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
    store.write(table([{**common(tx(18), b["bravo_x"], "comet_usdc", "0x" + "c3" * 20, "SetSupplyKink"),
                        "contract_role": "configurator", "parameter": "supply_kink", "args_json": "{}"}],
                      R06_CONFIG_SCHEMA), store.partition(R06_CONFIG, market="comet_usdc", month="2024-03"),
                name="R06_config")
    store.write(table([{**common(tx(20), b["pause"], "comet_usdc", "0x" + "c3" * 20, "PauseAction"),
                        "supply_paused": True}], R06_SCHEMA),
                store.partition(R06, market="comet_usdc", month="2024-03"), name="R06")
    meta = [(h, block, f, to) for h, block, _m, _a, _e, _p, f, to in changes] + [
        (tx(18), b["bravo_x"], EOA, BRAVO), (tx(20), b["pause"], EOA, OTHER)]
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

    def get(self, url):
        self.urls.append(url)
        return type("R", (), {"content": self.body})()


def test_helpers():
    # the CIDv0 of a known digest, as IPFS computes it (sha256 of the empty file)
    assert ipfs_cid("0xe3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == \
        "QmdfTbBqBPQ7VNxZEYEj14VmRuZBkqFbiwReogJgS1zR1n"
    assert ipfs_title(b'{"title": "  Raise   caps ", "author": "x"}') == "Raise caps"
    assert ipfs_title(b"---\ntitle: Freeze CRV\nauthor: y\n---\nbody") == "Freeze CRV"
    assert ipfs_title(b"not json") is None
    assert description_title("\n\n# Title one\nbody") == "Title one"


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
    assert http.urls == ["https://ipfs.io/ipfs/" + ipfs_cid(IPFS)]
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
                      tx(18): ("vote", "compound_governor_bravo"), tx(20): ("unknown", None)}
    assert actions[tx(12)]["actor"].startswith("Aave Risk Council")
    assert actions[tx(18)]["rate_change"] and actions[tx(13)]["rate_change"] and not actions[tx(12)]["rate_change"]
    assert actions[tx(20)]["events"] == ["PauseAction"]

    inc = store.read(store.partition(R18_INCIDENTS)).to_pylist()
    assert inc[0]["first_tx_block"] == b["deploy"] and len(inc[0]["sources"]) == 2
    assert qa_governance(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_governance.json").read_text())
    assert check(report, "rate parameters")["detail"].startswith("0 of 3 rate changes")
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
    rows = [{"protocol": "aave", "contract_key": "aave_v3_governance", "contract": CORE, "block_number": 100 + i,
             "block_time_utc": dt.datetime(2024, 3, 1, tzinfo=dt.UTC), "transaction_hash": f"0x{i:064x}",
             "transaction_index": 0, "log_index": 0, "event": "ProposalCreated", "item_kind": "proposal",
             "item_id": str(i), "ipfs_hash": f"0x{i + 1:064x}"} for i in range(n)]
    store.write(_table(rows, R18_EVENTS_SCHEMA), store.partition(R18_EVENTS), name="R18_governance_events")


def test_titles_leave_a_failing_gateway_and_keep_what_they_fetched(settings, store):
    s = dataclasses.replace(settings, governance=dataclasses.replace(settings.governance,
                                                                     ipfs_gateway="https://gw.example/ipfs/"))
    _proposals(store, 25)

    class Down:
        calls = 0

        def get(self, url):
            Down.calls += 1
            raise RuntimeError("gateway down")

    out = fetch_titles(s, None, store, Down())
    assert out["ipfs_gave_up"] and Down.calls == 10  # ten failures in a row, then the gateway is left alone
    titles = store.read(store.file(*TITLES)).to_pylist()
    assert len(titles) == 10 and {t["status"] for t in titles} == {"failed: RuntimeError"}
    assert fetch_titles(s, None, store, FakeHttp(b'{"title": "T"}'))["ok"] == 15  # the ones not tried
    assert fetch_titles(s, None, store, FakeHttp(b'{"title": "T"}'), retry_failed=True)["ok"] == 10
    assert {t["status"] for t in store.read(store.file(*TITLES)).to_pylist()} == {"ok"}

    class RunsOut:
        calls = 0

        def get(self, url):
            RunsOut.calls += 1
            if RunsOut.calls > 3:
                raise AllowanceExhausted("HTTP 402", code=402)
            return type("R", (), {"content": b'{"title": "U"}'})()

    store.file(*TITLES).unlink()
    with pytest.raises(AllowanceExhausted):
        fetch_titles(s, None, store, RunsOut())
    assert [t["title"] for t in store.read(store.file(*TITLES)).to_pylist()] == ["U"] * 3  # kept when stopped
