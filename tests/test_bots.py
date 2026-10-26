"""Chunk 10, the wallets linked to the named MEV bots (bots.py, D6_bot_links), from R12 rows written by hand: who
counts as a funder (a payment in the withdrawal's own block), and who is linked in which month."""

import datetime as dt
from decimal import Decimal

import pyarrow as pa
import pytest
from comet_sim import addr

from ch1runs import bots as BT
from ch1runs.ether import PAYMENTS_SCHEMA as ETHER_PAYMENTS_SCHEMA
from ch1runs.ether import R12_ETHER_PAYMENTS
from ch1runs.transfers import R12_TRANSFERS, R12_WINDOWS, TRANSFERS_SCHEMA, WINDOWS_SCHEMA

BOT = "0x000000000035b5e5ad9019092c665357240f594e"         # named in config/destinations.yaml: bots
RESOLVER = "0xa8c1c98aaf99a5dfc907d61b892b2ad624901185"    # named too; also fills 1inch Fusion orders
CREATOR = "0x3376ebc8dce3453a045a145ab7b1e728b2ed581e"     # sent the transactions that created BOT and another
USDC, WETH = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
F1, F2, MAKER, ROUTED, PAID, ETHER, ROUTER = (addr(f"bots-{k}") for k in (
    "f1", "f2", "maker", "routed", "paid", "ether", "router"))
OCT, NOV = "2023-10", "2023-11"
T = {OCT: 1_696_118_400, NOV: 1_698_796_800}               # the months' first seconds
B0 = {OCT: 18_250_000, NOV: 18_470_000}


def _ts(s):
    return dt.datetime.fromtimestamp(s, dt.UTC)


def _window(month, n, owner, receiver=None):
    t = T[month] + 3600 * n
    return {"market": "aave_core", "block_number": B0[month] + n, "transaction_hash": f"0x{month[-2:]}{n:062x}",
            "log_index": 1, "part": 0, "owner": owner, "receiver": receiver, "routed_via": None, "token": USDC,
            "withdrawal_time": _ts(t), "time_exact": True, "window_end": _ts(t + 3600), "searched_from": _ts(t),
            "searched_to": _ts(t + 3600), "owner_transfers": 1, "owner_capped": False, "receiver_transfers": 0,
            "receiver_capped": False, "beyond_extraction": False}


def _transfer(month, n, owner, to, *, later=0, kind="owner", frm=None):
    w = _window(month, n, owner)
    return {"market": "aave_core", "withdrawal_block": w["block_number"], "withdrawal_transaction_hash":
            w["transaction_hash"], "withdrawal_log_index": 1, "withdrawal_part": 0, "owner": owner, "token": USDC,
            "kind": kind, "block_number": w["block_number"] + later, "block_timestamp": _ts(T[month] + 3600 * n
                                                                                             + 12 * later),
            "transaction_index": 3, "log_index": 7, "from_address": frm or owner, "to_address": to,
            "amount": Decimal(10**6), "seconds_after": 12 * later}


def _ether(month, n, owner, to, *, later=0):
    w = _window(month, n, owner)
    return {"market": "aave_core", "withdrawal_block": w["block_number"], "withdrawal_transaction_hash":
            w["transaction_hash"], "withdrawal_log_index": 1, "withdrawal_part": 0, "owner": owner,
            "block_number": w["block_number"] + later, "block_timestamp": _ts(T[month] + 3600 * n + 12 * later),
            "transaction_index": 4, "to_address": to, "amount": Decimal(10**18), "seconds_after": 12 * later}


def _write(store, table, schema, rows):
    """rows: (row, month) pairs, written month by month."""
    for month in (OCT, NOV):
        store.write(pa.Table.from_pylist([r for r, m in rows if m == month], schema=schema),
                    store.partition(table, month=month), name=table.split("/", 1)[1], params={})


def _world(store):
    windows = [(_window(OCT, 1, F1), OCT), (_window(NOV, 1, F1), NOV), (_window(OCT, 2, F2), OCT),
               (_window(OCT, 3, MAKER), OCT), (_window(OCT, 4, ROUTED, ROUTER), OCT),
               (_window(NOV, 5, PAID, BOT), NOV), (_window(OCT, 6, ETHER), OCT)]
    transfers = [(_transfer(OCT, 1, F1, BOT), OCT), (_transfer(NOV, 1, F1, BOT), NOV),   # in both months
                 (_transfer(OCT, 2, F2, BOT), OCT),                                      # in October only
                 (_transfer(OCT, 3, MAKER, RESOLVER, later=5), OCT),                     # a fill, blocks later
                 (_transfer(OCT, 4, ROUTED, BOT, kind="receiver", frm=ROUTER), OCT)]     # a router's, in the call
    _write(store, R12_WINDOWS, WINDOWS_SCHEMA, windows)
    _write(store, R12_TRANSFERS, TRANSFERS_SCHEMA, transfers)
    _write(store, R12_ETHER_PAYMENTS, ETHER_PAYMENTS_SCHEMA, [(_ether(OCT, 6, ETHER, BOT), OCT)])


def test_funders_paid_a_bot_in_the_block_of_their_withdrawal(settings, store):
    _world(store)
    out = BT.build_bot_links(settings, store)
    assert out == {"step": "bot links", "status": "built", "funders": 4}
    t = store.read(store.file(*BT.BOT_LINKS_FILE)).to_pylist()
    funders = {(r["wallet"], r["bot"], r["month"], r["payments"]) for r in t if r["link"] == "funder"}
    assert funders == {(F1, BOT, OCT, 1), (F1, BOT, NOV, 1), (F2, BOT, OCT, 1), (PAID, BOT, NOV, 1),
                       (ETHER, BOT, OCT, 1)}                # not the maker, not the router's transfer
    named = BT.named_bots(settings)
    assert {r["wallet"] for r in t if r["link"] == "bot"} == set(named)
    assert {(r["wallet"], r["bot"]) for r in t if r["link"] == "creator"} >= {(CREATOR, BOT)}
    params = store.manifest(store.file(*BT.BOT_LINKS_FILE))["params"]
    assert params["funders"] == 4 and params["funders_in_one_month"] == 3 and params["r12_months"] == f"{OCT} to {NOV}"
    assert BT.build_bot_links(settings, store)["status"] == "skipped (complete)"


def test_a_funder_is_linked_only_in_the_months_it_is_known_from_another(settings, store):
    _world(store)
    BT.build_bot_links(settings, store)
    links = BT.BotLinks(store)
    wallets = pa.array([F1, F2, MAKER, ROUTED, PAID, ETHER, BOT, CREATOR.upper().replace("0X", "0x")])
    assert links.linked(wallets, OCT).tolist() == [True, False, False, False, True, False, True, True]
    assert links.linked(wallets, NOV).tolist() == [True, True, False, False, False, True, True, True]


def test_a_creator_needs_its_source(settings, tmp_path):
    import dataclasses

    (tmp_path / "cfg").mkdir()
    text = (settings.config_dir / BT.LISTS).read_text()
    (tmp_path / "cfg" / BT.LISTS).write_text(text.replace(', creator_source: "', ', creator_note: "', 1))
    with pytest.raises(SystemExit, match="creator_source"):
        BT.named_bots(dataclasses.replace(settings, config_dir=tmp_path / "cfg"))
