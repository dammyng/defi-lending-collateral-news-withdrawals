"""Chunk 8: Compound v3 debt account by account (against the model of comet_sim), the position spells D2 and the
wallet status D3 (from small ledgers written out by hand), and their checks."""

import dataclasses
import datetime as dt
import itertools
import json
from collections import Counter, defaultdict

import pyarrow as pa
import pytest
from aave_sim import MAX, AaveSim, random_market
from comet_sim import CometSim, addr
from test_ledger import build as build_aave
from test_ledger import comet_market, fit

from ch1runs import comet_debt as CD
from ch1runs import ledger_comet as LC
from ch1runs import positions as P
from ch1runs import qa_positions as Q
from ch1runs.comet import R07_COLLATERAL, R07C_SCHEMA
from ch1runs.ledger import ERAS_FILE
from ch1runs.storage import Store
from ch1runs.timeindex import HourIndex

DAY = int(dt.datetime(2023, 9, 29, tzinfo=dt.UTC).timestamp())


@pytest.fixture()
def window(settings):
    """The settings with a window that fits the simulated days (late September to October 2023)."""
    return dataclasses.replace(settings, history_start=dt.date(2023, 9, 1), state_start=dt.date(2023, 9, 1),
                               comet_history_start=dt.date(2023, 9, 1), comet_state_start=dt.date(2023, 9, 1),
                               extraction_end=dt.date(2023, 10, 31))


def debt_state(store, market="comet_usdc"):
    months = sorted(p.parent.name.split("=")[1] for p in store.files(CD.DEBT_STATE) if f"market={market}" in p.parts)
    rows = store.read(store.partition(CD.DEBT_STATE, market=market, month=months[-1])).to_pylist()
    return {r["owner"]: int(r["scaled"]) for r in rows}


def debt_stats(store, market="comet_usdc"):
    out = {}
    for p in store.files(CD.DEBT):
        if f"market={market}" in p.parts:
            for k, v in store.manifest(p)["params"]["stats"].items():
                out[k] = out.get(k, 0) + v
    return out


