"""Chunk 9, the pool x hour panel (D6), in the worlds of `panel_world` and `exposure_world`."""

import math

import panel_world as W
import pytest

from ch1runs.panel import D6_OUTCOMES, D6_STATE, POOLS_FILE, build_panel

H = W.HOUR


def _state(store):
    rows = store.read(store.partition(D6_STATE, market="aave_core", month="2023-10")).to_pylist()
    return {(r["reserve"], int(r["hour_utc"].timestamp())): r for r in rows}


def _outcomes(store):
    rows = store.read(store.partition(D6_OUTCOMES, market="aave_core", month="2023-10")).to_pylist()
    return {(r["reserve"], int(r["hour_utc"].timestamp()), r["group"]): r for r in rows}


def test_suppliers_and_state_at_the_hour_s_start(settings):
    win, store, hidx = W.build(settings)
    out = build_panel(win, store, hidx)
    assert {o["status"] for o in out[:-1]} == {"built"}
    s = _state(store)[(W.USDC, W.X - H)]
    assert s["supply"] == pytest.approx(8_900) and s["borrows"] == pytest.approx(4_000)
    assert s["utilisation"] == pytest.approx(4_000 / 8_900) and s["spare_cash"] == pytest.approx(4_900)
    assert s["buffer"] == pytest.approx(4_900 / 8_900) and s["supply_rate"] == pytest.approx(0.03)
    assert s["kink"] == pytest.approx(0.9) and s["slope2"] == pytest.approx(0.6)
    assert s["pure_balance"] == pytest.approx(1_800)             # P1, P2 and the vault
    assert s["pure_direct_balance"] == pytest.approx(1_500)      # without the vault
    assert s["levered_balance"] == pytest.approx(2_000) and s["sky_balance"] == pytest.approx(5_000)
    assert s["treasury_balance"] == pytest.approx(100) and s["all_balance"] == pytest.approx(8_900)
    assert s["pure_count"] == 3 and s["all_count"] == 6 and s["unknown_status_wallets"] == 0
    assert s["pure_top10"] == pytest.approx(1_800) and s["coverage_shortfall"] == pytest.approx(1_800 / 4_900)
    assert s["intermediated_share"] == pytest.approx(5_400 / 8_900)  # the vault, Sky and the treasury
    flows = _state(store)
    assert flows[(W.USDC, W.X)]["withdrawn"] == pytest.approx(600) and flows[(W.USDC, W.X)]["withdrawals"] == 1
    assert flows[(W.USDC, W.X + 2 * H)]["deposited"] == pytest.approx(200)
    assert flows[(W.WETH, W.X + H)]["repaid"] == pytest.approx(0.2)


def test_outcomes_follow_the_wallets_of_the_hour_s_start(settings):
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    o = _outcomes(store)
    pure = o[(W.USDC, W.X - H, "pure")]
    assert pure["balance"] == pytest.approx(1_800) and pure["count"] == 3
    assert pure["outflow_1h"] == pytest.approx(600 / 1_800)
    assert pure["outflow_24h"] == pytest.approx(1_000 / 1_800)            # P1's 1,200 capped at its 1,000
    assert pure["outflow_24h_uncapped"] == pytest.approx(1_200 / 1_800)
    assert pure["exit_share_24h"] == pytest.approx(1 / 3)
    assert pure["net_flow_24h"] == pytest.approx((-600 + 200 + 500 - 600) / 1_800)  # N counts: pure when it came
    assert pure["outflow_over_spare_24h"] == pytest.approx(1_000 / 4_900)
    lev = o[(W.USDC, W.X - H, "levered")]
    assert lev["outflow_24h"] == pytest.approx(600 / 2_000)               # 1,000 less the $400 repaid with it
    assert o[(W.USDC, W.X - H, "sky")]["outflow_24h"] == 0
    assert o[(W.USDC, W.X - H, "pure_direct")]["outflow_24h"] == pytest.approx(1_000 / 1_500)
    later = o[(W.USDC, W.X + 2 * H, "pure")]                             # after P1's first withdrawal; N comes
    assert later["balance"] == pytest.approx(400 + 500 + 300)              # during this hour, so not yet in
    assert later["outflow_24h"] == pytest.approx(400 / 1_200)             # P1's 600 capped at its 400
    last = o[(W.USDC, W.NOV - 10 * H, "pure")]
    assert last["outflow_24h"] is None and last["outflow_1h"] is not None  # its day runs past the data
    assert o[(W.USDC, W.X - 2 * H, "pure")]["outflow_1h"] == 0


