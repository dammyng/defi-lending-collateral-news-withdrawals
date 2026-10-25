"""A small world for D4 (chunk 9), on the hour index of `status_world` (300 blocks an hour, July to October 2023):
Aave Core with USDC, WETH and WST (an ETH-correlated staking token) and its ETH e-mode category, a Compound v3 USDC
market with WETH collateral, borrowers written into D2 by hand, R05, R07 and D5 for October.

Borrowers at 00:00 on 1 October (oracle prices: USDC $1, WETH $2,000, WST $2,300; thresholds USDC 78%, WETH 83%,
WST 81%, e-mode 93%):

* A: 10 WETH as collateral, owes 12,000 USDC (health factor 1.38);
* B: 10,000 USDC and 1 WST as collateral, owes 4 WETH (1.21): its debt splits 7,800 : 1,863;
* E: in e-mode, 10 WST as collateral at 93%, owes 10.3 WETH (1.038: within 5% of liquidation);
* F: 1 WST as collateral, owes 1,770 USDC (1.0525), pushed within 5% of liquidation when WST falls 2% from 05:00
  to 06:00 on 1 October (a market move; the oracle stays put, so F starts 2 October within 5% of liquidation at
  market prices and outside it at the oracle's); from 10:00 to 11:00 on 3 October WST has no market price and
  its oracle falls 4%, which would push F into liquidation; on 4 October WST's market price jumps 3% for an hour,
  taking F out of the 5% zone and back;
* U: 1 WETH supplied but not used as collateral, owes 100 USDC: backed by nothing;
* G: in Compound v3, 1 WETH as collateral (90% liquidation factor), owes 1,000 USDC of principal at the borrow
  index 1.1.
"""

from __future__ import annotations

import datetime as dt
import math

import pyarrow as pa
from comet_sim import addr
from status_world import B0, HOUR, MONTHS, NOV, OCT, B, blk, window, write_hours

from ch1runs import positions as P
from ch1runs.comet import (
    ASSET_SCHEMA,
    ASSETS_FILE,
    MARKET_SCHEMA,
    MARKETS_FILE,
    R07,
    R07_COLLATERAL,
    R07_SCHEMA,
    R07C_SCHEMA,
)
from ch1runs.emode import R04
from ch1runs.ledger import D1, D1_SCHEMA
from ch1runs.registry import RESERVE_SCHEMA
from ch1runs.returns import D5, D5_SCHEMA
from ch1runs.state import SCHEMA as R05_SCHEMA
from ch1runs.state import TABLE as R05
from ch1runs.util import month_start, next_month_start, to_unix

USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
WETH = addr("x-weth")
WST = addr("x-wst")
COMET = addr("x-comet")
PRICE = {USDC: 1.0, WETH: 2000.0, WST: 2300.0}
DEC = {USDC: 6, WETH: 18, WST: 18}
LT = {USDC: 7800, WETH: 8300, WST: 8100}
LEGACY = {USDC: 0, WETH: 1, WST: 1}
FALL_HOUR = OCT + 5 * HOUR
GAP_HOUR = OCT + 2 * 24 * HOUR + 10 * HOUR
BOUNCE_HOUR = OCT + 3 * 24 * HOUR + 8 * HOUR
A, Bw, E, F, U, G = (addr(f"x-{k}") for k in "abefug")


def _d2(store, market: str, aave: bool, changes: list[tuple]) -> None:
    """changes: (hour, block in hour, owner, reserve, kind, supply, variable debt, collateral on, e-mode)."""
    spells = P.Spells(market, aave)
    for m in MONTHS:
        lo, hi = to_unix(month_start(m)), to_unix(next_month_start(m))
        spells.begin_month(B(lo) + 1)
        for t, j, owner, reserve, kind, sup, vd, on, emode in sorted(c for c in changes if lo <= c[0] < hi):
            touched = {(owner, reserve)}
            if aave and emode is not None:
                touched |= spells.set_emode(owner, emode)
            p = spells.position(owner, reserve, kind)
            p.update(supply=sup, variable_debt=vd, stable_debt=0)
            if aave:
                p["collateral_on"] = on
            spells.settle(touched, blk(t, j), j)
        store.write(spells.table(), store.partition(P.D2, market=market, month=m), name="D2", params={})
        store.write(spells.state_table(), store.partition(P.D2_STATE, market=market, month=m), name="D2_state",
                    params={})
        store.write(D1_SCHEMA.empty_table(), store.partition(D1, market=market, month=m), name="D1", params={})


