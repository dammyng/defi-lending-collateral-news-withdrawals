"""Chunk 10, where withdrawn funds go (D6_destinations), in the world of `destinations_world`."""

import csv
import json

import destinations_world as DW
import pytest

from ch1runs import destinations as D

H = DW.HOUR


def _rows(store, market="aave_core", month="2023-10"):
    rows = store.read(store.partition(D.D6_DESTINATIONS, market=market, month=month)).to_pylist()
    return {(r["reserve"], int(r["hour_utc"].timestamp()), r["group"]): r for r in rows}


def _classes(row):
    return {c: pytest.approx(row[c], abs=1e-9) for c in D.CLASSES}


def _want(**kw):
    return {c: pytest.approx(kw.get(c, 0.0), abs=1e-9) for c in D.CLASSES}


# ---------------------------------------------------------------------------- the exchanges' files

def test_defillama_s_adapters_are_read_as_the_repository_writes_them(settings):
    DW.write_reference(settings)
    rows = D.defillama_wallets(settings.data_dir / "reference" / "DefiLlama-Adapters-main.zip")
    got = {(a, ex) for a, ex, _f in rows}
    assert got == {(DW.OKX_HOT, "okx-test"), (DW.GATE, "gate"), (DW.FLIP, "flipster"), (DW.BITGET, "bitget"),
                   (DW.BITGET_PUSHED, "bitget")}             # not the helper's, a comment's, or a protocol's
    assert {f for _a, _ex, f in rows} == {"cex/index.js", "cex/flipster.js", "projects/bitget/index.js"}


def test_the_proof_of_reserves_files_give_their_ethereum_addresses(settings):
    DW.write_reference(settings)
    ref = settings.data_dir / "reference"
    assert D.binance_wallets(ref / "binance_por_address.json") == [DW.BIN_HOT]
    assert D.bybit_wallets(ref / "bybit_por_202609.csv") == sorted([DW.BYBIT_HOT, DW.BYBIT_2])


def test_blocks_skip_strings_and_comments():
    text = 'x = [ "a]b", \'c[d\', `e]`, /* ] */ // ]\n 1 ]; tail'
    assert text[D._block_end(text, 4):] == "; tail"
    assert D._uncomment('[ "0xab" // "0xcd"\n /* "0xef" */ ]') == '[ "0xab" \n  ]'


def test_the_exchanges_wallets_are_built_once_per_set_of_files(settings, store):
    DW.write_reference(settings)
    out = D.build_exchange_wallets(settings, store)
    assert out["status"] == "built" and out["exchanges"] == 6 and out["addresses"] == 8
    assert D.build_exchange_wallets(settings, store)["status"] == "skipped (complete)"
    (settings.data_dir / "reference" / "bybit_por_202610.csv").write_text("Coin,Height,Amount,Address\n")
    assert D.build_exchange_wallets(settings, store)["status"] == "built"     # a new file: built again
    assert D.wallets(store)[DW.BIN_HOT] == "binance"


# ---------------------------------------------------------------------------- the probes and the lists

def test_the_probes_say_what_each_contract_is(settings):
    win, store, hidx, _ws = DW.build(settings, destinations=False)
    pr = D.probes(store)
    assert pr[DW.VAULT]["asset"] == DW.USDC
    assert (pr[DW.UNIPOOL]["token0"], pr[DW.UNIPOOL]["token1"], pr[DW.UNIPOOL]["factory"]) == (
        DW.USDC, DW.WETH, DW.FACTORY)
    assert pr[DW.CURVE]["pool_tokens"] == [DW.DAI, DW.USDC, DW.USDT]          # coins(uint256), a second round
    assert (pr[DW.CTOKEN]["underlying"], pr[DW.CTOKEN]["underlying_kind"]) == (DW.USDC, "ctoken")
    assert pr[DW.MYSTERY]["code"] == "contract" and not pr[DW.MYSTERY]["token0"]
    assert pr[DW.FRIEND]["code"] == "none" and pr[DW.DEP2]["code"] == "none"
    assert set(D.destination_addresses(store)) <= set(pr)
    again = D.build_destination_probes(win, DW.client(win), store, hidx)
    assert again["status"] == "skipped (complete)"


