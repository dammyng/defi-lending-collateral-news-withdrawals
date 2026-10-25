"""Chunk 6, R15: wallet labels on a fake chain whose accounts change code over three months: a counterfactual
Safe deployed after it first received aTokens, an account that delegates by EIP-7702 between two of its events,
and contracts of every kind the labels name. The fake endpoint answers the deployless code probe as the EVM would
(the probe's bytecode itself is checked against py-evm separately; its hex is pinned below)."""

import bisect
import dataclasses
import datetime as dt
import json
from decimal import Decimal

import pyarrow as pa
import pytest
from eth_abi import decode as abi_decode
from eth_abi import encode
from eth_utils import keccak

from ch1runs.abi import selector
from ch1runs.comet import R06, R06_SCHEMA
from ch1runs.labels import (
    EMPTY_HASH,
    PROBE_CREATE,
    PROBE_RUNTIME,
    R15,
    R15_CHANGES,
    R15_CHANGES_SCHEMA,
    R15_CHECK,
    ZERO32,
    ProbeError,
    Prober,
    build_wallet_labels,
    code_key,
    code_state,
    decode_probe,
    interface_answers,
    label_at,
    probe_request,
)
from ch1runs.ledger import D1, D1_SCHEMA
from ch1runs.qa_labels import qa_labels
from ch1runs.rpc import AllowanceExhausted, RpcError, TransientRpcError
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, utc


def a(byte: str) -> str:
    return "0x" + byte * 20


EOA, SAFE, CF, DEL, DSP, DSA, AA, VAULT, CLONE, TREAS, BORROWER = (a(x) for x in (
    "a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8", "a9", "aa", "ab"))
IMPL, DELEGATE, USDC = a("b1"), a("b2"), "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
D3M = "0xafa2dd8a0594b2b24b59de405da9338c4ce23437"  # config/markets.yaml: DIRECT-SPARK-DAI's pool
SINGLETON = "0xd9db270c1b5e3bd161e8c8503c55ceabee709552"  # Safe 1.3.0
ENTRY_07 = "0x0000000071727de22e5e9d8baf0edac6f37da032"


def test_probe_bytecode_and_decoding():
    # pinned: these are the bytes run through py-evm (Prague) against accounts with no code, a contract, a minimal
    # proxy, an EIP-7702 designator and no account; and up to 383 addresses in create mode (EIP-170)
    assert PROBE_CREATE.hex() == ("6100453803806100456000396020810481528060200160005b8281101561003e578051803f835260"
                                  "20600084602001833c506020019060400190610018565b5081900390f3")
    assert PROBE_RUNTIME.hex() == ("368060006000376020810481528060200160005b82811015610039578051803f8352602060008460"
                                   "2001833c506020019060400190610013565b5081900390f3")
    method, params = probe_request("create", [EOA, SAFE], 100)
    assert method == "eth_call" and "to" not in params[0] and params[1] == "0x64"
    assert params[0]["data"].endswith(EOA[2:].rjust(64, "0") + SAFE[2:].rjust(64, "0"))
    method, params = probe_request("override", [EOA], 100)
    assert params[0]["to"] in params[2] and params[0]["data"] == "0x" + EOA[2:].rjust(64, "0")
    answer = "0x" + (2).to_bytes(32, "big").hex() + "11" * 64 + "22" * 64
    assert decode_probe(answer, 2) == [("0x" + "11" * 32, "0x" + "11" * 32), ("0x" + "22" * 32, "0x" + "22" * 32)]
    with pytest.raises(RpcError):
        decode_probe(answer, 3)
    assert code_state(EMPTY_HASH, "0x" + "00" * 32) == "none" and code_state("0x" + "00" * 32, "0x" + "00" * 32) == "none"
    assert code_state("0x" + "12" * 32, "0xef0100" + DELEGATE[2:] + "00" * 9) == "designator"
    assert code_state("0x" + "12" * 32, "0x6080" + "00" * 30) == "contract"
    got = interface_answers({"version": (True, encode(["string"], ["1.3.0"])), "threshold": (True, encode(["uint256"], [2])),
                             "master": (True, encode(["address"], [SINGLETON])),
                             "asset": (True, encode(["address"], [USDC])), "total": (False, b"")})
    assert got["safe_version"] == "1.3.0" and got["safe_threshold"] == 2 and got["master_copy"] == SINGLETON
    assert got["vault_asset"] is None  # asset() alone is not ERC-4626