def test_a_round_trip_in_one_transaction_is_not_a_withdrawal(settings):
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    s, o = _state(store), _outcomes(store)
    rt = s[(W.USDC, W.RT)]
    assert rt["withdrawn"] == 0 and rt["deposited"] == 0 and rt["withdrawals"] == 0
    assert rt["withdrawn_round_trips"] == pytest.approx(2_000)
    before = o[(W.USDC, W.RT - H, "pure")]
    assert before["balance"] == pytest.approx(1_300)                    # P1 300, P2 500, the vault 300, N 200
    assert before["outflow_1h"] == 0                                     # not P2's 2,000 capped at its 500
    assert before["outflow_24h_uncapped"] == pytest.approx(100 / 1_300)  # P2's 100 at TM only
    assert before["net_flow_24h"] == pytest.approx(-100 / 1_300)


def test_round_trips_share_out_pro_rata():
    import numpy as np

    from ch1runs.panel import Events

    e = Events.__new__(Events)
    e.n = 6
    e.wid = np.array([1, 1, 1, 2, 2, 1])
    e.pool = np.array([0, 0, 0, 0, 0, 1])
    e.txid = np.array([0, 0, 0, 1, 2, 0])                  # transactions a, a, a, b, c, a
    e.tokens = np.array([200.0, 100.0, 120.0, 50.0, 50.0, 40.0])
    e.channel = np.array(["withdrawal", "withdrawal", "deposit", "withdrawal", "deposit", "deposit"], dtype=object)
    e.supply, e.debt = np.ones(6, dtype=bool), np.zeros(6, dtype=bool)
    keep_w, keep_d = e.round_trips()
    assert keep_w[:2] == pytest.approx([0.6, 0.6])        # 300 out, 120 back: 180 withdrawn, shared out
    assert keep_d[2] == 0 and keep_d[5] == 1              # the other pool's deposit is its own
    assert keep_w[3] == 1 and keep_d[4] == 1              # two transactions: no round trip



def test_the_outflow_kept_out_nets_what_is_put_back_within_a_day(settings):
    """(b), 26 October 2026: P1's 500 deposited 3 hours after its first 600 puts most of it back; its second 600,
    with nothing deposited in the day after it, stays out."""
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    o = _outcomes(store)
    pure = o[(W.USDC, W.X - H, "pure")]
    assert pure["outflow_24h"] == pytest.approx(1_000 / 1_800)            # P1's 1,200 capped at its 1,000
    assert pure["outflow_24h_kept_out"] == pytest.approx(700 / 1_800)     # 100 of the first 600, and the second
    assert o[(W.USDC, W.X - H, "pure_direct")]["outflow_24h_kept_out"] == pytest.approx(700 / 1_500)
    assert o[(W.USDC, W.X - H, "levered")]["outflow_24h_kept_out"] == pytest.approx(600 / 2_000)  # nothing back
    later = o[(W.USDC, W.X + 2 * H, "pure")]                              # P1's second 600, capped at its 400
    assert later["outflow_24h_kept_out"] == pytest.approx(400 / 1_200) == later["outflow_24h"]
    assert o[(W.USDC, W.TM - H, "pure")]["outflow_24h_kept_out"] == pytest.approx(100 / 1_300)  # P2's 100 at TM
    edge = o[(W.USDC, W.NOV - 30 * H, "pure")]                            # its day ends before the data do, its
    assert edge["outflow_24h"] is not None and edge["outflow_24h_kept_out"] is None  # second day does not