def test_the_lists_need_an_address_a_name_and_a_source(settings, tmp_path):
    import dataclasses

    lists = D.load_lists(settings)
    assert DW.MORPHO in lists["lending"] and DW.COW in lists["swap"] and DW.GATEWAY in lists["gateways"]
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / D.LISTS).write_text("swap:\n  - {address: '0x9008d19f58aabd9ed0d60971565aa8510560ab41', "
                                            "name: CoW}\n")
    with pytest.raises(SystemExit, match="a name and a source"):
        D.load_lists(dataclasses.replace(settings, config_dir=tmp_path / "cfg"))


# ---------------------------------------------------------------------------- where the funds went

def test_funds_paid_to_the_owner_are_classed_by_where_the_owner_sent_them(settings):
    _win, store, _hidx, _ws = DW.build(settings)
    r = _rows(store)
    w1 = r[(DW.USDC, DW.X, "pure")]
    assert w1["withdrawn"] == pytest.approx(600) and w1["withdrawals"] == 1
    assert _classes(w1) == _want(lending=95, same_pool=40, exchange=250, swap=55, unidentified=120, held=40)
    assert _classes(r[(DW.USDC, DW.X, "pure_direct")]) == _classes(w1)
    deposits = D.deposits(store)
    assert deposits == {DW.DEP: "binance", DW.DEP2: "bybit"}                  # not the friend, not Binance's own


def test_funds_paid_to_a_router_are_followed_through_it_first(settings):
    _win, store, _hidx, _ws = DW.build(settings)
    w2 = _rows(store)[(DW.USDC, DW.X + H, "levered")]
    assert _classes(w2) == _want(swap=300, exchange=400, unidentified=150, held=150)   # L1's 30 before: not counted
    w3 = _rows(store)[(DW.USDC, DW.X + 5 * H, "pure")]
    assert _classes(w3) == _want(exchange=600)                                         # P1's own 100: not counted


def test_each_transfer_counts_once_first_in_first_out(settings):
    _win, store, _hidx, _ws = DW.build(settings)
    r = _rows(store)
    both = r[(DW.USDC, DW.X + 10 * H, "pure")]
    assert both["withdrawals"] == 2 and both["withdrawn"] == pytest.approx(120)
    assert _classes(both) == _want(exchange=100, unidentified=20)      # not 41.7 and 8.3 with 70 held
    first = r[(DW.USDC, DW.OCT, "pure")]                                # September's withdrawal took its own first
    assert _classes(first) == _want(exchange=60)
    assert (DW.USDC, DW.RT, "pure") not in r                            # the round trip withdrew nothing


def test_ether_paid_out_is_followed_through_the_owner_s_own_payments(settings):
    _win, store, _hidx, _ws = DW.build(settings)
    r = _rows(store)
    assert _classes(r[(DW.WETH, DW.X + 20 * H, "levered")]) == _want(exchange=0.6, same_pool=0.1, held=0.3)
    assert _classes(r[(DW.WETH, DW.X + 30 * H, "levered")]) == _want(held=0.5)          # kept for the hour
    assert _classes(r[(DW.WETH, DW.X + 40 * H, "pure")]) == _want(unobserved=0.2)       # a vault's: not followed
    assert (DW.WETH, DW.X + 40 * H, "pure_direct") not in r