class LabelClient(FakeClient):
    """Accounts whose code changes at given blocks; the code probe answered in the modes given."""

    def __init__(self, chain, code, *, modes=("create", "override"), lie=False, born=None):
        super().__init__(chain)
        self.code, self.modes, self.lie = code, modes, lie
        self.born = born or {}  # address -> the block it comes into existence at (before it, EXTCODEHASH is 0)
        self.probe_calls = 0
        self.stop_after = None  # probe calls after which the endpoint stops answering

    def code_at(self, address, block):
        current = b""
        for start, code in self.code.get(address.lower(), []):
            if block >= start:
                current = code
        return current

    def get_code(self, address, block):
        return "0x" + self.code_at(address, block).hex()

    def batch(self, requests, *, allow_null=False):
        if self.stop_after is not None and self.probe_calls + len(requests) > self.stop_after:
            raise AllowanceExhausted("HTTP 402: daily credit limit", code=402)  # stops the run, as Ctrl-C would
        out = []
        for method, params in requests:
            assert method == "eth_call"
            call, block = params[0], int(params[1], 16)
            if "to" not in call:
                if "create" not in self.modes:
                    raise RpcError("contract creation is not supported in eth_call")
                data = bytes.fromhex(call["data"][2:])
                assert data.startswith(PROBE_CREATE)
                words = data[len(PROBE_CREATE):]
                assert len(words) // 32 <= 383, "a create call's answer would break EIP-170"
            else:
                if "override" not in self.modes:
                    raise RpcError("state overrides are not supported")
                assert call["data"] and params[2][call["to"]]["code"] == "0x" + PROBE_RUNTIME.hex()
                words = bytes.fromhex(call["data"][2:])
            addresses = ["0x" + words[i + 12:i + 32].hex() for i in range(0, len(words), 32)]
            self.probe_calls += 1
            parts = [len(addresses).to_bytes(32, "big")]
            for x in addresses:
                code = self.code_at(x, block)
                if self.lie and code:
                    code = code[::-1]
                nothing = bytes(32) if block < self.born.get(x, 0) else bytes.fromhex(EMPTY_HASH[2:])
                parts += [keccak(code) if code else nothing, code[:32].ljust(32, b"\0")]
            out.append("0x" + b"".join(parts).hex())
        return out


def table(rows, schema):
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