def build(settings):
    from dataclasses import replace

    from ch1runs.storage import Store

    win = replace(window(settings), markets={"aave_core": settings.markets["aave_core"]},
                  comets={"comet_usdc": settings.comets["comet_usdc"]})

    store = Store(win.data_dir)
    write_hours(store)
    store.write(pa.Table.from_pylist([
        {"market": "aave_core", "reserve": r, "symbol": s, "decimals": DEC[r], "a_token": addr(f"a-{s}"),
         "a_token_symbol": "a" + s, "variable_debt_token": addr(f"v-{s}"), "stable_debt_token": addr(f"s-{s}"),
         "initial_rate_strategy": None, "listed_block": B0, "listed_tx": None, "dropped_block": None}
        for r, s in ((USDC, "USDC"), (WETH, "WETH"), (WST, "WST"))], schema=RESERVE_SCHEMA),
        store.file("registry", "reserves.parquet"), name="reserves", params={})
    store.write(pa.Table.from_pylist([
        {"market": "comet_usdc", "label": "world", "design_role": "replication", "comet": COMET, "symbol": "cUSDCv3",
         "configurator": addr("configurator"), "base_token": USDC, "base_symbol": "USDC", "base_decimals": 6,
         "base_scale": "1000000", "deploy_block": B0, "end_block": B(NOV)}], schema=MARKET_SCHEMA),
        store.file(*MARKETS_FILE), name="markets", params={})
    store.write(ASSET_SCHEMA.empty_table(), store.file(*ASSETS_FILE), name="assets", params={})
    # e-mode: category 1 (93%) for WETH and WST, set in July (before v3.2: each asset's own category)
    store.write(pa.table({"block_number": [B0 + 1, B0 + 2, B0 + 3], "log_index": [0, 0, 0],
                          "event": ["EModeCategoryAdded", "EModeAssetCategoryChanged", "EModeAssetCategoryChanged"],
                          "asset": [None, WETH, WST], "category_id": pa.array([1, None, None], pa.int16()),
                          "parameter": ["liquidation_threshold", "category_id", "category_id"],
                          "new_value": ["9300", "1", "1"]}),
                store.partition(R04, market="aave_core", month="2023-07"), name="R04", params={})
    july = to_unix(month_start("2023-07"))
    w, d = 10**18, 10**6
    core = [
        (july + 2 * HOUR, 1, A, WETH, "reserve", 10 * w, 0, True, None),
        (july + 2 * HOUR, 2, A, USDC, "reserve", 0, 12_000 * d, False, None),
        (july + 3 * HOUR, 1, Bw, USDC, "reserve", 10_000 * d, 0, True, None),
        (july + 3 * HOUR, 2, Bw, WST, "reserve", 1 * w, 0, True, None),
        (july + 3 * HOUR, 3, Bw, WETH, "reserve", 0, 4 * w, False, None),
        (july + 4 * HOUR, 1, E, WST, "reserve", 10 * w, 0, True, 1),
        (july + 4 * HOUR, 2, E, WETH, "reserve", 0, 103 * w // 10, False, None),
        (july + 5 * HOUR, 1, F, WST, "reserve", 1 * w, 0, True, None),
        (july + 5 * HOUR, 2, F, USDC, "reserve", 0, 1_770 * d, False, None),
        (july + 6 * HOUR, 1, U, WETH, "reserve", 1 * w, 0, False, None),
        (july + 6 * HOUR, 2, U, USDC, "reserve", 0, 100 * d, False, None),
    ]
    _d2(store, "aave_core", True, core)
    _d2(store, "comet_usdc", False, [(july + 7 * HOUR, 1, G, WETH, "collateral", 1 * w, 0, None, None),
                                      (july + 7 * HOUR, 2, G, USDC, "base", 0, 1_000 * d, None, None)])
    hours = list(range(OCT, NOV, HOUR))
    rows = [{"market": "aave_core", "snapshot_utc": dt.datetime.fromtimestamp(t, dt.UTC), "block_number": B(t),
             "reserve": r, "price": str(int(PRICE[r] * 10**8)), "base_currency_unit": "100000000",
             "decimals": DEC[r], "normalized_income": str(10**27), "normalized_variable_debt": str(10**27),
             "liquidation_threshold_bps": LT[r], "emode_category_legacy": LEGACY[r], "reserve_id": i,
             "borrowing_enabled": True, "scaled_a_token_supply": str(10**DEC[r] * 100_000)}
            for t in hours for i, r in enumerate((USDC, WETH, WST))]
    store.write(pa.Table.from_pylist(rows, schema=R05_SCHEMA), store.partition(R05, market="aave_core", month="2023-10"),
                name="R05", params={})
    store.write(pa.Table.from_pylist([
        {"market": "comet_usdc", "snapshot_utc": dt.datetime.fromtimestamp(t, dt.UTC), "block_number": B(t),
         "comet": COMET, "base_token": USDC, "base_borrow_index": str(11 * 10**14), "base_price": str(10**8)}
        for t in hours], schema=R07_SCHEMA), store.partition(R07, month="2023-10"), name="R07", params={})
    store.write(pa.Table.from_pylist([
        {"market": "comet_usdc", "snapshot_utc": dt.datetime.fromtimestamp(t, dt.UTC), "block_number": B(t),
         "asset": WETH, "symbol": "WETH", "listed": True, "offset": 0, "scale": str(10**18),
         "liquidate_collateral_factor": str(9 * 10**17), "price": str(2000 * 10**8)} for t in hours],
        schema=R07C_SCHEMA), store.partition(R07_COLLATERAL, month="2023-10"), name="R07C", params={})
    # D5: WST falls 2% from 05:00 to 06:00 on 1 October in the market (its oracle stays put), has no market price
    # from 10:00 to 11:00 on 3 October, when its oracle falls 4%, and jumps 3% from 08:00 on 4 October, falling back
    # an hour later; nothing else moves
    d5 = []
    for t in hours:
        for a in (USDC, WETH, WST):
            r = math.log(0.98) if (a == WST and t == FALL_HOUR) else 0.0
            if a == WST and t == GAP_HOUR:
                r = None
            if a == WST and t in (BOUNCE_HOUR, BOUNCE_HOUR + HOUR):
                r = math.log(1.03) if t == BOUNCE_HOUR else -math.log(1.03)
            price = PRICE[a] * (0.98 if (a == WST and t > FALL_HOUR) else 1.0) * (
                1.03 if (a == WST and t == BOUNCE_HOUR + HOUR) else 1.0)
            d5.append({"asset": a, "key": a, "class": None, "hour_utc": dt.datetime.fromtimestamp(t, dt.UTC),
                       "price_usd": price, "log_return": r,
                       "oracle_return": math.log(0.96) if (a == WST and t == GAP_HOUR) else 0.0,
                       "material": False, "collateral": False, "below_oracle": False})
    store.write(pa.Table.from_pylist(d5, schema=D5_SCHEMA), store.partition(D5, month="2023-10"), name="D5",
                params={})
    return win, store