class RecordingSim(CometSim):
    """The model, noting the accounts whose borrowing or repayment a base transfer hides (no event names them)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.hidden: set[str] = set()

    def transfer(self, src, dst, amount):
        so, do = self.p[src], self.p[dst]
        super().transfer(src, dst, amount)
        named = {(r["from_address"], r["to_address"]) for r in self.r06
                 if r["event"] == "Transfer" and r["transaction_hash"] == self.tx}
        if (so > 0 > self.p[src] or (so <= 0 and self.p[src] < so)) and not any(f == src for f, _t in named):
            self.hidden.add(src)  # borrowed, and no burn names it
        if do < 0 and self.p[dst] > do and not any(t == dst for _f, t in named):
            self.hidden.add(dst)  # repaid, and no mint names it


def test_compound_debt_follows_the_contract_account_by_account(window):
    sim = comet_market(window, seed=5, days=4)
    store = Store(window.data_dir)
    sim.write(store)
    out = CD.build_comet_debt(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    assert out[0]["months_built"] == 2
    rec = CD.reconcile_debt(store, "comet_usdc")
    assert rec["hours"] > 90 and rec["max_share_apart"] < 1e-6 and rec["hours_beyond_tolerance"] == 0
    got = debt_state(store)
    true = {a: -p for a, p in sim.p.items() if p < 0}
    assert set(true) <= set(got) | set()
    for a, p in true.items():
        assert abs(got.get(a, 0) - p) <= max(20, p * 1e-6), a
    stats = debt_stats(store)
    assert stats["changes_exact_index"] > 0 and stats.get("repaid_beyond_debt", 0) == 0
    # The supply ledger is untouched by the borrow path the replay now also returns.
    assert LC.build_comet_ledger(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])[0][
        "months_built"] == 2
    assert LC.reconcile_comet(store, "comet_usdc")["hours_beyond_tolerance"] == 0


def test_compound_debt_channels_whole_repayments_and_hidden_sides(window):
    sim = RecordingSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                       base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 29, 0, 10, tzinfo=dt.UTC))
    a, b, c, d, _e, f, g, h = (addr(x) for x in "abcdefgh")
    plan = [
        (900, lambda: sim.supply(a, a, 10**13)),
        (1200, lambda: sim.withdraw(b, b, 5 * 10**11)),               # borrows from nothing
        (4000, lambda: sim.supply(b, b, 2 * 10**11)),                 # repays part
        (4300, lambda: sim.supply(c, c, 10**11)),
        (4600, lambda: sim.withdraw(c, c, 10**11 + 3 * 10**10)),      # takes its supply and borrows the rest
        (8000, lambda: (sim.accrue(), sim.supply(b, b, -sim.pv(sim.p[b])))),  # Supply(max): all of it, to the unit
        (8300, lambda: sim.withdraw(d, d, 10**11)),
        (9000, lambda: sim.absorb(addr("absorber"), d, 0)),            # wipes its debt
        (9600, lambda: sim.transfer(a, f, 10**13 + 10**12)),           # more than a supplies: a borrows the rest
        (12000, lambda: sim.supply(g, g, 10**12)),
        (12300, lambda: sim.withdraw(h, h, 10**11)),
        (12600, lambda: sim.transfer(g, h, 5 * 10**10)),               # h repays, and no event names h
        (16000, lambda: sim.supply(c, c, 10**13)),                     # repays all and supplies: a Transfer follows
    ]
    done = []

    def step():
        if len(done) < len(plan) and sim.ts >= DAY + plan[len(done)][0]:
            plan[len(done)][1]()
            done.append(sim.ts)

    sim.run_to(DAY + 6 * 3600, step)
    assert len(done) == len(plan) and sim.hidden == {h}
    store = Store(window.data_dir)
    sim.write(store)
    CD.build_comet_debt(fit(window, sim), store, HourIndex.from_store(store), ["comet_usdc"])
    got = debt_state(store)
    true = {x: -p for x, p in sim.p.items() if p < 0}
    assert set(got) == set(true) == {a, h}
    assert abs(got[a] - true[a]) <= 2
    # h's repayment is unattributed: its debt stays at what it borrowed, and the totals still add up.
    assert got[h] > true[h]
    assert CD.reconcile_debt(store, "comet_usdc")["max_share_apart"] < 1e-9
    rows = store.read_all(CD.DEBT).to_pylist()
    by = {}
    for r in rows:
        by.setdefault(r["owner"], []).append((r["channel"], r["balance_after_tx"] == 0))
    assert by[b] == [("borrow", False), ("repay", False), ("repay", True)]
    assert by[c] == [("borrow", False), ("repay", True)] and by[d] == [("borrow", False), ("liquidation", True)]
    assert by[a] == [("transfer", False)]
    stats = debt_stats(store)
    assert stats["unattributed_repay"] == 1 and stats.get("repaid_beyond_debt", 0) == 0


# ---------------------------------------------------------------------------- D2: position spells

ALICE, BOB, CAROL = addr("alice"), addr("bob"), addr("carol")


def d2_months(store, market):
    return sorted(p.parent.name.split("=")[1] for p in store.files(P.D2) if f"market={market}" in p.parts)


def d2_month(store, market, month):
    return store.read(store.partition(P.D2, market=market, month=month)).to_pylist()


def open_rows(store, market, month):
    return {(r["owner"], r["reserve"], r["kind"]): r for r in d2_month(store, market, month)
            if r["valid_to_block"] is None}


def amounts(r):
    return int(r["supply"]), int(r["variable_debt"] or 0), int(r["stable_debt"] or 0)


def assert_spells_chain(store, market):
    """Each month starts where the last ended, and one position's rows follow each other without overlapping."""
    months = d2_months(store, market)
    for a, b in itertools.pairwise(months):
        prev = open_rows(store, market, a)
        carried = {(r["owner"], r["reserve"], r["kind"]): r for r in d2_month(store, market, b)
                   if r["valid_from_tx"] == -1}
        assert set(prev) == set(carried)
        for k, r in carried.items():
            assert amounts(r) == amounts(prev[k]) and r["collateral_on"] == prev[k]["collateral_on"]
            assert (r["since_block"], r["since_tx"], r["emode"]) == (prev[k]["since_block"], prev[k]["since_tx"],
                                                                      prev[k]["emode"])
    for m in months:
        by = {}
        for r in d2_month(store, market, m):
            by.setdefault((r["owner"], r["reserve"]), []).append(r)
        for rows in by.values():
            rows.sort(key=lambda r: (r["valid_from_block"], r["valid_from_tx"]))
            for x, y in itertools.pairwise(rows):
                assert (x["valid_to_block"], x["valid_to_tx"]) <= (y["valid_from_block"], y["valid_from_tx"])
                assert x["valid_to_block"] is not None


