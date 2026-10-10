"""Chunk 4: Sky savings-rate changes (R08) and Sky's positions in the lending markets (R09).

R08, one row per change of a savings rate:

* the Dai savings rate (`dsr`) of the Pot. The Pot predates named events: it logs every
  `file(bytes32,uint256)` call as an anonymous LogNote whose topics are the function selector
  (left-aligned), the caller, the parameter name ("dsr") and the new value;
* the USDS savings rate (`ssr`) of sUSDS (from September 2024), which emits `File(what, data)`.

Logs are fetched with topic filters, so only these calls are read. Each change is checked
against the contract: the rate read at its block must equal the new value, and the rate read at
the block before gives the old value.

R09, read every hour at B(T) from `extraction.state_start`, in one Multicall3 bundle:

* R09_sky_hourly: dsr, ssr and their accumulators (chi) and last update times (rho);
* R09_d3m_hourly, one row per hour and Sky vault type (ilk) that supplies a lending market (the
  D3Ms that supply DAI to SparkLend and USDS to Aave Prime; the allocator that mints USDS for the
  Spark Liquidity Layer): debt, the Vat ceiling and the ceiling rule (AutoLine), and the D3M hub's
  pool;
* R09_liquidity_layer_balances, one row per hour, holder and aToken: the aToken balances of the
  D3M pools and Liquidity Layer proxies in config/markets.yaml. A holder's balance in a reserve can
  only become positive through an aToken Transfer to it, so the pairs read are those found in R03
  (chunk 2), each from the block of its first such transfer.

Units: rates and accumulators in ray (1e27; a rate is per second), Vat debt (`art`) in wad (1e18),
Vat `rate` in ray; debt and ceilings are reported in wad (DAI or USDS, 18 decimals).
"""

from __future__ import annotations

import logging
from decimal import Decimal, getcontext
from itertools import pairwise
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ch1runs.abi import encode_call, parse_event, selector
from ch1runs.decode import R03
from ch1runs.logs import LogFetcher
from ch1runs.multicall import Call, run_multicalls
from ch1runs.rpc import RpcError
from ch1runs.storage import sha256_text
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import ZERO_ADDRESS, iso, midnight_utc, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.sky")
getcontext().prec = 60

SOURCE = "source/sky_logs"
R08 = "raw/R08_sky_rate_changes"
R09_SKY = "raw/R09_sky_hourly"
R09_D3M = "raw/R09_d3m_hourly"
R09_BALANCES = "raw/R09_liquidity_layer_balances"

RAY = 10**27
SECONDS_PER_YEAR = 365 * 86400


def bytes32(text: str) -> bytes:
    return text.encode().ljust(32, b"\0")


def topic_bytes32(text: str) -> str:
    return "0x" + bytes32(text).hex()


# Pot: LogNote(bytes4 indexed sig, address indexed usr, bytes32 indexed arg1, bytes32 indexed arg2, bytes data),
# anonymous, so topic0 is the selector itself, left-aligned in 32 bytes.
POT_FILE_TOPIC = "0x" + selector("file(bytes32,uint256)").hex() + "00" * 28
SUSDS_FILE = parse_event("File(bytes32 indexed what, uint256 data)")
SOURCES = {"pot": ("dsr", [POT_FILE_TOPIC, None, topic_bytes32("dsr")]),
           "susds": ("ssr", [SUSDS_FILE.topic0, topic_bytes32("ssr")])}


def annual_rate(per_second_ray: int | None) -> float | None:
    """Compounded yearly rate of a per-second rate in ray: (r / 1e27) ** 31,536,000 - 1."""
    if per_second_ray is None:
        return None
    return float((Decimal(per_second_ray) / Decimal(RAY)) ** SECONDS_PER_YEAR - 1)


def _uint_hex(out: str | None) -> int | None:
    return int(out, 16) if out and len(out) >= 66 else None


# ---------------------------------------------------------------------------- R08

R08_SCHEMA = pa.schema([
    pa.field("rate", pa.string(), nullable=False), pa.field("contract", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False), pa.field("hour_utc", pa.timestamp("s", tz="UTC")),
    pa.field("block_time_utc", pa.timestamp("s", tz="UTC")),
    pa.field("transaction_hash", pa.string(), nullable=False), pa.field("log_index", pa.int32(), nullable=False),
    pa.field("caller", pa.string()), pa.field("old_value", pa.string()), pa.field("new_value", pa.string()),
    pa.field("old_annual_rate", pa.float64()), pa.field("new_annual_rate", pa.float64()),
    pa.field("verified", pa.bool_()),
])


