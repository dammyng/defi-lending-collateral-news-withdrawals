"""A small world for D6 (chunk 9), on the hour index of `status_world` (300 blocks an hour, July to October 2023):
Aave Core's USDC and WETH reserves, wallets of every group, D2 and the ledger written by hand, R05 for October,
R15's labels, and D3 built from them. WETH's borrow cap is one token ($2,000): borrowing counts as off.

USDC suppliers from July: P1 1,000 and P2 500 (pure), V 300 (a vault, pure), K 5,000 (Sky's deposit module),
T 100 (the treasury) and L1 2,000 (levered: it owes 1 WETH). B supplies WETH and owes 4,000 USDC.
At X = 1 October + 100 h: P1 withdraws 600; at X + 1 h, L1 withdraws 1,000 and repays 0.2 WETH ($400) in the same
transaction; at X + 2 h, N deposits 200; at X + 3 h, P1 deposits 500; at X + 5 h, P1 withdraws 600 again. At RT =
X + 290 h, P2 deposits 2,000 and withdraws it in the same transaction (a round trip: its balance stays 500); at TM =
X + 300 h, P2 withdraws 100 in the hour's 200th block, 39 minutes 48 seconds in (5-minute bar 7). R13 times every
October transaction (block j of an hour is 12 (j - 1) seconds after its start). `write_r14` adds R14's failed
withdrawals (A5) for October, which `build` leaves out.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal

import pyarrow as pa
from comet_sim import addr
from status_world import B0, HOUR, MONTHS, NOV, OCT, B, blk, window, write_hours, write_labels

from ch1runs import positions as P
from ch1runs.ledger import D1, D1_SCHEMA
from ch1runs.registry import ADDRESS_SCHEMA, RESERVE_SCHEMA
from ch1runs.state import SCHEMA as R05_SCHEMA
from ch1runs.state import TABLE as R05
from ch1runs.util import month_key, month_start, next_month_start, to_unix

USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
WETH = addr("p-weth")
X = OCT + 100 * HOUR
RT, TM = X + 290 * HOUR, X + 300 * HOUR
P1, P2, V, K, T, L1, Bw, N = (addr(f"p-{k}") for k in ("p1", "p2", "v", "k", "t", "l1", "b", "n"))
GATEWAY = addr("p-gateway")                  # a router: it holds nothing in the pools
U6, U18 = 10**6, 10**18


def _d2(store, changes: list[tuple]) -> None:
    """changes: (hour, block in hour, owner, reserve, supply, variable debt)."""
    spells = P.Spells("aave_core", True)
    for m in MONTHS:
        lo, hi = to_unix(month_start(m)), to_unix(next_month_start(m))
        spells.begin_month(B(lo) + 1)
        for t, j, owner, reserve, sup, vd in sorted(c for c in changes if lo <= c[0] < hi):
            p = spells.position(owner, reserve, "reserve")
            p.update(supply=sup, variable_debt=vd, stable_debt=0)
            spells.settle({(owner, reserve)}, blk(t, j), j)
        store.write(spells.table(), store.partition(P.D2, market="aave_core", month=m), name="D2", params={})
        store.write(spells.state_table(), store.partition(P.D2_STATE, market="aave_core", month=m), name="D2_state",
                    params={})


def _d1(store, rows: list[tuple]) -> None:
    """rows: (hour, block in hour, tx, owner, reserve, token type, channel, scaled change)."""
    for m in MONTHS:
        mine = [r for r in rows if month_key(r[0]) == m]
        out = [{"market": "aave_core", "block_number": blk(t, j), "hour_utc": dt.datetime.fromtimestamp(t, dt.UTC),
                "transaction_hash": tx, "transaction_index": j, "log_index": i, "part": 0, "reserve": res,
                "token_type": tt, "owner": o, "channel": ch, "scaled_change": Decimal(sc), "index": Decimal(10**27),
                "index_exact": True, "balance_after_tx": Decimal(0), "counterparty": None, "routed_via": None,
                "event": "Burn" if sc < 0 else "Mint", "tx_from": o, "tx_to": None}
               for i, (t, j, tx, o, res, tt, ch, sc) in enumerate(mine)]
        store.write(pa.Table.from_pylist(out, schema=D1_SCHEMA), store.partition(D1, market="aave_core", month=m),
                    name="D1", params={})


def write_r14(store, calls: list[dict]) -> None:
    """R14 for October: each call a dict of hour, owner and amount (USDC, or "all"), and optionally block (in the
    hour), sender, direct, call_failed and revert (the revert data; Panic(0x11) unless given)."""
    from ch1runs import failed as F

    rows = []
    for i, c in enumerate(calls):
        t, j, direct, failed = c["hour"], c.get("block", 5), c.get("direct", True), c.get("call_failed", True)
        every = c["amount"] == "all"
        rows.append({"market": "aave_core", "block_number": blk(t, j),
                     "block_timestamp": dt.datetime.fromtimestamp(t + 12 * (j - 1), dt.UTC),
                     "transaction_hash": "0x" + f"{9_000 + i:064x}", "transaction_index": 1,
                     "trace_address": "[]" if direct else "[0]", "depth": 0 if direct else 1, "direct": direct,
                     "sender": c.get("sender", c["owner"]),
                     "tx_target": addr("pool-aave_core") if direct else c["owner"],
                     "caller": c["owner"], "target": addr("pool-aave_core"), "function": "withdraw", "asset": USDC,
                     "amount": str(F.MAX_UINT if every else int(c["amount"] * U6)), "withdraw_all": every,
                     "owner": c["owner"], "receiver": c["owner"], "base_asset": True, "call_failed": failed,
                     "tx_failed": True, "error": "Reverted" if failed else None,
                     "revert_data": c.get("revert", F.PANIC_UNDERFLOW) if failed else None, "reason": None,
                     "malformed": False})
    store.write(pa.Table.from_pylist(rows, schema=F.R14_SCHEMA), store.partition(F.R14, month="2023-10"),
                name="R14_failed_withdrawals", params={})


def _usdc_supply(t: int) -> int:
    """USDC supplied at the start of hour t: the wallets' balances (the moves of the module's docstring)."""
    moves = ((X, -600), (X + HOUR, -1_000), (X + 2 * HOUR, 200), (X + 3 * HOUR, 500), (X + 5 * HOUR, -600),
             (TM, -100))
    return (8_900 + sum(d for at, d in moves if t > at)) * U6


def _r13(store, txs: list[tuple]) -> None:
    """R13 for October: txs are (hour, block in hour, tx, sender)."""
    from ch1runs.tx_meta import R13, R13_SCHEMA

    rows = [{"block_number": blk(t, j), "block_timestamp": dt.datetime.fromtimestamp(t + 12 * (j - 1), dt.UTC),
             "transaction_index": 1, "transaction_hash": tx, "from_address": o, "to_address": addr("pool-aave_core"),
             "selector": "0x12345678", "value_wei": 0, "gas_limit": 1, "effective_gas_price": 1,
             "base_fee_per_gas": 1, "gas_used": 1, "status": 1, "transaction_type": 2, "lending_logs": [],
             "markets": ["aave_core"], "source": "bigquery"} for t, j, tx, o in sorted(set(txs))]
    store.write(pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in R13_SCHEMA},
                         schema=R13_SCHEMA), store.partition(R13, month="2023-10"), name="R13", params={})


def _r05(store) -> None:
    rows = []
    for t in range(OCT, NOV + 1, HOUR):
        for r, dec, price in ((USDC, 6, 10**8), (WETH, 18, 2000 * 10**8)):
            supply = _usdc_supply(t) if r == USDC else 5 * U18
            debt = 4_000 * U6 if r == USDC else (U18 if t <= X + HOUR else 8 * U18 // 10)
            rows.append({"market": "aave_core", "snapshot_utc": dt.datetime.fromtimestamp(t, dt.UTC), "block_number": B(t),
                         "reserve": r, "symbol": "USDC" if r == USDC else "WETH", "decimals": dec,
                         "liquidation_threshold_bps": 8000, "borrowing_enabled": True, "is_active": True,
                         "is_frozen": False, "is_paused": False, "virtual_accounting_enabled": True,
                         "supply_cap_tokens": 0, "borrow_cap_tokens": 0 if r == USDC else 1,
                         "emode_category_legacy": 0,
                         "normalized_income": str(10**27), "normalized_variable_debt": str(10**27),
                         "scaled_a_token_supply": str(supply), "scaled_variable_debt_supply": str(debt),
                         "virtual_underlying_balance": str(supply - debt), "deficit": "0",
                         "current_liquidity_rate": str(3 * 10**25), "current_variable_borrow_rate": str(5 * 10**25),
                         "liquidity_index": str(10**27), "variable_borrow_index": str(10**27),
                         "optimal_usage_ratio_ray": str(9 * 10**26), "variable_rate_slope2_ray": str(6 * 10**26),
                         "price": str(price), "base_currency_unit": str(10**8), "reserve_id": 0 if r == USDC else 1})
    for m in ("2023-10", "2023-11"):
        mine = [x for x in rows if month_key(int(x["snapshot_utc"].timestamp())) == m]
        store.write(pa.Table.from_pylist(mine, schema=R05_SCHEMA), store.partition(R05, market="aave_core", month=m),
                    name="R05", params={})


def _r02(store) -> None:
    """The reserves' last ReserveDataUpdated logs before October, with the indexes and rates R05 stores."""
    from ch1runs.decode import R02, R02_SCHEMA

    t = to_unix(month_start("2023-09")) + 5 * HOUR
    rows = [{"market": "aave_core", "block_number": blk(t, 1), "hour_utc": dt.datetime.fromtimestamp(t, dt.UTC),
             "transaction_hash": "0x" + f"{i:064x}", "transaction_index": 1, "log_index": i,
             "contract": addr("pool-aave_core"), "event": "ReserveDataUpdated", "reserve": r,
             "liquidity_rate": str(3 * 10**25), "variable_borrow_rate": str(5 * 10**25),
             "liquidity_index": str(10**27), "variable_borrow_index": str(10**27)}
            for i, r in enumerate((USDC, WETH))]
    store.write(pa.Table.from_pylist(rows, schema=R02_SCHEMA), store.partition(R02, market="aave_core",
                                                                              month="2023-09"), name="R02", params={})