def test_a_deposit_puts_back_the_earliest_withdrawals_open_within_a_day():
    import numpy as np

    from ch1runs.panel import Events

    e = Events.__new__(Events)
    # wallet 1, pool 0: out 100 (hour 0), out 50 (hour 5), in 120 (hour 20), in 60 (hour 30), out 40 (hour 40,
    # block 1), in 40 (hour 40, block 2); wallet 2: in 70 (hour 0), out 70 (hour 1); wallet 1, pool 1: in 30
    # (hour 41); wallet 3: out 80 (hour 0), in 80 (hour 24); wallet 4: out 10 (hour 0), in 10 (hour 25)
    rows = [(1, 0, 0, 1, "withdrawal", 100.0), (1, 0, 5, 1, "withdrawal", 50.0), (1, 0, 20, 1, "deposit", 120.0),
            (1, 0, 30, 1, "deposit", 60.0), (1, 0, 40, 1, "withdrawal", 40.0), (1, 0, 40, 2, "deposit", 40.0),
            (2, 0, 0, 1, "deposit", 70.0), (2, 0, 1, 1, "withdrawal", 70.0), (1, 1, 41, 1, "deposit", 30.0),
            (3, 0, 0, 1, "withdrawal", 80.0), (3, 0, 24, 1, "deposit", 80.0),
            (4, 0, 0, 1, "withdrawal", 10.0), (4, 0, 25, 1, "deposit", 10.0)]
    e.n = len(rows)
    e.wid, e.pool, e.hour = (np.array([r[i] for r in rows]) for i in range(3))
    e.block = e.hour * 300 + np.array([r[3] for r in rows])
    e.log_index, e.part = np.zeros(e.n, dtype=np.int64), np.zeros(e.n, dtype=np.int64)
    e.channel = np.array([r[4] for r in rows], dtype=object)
    e.supply, e.debt = np.ones(e.n, dtype=bool), np.zeros(e.n, dtype=bool)
    tok = np.array([r[5] for r in rows])
    kept = e.put_back(tok, tok)
    assert kept[:2] == pytest.approx([0.0, 30 / 50])   # 120 back: the first 100, then 20 of the 50
    assert kept[4] == 0.0                              # put back in a later block of its own hour
    assert kept[7] == 1.0                              # a deposit before a withdrawal puts nothing back
    assert kept[9] == 0.0 and kept[11] == 1.0          # 24 hours after: back; 25: too late
    assert kept[2] == 1.0 and kept[8] == 1.0           # deposits are not withdrawals; another pool's is its own


def test_a_change_to_the_outcomes_rules_rebuilds_the_outcomes_only(settings, monkeypatch):
    import ch1runs.panel as P

    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    state = store.partition(D6_STATE, market="aave_core", month="2023-10")
    before = store.manifest(state)
    monkeypatch.setattr(P, "OUTCOME_RULES", P.OUTCOME_RULES + 1)
    out = build_panel(win, store, hidx)
    months = [o for o in out if "month" in o]
    assert {o["status"] for o in months} == {"built (outcomes only)"}
    assert store.manifest(state) == before                                # D6_state untouched
    assert out[-1] == {"table": "D6_pools", "status": "skipped (D6_state unchanged)"}
    o = store.manifest(store.partition(D6_OUTCOMES, market="aave_core", month="2023-10"))["params"]
    assert o["outcome_rules"] == P.OUTCOME_RULES and o["put_back"][W.USDC] == pytest.approx([2_300, 500])

A5_CALLS = [
    {"hour": W.X + H, "owner": W.P1, "amount": 900},                       # 600 of it withdrawn at X + 5 h
    {"hour": W.X + 10 * H, "owner": W.P2, "amount": 4_500},                # above the hour's spare cash of 3,400
    {"hour": W.X + 10 * H, "block": 7, "owner": W.P2, "amount": 150},      # its retries, smaller
    {"hour": W.X + 12 * H, "owner": W.P2, "amount": 200},
    {"hour": W.X + 4 * H, "owner": W.V, "amount": "all"},                  # the vault asks for all of it
    {"hour": W.X + 30 * H, "owner": W.GATEWAY, "sender": W.N, "amount": 100, "direct": False},   # for N
    {"hour": W.X + 8 * H, "owner": W.P1, "amount": 250, "revert": "0x6679996d"},   # the health factor: not cash
    {"hour": W.X + 9 * H, "owner": W.P1, "amount": 250, "call_failed": False},     # went through; the tx failed
]