def test_ether_that_created_a_contract_is_unidentified(settings):
    """A payment of ether with no recipient (its transaction created a contract): unidentified, counted with the
    contracts not recognised but not listed among them (no address), and neither probed nor counted as not probed."""
    import datetime as dt
    from decimal import Decimal

    import pyarrow as pa

    import ch1runs.qa_destinations as Q

    win, store, hidx, ws = DW.build(settings, destinations=False)
    p = store.partition(DW.R12_ETHER_PAYMENTS, month="2023-10")
    rows = store.read(p).to_pylist()
    (first,) = [r for r in rows if r["withdrawal_transaction_hash"] == ws["W7"].tx and r["to_address"] == DW.BIN_HOT]
    rows.append(first | {"block_number": first["block_number"] + 25, "to_address": None,
                         "block_timestamp": first["block_timestamp"] + dt.timedelta(seconds=300),
                         "amount": Decimal(5 * 10**16), "seconds_after": first["seconds_after"] + 300})
    store.write(pa.Table.from_pylist(rows, schema=DW.ETHER_PAYMENTS_SCHEMA), p, name="R12_ether_payments", params={})
    assert None not in D.destination_addresses(store) and D.CREATION not in D.destination_addresses(store)
    D.build_destinations(win, store, hidx)
    w7 = _rows(store)[(DW.WETH, DW.X + 20 * H, "levered")]
    assert _classes(w7) == _want(exchange=0.6, same_pool=0.1, unidentified=0.05, held=0.25)
    params = store.manifest(store.partition(D.D6_DESTINATIONS, market="aave_core", month="2023-10"))["params"]
    assert params["unidentified_to_contracts"] == {DW.USDC: pytest.approx(110), DW.WETH: pytest.approx(0.05)}
    assert DW.WETH not in params["unidentified_contracts"]
    assert params["month_stats"]["destinations_not_probed"] == 0 and params["month_stats"]["ether_payments_read"] == 5
    assert Q.qa_destinations(win, store, hidx, DW.TxClient(ws))


def test_cut_windows_are_marked(settings):
    _win, store, _hidx, _ws = DW.build(settings)
    r = _rows(store)
    tm = r[(DW.USDC, DW.TM, "pure")]
    assert _classes(tm) == _want(unidentified=100) and tm["windows_cut_short"] == pytest.approx(100)


def test_the_month_s_manifest_counts_what_the_rows_do_not_show(settings):
    _win, store, _hidx, _ws = DW.build(settings)
    params = store.manifest(store.partition(D.D6_DESTINATIONS, market="aave_core", month="2023-10"))["params"]
    assert params["stats"] == {"withdrawals": 10, "paid_to_the_owner": 5, "routed": 1, "paid_to_another_address": 1,
                               "paid_as_ether_followed": 2, "paid_as_ether": 1}
    assert params["tokens_paid_as_ether_followed"] == {DW.WETH: pytest.approx(1.5)}
    assert params["month_stats"]["ether_payments_read"] == 4
    assert params["unidentified_contracts"] == {DW.USDC: [[DW.MYSTERY, 60.0], [DW.ROUTER, 50.0]]}
    assert "lending_back_to_the_same_pool" not in params and params.get("lending_to_study_markets", {}) == {}
    assert params["unidentified_to_bots"] == {DW.USDC: pytest.approx(20)}
    assert params["tokens_paid_as_ether"] == {DW.WETH: pytest.approx(0.2)} and params["ungrouped_tokens"] == {}
    assert params["month_stats"]["destinations_not_probed"] == 0              # the zero address is no stranger
    assert params["unidentified_to_accounts"] == {DW.USDC: pytest.approx(40 + 100 + 70 + 20)}
    assert params["unidentified_to_contracts"] == {DW.USDC: pytest.approx(60 + 50)}
    assert params["unidentified_to_zero_address"] == {DW.USDC: pytest.approx(30)}


def test_a_withdrawal_without_its_window_is_unobserved():
    w = {"tokens": 10.0, "owner": "0xo", "receiver": None, "window": False, "receiver_searched": False,
         "receiver_t": [], "owner_t": [], "weth": False, "pool": "0xt", "routed": None}
    assert D.follow(w, {}, None)[2:] == (10.0, "without_window")
    w |= {"window": True, "receiver": "0xr"}
    assert D.follow(w, {}, None)[2:] == (10.0, "receiver_not_searched")


def test_a_month_is_rebuilt_only_when_an_input_changes(settings):
    win, store, hidx, _ws = DW.build(settings)
    out = D.build_destinations(win, store, hidx)
    assert {o["status"] for o in out} == {"skipped (complete)"}


# ---------------------------------------------------------------------------- the checks