def world(settings, store, *, modes=("create", "override"), lie=False, born=False):
    s = dataclasses.replace(settings, comets={"comet_usdc": settings.comets["comet_usdc"]},
                            history_start=dt.date(2024, 3, 1), state_start=dt.date(2024, 3, 1),
                            extraction_end=dt.date(2024, 5, 31), comet_history_start=dt.date(2024, 3, 1))
    chain = FakeChain(utc(2024, 2, 29, 20), days=95)

    def blk(m, d, h=12):
        return chain.first + bisect.bisect_left(chain.ts, to_unix(utc(2024, m, d, h)))

    b = {"cf_deploy": blk(3, 20, 12), "del_set": blk(4, 15, 12)}
    safe_code = bytes.fromhex("608060405273" + "11" * 20) + b"\x01" * 40
    clone = bytes.fromhex("363d3d373d3d3d363d73") + bytes.fromhex(IMPL[2:]) + bytes.fromhex("5af43d82803e903d91602b57fd5bf3")
    code = {SAFE: [(0, safe_code)], CF: [(b["cf_deploy"], safe_code)],
            DEL: [(b["del_set"], bytes.fromhex("ef0100" + DELEGATE[2:]))],
            DSP: [(0, b"\x60\x02" * 30)], DSA: [(0, b"\x60\x03" * 30)], AA: [(0, b"\x60\x04" * 30)],
            VAULT: [(0, b"\x60\x05" * 30)], CLONE: [(0, clone)], TREAS: [(0, b"\x60\x06" * 30)],
            D3M: [(0, b"\x60\x07" * 30)], s.rpc.multicall.address: [(0, b"\x60\x08" * 30)],
            s.markets["aave_core"].pool: [(0, b"\x60\x09" * 30)]}
    # with `born`, the plain account comes into existence at its first deposit, as a new address does
    client = LabelClient(chain, code, modes=modes, lie=lie, born={EOA: blk(3, 5, 10)} if born else None)
    for safe in (SAFE, CF):
        client.register(safe, selector("VERSION()"), lambda _a, _b: encode(["string"], ["1.3.0"]))
        client.register(safe, selector("getThreshold()"), lambda _a, _b: encode(["uint256"], [2]))
        client.register(safe, selector("masterCopy()"), lambda _a, _b: encode(["address"], [SINGLETON]))
    client.register(AA, selector("entryPoint()"), lambda _a, _b: encode(["address"], [ENTRY_07]))
    client.register(VAULT, selector("asset()"), lambda _a, _b: encode(["address"], [USDC]))
    client.register(VAULT, selector("totalAssets()"), lambda _a, _b: encode(["uint256"], [1000]))
    client.register(s.labels.dsproxy_factory, selector("isProxy(address)"),
                    lambda args, _b: encode(["bool"], [abi_decode(["address"], args)[0].lower() == DSP]))
    client.register(s.labels.instadapp_list, selector("accountID(address)"),
                    lambda args, _b: encode(["uint64"], [7 if abi_decode(["address"], args)[0].lower() == DSA else 0]))
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    events = [  # (market, owner, month, day, hour, channel)
        ("aave_core", EOA, 3, 5, 10, "deposit"), ("aave_core", EOA, 3, 25, 9, "withdrawal"),
        ("aave_core", CF, 3, 10, 9, "transfer"), ("aave_core", CF, 3, 20, 13, "deposit"),
        ("aave_core", SAFE, 4, 2, 9, "deposit"),
        ("aave_core", DEL, 4, 15, 8, "deposit"), ("aave_core", DEL, 4, 15, 16, "withdrawal"),
        ("aave_core", DSP, 5, 3, 9, "deposit"), ("aave_core", DSA, 5, 4, 9, "deposit"),
        ("aave_core", AA, 5, 5, 9, "deposit"), ("aave_core", VAULT, 5, 6, 9, "deposit"),
        ("aave_core", CLONE, 5, 7, 9, "deposit"), ("aave_core", TREAS, 3, 6, 9, "treasury_mint"),
        ("sparklend", D3M, 4, 9, 9, "deposit"),
    ]
    by_month: dict[str, list] = {}
    for i, (m, owner, mon, d, h, channel) in enumerate(events):
        block = blk(mon, d, h)
        by_month.setdefault((m, f"2024-{mon:02d}"), []).append({
            "market": m, "block_number": block, "hour_utc": int(hidx.hour_of([block])[0]),
            "transaction_hash": "0x" + f"{i:064x}", "transaction_index": 0, "log_index": i, "part": 0,
            "reserve": USDC, "token_type": "atoken", "owner": owner, "channel": channel,
            "scaled_change": Decimal(1), "index": Decimal(10**27), "index_exact": True,
            "balance_after_tx": Decimal(1), "event": "Mint"})
    for (m, month), rows in by_month.items():
        store.write(table(rows, D1_SCHEMA), store.partition(D1, market=m, month=month), name="D1")
    borrow = blk(5, 10, 9)
    store.write(table([{"market": "comet_usdc", "block_number": borrow, "hour_utc": int(hidx.hour_of([borrow])[0]),
                        "transaction_hash": "0x" + "ee" * 32, "transaction_index": 0, "log_index": 1,
                        "contract": s.comets["comet_usdc"].comet, "event": "Withdraw", "from_address": BORROWER,
                        "to_address": BORROWER, "amount": "5"}], R06_SCHEMA),
                store.partition(R06, market="comet_usdc", month="2024-05"), name="R06")
    return s, client, hidx, b, blk