def test_a5_adds_the_withdrawals_that_failed_for_want_of_cash(settings):
    """A5 (29 October 2026): each wallet once in the window, at its largest attempt, net of what it withdrew from the
    window's first attempt on, up to its balance at t; "all of it" asks for the whole; a router's call counts for
    its sender; the strict outcome keeps only the attempts above the hour's spare cash. R14 rebuilds the outcomes
    alone."""
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    plain = _outcomes(store)[(W.USDC, W.X - H, "pure")]
    assert plain["outflow_24h_with_failed"] == plain["outflow_24h_with_failed_strict"] == plain["outflow_24h"]
    state = store.partition(D6_STATE, market="aave_core", month="2023-10")
    before = store.manifest(state)
    W.write_r14(store, A5_CALLS)
    out = build_panel(win, store, hidx)
    status = {o["month"]: o["status"] for o in out if "month" in o}
    assert status == {"2023-10": "built (outcomes only)"} and store.manifest(state) == before
    o = _outcomes(store)
    first = o[(W.USDC, W.X - H, "pure")]                                   # P1 1,000, P2 500, the vault 300
    assert first["outflow_24h"] == pytest.approx(1_000 / 1_800)           # P1's 1,200 capped at its 1,000
    assert first["outflow_24h_with_failed"] == pytest.approx(1)           # P2's 4,500 capped at 500; the vault's 300
    assert first["outflow_24h_with_failed_strict"] == pytest.approx(1_500 / 1_800)
    assert first["outflow_12h"] == first["outflow_48h"] == pytest.approx(1_000 / 1_800)
    at_x = o[(W.USDC, W.X, "pure")]                                        # P1's 900 less its 600 at X + 5 h
    assert at_x["outflow_24h"] == pytest.approx(600 / 1_800)
    assert at_x["outflow_24h_with_failed"] == pytest.approx((900 + 500 + 300) / 1_800)
    assert at_x["outflow_24h_with_failed_strict"] == pytest.approx((600 + 500) / 1_800)
    later = o[(W.USDC, W.X + 6 * H, "pure")]                               # P2, and N through the router
    assert later["balance"] == pytest.approx(1_300) and later["outflow_24h"] == 0
    assert later["outflow_24h_with_failed"] == pytest.approx(600 / 1_300)
    assert later["outflow_24h_with_failed_strict"] == pytest.approx(500 / 1_300)
    assert o[(W.USDC, W.X + 20 * H, "pure")]["outflow_24h_with_failed"] == pytest.approx(100 / 1_300)
    direct = o[(W.USDC, W.X - H, "pure_direct")]                           # without the vault
    assert direct["outflow_24h_with_failed"] == pytest.approx(1) == direct["outflow_24h_with_failed_strict"]
    assert o[(W.USDC, W.X - H, "levered")]["outflow_24h_with_failed"] == o[(W.USDC, W.X - H, "levered")]["outflow_24h"]
    stats = store.manifest(store.partition(D6_OUTCOMES, market="aave_core", month="2023-10"))["params"]["stats"]
    assert (stats["a5_failed_calls"], stats["a5_failed_calls_strict"], stats["a5_counted_for_the_sender"],
            stats["a5_no_balance_in_the_pool"]) == (6, 1, 1, 0)


