"""Chunk 4, Compound v3: registry, raw logs, R06 and R07 against a fake USDC market (see worlds.py)."""

import dataclasses
import datetime as dt
import json
from collections import Counter

import pyarrow as pa
import pytest
from eth_abi import encode

from ch1runs import qa
from ch1runs.abi import selector
from ch1runs.comet import (
    R06,
    R06_CONFIG,
    R07,
    R07_COLLATERAL,
    R07C_SCHEMA,
    CometRegistry,
    CometStateReader,
    build_comet_registry,
    build_comet_state_month,
    decode_comet_month,
    describe_revert,
    extract_comet_month,
)
from ch1runs.qa import _collateral_not_read
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, Revert, raw_log, utc, word
from worlds import (
    CB,
    CW,
    F0,
    F1,
    GOV,
    IMPL,
    IMPL2,
    LIQUIDATOR,
    OTHER_COMET,
    USER,
    ZERO,
    comet_rate,
    make_comet_world,
)


def comet_only(settings, start, end):
    """Two Compound v3 markets (USDS is not deployed on the fake chain), no Aave markets."""
    return dataclasses.replace(settings, markets={}, comets={k: settings.comets[k] for k in ("comet_usdc", "comet_usds")},
                               history_start=start, comet_history_start=start, state_start=start, extraction_end=end)


def build(settings, store):
    client, w = make_comet_world(settings)
    build_hour_blocks(settings, client, store)
    hidx = HourIndex.from_store(store)
    summary = build_comet_registry(settings, client, store, hidx, ["comet_usdc", "comet_usds"])
    return client, w, hidx, summary, CometRegistry.from_store(store)