def test_aave_spells_carry_the_ledgers_balances_across_months(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC))
    random_market(sim, n_steps=900, seed=7, upgrade_at=450)
    store, _ = build_aave(window, sim)
    out = P.build_positions(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    assert out[0]["months_built"] == 2 and out[0]["problems"] == {}
    months = d2_months(store, "aave_core")
    assert months == ["2023-09", "2023-10"]
    field = {}
    for r in sim.reserves.values():
        field.update({r.a.address: (r.asset, 0), r.v.address: (r.asset, 1), r.s.address: (r.asset, 2)})
    true: dict = {}
    for (token, user), s in sim.true_balances().items():
        reserve, k = field[token]
        true.setdefault((user, reserve), [0, 0, 0])[k] = s
    got = {(o, r): list(amounts(row)) for (o, r, _k), row in open_rows(store, "aave_core", months[-1]).items()}
    assert got == true
    assert_spells_chain(store, "aave_core")
    assert all(r["kind"] == "reserve" and r["emode"] == 0 for r in d2_month(store, "aave_core", months[0]))
    eras = {r["token"]: (r["reserve"], r["token_type"]) for r in store.read(store.file(*ERAS_FILE)).to_pylist()}
    for m in months:  # the check of chunk 8's QA: D2 at each month's end is the ledger's state then
        assert Q.ledger_differences(window, store, "aave_core", m, eras) == []
    assert P.build_positions(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])[0][
        "months_built"] == 0


def test_aave_spells_follow_collateral_flags_and_emode(window):
    sim = AaveSim(start=dt.datetime(2023, 9, 30, 20, tzinfo=dt.UTC))
    usdc, weth = sim.list_reserve("USDC").asset, sim.list_reserve("WETH").asset
    sim.next_block()
    sim.begin(ALICE)
    sim.supply(ALICE, "USDC", 10**9, in_tx=True)
    sim.pool_event("ReserveUsedAsCollateralEnabled", reserve=usdc, user=ALICE)
    sim.next_block(10)
    sim.begin(BOB)
    sim.supply(BOB, "WETH", 10**18, in_tx=True)
    sim.pool_event("ReserveUsedAsCollateralEnabled", reserve=weth, user=BOB)
    sim.next_block(10)
    sim.begin(BOB)
    sim.pool_event("UserEModeSet", user=BOB, category_id=1)
    sim.next_block(10)
    sim.borrow(BOB, "USDC", 10**8)
    sim.next_block(10)
    sim.begin(ALICE)
    sim.pool_event("ReserveUsedAsCollateralDisabled", reserve=usdc, user=ALICE)
    sim.advance(6)  # into October
    sim.begin(BOB)
    sim.pool_event("UserEModeSet", user=BOB, category_id=0)
    sim.next_block(10)
    sim.withdraw(ALICE, "USDC", MAX)
    sim.next_block(10)
    sim.begin(CAROL)
    sim.pool_event("UserEModeSet", user=CAROL, category_id=2)  # before it supplies anything
    sim.next_block(10)
    sim.supply(CAROL, "WETH", 10**17)
    store, _ = build_aave(window, sim)
    P.build_positions(fit(window, sim), store, HourIndex.from_store(store), ["aave_core"])
    rows = sorted((r for m in d2_months(store, "aave_core") for r in d2_month(store, "aave_core", m)),
                  key=lambda r: (r["valid_from_block"], r["valid_from_tx"]))

    def seq(owner, reserve):  # (carried, collateral on, e-mode, supply, debt, still open)
        return [(r["valid_from_tx"] == -1, r["collateral_on"], r["emode"], int(r["supply"]) > 0,
                 int(r["variable_debt"]) > 0, r["valid_to_block"] is None)
                for r in rows if (r["owner"], r["reserve"]) == (owner, reserve)]

    # September's last rows stay open (they run on past the month's end); October carries them in
    assert seq(ALICE, usdc) == [(False, True, 0, True, False, False), (False, False, 0, True, False, True),
                                (True, False, 0, True, False, False)]
    assert seq(BOB, weth) == [(False, True, 0, True, False, False), (False, True, 1, True, False, True),
                              (True, True, 1, True, False, False), (False, True, 0, True, False, True)]
    assert seq(BOB, usdc) == [(False, False, 1, False, True, True), (True, False, 1, False, True, False),
                              (False, False, 0, False, True, True)]
    assert seq(CAROL, weth) == [(False, False, 2, True, False, True)]
    carried = next(r for r in rows if r["valid_from_tx"] == -1 and r["owner"] == BOB and r["reserve"] == weth)
    first = [r for r in rows if r["owner"] == BOB and r["reserve"] == weth][1]
    assert (carried["since_block"], carried["since_tx"]) == (first["valid_from_block"], first["valid_from_tx"])
    state = store.read(store.partition(P.D2_STATE, market="aave_core", month="2023-10")).to_pylist()
    assert [(r["owner"], r["emode"]) for r in state if r["kind"] == "emode"] == [(CAROL, 2)]
    assert_spells_chain(store, "aave_core")
    t = P.state_at(rows, carried["valid_from_block"])
    assert t[(BOB, weth, "reserve")]["emode"] == 1 and (ALICE, usdc, "reserve") in t