def test_a5_strict_is_netted_from_the_first_attempt_of_either_kind():
    """A wallet of 1,000 withdraws 300 at hour 5, between a failed attempt of 500 at hour 3 and one of 800 above the
    spare cash at hour 8: both outflows net the 300 from hour 3 on, so the strict one (800 less 300) equals the
    other and is never above it, as netting it from hour 8 would make it (all 800, capped at 1,000)."""
    from types import SimpleNamespace

    import numpy as np

    from ch1runs.panel import GROUPS, _a5_added

    H, width = 30, 30 + 170
    pc_ = {"wid": np.array([0]), "a": np.array([0]), "b": np.array([H]), "scaled": np.array([1_000.0])}
    grp = {g: np.array([g == "pure"]) for g in GROUPS}
    wd = (np.array([0]), np.array([5]), np.array([300.0]), np.array([300.0]))
    failed = (np.array([0, 0]), np.array([3, 8]), np.array([500.0, 800.0]), np.array([False, True]))
    add, strict = _a5_added(SimpleNamespace(H=H), pc_, grp, np.ones(H + 200), wd, failed, np.array([0]), width)
    assert add["pure"][0] == pytest.approx(500) == strict["pure"][0]        # 300 + (800 - 300), less the 300
    assert (strict["pure"] <= add["pure"] + 1e-12).all() and not add["levered"].any()
    assert add["pure"][4] == pytest.approx(700) == strict["pure"][4]        # hour 3 is out of hour 4's window
    assert add["pure"][5] == pytest.approx(800) == strict["pure"][5]        # after the 300: hour 8's 800 alone


def test_the_5_minute_timing_counts_from_each_bar_on(settings):
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    o = _outcomes(store)
    tm = o[(W.USDC, W.TM, "pure")]
    assert tm["outflow_24h"] == 0
    assert tm["outflow_24h_from_bar"] == pytest.approx([100 / 1_300] * 8 + [0] * 4)   # P2's 100 in bar 7
    assert o[(W.USDC, W.TM - H, "pure")]["outflow_24h_from_bar"] == pytest.approx([100 / 1_300] * 12)
    x = o[(W.USDC, W.X, "pure")]           # P1's 600 in bar 0 of hour X, then 600 more at X + 5 h, of its 1,000
    assert x["outflow_24h"] == pytest.approx(600 / 1_800)
    assert x["outflow_24h_from_bar"] == pytest.approx([1_000 / 1_800] + [600 / 1_800] * 11)
    assert o[(W.USDC, W.X, "levered")]["outflow_24h_from_bar"] == pytest.approx([600 / 2_000] * 12)  # net of $400
    assert o[(W.USDC, W.NOV - 10 * H, "pure")]["outflow_24h_from_bar"] is None


def test_the_pool_list_classes_pools_by_the_frozen_rules(settings):
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx)
    pools = {r["symbol"]: r for r in store.read(store.file(*POOLS_FILE)).to_pylist()}
    assert set(pools) == {"USDC", "WETH"}
    u = pools["USDC"]
    assert u["hours_measured"] == 31 * 24 and u["median_utilisation"] == pytest.approx(4_000 / 7_400)  # after X
    assert u["class"] == "neither" and u["design_names"] == "lending"   # $8,900 is far below $50m
    assert u["fewer_than_100_suppliers"]                                  # three pure wallets, two direct
    assert pools["WETH"]["borrowing_on_share"] == 0                       # a cap of one token: under $1m
    assert math.isclose(u["borrowing_on_share"], 1.0)


def test_the_group_without_the_bots_wallets(settings, monkeypatch):
    """`pure_no_bots`: P2, which paid a named MEV bot in the block of its withdrawal in September, is left out in
    October; P1, which did so in October only, stays in October (no wallet leaves for what it did in the month)."""
    import datetime as dt
    import json
    from decimal import Decimal

    import pyarrow as pa

    import ch1runs.qa_panel as Q
    from ch1runs.transfers import R12_TRANSFERS, TRANSFERS_SCHEMA

    win, store, hidx = W.build(settings)
    bot = "0x000000000035b5e5ad9019092c665357240f594e"         # named in config/destinations.yaml

    def paid(owner, t, block):
        return {"market": "aave_core", "withdrawal_block": block, "withdrawal_transaction_hash": "0x" + "ab" * 32,
                "withdrawal_log_index": 1, "withdrawal_part": 0, "owner": owner, "token": W.USDC, "kind": "owner",
                "block_number": block, "block_timestamp": dt.datetime.fromtimestamp(t, dt.UTC), "transaction_index": 2,
                "log_index": 5, "from_address": owner, "to_address": bot, "amount": Decimal(10**6), "seconds_after": 0}

    for month, owner, t in (("2023-09", W.P2, W.OCT - 20 * 86400), ("2023-10", W.P1, W.X)):
        store.write(pa.Table.from_pylist([paid(owner, t, 18_000_000)], schema=TRANSFERS_SCHEMA),
                    store.partition(R12_TRANSFERS, month=month), name="R12_withdrawal_transfers", params={})
    build_panel(win, store, hidx)
    s = _state(store)[(W.USDC, W.X - H)]
    assert s["pure_balance"] == pytest.approx(1_800) and s["pure_no_bots_balance"] == pytest.approx(1_800 - 500)
    o = _outcomes(store)[(W.USDC, W.X - H, "pure_no_bots")]
    assert o["balance"] == pytest.approx(1_300) and o["outflow_24h"] == pytest.approx(1_000 / 1_300)  # P1's
    monkeypatch.setattr(Q, "SPARE_MIN_USD", 0.0)
    assert Q.qa_panel(win, store, hidx)
    report = json.loads((win.reports_dir / "qa" / "chunk9_panel.json").read_text())
    (links,) = [c for c in report["checks"] if c["check"].startswith("D6_bot_links")]
    assert links["pass"] and "2 funders (2 in one month only); R12 read: 2023-09 to 2023-10" in links["detail"]
    (left,) = [v for k, v in report["tables"].items() if k.startswith("The pure balance that `pure_no_bots`")]
    assert left[0]["pool"] == "USDC" and left[-1]["pool"] == "all"


