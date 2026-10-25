"""A small world for D3 (chunk 8), written out by hand: an hour index of exactly 300 blocks an hour from
1 July to 1 November 2023, D2 spells built with positions.Spells from a list of changes, R05 and R07 at fixed
prices and indexes in October (R05 begins on `state_start`, 1 October), R15 labels and R19 Morpho borrows."""

from __future__ import annotations

import dataclasses
import datetime as dt

import pyarrow as pa
from comet_sim import addr

from ch1runs import positions as P
from ch1runs.comet import ASSET_SCHEMA, ASSETS_FILE, MARKET_SCHEMA, MARKETS_FILE, R07, R07_SCHEMA
from ch1runs.labels import R15, R15_SCHEMA
from ch1runs.ledger import D1, D1_SCHEMA
from ch1runs.morpho import R19, R19_SCHEMA
from ch1runs.registry import ADDRESS_SCHEMA, RESERVE_SCHEMA
from ch1runs.state import SCHEMA as R05_SCHEMA
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import SCHEMA as R01_SCHEMA
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import month_key, month_start, next_month_start, to_unix

HOUR = 3600
JUL = int(dt.datetime(2023, 7, 1, tzinfo=dt.UTC).timestamp())
OCT = int(dt.datetime(2023, 10, 1, tzinfo=dt.UTC).timestamp())
NOV = int(dt.datetime(2023, 11, 1, tzinfo=dt.UTC).timestamp())
B0 = 17_600_000  # B(1 July)
MONTHS = ["2023-07", "2023-08", "2023-09", "2023-10"]
WETH = addr("world-weth")
NEW = addr("world-new")  # listed in Aave Core at 1 October + 500 h; R05 reads it from the next hour
MORPHO_MARKET = "0x" + "4d" * 32