def _rate_logs(store, name: str) -> list[dict[str, Any]]:
    return store.read(store.partition(SOURCE, contract=name)).to_pylist()


def build_sky_rates(settings, client, store, hour_index, *, force: bool = False) -> dict[str, Any]:
    """Fetch the rate-setting logs over the whole hour index, then write R08 with checked old and new values."""
    sky = settings.sky
    if sky is None:
        raise SystemExit("config/markets.yaml has no `sky:` section")
    lo, hi = hour_index.block_range(hour_index.first_unix, hour_index.last_unix)
    contracts = {"pot": sky.pot, "susds": sky.susds}
    fetched = {}
    for name, (_rate, topics) in SOURCES.items():
        path = store.partition(SOURCE, contract=name)
        expect = {"from_block": lo, "to_block": hi, "address": contracts[name], "topics": topics}
        if force or not store.is_complete(path, expect):
            fetcher = LogFetcher(client, settings.rpc.logs)
            table = fetcher.fetch_table([contracts[name]], lo, hi, topics)
            store.write(table, path, name="source_sky_logs",
                        params={**expect, "requests": fetcher.requests, "rpc_host": client.host})
            log.info("sky logs %s: %d rate changes in blocks %d..%d (%d requests)", name, table.num_rows, lo, hi,
                     fetcher.requests)
        fetched[name] = path
    out = store.partition(R08)
    expect8 = {name: store.manifest(p).get("sha256") for name, p in fetched.items()}
    # Rebuilt (from the stored logs) until every change is confirmed and every daily move is explained.
    if not force and store.is_complete(out, {**expect8, "unverified": 0, "daily_moves_without_log": []}):
        return {"status": "skipped (complete)"}

    changes = []
    for name, (rate, _topics) in SOURCES.items():
        for r in _rate_logs(store, name):
            if name == "pot":  # LogNote: topic1 = caller, topic3 = new value
                value, caller = int(r["topic3"], 16), "0x" + r["topic1"][-40:]
            else:              # File(what, data): new value in data
                value, caller = int(r["data"][2:66], 16), None
            changes.append({"rate": rate, "contract": r["address"], "block_number": r["block_number"],
                            "transaction_hash": r["transaction_hash"], "log_index": r["log_index"],
                            "caller": caller, "new_value": value})
    changes.sort(key=lambda c: (c["block_number"], c["log_index"]))
    rows = _verify_changes(client, contracts, changes)
    if rows:
        blocks = np.asarray([r["block_number"] for r in rows], dtype=np.int64)
        hours = hour_index.hour_of(blocks)
        stamps = client.block_timestamps(sorted({int(b) for b in blocks}))
        for r, h in zip(rows, hours, strict=True):
            r["hour_utc"] = int(h)
            r["block_time_utc"] = stamps[r["block_number"]]
    days, unexplained = daily_rate_check(settings, client, hour_index, rows)
    table = pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in R08_SCHEMA}, schema=R08_SCHEMA)
    bad = sum(not r["verified"] for r in rows)
    store.write(table, out, name="R08_sky_rate_changes",
                params={**expect8, "from_block": lo, "to_block": hi, "unverified": bad, "daily_reads": days,
                        "daily_moves_without_log": unexplained, "rpc_host": client.host},
                inputs=list(fetched.values()))
    log.info("R08: %d savings-rate changes (%d dsr, %d ssr); %d not confirmed by the contract; %d daily moves "
             "without a logged change", len(rows), sum(r["rate"] == "dsr" for r in rows),
             sum(r["rate"] == "ssr" for r in rows), bad, len(unexplained))
    return {"status": "built", "changes": len(rows), "unverified": bad, "unexplained_daily_moves": len(unexplained)}