def test_labels_offline(settings, store):
    s, client, hidx, b, blk = world(settings, store)
    out = build_wallet_labels(s, client, store, hidx)
    assert {o["step"] for o in out} >= {"universe", "month probes", "changes", "interfaces", "check", "labels"}
    labels = store.read(store.partition(R15))
    by = {}
    for r in labels.to_pylist():
        by.setdefault(r["address"], []).append(r)

    def kinds(x):
        return [r["type"] for r in sorted(by[x], key=lambda r: r["interval"])]

    assert kinds(EOA) == ["plain"] and kinds(BORROWER) == ["plain"]
    assert kinds(SAFE) == ["safe"] and "Safe 1.3.0" in by[SAFE][0]["detail"] and by[SAFE][0]["confidence"] == "documented"
    assert kinds(CF) == ["plain", "safe"]  # received aTokens before it was deployed
    assert kinds(DEL) == ["plain", "eip7702_delegated"] and by[DEL][1]["delegate"] == DELEGATE
    assert kinds(DSP) == ["proxy_wallet"] and by[DSP][0]["detail"] == "DSProxy"
    assert kinds(DSA) == ["proxy_wallet"] and by[DSA][0]["detail"] == "Instadapp DSA 7"
    assert kinds(AA) == ["erc4337_account"] and "v0.7" in by[AA][0]["detail"]
    assert kinds(VAULT) == ["vault"] and by[VAULT][0]["confidence"] == "inferred"
    assert kinds(CLONE) == ["contract"] and by[CLONE][0]["implementation"] == IMPL
    assert kinds(TREAS) == ["treasury"] and kinds(D3M) == ["d3m"]

    # the counterfactual Safe: found to the day, then to its event that day; its earlier transfer stays plain
    changes = {r["address"]: r for r in store.read(store.partition(R15_CHANGES, month="2024-03")).to_pylist()}
    cf = changes[CF]
    assert cf["precision"] == "event" and cf["first_new_block"] == blk(3, 20, 13)
    assert cf["last_old_block"] == hidx.block_before(to_unix(utc(2024, 3, 20)))
    assert label_at(labels, CF, blk(3, 10, 9))["type"] == "plain"
    assert label_at(labels, CF, blk(3, 20, 13))["type"] == "safe"
    # the delegation between two events on 15 April: each event falls on its own side
    d = {r["address"]: r for r in store.read(store.partition(R15_CHANGES, month="2024-04")).to_pylist()}[DEL]
    assert (d["last_old_block"], d["first_new_block"]) == (blk(4, 15, 8), blk(4, 15, 16))
    assert d["last_old_block"] < b["del_set"] <= d["first_new_block"]
    assert label_at(labels, DEL, blk(4, 15, 8))["type"] == "plain"
    assert label_at(labels, DEL, blk(4, 15, 16))["type"] == "eip7702_delegated"
    assert all(r["agrees"] for r in store.read(store.partition(R15_CHECK)).to_pylist())

    assert qa_labels(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_labels.json").read_text())
    assert all(c["pass"] for c in report["checks"])
    calls = client.probe_calls
    again = build_wallet_labels(s, client, store, hidx)
    assert all(o["status"] == "skipped (complete)" for o in again) and client.probe_calls == calls


def test_override_mode_when_create_calls_are_refused(settings, store):
    s, client, hidx, _b, _blk = world(settings, store, modes=("override",))
    build_wallet_labels(s, client, store, hidx)
    probes = store.files("raw/R15_code_probes")
    assert probes and all(store.manifest(p)["params"]["mode"] == "override" for p in probes)


def test_an_endpoint_that_misreads_code_is_refused(settings, store):
    s, client, hidx, _b, _blk = world(settings, store, lie=True)
    with pytest.raises(SystemExit, match="code probe"):
        build_wallet_labels(s, client, store, hidx)


def test_qa_wants_the_sample_to_agree(settings, store):
    s, client, hidx, _b, _blk = world(settings, store)
    build_wallet_labels(s, client, store, hidx)
    path = store.partition(R15_CHECK)
    rows = store.read(path).to_pylist()
    rows[0]["agrees"] = False
    from ch1runs.labels import R15_CHECK_SCHEMA

    store.write(table(rows, R15_CHECK_SCHEMA), path, name="R15_probe_check",
                params=store.manifest(path)["params"])
    assert not qa_labels(s, store, hidx)


def test_an_account_coming_into_existence_is_no_change_of_code(settings, store):
    """EXTCODEHASH is 0 before an account exists and keccak256("") after: no change of code (before 0.6.6 it counted
    as one, for 77% of the rows of R15_code_changes on the real data)."""
    assert code_key(ZERO32, ZERO32) == code_key(EMPTY_HASH, ZERO32) == ("none",)
    s, client, hidx, _b, blk = world(settings, store, born=True)
    out = build_wallet_labels(s, client, store, hidx)
    march = {r["address"]: r for r in store.read(store.partition(R15_CHANGES, month="2024-03")).to_pylist()}
    first = store.read(store.partition("raw/R15_code_probes", month="2024-03")).to_pylist()
    assert next(r for r in first if r["address"] == EOA)["code_hash"] == ZERO32  # not there yet on 1 March
    assert EOA not in march and CF in march  # the Safe's deployment is still found
    labels = store.read(store.partition(R15)).to_pylist()
    assert [r["type"] for r in labels if r["address"] == EOA] == ["plain"]
    assert next(o for o in out if o.get("month") == "2024-03" and o["step"] == "changes")["changes"] == 1

    # a month built before 0.6.6, with the row it then gave for the plain account: rebuilt from its rows, no call
    path = store.partition(R15_CHANGES, month="2024-03")
    params = {k: v for k, v in store.manifest(path)["params"].items() if k != "no_code"}
    old = [*march.values(), {"address": EOA, "last_old_block": blk(3, 5, 9), "first_new_block": blk(3, 5, 10),
                             "old_hash": ZERO32, "old_word": ZERO32, "new_hash": EMPTY_HASH, "new_word": ZERO32,
                             "precision": "event", "events_that_day": 1}]
    store.write(table(old, R15_CHANGES_SCHEMA), path, name="R15_code_changes", params=params)
    calls = client.probe_calls
    again = build_wallet_labels(s, client, store, hidx)
    redo = next(o for o in again if o.get("month") == "2024-03" and o["step"] == "changes")
    assert redo["status"] == "rebuilt from its rows" and redo["dropped"] == 1 and client.probe_calls == calls
    assert [r["address"] for r in store.read(path).to_pylist()] == [CF]
    assert all(o["status"] == "skipped (complete)" for o in build_wallet_labels(s, client, store, hidx)
               if o["step"] == "changes")


class Failing:
    """An endpoint whose every probe fails, with the error given."""

    def __init__(self, exc):
        self.exc, self.calls = exc, 0

    def batch(self, requests, *, allow_null=False):
        self.calls += 1
        raise self.exc


def test_a_failing_endpoint_stops_the_probe_rather_than_multiplying_the_calls():
    addresses = [a(f"{i:02x}") for i in range(1, 41)]
    busy = Failing(TransientRpcError("project ID request rate exceeded", code=-32005))
    with pytest.raises(TransientRpcError):
        Prober(busy, "create", 380).probe([(100, addresses)])
    assert busy.calls <= 8  # split down to one address, then stopped: not 79 calls, each retried
    refusing = Failing(RpcError("execution aborted"))
    with pytest.raises(ProbeError, match="20 probes of one address failed in a row"):
        Prober(refusing, "create", 380).probe([(100, addresses)])


def test_a_month_stopped_part_way_asks_again_for_nothing_it_had(settings, store, tmp_path, caplog):
    """Each probe answer is kept as it comes while a month's changes are located: a run stopped part way (the
    daily allowance, Ctrl-C) and started again sends no call twice, and the month says how it is getting on."""
    import logging

    from ch1runs.storage import Store

    caplog.set_level(logging.INFO, logger="ch1runs.labels")
    s, client, hidx, _b, _blk = world(settings, store)
    build_wallet_labels(s, client, store, hidx)
    whole = client.probe_calls
    assert "code changes 2024-03: 1 wallets changed; reading them at 30 day starts" in caplog.text
    assert "2 months left" in caplog.text

    store2 = Store(tmp_path / "other")
    s2, client2, hidx2, _b2, _blk2 = world(dataclasses.replace(settings, data_dir=tmp_path / "other"), store2)
    month_probes = 4  # one call for each month start (March to June)
    client2.stop_after = month_probes + 12  # stops while the March day starts are being read
    with pytest.raises(AllowanceExhausted):
        build_wallet_labels(s2, client2, store2, hidx2)
    kept = store2.file("source", "R15_probe_answers", "month=2024-03.csv")
    assert kept.is_file() and kept.read_text().count("\n") > 0
    first = client2.probe_calls
    client2.stop_after = None
    build_wallet_labels(s2, client2, store2, hidx2)
    # nothing asked twice: the second run's only extra call is its check of the probe's mode
    assert client2.probe_calls == whole + 1 and first > month_probes
    assert "answers kept from a run stopped part way are used again" in caplog.text and not kept.exists()
    assert store2.read(store2.partition(R15_CHANGES, month="2024-03")).to_pylist() == \
        store.read(store.partition(R15_CHANGES, month="2024-03")).to_pylist()


def test_hand_labels_name_the_owner_and_keep_what_the_code_says(settings, store):
    """A hand label sets an owner's kind for every stretch, refines a contract's kind, and leaves the code's kind of
    a stretch without code or with a delegation as it is; its name always comes first."""
    from ch1runs.config import ManualLabel

    s, client, hidx, _b, _blk = world(settings, store)
    manual = (ManualLabel(CF, "exchange", "Exchange X deposit Safe", "https://example.org/x"),  # plain, then a Safe
              ManualLabel(DEL, "plain", "Fund Y", "https://example.org/y"),  # plain, then delegated: stays so
              ManualLabel(CLONE, "vault", "Strategy Z", "https://example.org/z"))  # a contract: becomes a vault
    s = dataclasses.replace(s, labels=dataclasses.replace(s.labels, manual=manual))
    build_wallet_labels(s, client, store, hidx)
    by = {}
    for r in store.read(store.partition(R15)).to_pylist():
        by.setdefault(r["address"], []).append(r)

    def kinds(x):
        return [r["type"] for r in sorted(by[x], key=lambda r: r["interval"])]

    assert kinds(CF) == ["exchange", "exchange"] and kinds(DEL) == ["plain", "eip7702_delegated"]
    assert kinds(CLONE) == ["vault"] and by[CLONE][0]["implementation"] == IMPL
    assert all(r["detail"].startswith("Fund Y") and r["confidence"] == "manual" for r in by[DEL])
    assert by[DEL][1]["delegate"] == DELEGATE