def B(t: int) -> int:
    """The last block before boundary t."""
    return B0 + 300 * ((t - JUL) // HOUR)


def blk(t: int, j: int = 1) -> int:
    """Block j (1 to 300) of the hour that starts at t."""
    return B(t) + j


def at(when: str) -> int:
    return int(dt.datetime.fromisoformat(when).replace(tzinfo=dt.UTC).timestamp())


def window(settings):
    return dataclasses.replace(settings, history_start=dt.date(2023, 7, 1), state_start=dt.date(2023, 10, 1),
                               comet_history_start=dt.date(2023, 7, 1), comet_state_start=dt.date(2023, 7, 1),
                               extraction_end=dt.date(2023, 10, 31))


def write_hours(store) -> None:
    times = list(range(JUL, NOV + 1, HOUR))
    for m in MONTHS:
        ts = [t for t in times if month_key(t) == m] + [to_unix(next_month_start(m))]
        store.write(pa.table({"boundary_utc": pa.array(ts, pa.int64()).cast(pa.timestamp("s", tz="UTC")),
                              "boundary_unix": ts, "last_block_before": [B(t) for t in ts],
                              "last_block_timestamp": [t - 12 for t in ts], "first_block_at_or_after": [B(t) + 1 for t in ts],
                              "first_block_timestamp": ts,
                              "blocks_since_previous_boundary": pa.array([300] * len(ts), pa.int64())},
                             schema=R01_SCHEMA), store.partition(R01, month=m), name="R01", params={})


def write_registries(store, usdc: str, comet: str) -> None:
    reserves = [("aave_core", usdc, "USDC", 6), ("aave_core", WETH, "WETH", 18), ("aave_core", NEW, "NEW", 18),
                ("sparklend", usdc, "USDC", 6)]
    store.write(pa.Table.from_pylist([
        {"market": m, "reserve": r, "symbol": s, "decimals": d, "a_token": addr(f"a-{m}-{s}"),
         "a_token_symbol": "a" + s, "variable_debt_token": addr(f"v-{m}-{s}"), "stable_debt_token": addr(f"s-{m}-{s}"),
         "initial_rate_strategy": None, "listed_block": B0, "listed_tx": None, "dropped_block": None}
        for m, r, s, d in reserves], schema=RESERVE_SCHEMA), store.file("registry", "reserves.parquet"),
        name="reserves", params={})
    store.write(pa.Table.from_pylist([
        {"market": m, "role": "pool", "address": addr(f"pool-{m}"), "reserve": None, "valid_from_block": B0,
         "source": "config"} for m in ("aave_core", "sparklend")], schema=ADDRESS_SCHEMA),
        store.file("registry", "market_addresses.parquet"), name="market_addresses", params={"end_blocks": {}})
    store.write(pa.Table.from_pylist([
        {"market": "comet_usdc", "label": "world", "design_role": "replication", "comet": comet, "symbol": "cUSDCv3",
         "configurator": addr("configurator"), "base_token": usdc, "base_symbol": "USDC", "base_decimals": 6,
         "base_scale": "1000000", "deploy_block": B0, "end_block": B(NOV)}], schema=MARKET_SCHEMA),
        store.file(*MARKETS_FILE), name="markets", params={})
    store.write(ASSET_SCHEMA.empty_table(), store.file(*ASSETS_FILE), name="assets", params={})


def write_prices(store, usdc: str, comet: str, nvd: dict | None = None) -> None:
    """R05 and R07 every hour of October: USDC at a dollar, WETH at 2,000; Aave Core's USDC debt index 1.05."""
    nvd = nvd or {("aave_core", usdc): 105 * 10**25, ("aave_core", WETH): 10**27, ("sparklend", usdc): 10**27}
    nvd = {**nvd, ("aave_core", NEW): 10**27}
    price = {usdc: 10**8, WETH: 2000 * 10**8, NEW: 3 * 10**8}
    start = {NEW: OCT + 501 * HOUR}
    hours = list(range(OCT, NOV, HOUR))
    for market in ("aave_core", "sparklend"):
        mine = [(r, v) for (m, r), v in nvd.items() if m == market]  # reserve ids count from 0 in each market
        rows = [{"market": market, "snapshot_utc": dt.datetime.fromtimestamp(t, dt.UTC), "block_number": B(t),
                 "reserve": r, "normalized_variable_debt": str(v), "price": str(price[r]),
                 "base_currency_unit": "100000000", "reserve_id": i}
                for t in hours for i, (r, v) in enumerate(mine) if t >= start.get(r, 0)]
        store.write(pa.Table.from_pylist(rows, schema=R05_SCHEMA), store.partition(R05, market=market, month="2023-10"),
                    name="R05", params={})
    rows = [{"market": "comet_usdc", "snapshot_utc": dt.datetime.fromtimestamp(t, dt.UTC), "block_number": B(t),
             "comet": comet, "base_token": usdc, "base_borrow_index": str(11 * 10**14)} for t in hours]
    store.write(pa.Table.from_pylist(rows, schema=R07_SCHEMA), store.partition(R07, month="2023-10"), name="R07",
                params={})


def write_d2(store, market: str, aave: bool, changes: list[tuple]) -> None:
    """changes: (hour start, block in the hour, owner, reserve, kind, supply, variable debt, stable debt)."""
    spells = P.Spells(market, aave)
    for m in MONTHS:
        lo, hi = to_unix(month_start(m)), to_unix(next_month_start(m))
        spells.begin_month(B(lo) + 1)
        for t, j, owner, reserve, kind, sup, vd, sd in sorted(c for c in changes if lo <= c[0] < hi):
            p = spells.position(owner, reserve, kind)
            p.update(supply=sup, variable_debt=vd, stable_debt=sd)
            spells.settle({(owner, reserve)}, blk(t, j), j)
        store.write(spells.table(), store.partition(P.D2, market=market, month=m), name="D2", params={})
        store.write(spells.state_table(), store.partition(P.D2_STATE, market=market, month=m), name="D2_state",
                    params={})
        store.write(D1_SCHEMA.empty_table(), store.partition(D1, market=market, month=m), name="D1", params={})


def write_labels(store, wallets: list[str], changes: dict[str, tuple[int, str]]) -> None:
    rows = []
    for w in wallets:
        change = changes.get(w)
        base = {"address": w, "from_precision": "first_read", "is_contract": False, "detail": None, "code_hash": None,
                "delegate": None, "implementation": None, "source": "code", "confidence": "documented",
                "valid_from_utc": None, "valid_to_utc": None}
        if change is None:
            rows.append({**base, "interval": 0, "valid_from_block": None, "observed_from_block": B0 + 1,
                         "valid_to_block": B(NOV), "still_valid": True, "type": "plain"})
        else:
            block, kind = change
            rows.append({**base, "interval": 0, "valid_from_block": None, "observed_from_block": B0 + 1,
                         "valid_to_block": block - 1, "still_valid": False, "type": "plain"})
            rows.append({**base, "interval": 1, "valid_from_block": block, "observed_from_block": block,
                         "valid_to_block": B(NOV), "still_valid": True, "type": kind, "from_precision": "event"})
    store.write(pa.Table.from_pylist(rows, schema=R15_SCHEMA), store.partition(R15), name="R15", params={})


def write_morpho(store, rows: list[tuple]) -> None:
    """rows: (block, borrower, shares change)."""
    out = [{"block_number": b, "hour_utc": None, "transaction_hash": "0x" + f"{b:064x}", "transaction_index": 3,
            "log_index": 0, "event": "Borrow" if c > 0 else "Repay", "market_id": MORPHO_MARKET, "borrower": w,
            "borrow_shares_change": str(c)} for b, w, c in rows]
    for r in out:
        r["hour_utc"] = dt.datetime.fromtimestamp(JUL + HOUR * ((r["block_number"] - B0 - 1) // 300), dt.UTC)
    for m in MONTHS:
        mine = [r for r in out if month_key(int(r["hour_utc"].timestamp())) == m]
        store.write(pa.Table.from_pylist(mine, schema=R19_SCHEMA), store.partition(R19, month=m), name="R19",
                    params={})


def build(settings):
    """The world: nine wallets in Aave Core, SparkLend and Compound v3 USDC, July to October 2023."""
    win = window(settings)
    from ch1runs.storage import Store

    store = Store(win.data_dir)
    usdc, comet = win.comets["comet_usdc"].base_token, win.comets["comet_usdc"].comet
    write_hours(store)
    write_registries(store, usdc, comet)
    write_prices(store, usdc, comet)
    a, b, c, d, e, f, g, h, i = (addr(f"w-{x}") for x in "abcdefghi")
    H, R = HOUR, "reserve"
    core = [
        (at("2023-07-01T10:00"), 1, a, usdc, R, 1000 * 10**6, 0, 0),
        (at("2023-08-15T00:00"), 1, f, usdc, R, 500 * 10**6, 0, 0),
        (at("2023-09-05T00:00"), 1, g, usdc, R, 10 * 10**6, 0, 0),
        (at("2023-09-02T01:00"), 1, i, WETH, R, 2 * 10**18, 0, 0),
        (at("2023-09-03T00:00"), 1, i, usdc, R, 0, 10**9, 0),        # $1,050 owed, valued at R05's first hour
        (OCT - 5 * H, 1, i, usdc, R, 0, 0, 0),                       # repaid in full on 30 September, 19:00
        (at("2023-09-02T00:00"), 1, c, usdc, R, 100 * 10**6, 0, 0),
        (OCT + 30 * H, 1, c, usdc, R, 100 * 10**6, 500_000, 0),        # $0.525: dust
        (OCT - 20 * H, 1, b, WETH, R, 10**18, 0, 0),
        (OCT + 10 * H, 1, b, usdc, R, 0, 95_238_096, 0),               # $100
        (OCT + 20 * H, 1, b, usdc, R, 0, 0, 0),
        (OCT + 50 * H, 1, d, usdc, R, 50 * 10**6, 0, 0),
        (OCT + 60 * H, 1, d, usdc, R, 50 * 10**6, 10 * 10**6, 0),      # borrowed and repaid in one hour
        (OCT + 60 * H, 2, d, usdc, R, 50 * 10**6, 0, 0),
        (OCT + 300 * H, 1, h, usdc, R, 10**6, 0, 0),
        (OCT + 305 * H, 1, h, usdc, R, 0, 0, 0),                       # leaves, and comes back
        (OCT + 400 * H, 1, h, usdc, R, 2 * 10**6, 0, 0),
    ]
    spark = [(OCT + 40 * H, 1, c, usdc, R, 1000 * 10**6, 600_000, 0)]  # $0.60 more: $1.125 in all
    comet_rows = [(OCT + 70 * H, 1, e, WETH, "collateral", 10**18, 0, 0),
                  (OCT + 71 * H, 1, e, usdc, "base", 0, 50 * 10**6, 0)]  # $55 at the index 1.1
    write_d2(store, "sparklend", True, spark)
    write_d2(store, "comet_usdc", False, comet_rows)
    j = addr("w-j")
    core += [(OCT + 499 * H, 1, j, usdc, R, 10**6, 0, 0),
             (OCT + 500 * H, 2, j, NEW, R, 0, 10 * 10**18, 0)]  # $30 borrowed in the listing hour
    write_d2(store, "aave_core", True, core)
    write_labels(store, [a, b, c, d, e, f, g, i, j], {g: (blk(OCT + 200 * H, 5), "eip7702_delegated")})
    write_morpho(store, [(blk(OCT + 100 * H, 3), f, 10**12), (blk(OCT + 110 * H, 3), f, -(10**12)),
                         (blk(OCT + 120 * H, 3), addr("morpho-only"), 10**12)])
    return win, store, (a, b, c, d, e, f, g, h, i, j)


def endpoint(store, win, owe_more: dict | None = None):
    """A fake endpoint whose contracts answer from D2 at any block, at the world's prices and indexes;
    `owe_more` adds base units of Aave Core USDC debt to a wallet, to see a check fail."""
    from eth_abi import decode as abi_decode
    from eth_abi import encode as abi_encode

    from ch1runs.abi import selector

    from conftest import FakeClient

    usdc, comet = win.comets["comet_usdc"].base_token, win.comets["comet_usdc"].comet
    owe_more = owe_more or {}
    rows = {(m, mo): store.read(store.partition(P.D2, market=m, month=mo)).to_pylist()
            for m in ("aave_core", "sparklend", "comet_usdc") for mo in MONTHS}
    nvd = {("aave_core", usdc): 1.05, ("aave_core", WETH): 1.0, ("aave_core", NEW): 1.0, ("sparklend", usdc): 1.0}
    dec, price = {usdc: 6, WETH: 18, NEW: 18}, {usdc: 1, WETH: 2000, NEW: 3}
    ids = {("aave_core", usdc): 0, ("aave_core", WETH): 1, ("aave_core", NEW): 2, ("sparklend", usdc): 0}

    def mine(market, owner, block):
        month = month_key(JUL + HOUR * ((block - B0 - 1) // 300))
        state = P.state_at(rows[(market, month)], block)
        return {k[1:]: r for k, r in state.items() if k[0] == owner}

    def account_data(market):
        def fn(args, block):
            (w,) = abi_decode(["address"], args)
            usd = owe_more.get(w, 0) / 10**6 if market == "aave_core" else 0.0
            for (reserve, _kind), r in mine(market, w.lower(), block).items():
                usd += (int(r["variable_debt"]) * nvd[(market, reserve)] + int(r["stable_debt"])) \
                    * price[reserve] / 10 ** dec[reserve]
            return abi_encode(["uint256"] * 6, [0, round(usd * 10**8), 0, 0, 0, 0])
        return fn

    def configuration(market):
        def fn(args, block):
            (w,) = abi_decode(["address"], args)
            bits = 0
            for (reserve, _kind), r in mine(market, w.lower(), block).items():
                k = ids[(market, reserve)]
                bits |= (int(r["collateral_on"]) << (2 * k + 1)) | (int(int(r["variable_debt"]) > 0) << (2 * k))
            return abi_encode(["uint256"], [bits])
        return fn

    def emode(market):
        def fn(args, block):
            (w,) = abi_decode(["address"], args)
            got = [r["emode"] for r in mine(market, w.lower(), block).values()]
            return abi_encode(["uint256"], [got[0] if got else 0])
        return fn

    def scaled(market, reserve, field):
        def fn(args, block):
            (w,) = abi_decode(["address"], args)
            r = mine(market, w.lower(), block).get((reserve, "reserve"))
            return abi_encode(["uint256"], [int(r[field]) if r else 0])
        return fn

    def basic(args, block):
        (w,) = abi_decode(["address"], args)
        r = mine("comet_usdc", w.lower(), block).get((usdc, "base"))
        p = int(r["supply"]) - int(r["variable_debt"] or 0) if r else 0
        return abi_encode(["int104", "uint64", "uint64", "uint16", "uint8"], [p, 0, 0, 0, 0])

    def borrowed(args, block):
        (w,) = abi_decode(["address"], args)
        r = mine("comet_usdc", w.lower(), block).get((usdc, "base"))
        return abi_encode(["uint256"], [int(r["variable_debt"] or 0) * 11 // 10 if r else 0])

    def collateral(args, block):
        w, asset = abi_decode(["address", "address"], args)
        r = mine("comet_usdc", w.lower(), block).get((asset.lower(), "collateral"))
        return abi_encode(["uint128", "uint128"], [int(r["supply"]) if r else 0, 0])

    client = FakeClient()
    for m in ("aave_core", "sparklend"):
        pool = addr(f"pool-{m}")
        client.register(pool, selector("getUserAccountData(address)"), account_data(m))
        client.register(pool, selector("getUserConfiguration(address)"), configuration(m))
        client.register(pool, selector("getUserEMode(address)"), emode(m))
        for reserve, symbol in ((usdc, "USDC"), (WETH, "WETH"), (NEW, "NEW")):
            client.register(addr(f"a-{m}-{symbol}"), selector("scaledBalanceOf(address)"), scaled(m, reserve, "supply"))
            client.register(addr(f"v-{m}-{symbol}"), selector("scaledBalanceOf(address)"),
                            scaled(m, reserve, "variable_debt"))
    client.register(comet, selector("userBasic(address)"), basic)
    client.register(comet, selector("borrowBalanceOf(address)"), borrowed)
    client.register(comet, selector("userCollateral(address,address)"), collateral)
    return client