def test_the_destination_checks_pass_and_the_worksheet_is_kept(settings):
    import ch1runs.qa_destinations as Q

    win, store, hidx, ws = DW.build(settings)
    endpoint = DW.TxClient(ws)
    assert Q.qa_destinations(win, store, hidx, endpoint)
    report = json.loads((win.reports_dir / "qa" / "chunk10_destinations.json").read_text())
    assert all(c["pass"] for c in report["checks"])
    assert sorted(endpoint.asked) == sorted([ws["W7"].tx, ws["W10"].tx])
    (gw,) = [c for c in report["checks"] if c["check"].startswith("the ether a gateway paid out")]
    assert gw["detail"] == "2 sampled, 1 read (the rest called through another contract): 1 paid the owner, 0 another address"
    (eth,) = [c for c in report["checks"] if c["check"].startswith("R12's ether scan")]
    assert eth["detail"].startswith("1 months; ")
    (part,) = [c for c in report["checks"] if c["check"].startswith("the groups partition")]
    assert part["detail"].startswith("0 of 2 pool-months differ")
    (followed,) = [c for c in report["checks"] if c["check"].startswith("every withdrawal R12")]
    assert followed["detail"].startswith("10 withdrawals: paid to the owner 5, routed 1, paid to another address 1, "
                                         "paid as ether followed 2, paid as ether 1, receiver not searched 0, "
                                         "without window 0")
    tables = report["tables"]
    (by_year,) = [v for k, v in tables.items() if k.startswith("Where pure suppliers")]
    assert by_year[0]["market"] == "aave_core" and by_year[0]["withdrawn_usd_m"] == pytest.approx(0.00188)
    assert by_year[0]["exchange"] == f"{(250 + 600 + 100 + 60) / 1880:.1%}"     # with the vault's 0.2 WETH ($400)
    assert by_year[0]["unobserved"] == f"{400 / 1880:.1%}"
    (unknown,) = [v for k, v in tables.items() if k.startswith("Contracts not recognised")]
    assert [u["contract"] for u in unknown] == [DW.MYSTERY, DW.ROUTER]
    (kinds,) = [v for k, v in tables.items() if k.startswith("What the unidentified went to")]
    assert kinds[-1]["market"] == "all" and kinds[-1]["unidentified_usd_m"] == 0.00039
    assert {k: kinds[-1][k] for k in ("bots", "contracts", "accounts", "zero_address", "not_probed")} == {
        "bots": f"{20 / 390:.1%}", "contracts": f"{110 / 390:.1%}", "accounts": f"{230 / 390:.1%}",
        "zero_address": f"{30 / 390:.1%}", "not_probed": "0.0%"}
    (lend,) = [v for k, v in tables.items() if k.startswith("Lending to another")]
    assert lend == [{"market": "aave_core", "lending_usd_m": 0.000095, "to_another_study_pool": "0.0%"}]
    sheet = win.reports_dir / "hand_checks" / Q.WORKSHEET
    with sheet.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["address"] for r in rows] == [DW.DEP, DW.DEP2] and rows[0]["exchange"] == "binance"
    assert rows[0]["address_page"].endswith(f"{DW.DEP}#tokentxns")
    rows[0]["pattern"], rows[1]["pattern"] = "deposit: sweeps each receipt to Binance", "Wallet"   # by hand
    with sheet.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert Q.qa_destinations(win, store, hidx, endpoint)
    report = json.loads((win.reports_dir / "qa" / "chunk10_destinations.json").read_text())
    (ws,) = [c for c in report["checks"] if c["check"].startswith("the hand check's worksheet")]
    assert ws["detail"] == "kept; 2 of 2 checked (1 deposit, 1 wallet): the pass rule cannot be met"
    with sheet.open(newline="") as fh:
        assert list(csv.DictReader(fh))[1]["pattern"] == "Wallet"          # never overwritten


