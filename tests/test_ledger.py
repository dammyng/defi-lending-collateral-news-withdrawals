"""Chunk 7: the ledger (D1) against a model of Aave v3's contracts (aave_sim) and of a Compound v3 market
(comet_sim). The models run actions forward, as the contracts do; the ledger works back from the events, so
its balances can be compared with the true ones."""

import csv
import dataclasses
import datetime as dt
import json

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from aave_sim import MAX, AaveSim, addr, random_market
from comet_sim import CometSim

from ch1runs import ledger as L
from ch1runs import ledger_comet as LC
from ch1runs import qa_ledger as Q
from ch1runs.cli import main
from ch1runs.storage import Store
from ch1runs.timeindex import HourIndex

from conftest import REPO

ALICE, BOB, CAROL, LIQ = addr("alice"), addr("bob"), addr("carol"), addr("liq")


@pytest.fixture()
def window(settings):
    """The settings with a window that fits the simulated days (late September to October 2023)."""
    return dataclasses.replace(settings, history_start=dt.date(2023, 9, 1), state_start=dt.date(2023, 9, 1),
                               comet_history_start=dt.date(2023, 9, 1), comet_state_start=dt.date(2023, 9, 1),
                               extraction_end=dt.date(2023, 10, 31))


def fit(window, sim):
    """The window, ending on the last simulated day."""
    last = dt.datetime.fromtimestamp(max(sim.block_ts.values()), dt.UTC).date()
    return dataclasses.replace(window, extraction_end=last)


def build(window, sim, markets=("aave_core",), **kw):
    store = Store(window.data_dir)
    sim.write(store)
    return store, L.build_ledger(fit(window, sim), store, HourIndex.from_store(store), list(markets), **kw)


def last_state(store, market="aave_core"):
    months = sorted(p.parent.name.split("=")[1] for p in store.files(L.D1_STATE) if f"market={market}" in p.parts)
    rows = store.read(store.partition(L.D1_STATE, market=market, month=months[-1])).to_pylist()
    return {(r["token"], r["owner"]): int(r["scaled"]) for r in rows}


def manifests(store, market="aave_core"):
    return [store.manifest(p) for p in store.files(L.D1) if f"market={market}" in p.parts]


def problems(store, market="aave_core"):
    out = {}
    for m in manifests(store, market):
        for k, v in m["params"]["stats"].items():
            if not k.startswith("routed_"):
                out[k] = out.get(k, 0) + v
    return out


def d1_rows(store, market="aave_core"):
    tab = store.read_all(L.D1)
    return tab.filter(pc.equal(tab["market"], market)).to_pylist()


def short_month(sim):
    """Supplies, transfers, borrowing, repaying, a gateway withdrawal and a liquidation of each kind."""
    sim.list_reserve("USDC")
    sim.list_reserve("WETH")
    sim.next_block()
    sim.supply(ALICE, "USDC", 1_000_000_123)
    sim.supply(BOB, "WETH", 5 * 10**18 + 77)
    sim.next_block(30)
    sim.accrue("USDC")
    sim.accrue("WETH")
    sim.borrow(BOB, "USDC", 400_000_001)
    sim.transfer(ALICE, CAROL, "USDC", 100_000_003)
    sim.next_block(900)
    sim.accrue("USDC", 1.0003, 1.0007)
    sim.withdraw(ALICE, "USDC", 200_000_011)
    sim.gateway_withdraw(BOB, "WETH", 10**18 + 5)
    sim.repay(BOB, "USDC", 100_000_000)
    sim.next_block(2000)
    sim.accrue("USDC", 1.0002, 1.0004)
    sim.liquidate(LIQ, "WETH", "USDC", BOB, 50_000_000, 2 * 10**16 + 3, 10**15 + 1, receive_atoken=False)
    sim.liquidate(LIQ, "WETH", "USDC", BOB, 10_000_000, 4 * 10**15 + 3, 2 * 10**14, receive_atoken=True)
    sim.mint_to_treasury("USDC", 12_345)
    sim.zap_deposit(CAROL, "USDC", 7_000_001, addr("zap"))


# ---------------------------------------------------------------------------- balances and totals