def daily_rate_check(settings, client, hour_index, rows: list[dict]) -> tuple[int, list[dict]]:
    """Read the dsr and ssr at every midnight of the hour index; return the number of days read and every
    move between two consecutive readings with no change logged in between (each a missed log, if any)."""
    sky, mc = settings.sky, settings.rpc.multicall
    days = [t for t in hour_index.boundaries(hour_index.first_unix, hour_index.last_unix + 1) if t % 86400 == 0]
    blocks = [hour_index.block_before(t) for t in days]
    jobs = [(b, [Call(sky.pot, encode_call("dsr()"), "dsr"), Call(sky.susds, encode_call("ssr()"), "ssr")])
            for b in blocks]
    results = run_multicalls(client, mc.address, jobs, mc.max_calls_per_multicall)
    readings: dict[str, list[tuple[int, int, int]]] = {"dsr": [], "ssr": []}
    for t, b, res in zip(days, blocks, results, strict=True):
        for item in res:
            value = _first_word(item.data) if item.success else None
            if value is not None:  # sUSDS answers nothing before it existed; a failed read is skipped
                readings[item.key].append((t, b, value))
    out = []
    for rate, series in readings.items():
        logged = np.asarray(sorted(r["block_number"] for r in rows if r["rate"] == rate), dtype=np.int64)
        for (_t0, b0, v0), (t1, b1, v1) in pairwise(series):
            if v0 != v1 and not np.any((logged > b0) & (logged <= b1)):
                out.append({"rate": rate, "day": iso(t1)[:10], "from": str(v0), "to": str(v1)})
    return len(days), out


def _verify_changes(client, contracts: dict[str, str], changes: list[dict]) -> list[dict]:
    """Old value from the rate at the block before (or the previous change in the same block); verified when
    the rate read at the block equals the block's last new value."""
    getters = {"dsr": (contracts["pot"], "dsr()"), "ssr": (contracts["susds"], "ssr()")}
    rows: list[dict] = []
    by_key: dict[tuple[str, int], list[dict]] = {}
    for c in changes:
        by_key.setdefault((c["rate"], c["block_number"]), []).append(c)
    for (rate, block), group in sorted(by_key.items(), key=lambda kv: kv[0][1]):
        to, sig = getters[rate]
        data = "0x" + encode_call(sig).hex()
        try:
            before, after = _uint_hex(client.eth_call(to, data, block - 1)), _uint_hex(client.eth_call(to, data, block))
        except RpcError as exc:
            log.warning("could not read %s around block %d: %s", rate, block, exc)
            before = after = None
        prev = before
        for c in group:
            rows.append({**c, "old_value": None if prev is None else str(prev), "new_value": str(c["new_value"]),
                         "old_annual_rate": annual_rate(prev), "new_annual_rate": annual_rate(c["new_value"]),
                         "verified": after is not None and after == group[-1]["new_value"]})
            prev = c["new_value"]
    rows.sort(key=lambda r: (r["block_number"], r["log_index"]))
    return rows


# ---------------------------------------------------------------------------- R09

R09_SKY_SCHEMA = pa.schema([
    pa.field("snapshot_utc", pa.timestamp("s", tz="UTC"), nullable=False), pa.field("block_number", pa.int64()),
    pa.field("dsr", pa.string()), pa.field("pot_chi", pa.string()), pa.field("pot_rho", pa.int64()),
    pa.field("ssr", pa.string()), pa.field("susds_chi", pa.string()), pa.field("susds_rho", pa.int64()),
    pa.field("dsr_annual", pa.float64()), pa.field("ssr_annual", pa.float64()), pa.field("failed_reads", pa.string()),
])
R09_D3M_SCHEMA = pa.schema([
    pa.field("snapshot_utc", pa.timestamp("s", tz="UTC"), nullable=False), pa.field("block_number", pa.int64()),
    pa.field("ilk", pa.string(), nullable=False), pa.field("kind", pa.string()), pa.field("urn", pa.string()),
    pa.field("art", pa.string()), pa.field("rate", pa.string()), pa.field("debt", pa.string()),
    pa.field("line", pa.string()), pa.field("urn_ink", pa.string()), pa.field("urn_art", pa.string()),
    pa.field("autoline_line", pa.string()), pa.field("autoline_gap", pa.string()),
    pa.field("autoline_ttl", pa.int64()), pa.field("hub_pool", pa.string()), pa.field("hub_plan", pa.string()),
    pa.field("failed_reads", pa.string()),
])
R09_BALANCE_SCHEMA = pa.schema([
    pa.field("snapshot_utc", pa.timestamp("s", tz="UTC"), nullable=False), pa.field("block_number", pa.int64()),
    pa.field("holder", pa.string(), nullable=False), pa.field("holder_label", pa.string()),
    pa.field("market", pa.string()), pa.field("reserve", pa.string()), pa.field("symbol", pa.string()),
    pa.field("a_token", pa.string(), nullable=False), pa.field("balance", pa.string()),
    pa.field("first_transfer_block", pa.int64()), pa.field("failed", pa.bool_()),
])