def test_a_month_is_rebuilt_only_when_an_input_changes(settings):
    win, store, hidx = W.build(settings)
    build_panel(win, store, hidx, months=["2023-10"])
    out = build_panel(win, store, hidx, months=["2023-10"])
    assert {o["status"] for o in out} == {"skipped (complete)"}


def test_the_panel_checks_pass(settings, monkeypatch):
    import json

    import ch1runs.qa_panel as Q

    win, store, hidx = W.build(settings)
    W.write_r14(store, A5_CALLS)
    build_panel(win, store, hidx)
    monkeypatch.setattr(Q, "SPARE_MIN_USD", 0.0)             # the world's pools are far below $1m
    assert Q.qa_panel(win, store, hidx)
    report = json.loads((win.reports_dir / "qa" / "chunk9_panel.json").read_text())
    assert all(c["pass"] for c in report["checks"])
    (rates,) = [c for c in report["checks"] if c["check"].startswith("the design's index")]
    assert rates["detail"].startswith("0 of 1,488")        # two reserves x 744 hours of October
    (spare,) = [c for c in report["checks"] if c["check"].startswith("the design's spare-cash")]
    assert spare["detail"].startswith("0 pool-hours beyond in 0 pool-months, of 1,488;")
    (trips,) = [c for c in report["checks"] if c["check"].startswith("withdrawals are net of same-transaction")]
    assert trips["detail"].startswith("0 of 2 pool-months differ; 0 pool-hours below zero; 1 of 2 pools")
    (kept,) = [c for c in report["checks"] if c["check"].startswith("the outflow kept out")]
    assert kept["detail"].startswith("0 out of range, 0 empty with a full window and a balance, 0 filled past")
    assert kept["detail"].endswith("0 of 2 pool-months differ from D1")
    (a5,) = [c for c in report["checks"] if c["check"].startswith("A5's outflows")]
    assert " 0 out of range, 0 empty where the outflow is not" in a5["detail"] and not a5["detail"].startswith("0 ")
    (back,) = [v for k, v in report["tables"].items() if k.startswith("What was put back within 24 hours")]
    assert {(r["pool"], r["put_back_in_D6"], r["put_back_from_D1"]) for r in back} == {("USDC", 500.0, 500.0),
                                                                                    ("WETH", 0.0, 0.0)}
    (netted,) = [v for k, v in report["tables"].items() if k.startswith("Same-transaction round trips")]
    assert netted == [{"market": "aave_core", "pool": "USDC", "withdrawn_net": 2_300.0, "round_trips": 2_000.0,
                       "share_of_gross": "46.51%"}]
    s = _state(store)
    first = s[(W.USDC, W.OCT)]                               # the month's first hour, from September's D2
    assert first["all_balance"] == pytest.approx(8_900) and first["pure_balance"] == pytest.approx(1_800)