def test_compound_v3_offline(settings, store):
    s = comet_only(settings, dt.date(2023, 9, 29), dt.date(2023, 10, 2))
    client, w, hidx, summary, reg = build(s, store)
    assert summary == {"comet_usdc": {"deploy_block": w["deploy"], "collateral_assets": 2},
                       "comet_usds": {"deploy_block": None, "collateral_assets": 0}}
    assert reg.markets() == ["comet_usdc"]
    m = reg.market("comet_usdc")
    assert (m["symbol"], m["base_symbol"], m["base_decimals"], m["base_scale"]) == ("cUSDCv3", "USDC", 6, "1000000")
    assets = reg.assets("comet_usdc")
    assert [a["symbol"] for a in assets] == ["WETH", "WBTC"] and assets[0]["borrow_collateral_factor"] == str(8 * 10**17)

    # raw logs and R06
    for month in ("2023-09", "2023-10"):
        assert extract_comet_month(s, client, store, reg, hidx, "comet_usdc", month)["status"] == "built"
        assert decode_comet_month(s, store, reg, hidx, "comet_usdc", month)["status"] == "built"
    assert extract_comet_month(s, client, store, reg, hidx, "comet_usdc", "2023-10")["status"] == "skipped (complete)"
    assert extract_comet_month(s, client, store, reg, hidx, "comet_usds", "2023-09")["status"] == \
        "market not deployed yet"
    by: dict[str, list] = {}
    for e in store.read_all(R06).to_pylist():
        by.setdefault(e["event"], []).append(e)
    assert sorted(by) == ["AbsorbCollateral", "AbsorbDebt", "Approval", "BuyCollateral", "PauseAction", "Supply",
                          "SupplyCollateral", "Transfer", "Withdraw", "WithdrawReserves"]
    supply, withdraw = by["Supply"][0], by["Withdraw"][0]
    assert (supply["from_address"], supply["to_address"], supply["amount"]) == (USER, USER, str(5_000 * 10**6))
    assert supply["hour_utc"].hour == 4 and withdraw["amount"] == str(1_000 * 10**6)
    assert [(t["from_address"], t["to_address"]) for t in by["Transfer"]] == [(ZERO, USER), (USER, ZERO)]
    assert by["SupplyCollateral"][0]["asset"] == CW and by["SupplyCollateral"][0]["amount"] == str(2 * 10**18)
    absorb = by["AbsorbDebt"][0]
    assert (absorb["absorber"], absorb["borrower"], absorb["base_paid_out"], absorb["usd_value"]) == \
        (LIQUIDATOR, USER, str(700 * 10**6), str(700 * 10**8))
    assert by["AbsorbCollateral"][0]["collateral_absorbed"] == str(10**18)
    assert by["BuyCollateral"][0]["base_amount"] == str(2_400 * 10**6)
    pause = by["PauseAction"][0]
    assert pause["withdraw_paused"] is True and pause["supply_paused"] is False
    assert json.loads(by["Approval"][0]["args_json"])["amount"] == str(2**256 - 1)

    cfg = store.read_all(R06_CONFIG).to_pylist()
    changes = {(r["event"], r["asset"], r["parameter"]): (r["old_value"], r["new_value"]) for r in cfg}
    assert changes[("SetBorrowKink", None, "borrow_kink")] == (str(9 * 10**17), str(92 * 10**16))
    assert changes[("UpdateAssetSupplyCap", CW, "supply_cap")] == (str(100_000 * 10**18), str(150_000 * 10**18))
    assert changes[("AddAsset", CB, "borrow_collateral_factor")] == (None, str(7 * 10**17))
    # SetConfiguration is compared field by field: only what changed, collateral by asset.
    assert changes[("SetConfiguration", None, "governor")] == (ZERO, GOV)
    assert changes[("SetConfiguration", None, "borrow_kink")] == ("0", str(9 * 10**17))
    assert changes[("SetConfiguration", CW, "supply_cap")] == (None, str(100_000 * 10**18))
    assert ("SetConfiguration", None, "base_tracking_supply_speed") not in changes  # zero before and after
    assert [r["new_value"] for r in cfg if r["event"] == "Upgraded"] == [IMPL, IMPL2]
    assert changes[("AdminChanged", None, "admin")] == (ZERO, GOV)
    # The configurator's events about another market, or about no market, are never fetched.
    assert not any(OTHER_COMET in r["args_json"] for r in cfg)
    assert not any(r["event"] == "GovernorTransferred" for r in cfg)

    # R07
    reader = CometStateReader(s, client, reg)
    for month in ("2023-09", "2023-10"):
        assert build_comet_state_month(s, client, store, reg, hidx, month, reader=reader)["status"] == "built"
    rows = store.read_all(R07).to_pylist()
    n = len(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1)) - 1  # deployed at 00:30 on the first day
    assert len(rows) == n and {r["market"] for r in rows} == {"comet_usdc"}
    first, last = rows[0], rows[-1]
    assert first["supply_rate"] == str(comet_rate(int(first["utilization"]), "supply"))
    assert first["borrow_rate"] == str(comet_rate(int(first["utilization"]), "borrow"))
    assert first["withdraw_paused"] is False and last["withdraw_paused"] is True and last["pause_flags"] == 4
    assert first["reserves"] == str(5_000 * 10**6) and first["base_price"] == str(10**8)
    assert first["borrow_kink"] == str(9 * 10**17) and first["num_assets"] == 2 and first["failed_reads"] is None
    collateral = store.read_all(R07_COLLATERAL).to_pylist()
    weth = [r for r in collateral if r["asset"] == CW]
    wbtc = [r for r in collateral if r["asset"] == CB]
    assert len(weth) == n and 0 < len(wbtc) < n and min(r["block_number"] for r in wbtc) >= w["add_block"]
    assert weth[0]["price"] == str(2_500 * 10**8) and weth[0]["symbol"] == "WETH" and weth[0]["listed"]
    assert wbtc[0]["total_supply_asset"] == str(5 * 10**8)

    # QA: everything passes but the deliberately unknown topic, which is far above 0.1% of this tiny sample.
    assert not qa.qa_comet(s, store, reg, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk4_comet.json").read_text())
    assert [c["check"] for c in report["checks"] if not c["pass"]] == ["unknown topics below 0.1% of logs"]


def test_comet_state_rereads_hours_with_dropped_reads(settings, store):
    """A request that fails part-way (no return data) is read again; a revert with data is the contract's answer."""
    s = comet_only(settings, dt.date(2023, 9, 29), dt.date(2023, 9, 30))
    client, w, hidx, _summary, reg = build(s, store)
    comet = s.comets["comet_usdc"].comet
    seen: dict[str, list[int]] = {}

    def drop_once(signature, hour):
        flaky_block = hidx.block_before(to_unix(utc(2023, 9, 29, hour)))
        good = client.contracts[(comet.lower(), selector(signature))]
        calls = seen.setdefault(signature, [])

        def flaky(args, block):
            calls.append(block)
            if block == flaky_block and calls.count(block) == 1:
                raise RuntimeError("request dropped")
            return good(args, block)

        client.register(comet, selector(signature), flaky)
        return flaky_block

    blocks = {sig: drop_once(sig, hour) for sig, hour in (("totalSupply()", 7), ("totalsCollateral(address)", 9),
                                                          ("getAssetInfoByAddress(address)", 11),
                                                          ("getPrice(address)", 13))}
    assert build_comet_state_month(s, client, store, reg, hidx, "2023-09")["status"] == "built"
    rows = store.read_all(R07).to_pylist()
    collateral = store.read_all(R07_COLLATERAL).to_pylist()
    assert not any(r["failed_reads"] for r in rows + collateral)
    assert [r["snapshot_utc"] for r in rows] == sorted(r["snapshot_utc"] for r in rows) and len(rows) == 47
    # each dropped hour was read once more, and nothing else was
    assert seen["totalSupply()"].count(blocks["totalSupply()"]) == 2
    assert seen["totalSupply()"].count(blocks["totalsCollateral(address)"]) == 2
    # WETH every hour; WBTC only once listed (06:00 on 30 September): before that its reverts are answers
    weth = [r for r in collateral if r["symbol"] == "WETH"]
    wbtc = [r for r in collateral if r["symbol"] == "WBTC"]
    assert len(weth) == 47 and len(wbtc) == sum(r["block_number"] >= w["add_block"] for r in rows) > 0
    assert min(r["block_number"] for r in wbtc) >= w["add_block"] and all(r["listed"] for r in collateral)


def test_price_reverts_are_the_chains_answer(settings, store):
    """A price the chain refuses is recorded as such (`ap:reverted`, `bp:reverted`), not as a gap: at once when
    the revert carries data; when it does not, once the read sent on its own reverts too. A read that fails
    on its own as well is left to the re-reads of its hour."""
    s = comet_only(settings, dt.date(2023, 9, 29), dt.date(2023, 9, 30))
    client, _w, hidx, _summary, reg = build(s, store)
    comet, base = s.comets["comet_usdc"].comet, reg.market("comet_usdc")["base_token"]

    def at(hour):
        return hidx.block_before(to_unix(utc(2023, 9, 29, hour)))

    loud, silent, flaky, stale = {at(6), at(7)}, at(10), at(13), at(15)
    good = client.contracts[(comet.lower(), selector("getPrice(address)"))]
    calls: Counter = Counter()

    def price(args, block):
        feed = "0x" + args[12:32].hex()
        calls[(feed, block)] += 1
        if feed == F1 and block in loud:
            raise Revert(selector("BadPrice()"))
        if feed == F1 and block == silent:
            raise Revert(b"")  # a revert without data: inside Multicall3 it looks like a dropped request
        if feed == F1 and block == flaky and calls[(feed, block)] <= 2:
            raise RuntimeError("request dropped")  # in the bundle, and again on its own
        if feed == F0 and block == stale:
            raise Revert(selector("Error(string)") + encode(["string"], ["stale price"]))
        return good(args, block)

    client.register(comet, selector("getPrice(address)"), price)
    assert build_comet_state_month(s, client, store, reg, hidx, "2023-09")["status"] == "built"
    rows = {r["block_number"]: r for r in store.read_all(R07).to_pylist()}
    weth = {r["block_number"]: r for r in store.read_all(R07_COLLATERAL).to_pylist() if r["asset"] == CW}
    for b in loud | {silent}:
        assert (weth[b]["failed_reads"], weth[b]["price"], weth[b]["listed"]) == ("ap:reverted", None, True)
    assert weth[flaky]["failed_reads"] is None and weth[flaky]["price"] == str(2_500 * 10**8)
    assert (rows[stale]["failed_reads"], rows[stale]["base_price"]) == ("bp:reverted", None)
    assert rows[stale]["total_supply"] is not None  # the rest of the hour stands
    # a revert with data costs one read; one without data a second, on its own, and no re-read of the hour;
    # a read that fails on its own too is settled by re-reading its hour
    assert all(calls[(F1, b)] == 1 for b in loud) and calls[(F0, stale)] == 1
    assert calls[(F1, silent)] == 2 and calls[(F1, flaky)] == 3
    assert calls[(F0, flaky)] == 2 and calls[(F0, silent)] == 1  # the hour re-read, and the one not re-read
    params = store.manifest(store.partition(R07, month="2023-09"))["params"]
    assert {(x["asset"], x["read"]): (x["hours"], x["revert"]) for x in params["reverted_reads"]} == {
        (CW, "ap:reverted"): (3, "BadPrice()"), (base, "bp:reverted"): (1, 'Error("stale price")')}

    # QA: reverts are reported, not failed
    checks, tables = qa._qa_comet_state(store, R07, R07_COLLATERAL)
    result = {c["check"]: c for c in checks}
    market_check = result["every read completed once each market opened"]
    collateral_check = result["every collateral read completed (listing, total, price)"]
    assert market_check["pass"] and "base price reverted on-chain in 1" in market_check["detail"]
    assert collateral_check["pass"] and "price reverted on-chain in 3 rows" in collateral_check["detail"]
    table = tables["Price reads the chain refused (getPrice reverted: on-chain answers, not gaps)"]
    assert [(t["asset"], t["read"], t["hours"], t["max_supplied"]) for t in table] == [
        ("WETH", "ap:reverted", 3, "1,000"), (f"base asset {base}", "bp:reverted", 1, "")]

    # A price read that did not complete (as files from 0.2.3 and earlier record a revert) fails, with the
    # command that rebuilds its month.
    path = store.partition(R07_COLLATERAL, month="2023-09")
    old = store.read(path).to_pylist()
    for r in old:
        if r["failed_reads"] == "ap:reverted":
            r["failed_reads"] = "ap"
    store.write(pa.Table.from_pylist(old, schema=R07C_SCHEMA), path, name="R07_comet_collateral_hourly")
    checks, _tables = qa._qa_comet_state(store, R07, R07_COLLATERAL)
    collateral_check = next(c for c in checks if c["check"].startswith("every collateral read"))
    assert not collateral_check["pass"] and collateral_check["detail"].startswith("3 rows in 2023-09")
    assert "`ch1runs comet-state --start-month 2023-09 --end-month 2023-09 --force`" in collateral_check["detail"]


def test_describe_revert():
    assert describe_revert(selector("BadPrice()")) == "BadPrice()"
    assert describe_revert("0x" + (selector("Error(string)") + encode(["string"], ["stale"])).hex()) == 'Error("stale")'
    assert describe_revert(selector("Panic(uint256)") + encode(["uint256"], [0x11])) == "Panic(0x11)"
    assert describe_revert(bytes.fromhex("deadbeef") + b"\0" * 32) == "0xdeadbeef (+32 bytes)"
    assert describe_revert(selector("Error(string)") + b"\1") == "0x08c379a0 (+1 bytes)"  # malformed reason
    assert describe_revert("0x") is None and describe_revert(None) is None and describe_revert({"x": 1}) is None
    assert describe_revert("revert") == "revert"  # Nethermind's data field


def test_missing_deployment_logs_before_the_merge_stop_the_run(settings, store):
    """An endpoint that dropped pre-Merge history answers an empty list; the deployment block exposes it."""
    s = comet_only(settings, dt.date(2022, 8, 22), dt.date(2022, 8, 24))
    client = FakeClient(FakeChain(utc(2022, 8, 20), days=6, first_block=15_300_000))
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    c = s.comets["comet_usdc"]
    reg = CometRegistry([{"market": "comet_usdc", "comet": c.comet, "configurator": c.configurator,
                          "deploy_block": hidx.block_before(hidx.first_unix) + 500,
                          "end_block": hidx.block_before(hidx.last_unix)}], [])
    with pytest.raises(SystemExit, match="full history"):
        extract_comet_month(s, client, store, reg, hidx, "comet_usdc", "2022-08")


def test_registry_stops_rather_than_drop_collateral(settings, store):
    s = comet_only(settings, dt.date(2023, 9, 29), dt.date(2023, 9, 30))
    client, _w = make_comet_world(s)
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    comet = s.comets["comet_usdc"].comet

    def broken(args, block):
        raise RuntimeError("request dropped")

    client.register(comet, selector("getAssetInfo(uint8)"), broken)
    with pytest.raises(SystemExit, match="getAssetInfo failed"):
        build_comet_registry(s, client, store, hidx, ["comet_usdc"])
    client.register(comet, selector("numAssets()"), broken)
    with pytest.raises(SystemExit, match="numAssets"):
        build_comet_registry(s, client, store, hidx, ["comet_usdc"])
    client.register(comet, selector("baseToken()"), broken)
    with pytest.raises(SystemExit, match="baseToken"):
        build_comet_registry(s, client, store, hidx, ["comet_usdc"], verify=False)


def test_collateral_in_events_but_not_in_the_registry_is_flagged(settings, store):
    s = comet_only(settings, dt.date(2023, 9, 29), dt.date(2023, 9, 30))
    client, _w, hidx, _summary, reg = build(s, store)
    extract_comet_month(s, client, store, reg, hidx, "comet_usdc", "2023-09")
    decode_comet_month(s, store, reg, hidx, "comet_usdc", "2023-09")
    assert _collateral_not_read(store, reg, R06) == []
    partial = CometRegistry([reg.market("comet_usdc")], [a for a in reg.assets("comet_usdc") if a["asset"] != CW])
    assert _collateral_not_read(store, partial, R06) == [("comet_usdc", CW)]


class SometimesForgetful(FakeClient):
    """Answers every other read of a month's blocks for one address with an empty list, as a server that
    dropped old history would behind a load balancer."""

    def __init__(self, chain, address):
        super().__init__(chain)
        self.address, self.starts, self.reads = address.lower(), set(), 0

    def get_logs(self, addresses, from_block, to_block, topics=None):
        if self.address in {a.lower() for a in addresses} and from_block in self.starts:
            self.reads += 1
        out = super().get_logs(addresses, from_block, to_block, topics)
        if self.reads % 2 == 0:
            out = [x for x in out if x["address"].lower() != self.address]
        return out


def test_pre_merge_logs_must_be_given_twice_alike(settings, store):
    s = comet_only(settings, dt.date(2022, 8, 22), dt.date(2022, 8, 24))
    chain = FakeChain(utc(2022, 8, 20), days=6, first_block=15_300_000)
    c = s.comets["comet_usdc"]
    for client_type in ("steady", "forgetful"):
        client = FakeClient(chain) if client_type == "steady" else SometimesForgetful(chain, c.comet)
        build_hour_blocks(s, client, store)
        hidx = HourIndex.from_store(store)
        deploy = hidx.block_before(hidx.first_unix) + 500
        upgraded = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b"
        client.logs = [raw_log(deploy, 0, c.comet, [upgraded, "0x" + word("0x" + "1d" * 20)], "0x")]
        reg = CometRegistry([{"market": "comet_usdc", "comet": c.comet, "configurator": c.configurator,
                              "deploy_block": deploy, "end_block": hidx.block_before(hidx.last_unix)}], [])
        if client_type == "forgetful":
            client.starts.add(hidx.block_before(hidx.first_unix) + 1)
            with pytest.raises(SystemExit, match="different logs"):
                extract_comet_month(s, client, store, reg, hidx, "comet_usdc", "2022-08", force=True)
        else:
            assert extract_comet_month(s, client, store, reg, hidx, "comet_usdc", "2022-08")["logs"] == 1