def test_a_word_the_worksheet_does_not_know_is_reported(tmp_path):
    from ch1runs.qa_destinations import WORKSHEET_KEYS, keep_worksheet

    rows = [{**{k: f"{k}-{i}" for k in WORKSHEET_KEYS}, "pattern": "", "label_seen": "", "checked": ""}
            for i in range(2)]
    sheet = tmp_path / "sheet.csv"
    assert keep_worksheet(sheet, rows) == "written: 2 addresses to check"
    filled = [rows[0] | {"pattern": "deposit: sweeps each receipt"}, rows[1] | {"pattern": "contract: a proxy"}]
    with sheet.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(filled)
    assert keep_worksheet(sheet, rows) == ("kept; 2 of 2 checked (1 deposit, 1 not one of the four words: contract): "
                                           "the pass rule cannot be met")
    header = ",".join(rows[0]) + ","                       # saved with a trailing comma, a note with a bare comma
    line = ",".join(str(v) for v in rows[0].values()).replace(",,,", ",deposit: 2 sweeps (2,977 and 698),none,") \
        + "26 Oct 2026 KD"
    sheet.write_text(header + "\n" + line + "\n" + ",".join(str(v) for v in filled[1].values()) + ",\n")
    assert keep_worksheet(sheet, rows).endswith("; 1 row with cells beyond the worksheet's columns (line 2): a comma "
                                                "inside a note? Put the note in double quotes")


def test_the_checks_fail_where_a_window_is_missing(settings):
    import ch1runs.qa_destinations as Q
    from ch1runs.transfers import R12_WINDOWS

    win, store, hidx, _ws = DW.build(settings, destinations=False)
    p = store.partition(R12_WINDOWS, month="2023-10")
    t = store.read(p)
    import pyarrow.compute as pc

    store.write(t.filter(pc.not_equal(t["transaction_hash"], "0xa7")), p, name="R12_withdrawal_windows", params={})
    D.build_destinations(win, store, hidx)
    assert _classes(_rows(store)[(DW.USDC, DW.TM, "pure")]) == _want(unobserved=100)
    assert not Q.qa_destinations(win, store, hidx, DW.TxClient(_ws))
    report = json.loads((win.reports_dir / "qa" / "chunk10_destinations.json").read_text())
    (followed,) = [c for c in report["checks"] if c["check"].startswith("every withdrawal R12")]
    assert not followed["pass"] and followed["detail"].endswith("without window 1; 0 transfers to addresses not probed")


def test_a_market_not_yet_live_has_nothing_to_compare(settings, monkeypatch):
    import dataclasses

    import ch1runs.qa_destinations as Q
    import ch1runs.shocks as K

    win, store, hidx, ws = DW.build(settings)
    # Aave Prime with a pool but nothing yet (as before its launch): empty months of D6_destinations, no D6_state
    late = dataclasses.replace(win, markets={**win.markets, "aave_prime": settings.markets["aave_prime"]})
    pools = K.pools_of(win, store)
    monkeypatch.setattr(K, "pools_of", lambda _s, _st: {**pools, "aave_prime": {DW.USDC: "USDC"}})
    D.build_destinations(late, store, hidx)
    assert store.read(store.partition(D.D6_DESTINATIONS, market="aave_prime", month="2023-10")).num_rows == 0
    assert Q.qa_destinations(late, store, hidx, DW.TxClient(ws))
    report = json.loads((win.reports_dir / "qa" / "chunk10_destinations.json").read_text())
    (part,) = [c for c in report["checks"] if c["check"].startswith("the groups partition")]
    assert part["detail"].endswith("; 1 empty market-months before the market's first in D6_state")


def test_converters_count_as_swaps_and_named_contracts_by_kind(settings):
    from collections import Counter

    lists = D.load_lists(settings)
    c = D.Classifier.__new__(D.Classifier)
    c.lists, c.exchange, c.deposit, c.probe, c.counts = lists, {}, {}, {}, Counter()
    comet, weth, wsteth = "0x" + "c3" * 20, "0x" + "ee" * 20, "0x" + "57" * 20
    c.pool_of = {comet: ("comet_weth", weth)}
    psm, lido = "0xa188eec8f81263234da3622a406892f3d630f98c", "0x889edc2edab5f40e902b864ad4d7ade8e412f9b1"
    assert c(psm, DW.USDC, "aave_core") == "swap" and c(lido, wsteth, "aave_core") == "swap"
    assert c(DW.BOT, DW.USDC, "aave_core") == "unidentified" and c.kind(DW.BOT, DW.USDC) == "bots"
    assert c(comet, weth, "comet_weth") == "same_pool" and c(comet, weth, "aave_core") == "lending"
    assert c(comet, wsteth, "aave_core") == "unidentified" and c.kind(comet, wsteth) == "study_collateral"
    assert not c.counts                                       # nothing above needed a probe