def build(settings):
    from ch1runs.storage import Store
    from ch1runs.timeindex import HourIndex
    from ch1runs.wallet_status import build_wallet_status

    win = dataclasses.replace(window(settings), markets={"aave_core": settings.markets["aave_core"]}, comets={})
    store = Store(win.data_dir)
    write_hours(store)
    store.write(pa.Table.from_pylist([
        {"market": "aave_core", "reserve": r, "symbol": s, "decimals": d, "a_token": addr(f"a-{s}"),
         "a_token_symbol": "a" + s, "variable_debt_token": addr(f"v-{s}"), "stable_debt_token": addr(f"s-{s}"),
         "initial_rate_strategy": None, "listed_block": B0, "listed_tx": None, "dropped_block": None}
        for r, s, d in ((USDC, "USDC", 6), (WETH, "WETH", 18))], schema=RESERVE_SCHEMA),
        store.file("registry", "reserves.parquet"), name="reserves", params={})
    store.write(pa.Table.from_pylist([
        {"market": "aave_core", "role": "pool", "address": addr("pool-aave_core"), "reserve": None,
         "valid_from_block": B0, "source": "config"}], schema=ADDRESS_SCHEMA),
        store.file("registry", "market_addresses.parquet"), name="market_addresses", params={"end_blocks": {}})
    july = to_unix(month_start("2023-07")) + HOUR
    changes = [(july, 1, P1, USDC, 1_000 * U6, 0), (july, 2, P2, USDC, 500 * U6, 0), (july, 3, V, USDC, 300 * U6, 0),
               (july, 4, K, USDC, 5_000 * U6, 0), (july, 5, T, USDC, 100 * U6, 0),
               (july, 6, L1, USDC, 2_000 * U6, 0), (july, 7, L1, WETH, 0, U18),
               (july, 8, Bw, WETH, 5 * U18, 0), (july, 9, Bw, USDC, 0, 4_000 * U6),
               (X, 10, P1, USDC, 400 * U6, 0),
               (X + HOUR, 10, L1, USDC, 1_000 * U6, 0), (X + HOUR, 10, L1, WETH, 0, 8 * U18 // 10),
               (X + 2 * HOUR, 10, N, USDC, 200 * U6, 0),
               (X + 3 * HOUR, 10, P1, USDC, 900 * U6, 0),
               (X + 5 * HOUR, 10, P1, USDC, 300 * U6, 0),
               (TM, 200, P2, USDC, 400 * U6, 0)]
    _d2(store, changes)
    ledger = [(X, 10, "0xa1", P1, USDC, "atoken", "withdrawal", -600 * U6),
              (X + HOUR, 10, "0xb1", L1, USDC, "atoken", "withdrawal", -1_000 * U6),
              (X + HOUR, 10, "0xb1", L1, WETH, "vdebt", "repay", -2 * U18 // 10),
              (X + 2 * HOUR, 10, "0xc1", N, USDC, "atoken", "deposit", 200 * U6),
              (X + 3 * HOUR, 10, "0xd1", P1, USDC, "atoken", "deposit", 500 * U6),
              (X + 5 * HOUR, 10, "0xe1", P1, USDC, "atoken", "withdrawal", -600 * U6),
              (RT, 10, "0xf1", P2, USDC, "atoken", "deposit", 2_000 * U6),
              (RT, 10, "0xf1", P2, USDC, "atoken", "withdrawal", -2_000 * U6),
              (TM, 200, "0xa7", P2, USDC, "atoken", "withdrawal", -100 * U6)]
    _d1(store, ledger)
    _r13(store, [(t, j, tx, o) for t, j, tx, o, *_ in ledger])
    _r05(store)
    _r02(store)
    write_labels(store, [P1, P2, V, K, T, L1, Bw, N], {V: (B0 + 1, "vault"), K: (B0 + 1, "d3m"),
                                                      T: (B0 + 1, "treasury")})
    hidx = HourIndex.from_store(store)
    build_wallet_status(win, store, hidx)
    return win, store, hidx
