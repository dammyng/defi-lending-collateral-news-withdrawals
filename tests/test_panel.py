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
    (netted,) = [v for k, v in report["tables"].items() if k.startswith("Same-transaction round trips")]
    assert netted == [{"market": "aave_core", "pool": "USDC", "withdrawn_net": 2_300.0, "round_trips": 2_000.0,
                       "share_of_gross": "46.51%"}]
    s = _state(store)
    first = s[(W.USDC, W.OCT)]                               # the month's first hour, from September's D2
    assert first["all_balance"] == pytest.approx(8_900) and first["pure_balance"] == pytest.approx(1_800)
