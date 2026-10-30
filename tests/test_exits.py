"""Chunk 12's D7, the wallets' exit histories (exits.py), and its checks (qa_exits.py), in `panel_world`: P1 withdraws
600 of its 1,000 USDC an hour after X - 1 h and 600 again five hours later, P2 and the vault V hold on; the sit-out,
the controls and their weights, the gas cost, the checks, and the checksum file."""

import datetime as dt
import json

import numpy as np
import panel_world as W
import pyarrow as pa
import pytest
from comet_sim import addr

from ch1runs import exits as E
from ch1runs.panel import build_panel
from ch1runs.qa_exits import qa_exits

H = W.HOUR
POOLS = {"aave_core": {W.USDC: "USDC", W.WETH: "WETH"}}


LEDGER_TXS = [(W.X, 10, "0xa1", W.P1), (W.X + H, 10, "0xb1", W.L1), (W.X + 2 * H, 10, "0xc1", W.N),
              (W.X + 3 * H, 10, "0xd1", W.P1), (W.X + 5 * H, 10, "0xe1", W.P1), (W.RT, 10, "0xf1", W.P2),
              (W.TM, 200, "0xa7", W.P2)]


def _r13(store, txs, gwei):
    """R13 for October, as panel_world writes it, each transaction at `gwei`."""
    from ch1runs.tx_meta import R13, R13_SCHEMA

    rows = [{"block_number": W.blk(t, j), "block_timestamp": dt.datetime.fromtimestamp(t + 12 * (j - 1), dt.UTC),
             "transaction_index": 1, "transaction_hash": tx, "from_address": o, "to_address": addr("pool-aave_core"),
             "selector": "0x12345678", "value_wei": 0, "gas_limit": 1, "effective_gas_price": int(gwei * 10**9),
             "base_fee_per_gas": 1, "gas_used": 1, "status": 1, "transaction_type": 2, "lending_logs": [],
             "markets": ["aave_core"], "source": "bigquery"} for t, j, tx, o in sorted(set(txs))]
    store.write(pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in R13_SCHEMA},
                         schema=R13_SCHEMA), store.partition(R13, month="2023-10"), name="R13", params={})


def _world(settings, monkeypatch, gas=True):
    win, store, hidx = W.build(settings)
    if gas:                                       # a transaction in every hour of October, at 10 gwei
        _r13(store, LEDGER_TXS + [(t, 2, f"0x{t:x}", W.P2) for t in range(W.OCT, W.NOV, H)], 10)
    build_panel(win, store, hidx)
    monkeypatch.setattr(E, "lending_pools", lambda store, market: POOLS.get(market, {}))
    return win, store, hidx


def _rows(store):
    return store.read(store.partition(E.D7, market="aave_core", month="2023-10")).to_pylist()


def test_the_exit_its_controls_and_the_sit_out(settings, monkeypatch):
    win, store, hidx = _world(settings, monkeypatch)
    out = E.build_exit_histories(win, store, hidx, markets=["aave_core"])
    assert [o["status"] for o in out if o.get("month") == "2023-10"] == ["built"]
    rows = _rows(store)
    ex = [r for r in rows if r["exit"]]
    assert len(ex) == 1                                     # P1's second withdrawal is within its sit-out
    e = ex[0]
    assert e["wallet"] == W.P1 and int(e["hour_utc"].timestamp()) == W.X - H
    assert e["balance"] == pytest.approx(1_000) and e["feasible"] == pytest.approx(1_000)
    assert e["withdrawn_first_hour"] == pytest.approx(600) and e["withdrawn_24h_uncapped"] == pytest.approx(1_200)
    assert e["withdrawn_24h"] == pytest.approx(1_000) and e["share_feasible"] == pytest.approx(1.0)
    assert (e["pure_count"], e["at_risk"], e["exits_at_hour"]) == (3, 3, 1)
    assert e["risk_balance"] == pytest.approx(1_800) and e["exits_90d"] == 0 and e["wallet_type"] == "plain"
    assert e["gas_usd"] == pytest.approx(10e9 * E.GAS_UNITS * 2_000 / 1e18)      # 10 gwei, WETH at $2,000
    con = [r for r in rows if not r["exit"]]
    assert {r["wallet"] for r in con} == {W.P2, W.V} and {r["stratum"] for r in rows} == {e["stratum"]}
    assert all(r["weight"] == pytest.approx(1.0) for r in con)           # (3 at risk - 1 exit) / 2 drawn
    assert {r["wallet_type"] for r in con} == {"plain", "vault"}
    assert all(r["withdrawn_24h"] == 0 for r in con)
    again = E.build_exit_histories(win, store, hidx, markets=["aave_core"])
    assert {o["status"] for o in again if "month" in o} == {"skipped (complete)"}


def test_one_exit_per_sequence_and_the_wallets_sitting_out():
    cw = np.array([5, 5, 5, 5, 7])
    ct = np.array([10, 20, 34, 35, 3])
    last = {7: -30}                                         # wallet 7 exited 33 hours before hour 3
    assert E.accept(cw, ct, last) == [(5, 10), (5, 35), (7, 3)]        # 20 and 34 sit out 10's 24 hours
    at = E.sitting_out({5: [10, 35], 7: [-30, 3]})
    assert at(11) == {5, 7} and at(34) == {5} and at(35) == set() and at(4) == {7}      # the 24 hours before
    assert at(27) == {5, 7} and at(28) == {5} and at(36) == {5} and at(-29) == {7}


def test_the_controls_are_drawn_by_hash():
    a = E.draw("aave_core", "0xr", 1_700_000_000, "0xexit", 500)
    assert len(a) == E.CONTROLS and len(set(a.tolist())) == E.CONTROLS and a.max() < 500     # without replacement
    assert (a == E.draw("aave_core", "0xr", 1_700_000_000, "0xexit", 500)).all()            # the same draw again
    assert set(a.tolist()) != set(E.draw("aave_core", "0xr", 1_700_003_600, "0xexit", 500).tolist())  # another hour
    assert E.draw("aave_core", "0xr", 1, "0xexit", 3).tolist() == [0, 1, 2]                 # all where fewer
    assert len(E.draw("aave_core", "0xr", 1, "0xexit", 0)) == 0


def test_the_checks_pass_and_the_checksums(settings, monkeypatch):
    win, store, hidx = _world(settings, monkeypatch)
    E.build_exit_histories(win, store, hidx, markets=["aave_core"])
    assert qa_exits(win, store)
    report = json.loads((win.reports_dir / "qa" / "chunk12_exits.json").read_text())
    assert all(c["pass"] for c in report["checks"]), report["checks"]
    out = E.write_checksums(win, store)
    assert out["files"] == len(store.files(E.D7)) and (store.root / E.CHECKSUMS).is_file()


def test_the_gas_cost_is_checked(settings, monkeypatch):
    win, store, hidx = _world(settings, monkeypatch, gas=False)       # R13 only in the ledger's hours
    E.build_exit_histories(win, store, hidx, markets=["aave_core"])
    assert np.isnan(_rows(store)[0]["gas_usd"])              # no transaction in hour X - 2 h