def find_holder_tokens(store, registry, holders: dict[str, str]) -> list[dict[str, Any]]:
    """(holder, aToken) pairs that ever received an aToken Transfer, from R03, with the first block."""
    wanted = sorted(set(holders.values()))
    files = store.files(R03)
    if not files:
        raise SystemExit("R03 (lending token logs) missing: run chunk 2 (`ch1runs logs` and `ch1runs decode`) first.")
    first: dict[tuple[str, str], dict[str, Any]] = {}
    cols = ["market", "block_number", "contract", "token_type", "reserve", "to_address"]
    for path in files:
        t = pq.read_table(path, columns=cols, filters=[("to_address", "in", wanted)])
        for r in t.to_pylist():
            if r["token_type"] != "atoken":
                continue
            key = (r["to_address"], r["contract"])
            if key not in first or r["block_number"] < first[key]["first_transfer_block"]:
                first[key] = {"holder": r["to_address"], "a_token": r["contract"], "market": r["market"],
                              "reserve": r["reserve"], "first_transfer_block": r["block_number"],
                              "source": path}
    labels = {a: label for label, a in holders.items()}
    symbols = {(r["market"], r["reserve"]): r["symbol"] for m in registry.markets() for r in registry.reserves(m)}
    out = []
    for p in sorted(first.values(), key=lambda x: (x["first_transfer_block"], x["holder"], x["a_token"])):
        out.append({**p, "holder_label": labels.get(p["holder"]), "symbol": symbols.get((p["market"], p["reserve"]))})
    return out


def verify_sky_config(settings, client, end_block: int) -> list[str]:
    """Check each configured urn against its ilk at the end block; return warnings (stop on a clear mismatch)."""
    sky, notes = settings.sky, []
    for ilk in sky.ilks:
        try:
            out = client.eth_call(ilk.urn, "0x" + encode_call("ilk()").hex(), end_block)
        except RpcError:
            out = None
        if out and len(out) >= 66:
            name = bytes.fromhex(out[2:66]).rstrip(b"\0").decode(errors="replace")
            if name != ilk.ilk:
                raise SystemExit(f"config/markets.yaml: the urn of {ilk.ilk} ({ilk.urn}) reports ilk {name!r}; "
                                 "check the chainlog and fix the config.")
        else:
            notes.append(f"{ilk.ilk}: {ilk.urn} has no ilk() getter at block {end_block}; not checked")
        vat = _uint_words(client, sky.vat, encode_call("ilks(bytes32)", bytes32(ilk.ilk)), end_block, 5)
        if vat is None or vat[1] == 0:
            notes.append(f"{ilk.ilk}: not initialised in the Vat at block {end_block}")
    return notes


def _uint_words(client, to: str, data: bytes, block: int, n: int) -> list[int] | None:
    try:
        out = client.eth_call(to, "0x" + data.hex(), block)
    except RpcError:
        return None
    raw = bytes.fromhex(out[2:]) if out else b""
    if len(raw) < 32 * n:
        return None
    return [int.from_bytes(raw[32 * i : 32 * (i + 1)], "big") for i in range(n)]


def _words(data: bytes | None, n: int) -> list[int] | None:
    if not data or len(data) < 32 * n:
        return None
    return [int.from_bytes(data[32 * i : 32 * (i + 1)], "big") for i in range(n)]


def _first_word(data: bytes | None) -> int | None:
    words = _words(data, 1)
    return words[0] if words else None


def _s(x: int | None) -> str | None:
    return None if x is None else str(x)