class CollateralSim(CometSim):
    """The model with collateral balances (two assets) and their totals at every R07 read. As Comet's first
    implementation (2022) did, the market keeps what it absorbs as its own collateral, in the totals, until it
    sells it (WithdrawCollateral from the market itself)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.c: dict = defaultdict(int)
        self.own: dict = defaultdict(int)
        self.totals_at: dict = {}
        self.second = addr("wbtc-collateral")

    def supply_collateral(self, frm, dst, asset, amount):
        self.begin(frm)
        self.c[(dst, asset)] += amount
        self.emit("SupplyCollateral", from_address=frm, to_address=dst, asset=asset, amount=amount)

    def withdraw_collateral(self, src, to, asset, amount):
        self.begin(src)
        self.c[(src, asset)] -= amount
        self.emit("WithdrawCollateral", from_address=src, to_address=to, asset=asset, amount=amount)

    def transfer_collateral(self, frm, to, asset, amount):
        self.begin(frm)
        self.c[(frm, asset)] -= amount
        self.c[(to, asset)] += amount
        self.emit("TransferCollateral", from_address=frm, to_address=to, asset=asset, amount=amount)

    def absorb(self, absorber, account, collateral_value, transfer=True):
        n = len(self.r06)
        super().absorb(absorber, account, collateral_value, transfer)
        for r in self.r06[n:]:
            if r["event"] == "AbsorbCollateral":
                seized = self.c.pop((account, r["asset"]), 0)
                r["collateral_absorbed"] = str(seized)
                self.own[r["asset"]] += seized

    def sell(self, buyer, asset, amount):
        self.begin(buyer)
        self.own[asset] -= amount
        self.emit("WithdrawCollateral", from_address=self.comet, to_address=buyer, asset=asset, amount=amount)
        self.emit("BuyCollateral", buyer=buyer, asset=asset, collateral_amount=amount)

    def read_r07(self, t):
        totals: dict = defaultdict(int, self.own)
        for (_a, asset), v in self.c.items():
            totals[asset] += v
        self.totals_at[t] = dict(totals)
        return super().read_r07(t)

    def write(self, store):
        super().write(store)
        for path in store.files(R07_COLLATERAL):
            rows = []
            for r in store.read(path).to_pylist():
                t = int(r["snapshot_utc"].timestamp())
                for asset, symbol in ((self.collateral, "WETH"), (self.second, "WBTC")):
                    rows.append({**r, "asset": asset, "symbol": symbol,
                                 "total_supply_asset": str(self.totals_at.get(t, {}).get(asset, 0))})
            store.write(pa.Table.from_pylist(rows, schema=R07C_SCHEMA), path, name="R07_collateral", params={})


def collateral_market(window):
    sim = CollateralSim(market="comet_usdc", comet=window.comets["comet_usdc"].comet,
                        base=window.comets["comet_usdc"].base_token, start=dt.datetime(2023, 9, 30, 12, 10, tzinfo=dt.UTC))
    a, b, c, d, x = (addr(f"c-{t}") for t in "abcdx")
    weth, wbtc = sim.collateral, sim.second
    start = sim.ts
    plan = [
        (600, lambda: sim.supply(a, a, 10**13)),
        (1200, lambda: sim.supply_collateral(b, b, weth, 5 * 10**18)),
        (1800, lambda: sim.withdraw(b, b, 10**11)),                      # b borrows
        (2400, lambda: sim.supply_collateral(x, c, wbtc, 2 * 10**8)),    # supplied on c's behalf
        (3000, lambda: sim.withdraw(c, c, 5 * 10**10)),
        (3600, lambda: sim.transfer_collateral(b, d, weth, 10**18)),
        (4200, lambda: sim.withdraw_collateral(d, d, weth, 5 * 10**17)),
        (4800, lambda: sim.absorb(addr("absorber"), b, 0)),             # b's debt and weth are seized
        (5400, lambda: sim.sell(x, weth, 4 * 10**18 - 10**9)),           # 2022: the market sells most of it
        (43_800, lambda: sim.withdraw_collateral(d, d, weth, 5 * 10**17)),  # 1 October, 00:20: d has none left
        (46_200, lambda: (sim.accrue(), sim.supply(c, c, -sim.pv(sim.p[c])))),  # c repays all
    ]
    done = []

    def step():
        if len(done) < len(plan) and sim.ts >= start + plan[len(done)][0]:
            plan[len(done)][1]()
            done.append(sim.ts)

    sim.run_to(start + 16 * 3600, step)
    assert len(done) == len(plan)
    return sim, (a, b, c, d)


def test_compound_spells_hold_base_supply_debt_and_collateral(window):
    sim, (a, b, c, _d) = collateral_market(window)
    store = Store(window.data_dir)
    sim.write(store)
    fitted, hours = fit(window, sim), HourIndex.from_store(store)
    LC.build_comet_ledger(fitted, store, hours, ["comet_usdc"])
    CD.build_comet_debt(fitted, store, hours, ["comet_usdc"])
    out = P.build_positions(fitted, store, hours, ["comet_usdc"])
    assert out[0]["months_built"] == 2 and out[0]["problems"] == {}
    sold = sum(store.manifest(p)["params"]["stats"].get("collateral_events_of_the_market_itself", 0)
               for p in store.files(P.D2))
    assert sold == 1
    end = open_rows(store, "comet_usdc", "2023-10")
    coll = {(o, r): int(row["supply"]) for (o, r, k), row in end.items() if k == "collateral"}
    assert coll == {k: v for k, v in sim.c.items() if v} == {(c, sim.second): 2 * 10**8}
    base = {o: amounts(row)[:2] for (o, _r, k), row in end.items() if k == "base"}
    assert set(base) == {o for o, p in sim.p.items() if p} == {a}
    assert base[a][0] == sim.p[a] and base[a][1] == 0
    rows = [r for m in d2_months(store, "comet_usdc") for r in d2_month(store, "comet_usdc", m)]
    b_rows = sorted((r for r in rows if r["owner"] == b), key=lambda r: (r["kind"], r["valid_from_block"]))
    assert [(r["kind"], int(r["supply"]), int(r["variable_debt"] or 0) > 0) for r in b_rows] == [
        ("base", 0, True), ("collateral", 5 * 10**18, False), ("collateral", 4 * 10**18, False)]
    assert all(r["valid_to_block"] is not None for r in b_rows)  # all closed by the absorption
    assert all(r["variable_debt"] is None and r["collateral_on"] for r in rows if r["kind"] == "collateral")
    assert all(r["stable_debt"] is None and r["emode"] is None for r in rows)
    assert_spells_chain(store, "comet_usdc")
    row = {"comet": sim.comet, "base_token": sim.base}
    hours_compared, held = 0, {}
    for m in d2_months(store, "comet_usdc"):
        assert Q.ledger_differences(window, store, "comet_usdc", m, {}, row) == []
        n, gaps = Q.collateral_gaps(store, "comet_usdc", m, sim.comet, held)
        assert gaps == []
        hours_compared += n
    assert hours_compared == 2 * len(sim.totals_at)  # two assets at every hour
    assert held[sim.collateral][1] == 10**9          # what the market kept of what it absorbed
    # a collateral balance a unit short is found where it first shows (the gap moves with no absorption or sale);
    # a unit too many at every hour (more in D2 than in the market)
    path = store.partition(P.D2, market="comet_usdc", month="2023-10")
    t = store.read(path).to_pylist()
    k = next(n for n, r in enumerate(t) if r["kind"] == "collateral" and r["valid_from_tx"] == -1)
    for change, flagged in ((-1, 1), (2, 5)):
        t[k]["supply"] = int(t[k]["supply"]) + change
        store.write(pa.Table.from_pylist(t, schema=P.D2_SCHEMA), path, name="D2", params={})
        held = {}
        gaps = [g for m in d2_months(store, "comet_usdc")
                for g in Q.collateral_gaps(store, "comet_usdc", m, sim.comet, held)[1]]
        assert len(gaps) == flagged and gaps[0]["hour"] == "2023-10-01T00:00:00Z"


# ---------------------------------------------------------------------------- D3: wallet status

def test_wallet_status_by_hour_from_a_world_written_by_hand(settings):
    import status_world as W

    from ch1runs import wallet_status as S

    win, store, (a, b, c, d, e, f, g, h, i, j) = W.build(settings)
    usdc, comet = win.comets["comet_usdc"].base_token, win.comets["comet_usdc"].comet
    O_, H = W.OCT, W.HOUR
    ON = None
    out = S.build_wallet_status(win, store, HourIndex.from_store(store))
    assert out["status"] == "built" and out["months"] == 1 and out["months_read_before"] == 2
    assert out["problems"] == {}
    table = store.read(store.partition(S.D3, month="2023-10"))
    got: dict = {}
    for r in table.to_pylist():
        assert r["pure"] == (not r["debt_24h"])
        first = r["first_supply_utc"]
        got.setdefault(r["wallet"], []).append(
            ((int(r["from_utc"].timestamp()) - O_) // H, (int(r["to_utc"].timestamp()) - O_) // H, r["has_debt"],
             r["debt_24h"], r["debt_30d"], r["morpho_debt_24h"], r["wallet_type"],
             None if first is None else int(first.timestamp())))
    F, T, P_ = False, True, "plain"
    want = {
        a: [(0, 744, F, F, F, F, P_, W.at("2023-07-01T10:00"))],  # its first supply found in July, before the months read
        b: [(0, 11, F, F, F, F, P_, O_ - 20 * H), (11, 21, T, T, T, F, P_, O_ - 20 * H),
            (21, 45, F, T, T, F, P_, O_ - 20 * H), (45, 741, F, F, T, F, P_, O_ - 20 * H),
            (741, 744, F, F, F, F, P_, O_ - 20 * H)],
        c: [(0, 31, F, F, F, F, P_, W.at("2023-09-02T00:00")), (31, 41, F, F, F, F, P_, W.at("2023-09-02T00:00")),
            (41, 744, T, T, T, F, P_, W.at("2023-09-02T00:00"))],  # dust from hour 31: pure, but not strictly
        d: [(50, 51, F, F, F, F, P_, ON), (51, 61, F, F, F, F, P_, O_ + 50 * H), (61, 85, F, T, T, F, P_, O_ + 50 * H),
            (85, 744, F, F, T, F, P_, O_ + 50 * H)],
        e: [(70, 72, F, F, F, F, P_, ON), (72, 744, T, T, T, F, P_, ON)],
        f: [(0, 101, F, F, F, F, P_, W.at("2023-08-15T00:00")), (101, 135, F, F, F, T, P_, W.at("2023-08-15T00:00")),
            (135, 744, F, F, F, F, P_, W.at("2023-08-15T00:00"))],
        g: [(0, 201, F, F, F, F, P_, W.at("2023-09-05T00:00")),
            (201, 744, F, F, F, F, "eip7702_delegated", W.at("2023-09-05T00:00"))],
        h: [(300, 301, F, F, F, F, None, ON), (301, 306, F, F, F, F, None, O_ + 300 * H),
            (400, 744, F, F, F, F, None, O_ + 300 * H)],
        i: [(0, 20, F, T, T, F, P_, W.at("2023-09-02T01:00")), (20, 716, F, F, T, F, P_, W.at("2023-09-02T01:00")),
            (716, 744, F, F, F, F, P_, W.at("2023-09-02T01:00"))],
        j: [(499, 500, F, F, F, F, P_, ON), (500, 501, F, F, F, F, P_, O_ + 499 * H),
            (501, 744, T, T, T, F, P_, O_ + 499 * H)],  # valued at the new reserve's first read
    }
    assert got == want
    # without the $1 floor, only C's dust changes anything: from hour 31 it owes $0.525 in Aave Core
    strict = {(r["wallet"], (int(r["from_utc"].timestamp()) - O_) // H): (r["pure"], r["pure_strict"])
              for r in table.to_pylist()}
    assert [strict[(c, k)] for k in (0, 31, 41)] == [(True, True), (True, False), (False, False)]
    assert all(p == q for (w, _k), (p, q) in strict.items() if w != c)
    params = store.manifest(store.partition(S.D3, month="2023-10"))["params"]
    assert params["unlabelled_wallets"] == 1 and params["dust_usd"] == 1.0
    assert params["wallets"] == 10 and params["morpho_wallet_hours"] == 34
    first_reads = params["stats"].get("valued_at_r05s_first_hour", 0) + params["stats"].get(
        "valued_at_the_reserves_first_read", 0)
    assert first_reads == 1  # j's debt, borrowed in the hour NEW was listed
    # Rebuilt only when an input changes; a dearer index for Aave Core's USDC debt turns C's dust into debt.
    assert S.build_wallet_status(win, store, HourIndex.from_store(store))["status"] == "skipped (complete)"
    W.write_prices(store, usdc, comet, nvd={("aave_core", usdc): 3 * 10**27, ("aave_core", W.WETH): 10**27,
                                            ("sparklend", usdc): 10**27})
    S.build_wallet_status(win, store, HourIndex.from_store(store))
    rows = [r for r in store.read(store.partition(S.D3, month="2023-10")).to_pylist() if r["wallet"] == c]
    assert [((int(r["from_utc"].timestamp()) - O_) // H, r["has_debt"]) for r in rows] == [(0, False), (31, True)]


def test_positions_checks_read_the_endpoint_both_ways(settings):
    import status_world as W

    from ch1runs import wallet_status as S
    from ch1runs.comet import CometRegistry
    from ch1runs.registry import Registry

    win, store, wallets = W.build(settings)
    hours = HourIndex.from_store(store)
    S.build_wallet_status(win, store, hours)
    registry, comets = Registry.from_store(store), CometRegistry.from_store(store)

    def report(client):
        Q.qa_positions(win, store, hours, client, registry, comets)
        return {c["check"].split(":")[0]: c for c in json.loads(
            (win.reports_dir / "qa" / "chunk8_positions.json").read_text())["checks"]}

    checks = report(W.endpoint(store, win))
    for name in ("D2 built without problems (every log with its transaction's index; Compound v3 collateral never "
                 "below zero and absorbed whole)",
                 "a sample of Aave-family wallets read from the endpoint at month ends",
                 "a sample of Compound v3 accounts read from the endpoint at month ends",
                 "pure-supplier status both ways (A4)"):
        assert checks[name]["pass"], (name, checks[name]["detail"])
    status = json.loads((win.reports_dir / "qa" / "chunk8_positions.json").read_text())["tables"]["Pure-supplier check"]
    cats = Counter(r["category"] for r in status)
    # one hour from each run chosen: every run with debt (B, C, E, J) and every pure run after debt (B, D, I)
    assert cats["debtor"] == 4 and cats["pure"] == 15 and cats["pure, owed in the past 30 days"] == 3
    # A wallet that owes $2 more in Aave Core than D2 knows of fails the check wherever it is called pure.
    a = wallets[0]
    assert any(r["wallet"] == a for r in status)
    checks = report(W.endpoint(store, win, owe_more={a: 2 * 10**6}))
    assert not checks["pure-supplier status both ways (A4)"]["pass"]
