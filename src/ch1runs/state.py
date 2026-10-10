"""Chunk 3, table R05: hourly contract state of every reserve, read with Multicall3.

At each boundary T of the hour index, the state is read at block B(T), the last
block before T, so a row describes the reserve at the start of hour T: the
moment the design's moderators (utilisation, spare cash, rates) are measured.

Two rounds of reads per boundary:

1. pool.getReserveData, normalised income and debt, scaled aToken and variable
   debt supply, stable debt supply (up to v3.1), the aToken's underlying balance,
   the virtual balance (v3.1 on), the deficit (v3.3 on), and the provider's
   current oracle;
2. the oracle price of each reserve and the rate-curve parameters, read from
   the strategy named in round 1 (v3.1 strategies: getInterestRateData; older
   ones: OPTIMAL_USAGE_RATIO and the slope getters).

Reads that do not exist in a given version fail harmlessly and are listed in
`failed_reads`. Integers are exact decimal strings; rates and indexes are in ray (1e27).
"""

from __future__ import annotations

import logging
from typing import Any

import pyarrow as pa

from ch1runs.abi import encode_call
from ch1runs.multicall import Call, run_multicalls
from ch1runs.reserveconfig import BOOL_FIELDS, FIELDS, decode_reserve_configuration
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import ZERO_ADDRESS, iso, midnight_utc, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.state")

TABLE = "raw/R05_lending_hourly_state"

_RAY_FIELDS = ["optimal_usage_ratio_ray", "base_variable_borrow_rate_ray", "variable_rate_slope1_ray",
               "variable_rate_slope2_ray"]

_FIELDS: list[tuple[str, pa.DataType]] = [
    ("market", pa.string()), ("snapshot_utc", pa.timestamp("s", tz="UTC")), ("block_number", pa.int64()),
    ("reserve", pa.string()), ("symbol", pa.string()), ("configuration", pa.string()),
    *[(name, pa.bool_() if name in BOOL_FIELDS else pa.int64()) for name in FIELDS],
    ("liquidity_index", pa.string()), ("current_liquidity_rate", pa.string()),
    ("variable_borrow_index", pa.string()), ("current_variable_borrow_rate", pa.string()),
    ("current_stable_borrow_rate", pa.string()), ("last_update_timestamp", pa.int64()), ("reserve_id", pa.int32()),
    ("a_token", pa.string()), ("stable_debt_token", pa.string()), ("variable_debt_token", pa.string()),
    ("interest_rate_strategy", pa.string()), ("accrued_to_treasury", pa.string()), ("unbacked", pa.string()),
    ("isolation_mode_total_debt", pa.string()), ("normalized_income", pa.string()),
    ("normalized_variable_debt", pa.string()), ("scaled_a_token_supply", pa.string()),
    ("scaled_variable_debt_supply", pa.string()), ("stable_debt_supply", pa.string()),
    ("underlying_balance_of_a_token", pa.string()),
    ("virtual_underlying_balance", pa.string()), ("deficit", pa.string()), ("oracle", pa.string()),
    ("price", pa.string()), ("base_currency_unit", pa.string()), ("rate_interface", pa.string()),
    *[(name, pa.string()) for name in _RAY_FIELDS],
    ("failed_reads", pa.string()),
]
SCHEMA = pa.schema([pa.field(n, t) for n, t in _FIELDS])

_ROUND1 = {
    "rd": "getReserveData(address)",
    "ni": "getReserveNormalizedIncome(address)",
    "nd": "getReserveNormalizedVariableDebt(address)",
    "virt": "getVirtualUnderlyingBalance(address)",
    "def": "getReserveDeficit(address)",
}
_V1 = {"opt": "OPTIMAL_USAGE_RATIO()", "base": "getBaseVariableBorrowRate()",
       "s1": "getVariableRateSlope1()", "s2": "getVariableRateSlope2()"}


def _uint(data: bytes) -> int | None:
    return int.from_bytes(data[:32], "big") if len(data) >= 32 else None


def _addr(data: bytes) -> str | None:
    return "0x" + data[12:32].hex() if len(data) >= 32 else None