class SkyReader:
    """Reads the three R09 tables at many blocks (one Multicall3 bundle per hour)."""

    def __init__(self, settings, client, pairs: list[dict[str, Any]]):
        self.sky, self.client, self.mc = settings.sky, client, settings.rpc.multicall
        self.pairs = pairs

    def _calls(self, block: int) -> list[Call]:
        s = self.sky
        calls = [Call(s.pot, encode_call("dsr()"), ("dsr", None)), Call(s.pot, encode_call("chi()"), ("pchi", None)),
                 Call(s.pot, encode_call("rho()"), ("prho", None)),
                 Call(s.susds, encode_call("ssr()"), ("ssr", None)),
                 Call(s.susds, encode_call("chi()"), ("schi", None)),
                 Call(s.susds, encode_call("rho()"), ("srho", None))]
        for ilk in s.ilks:
            b = bytes32(ilk.ilk)
            calls.append(Call(s.vat, encode_call("ilks(bytes32)", b), ("vat", ilk.ilk)))
            calls.append(Call(s.vat, encode_call("urns(bytes32,address)", b, ilk.urn), ("urn", ilk.ilk)))
            calls.append(Call(s.auto_line, encode_call("ilks(bytes32)", b), ("auto", ilk.ilk)))
            if ilk.kind == "d3m":
                calls.append(Call(s.d3m_hub, encode_call("ilks(bytes32)", b), ("hub", ilk.ilk)))
        for i, p in enumerate(self.pairs):
            if p["first_transfer_block"] <= block:
                calls.append(Call(p["a_token"], encode_call("balanceOf(address)", p["holder"]), ("bal", i)))
        return calls

    def read(self, boundaries: list[tuple[int, int]]) -> tuple[list[dict], list[dict], list[dict]]:
        jobs = [(block, self._calls(block)) for _t, block in boundaries]
        results = run_multicalls(self.client, self.mc.address, jobs, self.mc.max_calls_per_multicall)
        sky_rows, d3m_rows, balance_rows = [], [], []
        for (t, block), res in zip(boundaries, results, strict=True):
            got: dict[tuple[str, Any], bytes | None] = {}
            failed: dict[Any, list[str]] = {}
            for item in res:
                key, who = item.key
                got[(key, who)] = item.data if item.success else None
                if not item.success:
                    failed.setdefault(who, []).append(key)
            one = {key: _first_word(got.get((key, None))) for key in ("dsr", "pchi", "prho", "ssr", "schi", "srho")}
            sky_rows.append({
                "snapshot_utc": t, "block_number": block, "dsr": _s(one["dsr"]), "pot_chi": _s(one["pchi"]),
                "pot_rho": one["prho"], "ssr": _s(one["ssr"]), "susds_chi": _s(one["schi"]),
                "susds_rho": one["srho"], "dsr_annual": annual_rate(one["dsr"]), "ssr_annual": annual_rate(one["ssr"]),
                "failed_reads": ",".join(sorted(failed.get(None, []))) or None,
            })
            for ilk in self.sky.ilks:
                vat = _words(got.get(("vat", ilk.ilk)), 5)
                if vat is not None and vat[1] == 0:
                    continue  # the ilk does not exist yet at this block
                urn = _words(got.get(("urn", ilk.ilk)), 2)
                auto = _words(got.get(("auto", ilk.ilk)), 3)
                hub = _words(got.get(("hub", ilk.ilk)), 2) if ilk.kind == "d3m" else None
                art, rate = (vat[0], vat[1]) if vat else (None, None)
                ilk_failed = list(failed.get(ilk.ilk, []))
                for key, words in (("vat", vat), ("urn", urn), ("auto", auto)):
                    if words is None and key not in ilk_failed:
                        ilk_failed.append(key)  # answered, but too short to decode
                d3m_rows.append({
                    "snapshot_utc": t, "block_number": block, "ilk": ilk.ilk, "kind": ilk.kind, "urn": ilk.urn,
                    "art": _s(art), "rate": _s(rate), "debt": _s(art * rate // RAY) if vat else None,
                    "line": _s(vat[3] // RAY) if vat else None,
                    "urn_ink": _s(urn[0]) if urn else None, "urn_art": _s(urn[1]) if urn else None,
                    "autoline_line": _s(auto[0] // RAY) if auto else None,
                    "autoline_gap": _s(auto[1] // RAY) if auto else None,
                    "autoline_ttl": auto[2] if auto else None,
                    "hub_pool": ("0x" + f"{hub[0]:064x}"[-40:]) if hub else None,
                    "hub_plan": ("0x" + f"{hub[1]:064x}"[-40:]) if hub else None,
                    "failed_reads": ",".join(sorted(ilk_failed)) or None,
                })
            for i, p in enumerate(self.pairs):
                if p["first_transfer_block"] > block:
                    continue
                data = got.get(("bal", i))
                balance_rows.append({
                    "snapshot_utc": t, "block_number": block, "holder": p["holder"],
                    "holder_label": p["holder_label"], "market": p["market"], "reserve": p["reserve"],
                    "symbol": p["symbol"], "a_token": p["a_token"],
                    "balance": _s(_first_word(data)), "first_transfer_block": p["first_transfer_block"],
                    "failed": data is None or len(data) < 32,
                })
        return sky_rows, d3m_rows, balance_rows


def _table(rows: list[dict], schema: pa.Schema) -> pa.Table:
    return pa.table({f.name: pa.array([r.get(f.name) for r in rows], f.type) for f in schema}, schema=schema)


def sky_config_key(settings) -> str:
    s = settings.sky
    parts = [s.pot, s.susds, s.vat, s.auto_line, s.d3m_hub]
    parts += [f"{i.ilk}:{i.kind}:{i.urn}" for i in s.ilks]
    parts += [f"{label}:{a}" for label, a in sorted(s.holders.items())]
    return sha256_text(",".join(parts))


# Reads every hour must have; a failure means the request failed, so the hour is read again.
REREADS = 3


def _failed_hours(sky_rows, d3m_rows, balance_rows) -> set[int]:
    bad = {int(r["snapshot_utc"]) for r in sky_rows if r["failed_reads"] and "dsr" in r["failed_reads"]}
    bad |= {int(r["snapshot_utc"]) for r in d3m_rows if r["failed_reads"]}
    bad |= {int(r["snapshot_utc"]) for r in balance_rows if r["failed"]}
    return bad


def _replace_hours(old: list[dict], new: list[dict], hours: set[int]) -> list[dict]:
    """Rows of `old` outside `hours`, plus `new`, in hour order (stable, so the order within an hour is kept)."""
    return sorted([r for r in old if int(r["snapshot_utc"]) not in hours] + new, key=lambda r: int(r["snapshot_utc"]))


def build_sky_state_month(settings, client, store, hour_index, pairs: list[dict], month: str,
                          *, force: bool = False) -> dict[str, Any]:
    start = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.state_start)))
    stop = min(to_unix(next_month_start(month)), hour_index.last_unix + 1)
    boundaries = hour_index.boundaries(start, stop)
    if not boundaries:
        return {"month": month, "status": "outside window"}
    hours = [(t, hour_index.block_before(t)) for t in boundaries]
    last_block = hours[-1][1]
    active = [p for p in pairs if p["first_transfer_block"] <= last_block]
    paths = {name: store.partition(name, month=month) for name in (R09_SKY, R09_D3M, R09_BALANCES)}
    expect = {"first_boundary": hours[0][0], "last_boundary": hours[-1][0], "n_boundaries": len(hours),
              "config_sha256": sky_config_key(settings),
              "pairs_sha256": sha256_text(",".join(f"{p['holder']}:{p['a_token']}:{p['first_transfer_block']}"
                                                   for p in active))}
    if not force and all(store.is_complete(p, expect) for p in paths.values()):
        return {"month": month, "status": "skipped (complete)"}
    reader = SkyReader(settings, client, active)
    out: list[list[dict]] = [[], [], []]
    step = max(1, settings.rpc.multicall.hours_per_batch)
    for i in range(0, len(hours), step):
        chunk = hours[i : i + step]
        tables = list(reader.read(chunk))
        for attempt in range(1, REREADS + 1):
            bad = _failed_hours(*tables)
            if not bad:
                break
            log.warning("sky state: re-reading %d hour(s) with failed reads (attempt %d of %d), first %s",
                        len(bad), attempt, REREADS, iso(min(bad)))
            fresh = reader.read([(t, b) for t, b in chunk if t in bad])
            tables = [_replace_hours(old, new, bad) for old, new in zip(tables, fresh, strict=True)]
        for acc, part in zip(out, tables, strict=True):
            acc.extend(part)
    params = {**expect, "month": month, "pairs": len(active), "rpc_host": client.host}
    # The R03 files in which each pair's first Transfer was found, besides the month's hours and the reserves.
    inputs = [store.partition(R01, month=month), store.file("registry", "reserves.parquet"),
              *sorted({p["source"] for p in active})]
    for (name, path), rows_, schema in zip(paths.items(), out, (R09_SKY_SCHEMA, R09_D3M_SCHEMA, R09_BALANCE_SCHEMA),
                                           strict=True):
        store.write(_table(rows_, schema), path, name=name.split("/")[-1], params=params, inputs=inputs)
    log.info("sky state %s: %d hours, %d vault rows, %d balance rows (%d holder-token pairs)", month,
             len(out[0]), len(out[1]), len(out[2]), len(active))
    return {"month": month, "status": "built", "hours": len(out[0]), "vault_rows": len(out[1]),
            "balance_rows": len(out[2])}


def hub_pool_mismatches(d3m_rows: list[dict]) -> list[dict]:
    """Hours at which the D3M hub's pool for an ilk is not the configured urn (a replaced pool)."""
    out = []
    for r in d3m_rows:
        if r["kind"] == "d3m" and r["hub_pool"] not in (None, ZERO_ADDRESS) and r["hub_pool"] != r["urn"]:
            out.append(r)
    return out