def test_balances_and_hourly_totals_match_the_contracts(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    random_market(sim, n_steps=1500, seed=11, upgrade_at=750, gho=True)
    store, out = build(window, sim)
    assert out[0]["status"] == "built"
    assert last_state(store) == sim.true_balances()
    assert problems(store) == {}
    assert Q.qa_ledger(fit(window, sim), store) is False  # only the hand audit is missing
    report = json.loads((window.reports_dir / "qa" / "chunk7_ledger.json").read_text())
    failing = [c["check"] for c in report["checks"] if not c["pass"]]
    assert len(failing) == 2 and all(c.startswith("attribution") for c in failing)  # the two hand checks
    supply = next(c for c in report["checks"] if c["check"].startswith("supply reconciliation"))
    assert "0 differ" in supply["detail"] and not supply["detail"].startswith("0 ")
    channels = {k for m in manifests(store) for k in m["params"]["channels"]}
    assert {"atoken:deposit", "atoken:withdrawal", "atoken:transfer", "atoken:liquidation", "atoken:liquidation_fee",
            "atoken:treasury_mint", "atoken:repay_with_atokens", "vdebt:borrow", "vdebt:repay", "vdebt:liquidation",
            "vdebt:discount"} <= channels


def test_months_read_in_small_pieces_give_the_same_ledger(window, monkeypatch):
    monkeypatch.setattr(L, "CHUNK_ROWS", 37)
    sim = AaveSim(start=dt.datetime(2023, 9, 30, 12, tzinfo=dt.UTC))
    random_market(sim, n_steps=500, seed=13, upgrade_at=200, gho=True)
    store, out = build(window, sim)
    assert out[0]["months_built"] >= 2
    assert last_state(store) == sim.true_balances() and problems(store) == {}


def test_the_hourly_totals_are_the_contracts_at_every_boundary(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    short_month(sim)
    store, _out = build(window, sim)
    r05 = {(int(r["snapshot_utc"].timestamp()), r["a_token"]): int(r["scaled_a_token_supply"])
           for r in store.read_all("raw/R05_lending_hourly_state").to_pylist()}
    totals = store.read_all(L.D1_TOTALS).to_pylist()
    compared = [(int(r["snapshot_utc"].timestamp()), r["token"]) for r in totals
                if (int(r["snapshot_utc"].timestamp()), r["token"]) in r05]
    assert len(compared) >= 20
    assert all(int(r["scaled_total"]) == r05[(int(r["snapshot_utc"].timestamp()), r["token"])]
               for r in totals if (int(r["snapshot_utc"].timestamp()), r["token"]) in r05)


# ---------------------------------------------------------------------------- attribution

def test_a_gateway_withdrawal_is_the_wallets_whose_atokens_left(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    w = sim.list_reserve("WETH")
    sim.next_block()
    sim.supply(BOB, "WETH", 3 * 10**18)
    sim.next_block(400)
    sim.accrue("WETH")
    before = w.a.S[BOB]
    sim.gateway_withdraw(BOB, "WETH", MAX)
    store, _ = build(window, sim)
    rows = [r for r in d1_rows(store) if r["transaction_hash"] == sim.tx]
    assert [(r["owner"], r["channel"], r["routed_via"], int(r["scaled_change"])) for r in rows] == [
        (BOB, "withdrawal", sim.gateway, -before)]
    assert rows[0]["counterparty"] == sim.gateway and rows[0]["event"] == "BalanceTransfer"
    assert rows[0]["tx_from"] == BOB and rows[0]["tx_to"] == sim.gateway


def test_a_router_that_keeps_part_or_adds_its_own(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    u = sim.list_reserve("USDC")
    router = addr("router")
    sim.next_block()
    sim.supply(ALICE, "USDC", 10**9)
    sim.supply(router, "USDC", 10**8)
    sim.next_block(10)
    # Alice sends 300 to the router, which withdraws 200 of them: 200 are her withdrawal, 100 a transfer.
    sim.begin(ALICE, router)
    u.a.transfer(router, ALICE, router, 300 * 10**6 // 1000, u.li)
    sim.withdraw(router, "USDC", 200 * 10**6 // 1000, ALICE, in_tx=True)
    keep_tx = sim.tx
    sim.next_block(10)
    # Bob sends 50 to the router, which withdraws 80: 50 his, 30 the router's own.
    sim.supply(BOB, "USDC", 10**9)
    sim.begin(BOB, router)
    u.a.transfer(router, BOB, router, 50_000, u.li)
    sim.withdraw(router, "USDC", 80_000, BOB, in_tx=True)
    add_tx = sim.tx
    store, _ = build(window, sim)
    assert last_state(store) == sim.true_balances()
    by_tx = {}
    for r in d1_rows(store):
        by_tx.setdefault(r["transaction_hash"], []).append((r["owner"], r["channel"], r["routed_via"],
                                                            int(r["scaled_change"])))
    s200, s100 = L.ray_div_half(200_000, u.li), L.ray_div_half(300_000, u.li) - L.ray_div_half(200_000, u.li)
    assert sorted(by_tx[keep_tx]) == sorted([(ALICE, "withdrawal", router, -s200), (ALICE, "transfer", None, -s100),
                                             (router, "transfer", None, s100)])
    s50, s80 = L.ray_div_half(50_000, u.li), L.ray_div_half(80_000, u.li)
    assert sorted(by_tx[add_tx]) == sorted([(BOB, "withdrawal", router, -s50), (router, "withdrawal", None,
                                                                               -(s80 - s50))])


def test_two_hops_and_a_zap(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    u = sim.list_reserve("USDC")
    hop = addr("hop")
    sim.next_block()
    sim.supply(ALICE, "USDC", 10**9)
    sim.next_block(5)
    sim.begin(ALICE, hop)
    u.a.transfer(hop, ALICE, hop, 10**8, u.li)
    u.a.transfer(hop, hop, sim.gateway, u.a.balance_of(hop, u.li), u.li)
    sim.withdraw(sim.gateway, "USDC", u.a.balance_of(sim.gateway, u.li), sim.gateway, in_tx=True)
    hop_tx = sim.tx
    sim.zap_deposit(CAROL, "USDC", 7_000_001, addr("zap"))
    zap_tx = sim.tx
    store, _ = build(window, sim)
    rows = d1_rows(store)
    hop_rows = [(r["owner"], r["channel"], r["routed_via"]) for r in rows if r["transaction_hash"] == hop_tx]
    assert hop_rows == [(ALICE, "withdrawal", hop)]
    zap_rows = [(r["owner"], r["channel"], r["routed_via"], r["counterparty"]) for r in rows
                if r["transaction_hash"] == zap_tx]
    assert zap_rows == [(CAROL, "deposit", addr("zap"), addr("zap"))]


def test_a_liquidation_is_never_netted(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    w, _u = sim.list_reserve("WETH"), sim.list_reserve("USDC")
    sim.next_block()
    sim.supply(BOB, "WETH", 10**18)
    sim.supply(ALICE, "USDC", 10**10)
    sim.borrow(BOB, "USDC", 10**9)
    sim.next_block(100)
    sim.liquidate(LIQ, "WETH", "USDC", BOB, 10**8, 5 * 10**16, 10**15, receive_atoken=True)
    sim.withdraw(LIQ, "WETH", MAX, LIQ, in_tx=True)  # the liquidator cashes out in the same transaction
    store, _ = build(window, sim)
    rows = [(r["owner"], r["channel"], r["routed_via"]) for r in d1_rows(store) if r["transaction_hash"] == sim.tx]
    assert (BOB, "liquidation", None) in rows and (LIQ, "liquidation", None) in rows
    assert (BOB, "liquidation_fee", None) in rows and (sim.treasury, "liquidation_fee", None) in rows
    assert (LIQ, "withdrawal", None) in rows and not any(o == BOB and c == "withdrawal" for o, c, _v in rows)
    assert (BOB, "liquidation", None) in [(o, c, v) for o, c, v in rows] and last_state(store) == sim.true_balances()
    assert w.a.S[LIQ] == 0


def test_repay_with_atokens_deficit_cover_and_treasury(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    sim.list_reserve("USDC")
    umbrella = addr("umbrella")
    sim.next_block()
    sim.supply(ALICE, "USDC", 10**10)
    sim.supply(umbrella, "USDC", 10**9)
    sim.borrow(ALICE, "USDC", 10**8)
    sim.next_block(50)
    sim.accrue("USDC")
    sim.repay(ALICE, "USDC", 4 * 10**7, use_atokens=True)
    repay_tx = sim.tx
    sim.eliminate_deficit(umbrella, "USDC", 3 * 10**6)
    deficit_tx = sim.tx
    sim.mint_to_treasury("USDC", 999)
    store, _ = build(window, sim)
    rows = d1_rows(store)
    assert {(r["token_type"], r["channel"]) for r in rows if r["transaction_hash"] == repay_tx} == {
        ("vdebt", "repay"), ("atoken", "repay_with_atokens")}
    assert [r["channel"] for r in rows if r["transaction_hash"] == deficit_tx] == ["deficit_cover"]
    assert [(r["owner"], r["channel"]) for r in rows if r["transaction_hash"] == sim.tx] == [
        (sim.treasury, "treasury_mint")]
    assert problems(store) == {}


# ---------------------------------------------------------------------------- rounding and GHO

def test_v35_rounding_is_found_from_the_events_and_applied(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    random_market(sim, n_steps=600, seed=4, upgrade_at=150)
    store, out = build(window, sim)
    assert out[0]["rebuilds_for_rounding"] >= 1
    assert last_state(store) == sim.true_balances() and problems(store) == {}
    eras = store.read(store.file(*L.ERAS_FILE)).to_pylist()
    upgraded = [e for e in eras if e["era"] == 1]
    assert upgraded and all(e["rounding"] == "v3.5" for e in upgraded)
    assert all(e["rounding"] == "half_up" for e in eras if e["era"] == 0)
    # A second build uses the verdicts it saved: nothing to rebuild.
    again = L.build_ledger(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    assert again[0]["status"] == "skipped (complete)" and again[0]["rebuilds_for_rounding"] == 0


def test_a_reserve_nobody_borrows_from_gives_no_rounding_evidence(window):
    """At an index of exactly one ray both rules give the same amounts (Aave Prime's ezETH and tETH): such a
    reserve's eras take their rounding from the other tokens, not from its own exact matches."""
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    lst = sim.list_reserve("LST")
    holders = [addr(f"lst{i}") for i in range(12)]
    for i, h in enumerate(holders):
        sim.next_block(3)
        sim.supply(h, "LST", 10**18 + 7 * i)
    random_market(sim, n_steps=600, seed=4, upgrade_at=150)
    for i, h in enumerate(holders):
        sim.next_block(3)
        sim.supply(h, "LST", 3 * 10**17 + i)
        sim.withdraw(h, "LST", 10**17 + 5 * i)
    store, _out = build(window, sim)
    assert last_state(store) == sim.true_balances() and problems(store) == {}
    eras = {(e["token"], e["era"]): e for e in store.read(store.file(*L.ERAS_FILE)).to_pylist()}
    assert (eras[(lst.a.address, 0)]["decided_by"], eras[(lst.a.address, 0)]["rounding"]) == ("inherited", "half_up")
    assert (eras[(lst.a.address, 1)]["decided_by"], eras[(lst.a.address, 1)]["rounding"]) == ("inherited", "v3.5")
    assert all(e["token_type"] != "sdebt" for e in eras.values())  # stable debt involves no rounding


def test_gho_outside_aave_core_is_a_standard_debt_token(window):
    """Aave Prime's GHO reserve has its market's standard tokens: a balance increase short of the interest
    is a mismatch there, not a discount."""
    sim = AaveSim(market="aave_prime", start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    g = sim.list_reserve("GHO")
    g.asset = g.a.reserve = g.v.reserve = g.s.reserve = L.GHO
    sim.next_block()
    sim.supply(BOB, "GHO", 10**22)
    sim.borrow(ALICE, "GHO", 10**21 + 7)
    sim.next_block(600)
    sim.accrue("GHO", 1.0001, 1.0005)
    sim.borrow(ALICE, "GHO", 10**18)
    mint = [r for r in sim.r03 if r["event"] == "Mint" and r["contract"] == g.v.address][-1]
    assert int(mint["balance_increase"]) > 0
    mint["balance_increase"] = str(int(mint["balance_increase"]) - 1)
    mint["value"] = str(int(mint["value"]) - 1)
    store, _out = build(window, sim, markets=("aave_prime",))
    assert problems(store, "aave_prime") == {"balance_increase_mismatch": 1}
    assert not any(r["channel"] == "discount" for r in d1_rows(store, "aave_prime"))


def test_gho_discounts_are_burnt_and_a_full_repayment_clears_the_debt(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    g = sim.list_reserve("GHO", gho=True)
    sim.next_block()
    sim.upgrade_gho()
    sim.next_block()
    sim.borrow(ALICE, "GHO", 10**21 + 7)
    sim.gho_discount(ALICE, "GHO", 3000)
    for _ in range(3):
        sim.next_block(300)
        sim.accrue("GHO", 1.0, 1.0009)
        sim.gho_discount(ALICE, "GHO", 3000)
    sim.next_block(300)
    sim.accrue("GHO", 1.0, 1.0011)
    sim.borrow(ALICE, "GHO", 5 * 10**18)
    sim.next_block(300)
    sim.accrue("GHO", 1.0, 1.0007)
    sim.repay(ALICE, "GHO", MAX)
    assert g.v.S[ALICE] == 0
    store, _ = build(window, sim)
    assert last_state(store) == sim.true_balances() and problems(store) == {}
    discounts = [r for r in d1_rows(store) if r["channel"] == "discount"]
    assert len(discounts) >= 3 and all(int(r["scaled_change"]) < 0 for r in discounts)


def test_gho_full_repayments_before_aip_308_can_leave_a_unit(window):
    """Before GHO's debt token was upgraded (AIP 308, 1 September 2023), repaying the whole debt burnt
    rayDiv(amount) plus the discount, which could leave a unit of scaled debt (Aave Core's real data shows
    it); from the upgrade the whole balance is burnt."""
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    g = sim.list_reserve("GHO", gho=True)
    users = [addr(f"gho{i}") for i in range(40)]
    sim.next_block()
    for i, u in enumerate(users):
        sim.borrow(u, "GHO", 10**21 + 7919 * i)
        sim.gho_discount(u, "GHO", 602 + 37 * i)
    sim.next_block(300)
    sim.accrue("GHO", 1.0, 1.0009)
    left = 0
    for u in users[:20]:
        try:
            sim.repay(u, "GHO", MAX)
        except AssertionError:
            continue  # the burn exceeded the balance: the contract reverts
        left += g.v.S[u] > 0
    sim.upgrade_gho()
    sim.next_block(300)
    sim.accrue("GHO", 1.0, 1.0004)
    for u in users[20:]:
        sim.repay(u, "GHO", MAX)
        assert g.v.S[u] == 0
    assert left >= 1
    store, _ = build(window, sim)
    assert last_state(store) == sim.true_balances() and problems(store) == {}


def test_stable_debt_principal(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    u = sim.list_reserve("USDC")
    sim.next_block()
    sim.stable_borrow(ALICE, "USDC", 10**9)
    sim.next_block(100)
    sim.stable_borrow(ALICE, "USDC", 5 * 10**8, growth=0)
    sim.next_block(100)
    sim.stable_repay(ALICE, "USDC", 3 * 10**8)
    sim.stable_repay(ALICE, "USDC", 12 * 10**8)
    store, _ = build(window, sim)
    rows = [r for r in d1_rows(store) if r["token_type"] == "sdebt"]
    assert [r["channel"] for r in rows] == ["borrow", "borrow", "repay", "repay"]
    assert sum(int(r["scaled_change"]) for r in rows) == u.s.P[ALICE] == 0
    assert problems(store) == {}


# ---------------------------------------------------------------------------- what the checks catch

def test_a_wrong_balance_increase_and_a_missing_pool_event_are_caught(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 30, 12, tzinfo=dt.UTC))
    short_month(sim)
    mints = [r for r in sim.r03 if r["event"] == "Mint" and int(r["balance_increase"]) > 0]
    mints[0]["balance_increase"] = str(int(mints[0]["balance_increase"]) + 1)
    mints[0]["value"] = str(int(mints[0]["value"]) + 1)
    withdraw = next(r for r in sim.r02 if r["event"] == "Withdraw")
    sim.r02.remove(withdraw)
    store, _ = build(window, sim)
    found = problems(store)
    assert found.get("balance_increase_mismatch") == 1 and found.get("unmatched", 0) >= 1
    Q.qa_ledger(fit(window, sim), store)
    report = json.loads((window.reports_dir / "qa" / "chunk7_ledger.json").read_text())
    failing = {c["check"].split(" ")[1] for c in report["checks"] if not c["pass"]}
    assert {"balance", "Mint"} <= failing


def test_months_are_rebuilt_only_from_the_first_that_changed(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 30, 12, tzinfo=dt.UTC))
    random_market(sim, n_steps=300, seed=8)
    store, out = build(window, sim)
    assert out[0]["months_built"] == 2
    again = L.build_ledger(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    assert again[0]["months_built"] == 0 and again[0]["months_skipped"] == 2
    # A changed October (R03 rewritten) rebuilds October only; a changed September rebuilds both.
    path = store.partition("raw/R03_lending_token_logs", market="aave_core", month="2023-10")
    store.write(store.read(path), path, name="R03_lending_token_logs", params={"source_sha256": "again"})
    again = L.build_ledger(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    assert again[0]["months_built"] == 1
    path = store.partition("raw/R02_lending_pool_logs", market="aave_core", month="2023-09")
    tab = store.read(path)
    store.write(tab.slice(0, tab.num_rows), path, name="R02_lending_pool_logs", params={"source_sha256": "x"})
    store.manifest_path(path).write_text(store.manifest_path(path).read_text().replace(
        store.manifest(path)["sha256"], "0" * 64))
    again = L.build_ledger(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    assert again[0]["months_built"] == 2
    assert last_state(store) == sim.true_balances()


def test_missing_months_and_r13_stop_the_build(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 30, 12, tzinfo=dt.UTC))
    random_market(sim, n_steps=200, seed=2)
    store = Store(window.data_dir)
    sim.write(store)
    r13 = store.partition("raw/R13_tx_meta", month="2023-10")
    r13.unlink()
    with pytest.raises(SystemExit, match="R13"):
        L.build_ledger(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    longer = dataclasses.replace(window, extraction_end=dt.date(2023, 11, 30))
    with pytest.raises(SystemExit, match="missing for 2023-11"):
        L.build_ledger(longer, store, HourIndex.from_store(store), ["aave_core"])


# ---------------------------------------------------------------------------- the audit sample

def _rewrite(path, rows, columns, answer=None, at=None):
    for k, r in enumerate(rows):
        if at is None or k == at:
            r["correct"] = answer
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def test_the_audit_sample_is_written_once_and_gates_the_qa(window, monkeypatch):
    monkeypatch.setattr(Q, "AUDIT_SIZE", 5)
    monkeypatch.setattr(Q, "ROUTER_STRATA", 2)
    monkeypatch.setattr(Q, "ROUTER_MIN", 4)
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    random_market(sim, n_steps=800, seed=21)
    store, _ = build(window, sim)
    out = Q.write_audit_sample(fit(window, sim), store)
    assert out["status"] == "written" and out["rows"] == 5 and out["candidates"] > 5
    assert out["routers_status"] == "written"
    path = window.reports_dir / "ledger" / "attribution_audit.csv"
    rpath = window.reports_dir / "ledger" / "attribution_audit_routers.csv"
    rows = list(csv.DictReader(path.open()))
    extra = list(csv.DictReader(rpath.open()))
    assert [int(r["n"]) for r in rows] == [1, 2, 3, 4, 5] and all(r["etherscan"].endswith(r["transaction_hash"])
                                                                  for r in rows)
    # Each of the two busiest routers ends with at least four rows to check, none drawn twice.
    candidates = Q.audit_candidates(store)
    counts = {}
    for r in candidates:
        counts[r["routed_via"]] = counts.get(r["routed_via"], 0) + 1
    top = sorted(counts, key=lambda a: (-counts[a], a))[:2]
    assert len(top) == 2 and extra
    for router in top:
        got = sum(r["routed_via"] == router for r in rows + extra)
        assert got >= min(4, counts[router])
    assert {r["router_rank"] for r in extra} <= {"1", "2"}
    assert not {Q._ident(r) for r in rows} & {Q._ident(r) for r in extra}
    assert Q.write_audit_sample(fit(window, sim), store)["status"] == "exists"
    _rewrite(path, rows, Q.AUDIT_COLUMNS, "yes")
    assert Q.qa_ledger(fit(window, sim), store) is False  # the rows by router are still to check
    _rewrite(rpath, extra, Q.ROUTER_COLUMNS, "yes")
    assert Q.qa_ledger(fit(window, sim), store) is True
    _rewrite(rpath, extra, Q.ROUTER_COLUMNS, "no", at=0)
    assert Q.qa_ledger(fit(window, sim), store) is False
    _rewrite(rpath, extra, Q.ROUTER_COLUMNS, "yes", at=0)
    _rewrite(path, rows, Q.AUDIT_COLUMNS, "no", at=2)
    assert Q.qa_ledger(fit(window, sim), store) is False


def test_the_top_up_by_router_is_drawn_beside_an_existing_sample(window, monkeypatch):
    """A random sample drawn before the top-up existed (version 0.5.0) is kept as it is, and the rows by router
    are drawn around it."""
    monkeypatch.setattr(Q, "AUDIT_SIZE", 5)
    monkeypatch.setattr(Q, "ROUTER_STRATA", 2)
    monkeypatch.setattr(Q, "ROUTER_MIN", 4)
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    random_market(sim, n_steps=800, seed=21)
    store, _ = build(window, sim)
    Q.write_audit_sample(fit(window, sim), store)
    path = window.reports_dir / "ledger" / "attribution_audit.csv"
    rpath = window.reports_dir / "ledger" / "attribution_audit_routers.csv"
    before = path.read_bytes()
    rpath.unlink()
    out = Q.write_audit_sample(fit(window, sim), store)
    assert out["status"] == "exists" and out["routers_status"] == "written" and path.read_bytes() == before


# ---------------------------------------------------------------------------- Compound v3

def comet_market(window, seed=5, days=4):
    import random

    rng = random.Random(seed)
    sim = CometSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                   base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 29, 0, 10, tzinfo=dt.UTC))
    users = [addr(f"u{i}") for i in range(30)]

    def step():
        if rng.random() > 0.35:
            return
        u, v = rng.sample(users, 2)
        y, bal = rng.random(), sim.pv(sim.p[u])
        if y < 0.35:
            sim.supply(u, u, rng.randint(1, 10**12))
        elif y < 0.55 and bal > 0:
            sim.withdraw(u, u, "max" if rng.random() < 0.25 else rng.randint(1, bal))
        elif y < 0.65:
            sim.withdraw(u, u, max(1, bal) + rng.randint(1, 10**10))  # borrows the rest
        elif y < 0.80 and bal > 0:
            sim.transfer(u, v, rng.randint(1, bal + (10**9 if rng.random() < 0.2 else 0)))
        elif y < 0.85 and sim.p[u] < 0:
            sim.absorb(addr("absorber"), u, -sim.pv(sim.p[u]) + rng.randint(-10**9, 10**9))
        elif y < 0.95:
            sim.accrue_account(u)  # no event
        else:
            sim.supply(v, u, rng.randint(1, 10**11))

    sim.run_to(int((dt.datetime(2023, 9, 29, tzinfo=dt.UTC) + dt.timedelta(days=days)).timestamp()), step)
    return sim


def test_compound_principals_follow_the_index_within_rounding(window):
    sim = comet_market(window)
    store = Store(window.data_dir)
    sim.write(store)
    out = LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    assert out[0]["months_built"] == 2
    rec = LC.reconcile_comet(store, "comet_usdc")
    assert rec["hours"] > 90 and rec["max_share_apart"] < 1e-7 and rec["hours_beyond_tolerance"] == 0
    # Accounts accrued without an event leave indexes slightly off; the gap still moves only within what the
    # ledger declares.
    assert rec["hours_the_gap_moved"] > 0 and rec["moves_beyond_allowance"] == 0
    got = last_state(store, "comet_usdc")
    true = {(sim.comet, a): p for a, p in sim.supply_principals().items()}
    assert set(got) <= set(true) | {k for k, v in got.items() if v < 1000}
    for key, p in true.items():
        assert abs(got.get(key, 0) - p) <= max(1000, p * 1e-7)
    stats = {}
    for m in manifests(store, "comet_usdc"):
        for k, v in m["params"]["stats"].items():
            stats[k] = stats.get(k, 0) + v
    assert stats.get("negative_balance", 0) == 0 and stats["events_exact_index"] > 0
    rows = d1_rows(store, "comet_usdc")
    assert {r["channel"] for r in rows} >= {"deposit", "withdrawal", "transfer", "liquidation"}


def spike_market(window):
    """A Compound v3 market in which a large borrowing, repaid within the hour, lifts utilisation above the
    kink while a saver deposits; the saver withdraws everything two hours later."""
    sim = CometSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                   base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 29, 0, 10, tzinfo=dt.UTC))
    lender, borrower, whale, saver = addr("lender"), addr("borrower"), addr("whale"), addr("saver")
    day = int(dt.datetime(2023, 9, 29, tzinfo=dt.UTC).timestamp())
    plan = [(day + 900, lambda: sim.supply(lender, lender, 10**15)),
            (day + 1200, lambda: sim.withdraw(borrower, borrower, 5 * 10**14)),
            (day + 3 * 3600 + 300, lambda: sim.withdraw(whale, whale, 45 * 10**13)),
            (day + 3 * 3600 + 1200, lambda: sim.supply(saver, saver, 10**12 + 7)),
            (day + 3 * 3600 + 2400, lambda: sim.supply(whale, whale, 45 * 10**13 + 10**11)),
            (day + 3 * 3600 + 3300, lambda: sim.supply(lender, lender, 10**9)),
            (day + 5 * 3600 + 1800, lambda: sim.withdraw(saver, saver, "max"))]
    done, true = [], {}

    def step():
        if len(done) < len(plan) and sim.ts >= plan[len(done)][0]:
            plan[len(done)][1]()
            done.append(sim.ts)
            if len(done) == 4:
                true["saver"] = sim.p[saver]

    sim.run_to(day + 8 * 3600, step)
    assert len(done) == len(plan) and sim.p[saver] == 0
    store = Store(window.data_dir)
    sim.write(store)
    return sim, store, saver, true["saver"], done, day


def comet_stats(store):
    stats = {}
    for m in manifests(store, "comet_usdc"):
        for k, v in m["params"]["stats"].items():
            stats[k] = stats.get(k, 0) + v
    return stats


def test_compound_accrual_replayed_from_the_rate_curve(window):
    """With R07's rate curve the hour's accruals are replayed as the contract makes them: the replay ends on
    R07's next index, so every index of the hour is exact, the saver's principal is the contract's to the unit
    and the whole balance leaves at the end."""
    sim, store, saver, true, _done, _day = spike_market(window)
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == saver]
    assert [r["channel"] for r in rows] == ["deposit", "withdrawal"] and rows[0]["index_exact"]
    assert int(rows[0]["scaled_change"]) == true and int(rows[1]["scaled_change"]) == -true
    stats = comet_stats(store)
    assert stats["hours_replayed_exactly"] == 2 and not stats.get("hours_replayed_scaled")  # hours 3 and 5
    assert stats.get("negative_balance", 0) == 0 and not stats.get("rounding_corrections")
    assert LC.reconcile_comet(store, "comet_usdc")["max_share_apart"] == 0


def test_compound_index_follows_utilisation_without_the_curve(window):
    """Without the curve (a read that failed), the index between R07's reads follows the utilisation the
    events imply, so the depositor's principal comes out within a few parts in 10^8 of the contract's (the
    kink, which the ledger then cannot see, is what remains; an index interpolated linearly over the hour would
    be off by about 8 x 10^-7 here)."""
    sim, store, saver, true, done, day = spike_market(window)
    for path in store.files("raw/R07_comet_hourly_state"):
        tab = store.read(path)
        for name in LC.CURVE:
            tab = tab.set_column(tab.schema.get_field_index(name), name, pa.nulls(tab.num_rows, pa.string()))
        store.write(tab, path, name="R07", params={})
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == saver]
    assert [r["channel"] for r in rows] == ["deposit", "withdrawal"] and not rows[0]["index_exact"]
    assert abs(int(rows[0]["scaled_change"]) - true) <= true * 5e-8
    assert abs(int(rows[1]["scaled_change"]) + true) <= true * 5e-8
    left, right, own = LC.Anchors(LC._anchor_rows(store, "comet_usdc", ["2023-09"])).around(day + 3 * 3600)
    linear, _exact = LC.CometLedger.index_at(done[3], done[2], left, right, own)
    assert abs(linear - int(rows[0]["index"])) > 4e-7 * linear  # what the plain interpolation would have given
    stats = comet_stats(store)
    assert stats.get("hours_utilisation_rate", 0) >= 1 and not stats.get("hours_replayed_exactly")
    assert stats.get("negative_balance", 0) == 0
    assert LC.reconcile_comet(store, "comet_usdc")["max_share_apart"] < 1e-7


def upgrade_market(window):
    """A market whose rate curve is halved by an upgrade early in hour 3, before that hour's first event; a saver
    deposits after it, and a deposit of one unit of the base asset follows in hour 5."""
    sim = CometSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                   base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 29, 0, 10, tzinfo=dt.UTC))
    lender, borrower, saver, small = addr("lender"), addr("borrower"), addr("saver"), addr("small")
    day = int(dt.datetime(2023, 9, 29, tzinfo=dt.UTC).timestamp())
    marks: dict = {}
    plan = [(day + 900, lambda: sim.supply(lender, lender, 10**15)),
            (day + 1200, lambda: sim.withdraw(borrower, borrower, 8 * 10**14)),  # borrowed: utilisation 80%
            (day + 3 * 3600 + 300, lambda: sim.upgrade(s_low=sim.s_low // 2, b_low=sim.b_low // 2)),
            (day + 3 * 3600 + 1800, lambda: sim.supply(saver, saver, 10**13 + 7)),
            (day + 3 * 3600 + 2400, lambda: sim.supply(lender, lender, 10**12)),
            (day + 5 * 3600 + 600, lambda: (sim.supply(small, small, 10**6), marks.setdefault("small", sim.tx))),
            (day + 5 * 3600 + 1200, lambda: sim.supply(lender, lender, 10**9))]
    done: list = []

    def step():
        if len(done) < len(plan) and sim.ts >= plan[len(done)][0]:
            plan[len(done)][1]()
            done.append(sim.ts)

    sim.run_to(day + 8 * 3600, step)
    assert len(done) == len(plan)
    store = Store(window.data_dir)
    sim.write(store)
    return sim, store, saver, marks["small"]


def test_compound_upgrade_within_the_hour_switches_the_curve(window):
    """An upgrade does not accrue: the first accrual after it applies the new curve to all the time since the
    last one. The replay switches to R07's closing curve at the upgrade, so the hour is exact; without the
    upgrade in R06's configuration table the first index of the hour would be marked exact and be wrong, which
    the hour-by-hour check against the ledger's declared error catches."""
    sim, store, saver, _small = upgrade_market(window)
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == saver]
    assert rows[0]["index_exact"] and int(rows[0]["scaled_change"]) == sim.p[saver]
    stats = comet_stats(store)
    assert stats["hours_with_upgrade"] == 1 and stats["hours_replayed_exactly"] >= 2
    rec = LC.reconcile_comet(store, "comet_usdc")
    assert rec["max_share_apart"] == 0 and rec["moves_beyond_allowance"] == 0
    for path in store.files("raw/R06_comet_config_logs"):  # the upgrade unknown to the ledger
        store.write(store.read(path).slice(0, 0), path, name="R06_config", params={})
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == saver]
    assert abs(int(rows[0]["scaled_change"]) - sim.p[saver]) > 10**6
    rec = LC.reconcile_comet(store, "comet_usdc")
    assert rec["moves_beyond_allowance"] >= 1 and rec["largest_excess_hour"].startswith("2023-09-29T04")


def test_compound_hourly_check_catches_a_small_missed_event(window):
    """A deposit of one unit of the base asset missing from the logs leaves the gap far inside the backstop
    (10^-6 of supply) but moves it by more than the hour's events allow."""
    sim, store, _saver, small = upgrade_market(window)
    for path in store.files("raw/R06_comet_logs"):
        tab = store.read(path)
        store.write(tab.filter(pc.not_equal(tab["transaction_hash"], small)), path, name="R06", params={})
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    rec = LC.reconcile_comet(store, "comet_usdc")
    assert rec["hours_beyond_tolerance"] == 0 and 0 < rec["max_share_apart"] < 1e-8
    assert rec["moves_beyond_allowance"] == 1 and rec["largest_excess_hour"].startswith("2023-09-29T06")


def absorb_market(window, transfer: bool, upgrade: bool = False):
    """A borrower absorbed with collateral worth more than the debt, then withdrawing what that left it (the
    hour's only event; `upgrade`: after an upgrade that halves the curve)."""
    sim = CometSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                   base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 29, 0, 10, tzinfo=dt.UTC))
    lender, borrower, absorber = addr("lender"), addr("borrower"), addr("absorber")
    day = int(dt.datetime(2023, 9, 29, tzinfo=dt.UTC).timestamp())
    plan = [(day + 900, lambda: sim.supply(lender, lender, 10**15)),
            (day + 1200, lambda: sim.withdraw(borrower, borrower, 3 * 10**14)),
            (day + 1500, lambda: sim.withdraw(addr("other"), addr("other"), 5 * 10**14)),  # keeps rates up
            (day + 3 * 3600 + 600, lambda: sim.absorb(absorber, borrower, 3 * 10**14 + 6 * 10**10, transfer=transfer)),
            (day + 5 * 3600 + 300, lambda: sim.upgrade(s_low=sim.s_low // 2, b_low=sim.b_low // 2) if upgrade else None),
            (day + 5 * 3600 + 600, lambda: sim.withdraw(borrower, borrower, "max"))]
    done: list = []
    left: dict = {}

    def step():
        if len(done) < len(plan) and sim.ts >= plan[len(done)][0]:
            plan[len(done)][1]()
            done.append(sim.ts)
            if len(done) == 4:
                left["principal"] = sim.p[borrower]
            if len(done) == 5:  # the upgrade's own block: the withdrawal comes in a later one
                sim.next_block()

    sim.run_to(day + 8 * 3600, step)
    store = Store(window.data_dir)
    sim.write(store)
    return sim, store, borrower, left["principal"]


def test_compound_absorption_without_a_transfer_is_credited_from_the_totals(window):
    """Comet's first implementation emitted no Transfer for the supply an absorption leaves the borrower: the
    ledger takes it from R07's total supply base at the end of the hour, so the later withdrawal does not take the
    balance below zero, and the totals reconcile."""
    sim, store, borrower, credit = absorb_market(window, transfer=False)
    assert credit > 0
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == borrower]
    assert [r["channel"] for r in rows] == ["liquidation", "withdrawal"]
    assert rows[0]["event"] == "AbsorbDebt" and abs(int(rows[0]["scaled_change"]) - credit) <= 2
    stats = comet_stats(store)
    assert stats["absorb_supply_from_totals"] == 1 and not stats.get("negative_balance")
    rec = LC.reconcile_comet(store, "comet_usdc")
    assert rec["moves_beyond_allowance"] == 0 and rec["max_share_apart"] < 1e-12
    # with the Transfer (later implementations) nothing is taken from the totals
    sim, store, borrower, credit = absorb_market(window, transfer=True)
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"], force=True)
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == borrower]
    assert int(rows[0]["scaled_change"]) == credit and rows[0]["event"] == "Transfer"
    assert not comet_stats(store).get("absorb_supply_from_totals")


def test_compound_two_absorptions_in_an_hour_without_transfers(window):
    """Two borrowers absorbed in one hour by Comet's first implementation: the one whose collateral, at its
    liquidation factor, covered the debt is credited with what R07's totals gained; the other, whose debt was
    larger (Comet then pays out the debt itself), is left at zero."""
    sim = CometSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                   base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 29, 0, 10, tzinfo=dt.UTC))
    lender, a, b, absorber = addr("lender"), addr("a"), addr("b"), addr("absorber")
    day = int(dt.datetime(2023, 9, 29, tzinfo=dt.UTC).timestamp())
    plan = [(day + 900, lambda: sim.supply(lender, lender, 10**15)),
            (day + 1200, lambda: sim.withdraw(a, a, 3 * 10**14)),
            (day + 1500, lambda: sim.withdraw(b, b, 10**12)),
            (day + 3 * 3600 + 600, lambda: sim.absorb(absorber, a, 3 * 10**14 + 6 * 10**10, transfer=False)),
            (day + 3 * 3600 + 900, lambda: sim.absorb(absorber, b, 9 * 10**11, transfer=False))]
    done: list = []

    def step():
        if len(done) < len(plan) and sim.ts >= plan[len(done)][0]:
            plan[len(done)][1]()
            done.append(sim.ts)

    sim.run_to(day + 6 * 3600, step)
    assert sim.p[a] > 0 and sim.p[b] == 0
    store = Store(window.data_dir)
    sim.write(store)
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    credited = [r for r in d1_rows(store, "comet_usdc") if r["event"] == "AbsorbDebt"]
    assert [r["owner"] for r in credited] == [a] and abs(int(credited[0]["scaled_change"]) - sim.p[a]) <= 2
    stats = comet_stats(store)
    assert stats["absorb_supply_from_totals"] == 1 and not stats.get("absorb_supply_unknown")
    assert LC.reconcile_comet(store, "comet_usdc")["moves_beyond_allowance"] == 0


def test_compound_single_accrual_hour_takes_r07s_own_index(window):
    """In an hour whose only accrual is R07's last one, the index there is R07's own, exact, whichever way the
    rest of the hour is modelled: here the curve is missing (a read that failed) and an upgrade before the
    accrual has changed it, so R07's opening rate no longer applies."""
    sim, store, borrower, _credit = absorb_market(window, transfer=True, upgrade=True)
    for path in store.files("raw/R07_comet_hourly_state"):
        tab = store.read(path)
        for name in LC.CURVE:
            tab = tab.set_column(tab.schema.get_field_index(name), name, pa.nulls(tab.num_rows, pa.string()))
        store.write(tab, path, name="R07", params={})
    LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"], force=True)
    rows = [r for r in d1_rows(store, "comet_usdc") if r["owner"] == borrower]
    anchors = LC.Anchors(LC._anchor_rows(store, "comet_usdc", ["2023-09"]))
    h = int(rows[-1]["hour_utc"].timestamp())
    _left, right, _own = anchors.around(h)
    assert rows[-1]["index_exact"] and int(rows[-1]["index"]) == right["index"]
    assert LC.reconcile_comet(store, "comet_usdc")["moves_beyond_allowance"] == 0


def test_compound_needs_r07_from_launch(window):
    sim = comet_market(window, days=2)
    store = Store(window.data_dir)
    sim.write(store)
    store.partition("raw/R07_comet_hourly_state", month="2023-09").unlink()
    with pytest.raises(SystemExit, match="comet_state_start"):
        LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])


def test_cli_ledger_and_audit(window, monkeypatch, capsys):
    import ch1runs.cli as cli

    sim = AaveSim(start=dt.datetime(2023, 9, 30, 12, tzinfo=dt.UTC))
    random_market(sim, n_steps=300, seed=9)
    store = Store(window.data_dir)
    sim.write(store)
    monkeypatch.setattr(cli, "load_settings", lambda *a, **k: fit(window, sim))
    assert main(["--config-dir", str(REPO / "config"), "ledger", "--market", "aave_core"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["market"] == "aave_core" and out[0]["months_built"] == 2
    assert main(["--config-dir", str(REPO / "config"), "ledger-audit"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "written"
    assert main(["--config-dir", str(REPO / "config"), "qa", "ledger"]) == 1  # the hand audit is still to do
    with pytest.raises(SystemExit, match="unknown market"):
        main(["--config-dir", str(REPO / "config"), "ledger", "--market", "nowhere"])