def _s(x: int | None) -> str | None:
    return None if x is None else str(x)


def decode_reserve_data(data: bytes) -> dict[str, Any]:
    """The 15-word ReserveDataLegacy struct returned by getReserveData in every v3 version."""
    if len(data) < 15 * 32:
        raise ValueError(f"getReserveData returned {len(data)} bytes")
    w = [data[32 * i : 32 * (i + 1)] for i in range(15)]
    u = [int.from_bytes(x, "big") for x in w]
    return {
        "configuration": u[0],
        "liquidity_index": u[1], "current_liquidity_rate": u[2], "variable_borrow_index": u[3],
        "current_variable_borrow_rate": u[4], "current_stable_borrow_rate": u[5],
        "last_update_timestamp": u[6], "reserve_id": u[7],
        "a_token": "0x" + w[8][12:].hex(), "stable_debt_token": "0x" + w[9][12:].hex(),
        "variable_debt_token": "0x" + w[10][12:].hex(), "interest_rate_strategy": "0x" + w[11][12:].hex(),
        "accrued_to_treasury": u[12], "unbacked": u[13], "isolation_mode_total_debt": u[14],
    }


class StateReader:
    """Reads R05 rows for one market at many blocks, remembering each strategy's interface."""

    def __init__(self, settings, client, registry, market: str):
        self.settings, self.client, self.registry = settings, client, registry
        self.market = settings.market(market)
        self.mc = settings.rpc.multicall
        self.strategy_interface: dict[str, str] = {}  # address -> 'v2' | 'v1' | 'none'
        self.symbols = {r["reserve"]: r["symbol"] for r in registry.reserves(market)}

    def _round1(self, block: int, reserves: list[dict]) -> list[Call]:
        m = self.market
        calls = [Call(m.pool_addresses_provider, encode_call("getPriceOracle()"), ("oracle", None))]
        for r in reserves:
            a = r["reserve"]
            for key, sig in _ROUND1.items():
                calls.append(Call(m.pool, encode_call(sig, a), (key, a)))
            calls.append(Call(r["a_token"], encode_call("scaledTotalSupply()"), ("as", a)))
            if r["variable_debt_token"] and r["variable_debt_token"] != ZERO_ADDRESS:
                calls.append(Call(r["variable_debt_token"], encode_call("scaledTotalSupply()"), ("ds", a)))
            if r["stable_debt_token"] and r["stable_debt_token"] != ZERO_ADDRESS:  # stable debt: up to v3.1
                calls.append(Call(r["stable_debt_token"], encode_call("totalSupply()"), ("sd", a)))
            calls.append(Call(a, encode_call("balanceOf(address)", r["a_token"]), ("cash", a)))
        return calls

    def _round2(self, oracle: str | None, reserves: dict[str, dict]) -> list[Call]:
        calls = []
        if oracle and oracle != ZERO_ADDRESS:
            calls.append(Call(oracle, encode_call("BASE_CURRENCY_UNIT()"), ("unit", None)))
            for a in reserves:
                calls.append(Call(oracle, encode_call("getAssetPrice(address)", a), ("price", a)))
        for a, row in reserves.items():
            strategy = row.get("interest_rate_strategy")
            if not strategy or strategy == ZERO_ADDRESS:
                continue
            kind = self.strategy_interface.get(strategy)
            if kind in (None, "v2"):
                calls.append(Call(strategy, encode_call("getInterestRateData(address)", a), ("ir2", a)))
            if kind in (None, "v1"):
                for key, sig in _V1.items():
                    calls.append(Call(strategy, encode_call(sig), ("ir1" + key, a)))
        return calls

    def read(self, boundaries: list[tuple[int, int]]) -> list[dict[str, Any]]:
        """Rows for [(boundary_unix, block), ...]."""
        jobs1, reserve_sets = [], []
        for _t, block in boundaries:
            reserves = self.registry.active_reserves(self.market.key, block)
            reserve_sets.append(reserves)
            jobs1.append((block, self._round1(block, reserves)))
        results1 = run_multicalls(self.client, self.mc.address, jobs1, self.mc.max_calls_per_multicall)

        partial: list[dict[str, dict]] = []
        oracles: list[str | None] = []
        failures: list[dict[str, list[str]]] = []
        for reserves, res in zip(reserve_sets, results1, strict=True):
            rows: dict[str, dict] = {r["reserve"]: {} for r in reserves}
            failed: dict[str, list[str]] = {a: [] for a in rows}
            oracle = None
            for item in res:
                key, a = item.key
                if key == "oracle":
                    oracle = _addr(item.data) if item.success else None
                    continue
                if not item.success:
                    failed[a].append(key)
                    continue
                if key == "rd":
                    try:
                        rows[a].update(decode_reserve_data(item.data))
                    except ValueError:
                        failed[a].append(key)
                else:
                    rows[a][key] = _uint(item.data)
            if oracle is None or oracle == ZERO_ADDRESS:  # no oracle, so no prices this hour
                for a in failed:
                    failed[a].append("oracle")
            partial.append(rows)
            oracles.append(oracle)
            failures.append(failed)

        jobs2 = [(block, self._round2(oracle, rows))
                 for (_t, block), oracle, rows in zip(boundaries, oracles, partial, strict=True)]
        results2 = run_multicalls(self.client, self.mc.address, jobs2, self.mc.max_calls_per_multicall)

        out: list[dict[str, Any]] = []
        for (t, block), oracle, rows, failed, res in zip(boundaries, oracles, partial, failures, results2, strict=True):
            unit = None
            got: dict[tuple[str, str], bytes] = {}
            for item in res:
                key, a = item.key
                if key == "unit":
                    unit = _uint(item.data) if item.success else None
                    if unit is None:
                        for r in failed:
                            failed[r].append("unit")
                elif item.success:
                    got[(key, a)] = item.data
                elif a is not None:
                    failed[a].append(key)
            for a, row in rows.items():
                strategy = row.get("interest_rate_strategy")
                rates: list[int | None] = [None] * 4
                interface = None
                if ("ir2", a) in got and len(got[("ir2", a)]) >= 128:
                    d = got[("ir2", a)]
                    rates = [int.from_bytes(d[32 * i : 32 * (i + 1)], "big") for i in range(4)]
                    interface = "v2"
                elif all(("ir1" + k, a) in got for k in _V1):
                    rates = [_uint(got[("ir1" + k, a)]) for k in _V1]
                    interface = "v1"
                if strategy and strategy not in self.strategy_interface and strategy != ZERO_ADDRESS:
                    self.strategy_interface[strategy] = interface or "none"
                config = row.get("configuration")
                decoded = decode_reserve_configuration(config) if config is not None else {}
                record = {
                    "market": self.market.key, "snapshot_utc": t, "block_number": block, "reserve": a,
                    "symbol": self.symbols.get(a),
                    "configuration": _s(config),
                    **{name: decoded.get(name) for name in FIELDS},
                    "liquidity_index": _s(row.get("liquidity_index")),
                    "current_liquidity_rate": _s(row.get("current_liquidity_rate")),
                    "variable_borrow_index": _s(row.get("variable_borrow_index")),
                    "current_variable_borrow_rate": _s(row.get("current_variable_borrow_rate")),
                    "current_stable_borrow_rate": _s(row.get("current_stable_borrow_rate")),
                    "last_update_timestamp": row.get("last_update_timestamp"),
                    "reserve_id": row.get("reserve_id"),
                    "a_token": row.get("a_token"), "stable_debt_token": row.get("stable_debt_token"),
                    "variable_debt_token": row.get("variable_debt_token"), "interest_rate_strategy": strategy,
                    "accrued_to_treasury": _s(row.get("accrued_to_treasury")), "unbacked": _s(row.get("unbacked")),
                    "isolation_mode_total_debt": _s(row.get("isolation_mode_total_debt")),
                    "normalized_income": _s(row.get("ni")), "normalized_variable_debt": _s(row.get("nd")),
                    "scaled_a_token_supply": _s(row.get("as")), "scaled_variable_debt_supply": _s(row.get("ds")),
                    "stable_debt_supply": _s(row.get("sd")),
                    "underlying_balance_of_a_token": _s(row.get("cash")),
                    "virtual_underlying_balance": _s(row.get("virt")), "deficit": _s(row.get("def")),
                    "oracle": oracle, "price": _s(_uint(got[("price", a)])) if ("price", a) in got else None,
                    "base_currency_unit": _s(unit), "rate_interface": interface,
                    **dict(zip(_RAY_FIELDS, (_s(x) for x in rates), strict=True)),
                    "failed_reads": ",".join(sorted(set(failed[a]) - {"ir2", "ir1opt", "ir1base", "ir1s1", "ir1s2"}
                                                    if interface else set(failed[a]))) or None,
                }
                out.append(record)
        return out


def state_table(rows: list[dict[str, Any]]) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in SCHEMA}, schema=SCHEMA)


def build_state_month(settings, client, store, registry, hour_index, market: str, month: str,
                      *, force: bool = False, reader: StateReader | None = None) -> dict[str, Any]:
    start = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.state_start)))
    stop = min(to_unix(next_month_start(month)), hour_index.last_unix + 1)
    boundaries = hour_index.boundaries(start, stop)
    if not boundaries:
        return {"market": market, "month": month, "status": "outside window"}
    first_block = registry.first_block(market)
    pairs = [(t, hour_index.block_before(t)) for t in boundaries]
    registry.require_coverage(market, pairs[-1][1])
    pairs = [(t, b) for t, b in pairs if first_block is not None and b >= first_block]
    if not pairs:
        return {"market": market, "month": month, "status": "market not deployed yet"}
    path = store.partition(TABLE, market=market, month=month)
    expect = {"first_boundary": pairs[0][0], "last_boundary": pairs[-1][0], "n_boundaries": len(pairs)}
    if not force and store.is_complete(path, expect):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    reader = reader or StateReader(settings, client, registry, market)
    rows: list[dict[str, Any]] = []
    step = max(1, settings.rpc.multicall.hours_per_batch)
    for i in range(0, len(pairs), step):
        rows.extend(_read_with_rereads(reader, pairs[i : i + step], market))
    store.write(state_table(rows), path, name="R05_lending_hourly_state",
                params={**expect, "market": market, "month": month, "rpc_host": client.host},
                inputs=[store.file("registry", "reserves.parquet"), store.file("registry", "market_addresses.parquet"),
                        store.partition(R01, month=month)])
    log.info("state %s %s: %d rows, %d boundaries (%s .. %s)", market, month, len(rows), len(pairs),
             iso(pairs[0][0]), iso(pairs[-1][0]))
    return {"market": market, "month": month, "status": "built", "rows": len(rows)}


# Reads that exist in every Aave v3 version and every reserve; one of them failing means the endpoint
# failed (a dropped or truncated request), not that the contract lacks the function.
CORE_READS = frozenset({"rd", "ni", "nd", "as", "ds", "cash"})
REREADS = 3


def _core_failures(rows: list[dict[str, Any]]) -> set[int]:
    """Boundaries (unix seconds) at which some reserve is missing a core read."""
    out = set()
    for r in rows:
        if r["failed_reads"] and CORE_READS & set(r["failed_reads"].split(",")):
            out.add(int(r["snapshot_utc"]))
    return out


def _read_with_rereads(reader: StateReader, pairs: list[tuple[int, int]], market: str) -> list[dict[str, Any]]:
    """Read `pairs`, then read again any hour that lost a core read, up to REREADS times.

    A request that fails part-way leaves a block of reserves without data at one hour; reading that
    hour again almost always succeeds. Hours that still fail keep their failed reads, and `qa state`
    reports them.
    """
    rows = reader.read(pairs)
    for attempt in range(1, REREADS + 1):
        bad = _core_failures(rows)
        if not bad:
            break
        log.warning("state %s: re-reading %d hour(s) with failed core reads (attempt %d of %d), first %s",
                    market, len(bad), attempt, REREADS, iso(min(bad)))
        fresh = reader.read([(t, b) for t, b in pairs if t in bad])
        rows = sorted([r for r in rows if int(r["snapshot_utc"]) not in bad] + fresh,
                      key=lambda r: int(r["snapshot_utc"]))  # stable: reserve order within an hour is kept
    return rows
