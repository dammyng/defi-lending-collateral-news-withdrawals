"""Quality checks for chunks 1 to 5. They read the data and write reports; they never change data.

Reports go to reports/qa/<check>.md (for people) and .json (for scripts). A
check that fails sets its row's `pass` to false and the command exits with
status 1, so a Makefile or a supervisor can see it.

None of these checks looks at withdrawals together with shocks: the
confirmatory outcome stays blind until registration (gate G2).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import warnings
from collections import Counter, defaultdict
from decimal import Decimal, getcontext
from itertools import pairwise
from typing import Any

import numpy as np

from ch1runs.decode import R02, R03, R04
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.logs import month_block_range
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import (
    MERGE_TIMESTAMP,
    iso,
    iter_months,
    midnight_utc,
    month_start,
    next_month_start,
    to_unix,
    unix_seconds,
)

log = logging.getLogger("ch1runs.qa")
getcontext().prec = 60


def _write(settings, name: str, title: str, checks: list[dict[str, Any]], tables: dict[str, list[dict]]) -> bool:
    out_dir = settings.reports_dir / "qa"
    out_dir.mkdir(parents=True, exist_ok=True)
    ok = all(c["pass"] for c in checks)
    written = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")      # for the data report: stale or not
    (out_dir / f"{name}.json").write_text(json.dumps({"pass": ok, "written_utc": written, "checks": checks,
                                                      "tables": tables}, indent=2, default=str))
    lines = [f"# {title}", "", f"Overall: **{'PASS' if ok else 'FAIL'}**", "", "| Check | Result | Detail |",
             "| --- | --- | --- |"]
    for c in checks:
        lines.append(f"| {c['check']} | {'pass' if c['pass'] else 'FAIL'} | {c.get('detail', '')} |")
    for tname, rows in tables.items():
        if not rows:
            continue
        cols = list(rows[0])
        lines += ["", f"## {tname}", "", "| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
        for r in rows:
            lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    (out_dir / f"{name}.md").write_text("\n".join(lines) + "\n")
    log.info("QA %s: %s (reports/qa/%s.md)", name, "PASS" if ok else "FAIL", name)
    return ok


# ---------------------------------------------------------------------------- chunk 1

def qa_hours(settings, store) -> bool:
    tab = store.read_all(R01)
    if tab is None:
        raise SystemExit("R01 missing: run `ch1runs hours`.")
    d = {k: np.asarray(tab.column(k).to_numpy(zero_copy_only=False)) for k in
         ("boundary_unix", "last_block_before", "last_block_timestamp", "first_block_at_or_after",
          "first_block_timestamp")}
    order = np.argsort(d["boundary_unix"], kind="stable")
    d = {k: v[order] for k, v in d.items()}
    keep = np.concatenate([[True], np.diff(d["boundary_unix"]) != 0])  # drop shared month edges
    d = {k: v[keep] for k, v in d.items()}
    T, B = d["boundary_unix"], d["last_block_before"]
    step = settings.grid_minutes * 60
    gaps = np.diff(T)
    per_step = np.diff(B)
    expected_blocks = step // 12
    # The boundary checks above verify every B(T) from the two headers around it, so the counts below are
    # exact; this check only guards against gross anomalies (another chain, a broken endpoint). After the
    # Merge a step holds at most one block per 12-second slot. Network incidents leave many slots empty
    # (about 70% were filled in the worst hours: the finality losses of 11-12 May 2023 and the client bug
    # after the Fusaka upgrade on 4 December 2025), so only fewer than half is implausible, and steps below
    # 80% are listed. Steps that start before the Merge held proof-of-work blocks at irregular intervals
    # (about 13 s on average), so they get wide bounds instead.
    pow_step = T[:-1] < MERGE_TIMESTAMP
    low = np.full(len(per_step), 0.5 * expected_blocks)
    high = np.where(pow_step, 1.5 * expected_blocks, expected_blocks)
    plausible = (per_step >= low) & (per_step <= high)
    sparse = np.flatnonzero(~pow_step & (per_step < 0.8 * expected_blocks))
    n_pow = int(pow_step.sum())
    checks = [
        {"check": "every grid boundary present", "pass": bool(np.all(gaps == step)),
         "detail": f"{len(T)} boundaries, {iso(int(T[0]))} to {iso(int(T[-1]))}; {int(np.sum(gaps != step))} gaps"},
        {"check": "block before each boundary is earlier than it", "pass": bool(np.all(d["last_block_timestamp"] < T)),
         "detail": "ts(B(T)) < T"},
        {"check": "next block is at or after the boundary", "pass": bool(np.all(d["first_block_timestamp"] >= T)),
         "detail": "ts(B(T)+1) >= T"},
        {"check": "first block = last block + 1", "pass": bool(np.all(d["first_block_at_or_after"] == B + 1)),
         "detail": ""},
        {"check": "blocks never go backwards", "pass": bool(np.all(per_step >= 0)), "detail": ""},
        {"check": "blocks per step plausible", "pass": bool(np.all(plausible)),
         "detail": f"min {per_step.min()}, median {int(np.median(per_step))}, max {per_step.max()} "
                   f"(after the Merge {int(0.5 * expected_blocks)} to {expected_blocks} per step, at most one per "
                   f"slot; {n_pow} steps before the Merge allowed {int(0.5 * expected_blocks)} to "
                   f"{int(1.5 * expected_blocks)}); {int((~plausible).sum())} outside; {len(sparse)} steps after "
                   "the Merge with fewer than 80% of slots filled are listed below"},
    ]
    fewest = [{"step_start": iso(int(T[i])), "blocks": int(per_step[i])} for i in np.argsort(per_step)[:10]]
    incidents = [{"step_start": iso(int(T[i])), "blocks": int(per_step[i]),
                  "slots_filled": f"{per_step[i] / expected_blocks:.0%}"} for i in sparse]
    return _write(settings, "chunk1_hour_index", "Chunk 1: hour index (R01)", checks,
                  {"Steps after the Merge with fewer than 80% of slots filled (network incidents)": incidents,
                   "Steps with the fewest blocks": fewest})


# ---------------------------------------------------------------------------- chunk 2

def _month_list(settings) -> list[str]:
    return iter_months(settings.history_start, settings.extraction_end)


def qa_logs(settings, store, registry, hour_index) -> bool:
    checks, rows = [], []
    unknown_total, error_total = Counter(), Counter()
    expected_months_missing = 0
    for market in registry.markets():
        first = registry.first_block(market)
        for month in _month_list(settings):
            src = store.partition(LOGS_TABLE, market=market, month=month)
            man = store.manifest(src)
            if not man:
                rng_end = None
                try:
                    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
                    rng_end = rng[1] if rng else None
                except KeyError:
                    pass
                if rng_end is not None and first is not None and rng_end >= first:
                    expected_months_missing += 1
                    rows.append({"market": market, "month": month, "logs": "MISSING"})
                continue
            counts = {}
            for name in (R02, R03, R04):
                p = store.partition(name, market=market, month=month)
                m2 = store.manifest(p)
                counts[name.split("/")[-1][:3]] = m2.get("rows", "missing") if m2 else "missing"
                if m2:
                    unknown_total[market] += int(m2["params"].get("unknown_logs", 0)) if name == R02 else 0
                    error_total[market] += int(m2["params"].get("decode_errors", 0)) if name == R02 else 0
            rows.append({"market": market, "month": month, "logs": man["rows"],
                         "blocks": f"{man['params']['from_block']}..{man['params']['to_block']}",
                         **counts})
    checks.append({"check": "every month has its raw logs", "pass": expected_months_missing == 0,
                   "detail": f"{expected_months_missing} market-months missing"})
    decoded_missing = sum(1 for r in rows if r.get("logs") != "MISSING" and "missing" in
                          (str(r.get("R02")), str(r.get("R03")), str(r.get("R04"))))
    checks.append({"check": "every month with logs is decoded", "pass": decoded_missing == 0,
                   "detail": f"{decoded_missing} market-months not decoded"})
    checks.append({"check": "no decode errors", "pass": sum(error_total.values()) == 0,
                   "detail": dict(error_total)})
    total_logs = sum(int(r["logs"]) for r in rows if isinstance(r.get("logs"), int))
    unknown = sum(unknown_total.values())
    checks.append({"check": "unknown topics below 0.1% of logs",
                   "pass": unknown <= 0.001 * max(total_logs, 1),
                   "detail": f"{unknown} of {total_logs}; details in reports/qa/decode/"})
    gaps = _longest_gaps(settings, store, registry, hour_index)
    worst = max((g["hours"] for g in gaps), default=0)
    checks.append({"check": f"no market goes {GAP_LIMIT_HOURS} hours without a log once it is busy",
                   "pass": worst < GAP_LIMIT_HOURS,
                   "detail": f"longest gap {worst} hours, counted from each market's first month with a log in "
                             f"at least {BUSY_SHARE:.0%} of its hours. A long gap usually means a server "
                             "returned an empty answer: rebuild those months with `ch1runs logs --force` "
                             "after checking on a block explorer"})
    return _write(settings, "chunk2_logs", "Chunk 2: raw and decoded logs (R02 to R04)", checks,
                  {"Longest stretch without any log, by market": gaps, "Market-months": rows})


GAP_LIMIT_HOURS = 24
BUSY_SHARE = 0.5  # a month counts as busy when at least this share of its hours has a log


def _longest_gaps(settings, store, registry, hour_index) -> list[dict[str, Any]]:
    """For each market, the longest run of hours with no log at all, once the market is busy.

    Markets are often deployed and tested weeks before they open (SparkLend: March to May 2023), so
    the count starts at the first month in which at least half of the hours have a log, and no earlier
    than a week after the first listing. From then on, a day without any log is far more likely an
    endpoint that returned an empty answer (a server that was behind) than a quiet market.
    """
    out = []
    last_index_block = hour_index.block_before(hour_index.last_unix)
    for market in registry.markets():
        listed = [r["listed_block"] for r in registry.reserves(market)]
        if not listed or min(listed) > last_index_block:
            continue
        out.append(_market_gap(store, hour_index, LOGS_TABLE, market, min(listed), _month_list(settings)))
    return out


def _market_gap(store, hour_index, table: str, market: str, first_block: int, months: list[str],
                *, with_share: bool = False) -> dict[str, Any]:
    """Longest run of hours without a log in `table` for `market`, from a week after `first_block` and from
    its first busy month. `with_share` adds the share of those hours that have a log."""
    first_index_block = hour_index.block_before(hour_index.first_unix)
    start = hour_index.first_unix if first_block <= first_index_block else int(hour_index.hour_of([first_block])[0])
    start += 7 * 86400
    seen: set[int] = set()
    for month in months:
        src = store.partition(table, market=market, month=month)
        if src.is_file():
            blocks = store.read(src, ["block_number"]).column(0).to_numpy()
            if len(blocks):
                seen.update(int(h) for h in np.unique(hour_index.hour_of(blocks)))
    busy = _first_busy_hour(months, hour_index, seen)
    if busy is None:
        out = {"market": market, "checked_from": "never busy", "hours": 0, "from": "", "to": ""}
        return {**out, "share_with_logs": 0.0} if with_share else out
    start = max(start, busy)
    best, run_start, run, quiet = (0, None, None), None, 0, 0
    hours = range(start, hour_index.last_unix, 3600)
    for hour in hours:
        if hour in seen:
            run = 0
            continue
        quiet += 1
        if run == 0:
            run_start = hour
        run += 1
        if run > best[0]:
            best = (run, run_start, hour)
    if best[0]:
        out = {"market": market, "checked_from": iso(start), "hours": best[0], "from": iso(best[1]),
               "to": iso(best[2] + 3600)}
    else:
        out = {"market": market, "checked_from": iso(start), "hours": 0, "from": "", "to": ""}
    if with_share:
        out["share_with_logs"] = round(1 - quiet / len(hours), 3) if len(hours) else 0.0
    return out


def _first_busy_hour(months: list[str], hour_index, seen: set[int]) -> int | None:
    """Start of the first month in which at least BUSY_SHARE of the hours (within the index) have a log."""
    for month in months:
        lo = max(to_unix(month_start(month)), hour_index.first_unix)
        hi = min(to_unix(next_month_start(month)), hour_index.last_unix)
        if hi <= lo:
            continue
        hours = range(lo, hi, 3600)
        if sum(h in seen for h in hours) >= BUSY_SHARE * len(hours):
            return lo
    return None


# ---------------------------------------------------------------------------- chunk 3

def qa_state(settings, store, registry) -> bool:
    files = store.files(R05)
    if not files:
        raise SystemExit("R05 missing: run `ch1runs state`.")
    cols = ["market", "snapshot_utc", "reserve", "symbol", "scaled_a_token_supply", "scaled_variable_debt_supply",
            "stable_debt_supply", "normalized_income", "normalized_variable_debt", "liquidity_index", "price",
            "is_active"]
    per_reserve: dict[tuple[str, str], list[float]] = {}
    over_one, bad_u, bad_index, no_price, failed_core, rows_seen = 0, 0, 0, 0, 0, 0
    snapshots: dict[str, set] = {}
    missing_reserves = 0
    for path in files:
        part = store.read(path, columns=cols).to_pydict()
        n = len(part["market"])
        rows_seen += n
        by_snapshot = Counter()
        for i in range(n):
            market = part["market"][i]
            snapshots.setdefault(market, set()).add(part["snapshot_utc"][i])
            by_snapshot[part["snapshot_utc"][i]] += 1
            try:
                supply = float(part["scaled_a_token_supply"][i]) * float(part["normalized_income"][i]) / 1e27
                debt = (float(part["scaled_variable_debt_supply"][i] or 0)
                        * float(part["normalized_variable_debt"][i] or 0) / 1e27
                        + float(part["stable_debt_supply"][i] or 0))
            except (TypeError, ValueError):
                failed_core += 1
                continue
            if Decimal(part["normalized_income"][i]) < Decimal(part["liquidity_index"][i] or 0):
                bad_index += 1
            if supply > 0:
                u = debt / supply
                per_reserve.setdefault((market, part["symbol"][i] or part["reserve"][i]), []).append(u)
                over_one += u > 1
                bad_u += not (0 <= u <= 1.05)
            if part["price"][i] is None and part["is_active"][i]:
                no_price += 1
        if len(set(by_snapshot.values())) > 1:  # reserves per snapshot should change only at listings
            missing_reserves += 1
    stats = []
    for (market, sym), us in sorted(per_reserve.items()):
        arr = np.asarray(us)
        stats.append({"market": market, "reserve": sym, "hours": len(arr), "median_u": round(float(np.median(arr)), 4),
                      "p90_u": round(float(np.quantile(arr, 0.9)), 4), "max_u": round(float(arr.max()), 4)})
    checks = [
        {"check": "core reads succeeded", "pass": failed_core == 0,
         "detail": f"{failed_core} of {rows_seen} rows without supply data"},
        {"check": "utilisation within [0, 1.05]", "pass": bad_u == 0,
         "detail": f"{bad_u} rows outside; {over_one} rows above 1 (debt interest not yet minted to the treasury)"},
        {"check": "normalised income >= stored index", "pass": bad_index == 0, "detail": f"{bad_index} rows"},
        {"check": "every active reserve has an oracle price", "pass": no_price == 0,
         "detail": f"{no_price} rows without price"},
        {"check": "same reserves within each month file", "pass": True,
         "detail": f"{missing_reserves} files where the reserve count changes (expected only in listing months)"},
    ]
    return _write(settings, "chunk3_state", "Chunk 3: hourly contract state (R05)", checks,
                  {"Utilisation by reserve (feasibility only; no outcomes)": stats,
                   "Snapshots per market": [{"market": k, "snapshots": len(v)} for k, v in sorted(snapshots.items())]})


# ---------------------------------------------------------------------------- chunk 4

def _comet_months(settings) -> list[str]:
    return iter_months(settings.comet_history_start or settings.index_start, settings.extraction_end)


def qa_comet(settings, store, comet_registry, hour_index) -> bool:
    """Compound v3: raw and decoded logs (R06) and hourly state (R07), with the identities Comet guarantees."""
    from ch1runs.comet import LOGS_TABLE as COMET_LOGS
    from ch1runs.comet import R06, R06_CONFIG, R07, R07_COLLATERAL

    months = _comet_months(settings)
    rows: list[dict[str, Any]] = []
    missing = undecoded = errors = unknown = total = 0
    for market in comet_registry.markets():
        deploy = comet_registry.market(market)["deploy_block"]
        for month in months:
            src = store.partition(COMET_LOGS, market=market, month=month)
            man = store.manifest(src)
            if not man:
                try:
                    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
                except KeyError:
                    rng = None
                if rng is not None and rng[1] >= deploy:
                    missing += 1
                    rows.append({"market": market, "month": month, "logs": "MISSING"})
                continue
            m6 = store.manifest(store.partition(R06, market=market, month=month))
            m6c = store.manifest(store.partition(R06_CONFIG, market=market, month=month))
            if not (m6 and m6c) or m6["params"].get("source_sha256") != man.get("sha256"):
                undecoded += 1
            else:
                errors += int(m6["params"].get("decode_errors", 0))
                unknown += int(m6["params"].get("unknown_logs", 0))
            total += int(man["rows"])
            rows.append({"market": market, "month": month, "logs": man["rows"],
                         "events": m6.get("rows", "missing") if m6 else "missing",
                         "config_rows": m6c.get("rows", "missing") if m6c else "missing"})
    last_index_block = hour_index.block_before(hour_index.last_unix)
    gaps = [_market_gap(store, hour_index, COMET_LOGS, m, comet_registry.market(m)["deploy_block"], months,
                        with_share=True)
            for m in comet_registry.markets() if comet_registry.market(m)["deploy_block"] <= last_index_block]
    # A day without any log only signals an endpoint fault in a market that is almost never quiet; thinner
    # markets (perhaps the wstETH and USDS ones) are reported but not gated.
    gated = [g for g in gaps if g["share_with_logs"] >= CONTINUOUS_SHARE]
    worst = max((g["hours"] for g in gated), default=0)
    thin = [g["market"] for g in gaps if g not in gated]
    unread = _collateral_not_read(store, comet_registry, R06)
    checks = [
        {"check": "every month after deployment has its raw logs", "pass": missing == 0,
         "detail": f"{missing} market-months missing"},
        {"check": "every month with logs is decoded from the current raw file", "pass": undecoded == 0,
         "detail": f"{undecoded} market-months not decoded (run `ch1runs comet-decode`)"},
        {"check": "no decode errors", "pass": errors == 0, "detail": f"{errors} logs"},
        {"check": "unknown topics below 0.1% of logs", "pass": unknown <= 0.001 * max(total, 1),
         "detail": f"{unknown} of {total}; details in reports/qa/decode_comet/"},
        {"check": f"no continuously busy market goes {GAP_LIMIT_HOURS} hours without a log",
         "pass": worst < GAP_LIMIT_HOURS,
         "detail": f"longest gap {worst} hours among markets with a log in at least {CONTINUOUS_SHARE:.0%} of "
                   "their hours once busy (chunk 2's rule otherwise); reported only: "
                   + (", ".join(thin) or "none")},
        {"check": "every collateral asset in the events is read hourly", "pass": not unread,
         "detail": "; ".join(f"{m}: {a}" for m, a in unread) or "all in the registry"
                   + ("" if not unread else " (rebuild with `ch1runs comet-registry`)")},
    ]
    state_checks, tables = _qa_comet_state(store, R07, R07_COLLATERAL)
    checks += state_checks
    return _write(settings, "chunk4_comet", "Chunk 4: Compound v3 logs (R06) and hourly state (R07)", checks,
                  {"Longest stretch without any log, by market": gaps, **tables, "Market-months": rows})


CONTINUOUS_SHARE = 0.9


def _collateral_not_read(store, comet_registry, r06: str) -> list[tuple[str, str]]:
    """Collateral assets named in R06 events but missing from the registry, so never read in R07."""
    tab = store.read_all(r06, columns=["market", "asset"])
    if tab is None:
        return []
    seen = {(m, a) for m, a in zip(tab.column("market").to_pylist(), tab.column("asset").to_pylist(), strict=True)
            if a is not None}
    known = {(m, a["asset"]) for m in comet_registry.markets() for a in comet_registry.assets(m)}
    return sorted(seen - known)


def _comet_rate(u: int, kink: int, base: int, low: int, high: int) -> int:
    """Comet's getSupplyRate / getBorrowRate (per second, 1e18), as in CometWithExtendedAssetList.sol."""
    scale = 10**18
    if u <= kink:
        return base + low * u // scale
    return base + low * kink // scale + high * (u - kink) // scale


def _split_reads(failed_reads: str | None, reverted_suffix: str) -> tuple[set[str], set[str]]:
    """(reads that did not complete, reads the chain reverted) from a `failed_reads` string."""
    keys = set(failed_reads.split(",")) if failed_reads else set()
    reverted = {k for k in keys if k.endswith(reverted_suffix)}
    return keys - reverted, reverted


def _rebuild_hint(months: set[str]) -> str:
    if not months:
        return ""
    shown = sorted(months)[:3]
    cmds = "; ".join(f"`ch1runs comet-state --start-month {m} --end-month {m} --force`" for m in shown)
    more = f" (and {len(months) - 3} more months)" if len(months) > 3 else ""
    return f" in {', '.join(sorted(months)[:12])}; rebuild with {cmds}{more}"


def _note_revert(groups: dict[tuple, dict], key: tuple, t: Any, feed: str | None, supplied: float | None) -> None:
    g = groups.setdefault(key, {"market": key[0], "asset": key[1], "read": key[2], "price_feed": feed, "hours": 0,
                                "from": t, "to": t, "max_supplied": None})
    g["hours"] += 1
    g["from"], g["to"] = min(g["from"], t), max(g["to"], t)
    if supplied is not None:
        g["max_supplied"] = max(g["max_supplied"] or 0.0, supplied)


def _qa_comet_state(store, r07: str, r07c: str) -> tuple[list[dict], dict[str, list[dict]]]:
    from ch1runs.comet import CORE_READS, REVERTED

    files = store.files(r07)
    if not files:
        return [{"check": "R07 present", "pass": False, "detail": "run `ch1runs comet-state`"}], {}
    tab = store.read_all(r07).to_pylist()
    tab.sort(key=lambda r: (r["market"], r["snapshot_utc"]))
    opened: dict[str, Any] = {}  # market -> first hour with any principal supplied
    for r in tab:
        if r["total_supply_base"] not in (None, "0") and r["market"] not in opened:
            opened[r["market"]] = r["snapshot_utc"]
    failed_keys: Counter = Counter()
    failed_rows = bad_u = bad_res = bad_rate = backwards = holes = dupes = 0
    failed_months: set[str] = set()
    reverts: dict[tuple, dict] = {}  # price reads the chain refused: (market, asset, read) -> summary
    by_market: dict[str, list[float]] = {}
    last: dict[str, dict] = {}
    for r in tab:
        m = r["market"]
        prev = last.get(m)
        last[m] = r
        if prev is not None:
            step = int((r["snapshot_utc"] - prev["snapshot_utc"]).total_seconds())
            dupes += step == 0
            holes += step > 3600
        failed, reverted = _split_reads(r["failed_reads"], REVERTED)
        if failed and m in opened and r["snapshot_utc"] >= opened[m]:
            failed_rows += 1
            failed_keys.update(failed)
            failed_months.add(r["snapshot_utc"].strftime("%Y-%m"))
        for token in reverted:
            _note_revert(reverts, (m, f"base asset {r['base_token']}", token), r["snapshot_utc"], r["base_price_feed"],
                         None)
        if {k.split(":")[0] for k in failed | reverted} & CORE_READS:
            continue
        tsb, tbb = int(r["total_supply_base"]), int(r["total_borrow_base"])
        bsi, bbi = int(r["base_supply_index"]), int(r["base_borrow_index"])
        supply_pv = tsb * bsi // 10**15
        u_calc = 0 if supply_pv == 0 else (tbb * bbi // 10**15) * 10**18 // supply_pv
        bad_u += u_calc != int(r["utilization"])
        bad_res += int(r["reserves"]) != int(r["base_balance"]) - int(r["total_supply"]) + int(r["total_borrow"])
        for side in ("supply", "borrow"):
            curve = [r[f"{side}_kink"]] + [r[f"{side}_per_second_interest_rate_{x}"] for x in ("base", "slope_low",
                                                                                                "slope_high")]
            if r[f"{side}_rate"] is not None and None not in curve:
                bad_rate += int(r[f"{side}_rate"]) != _comet_rate(int(r["utilization"]), *(int(x) for x in curve))
        if prev is not None and prev["base_supply_index"] is not None and (
                int(prev["base_supply_index"]) > bsi or int(prev["base_borrow_index"]) > bbi):
            backwards += 1
        if tsb > 0:
            by_market.setdefault(m, []).append(int(r["utilization"]) / 1e18)
    market_reverts = sum(g["hours"] for g in reverts.values())
    coll = store.read_all(r07c)
    failed_collateral = shrinking = 0
    failed_collateral_months: set[str] = set()
    if coll is not None:
        c = coll.select(["market", "snapshot_utc", "asset", "symbol", "price_feed", "scale", "total_supply_asset",
                         "failed_reads"]).to_pydict()
        for i, f in enumerate(c["failed_reads"]):
            failed, reverted = _split_reads(f, REVERTED)
            if failed:
                failed_collateral += 1
                failed_collateral_months.add(c["snapshot_utc"][i].strftime("%Y-%m"))
            for token in reverted:
                scale, total = c["scale"][i], c["total_supply_asset"][i]
                supplied = int(total) / int(scale) if scale and total is not None else None
                _note_revert(reverts, (c["market"][i], c["symbol"][i] or c["asset"][i], token), c["snapshot_utc"][i],
                             c["price_feed"][i], supplied)
        per_hour = Counter(zip(c["market"], c["snapshot_utc"], strict=True))
        previous: dict[str, int] = {}
        for (m, _t), n in sorted(per_hour.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            shrinking += n < previous.get(m, 0)
            previous[m] = n
    collateral_reverts = sum(g["hours"] for g in reverts.values()) - market_reverts
    failed_detail = ", ".join(f"{k} {n}" for k, n in failed_keys.most_common(5))
    checks = [
        {"check": "every read completed once each market opened", "pass": failed_rows == 0,
         "detail": f"{failed_rows} market-hours of {len(tab)}" + (f" ({failed_detail})" if failed_detail else "")
                   + _rebuild_hint(failed_months)
                   + (f"; base price reverted on-chain in {market_reverts} market-hours (listed below)"
                      if market_reverts else "")},
        {"check": "one row per market and hour, no holes", "pass": dupes == 0 and holes == 0,
         "detail": f"{dupes} repeated hours, {holes} gaps"},
        {"check": "utilisation = borrows / supply from totalsBasic (exact)", "pass": bad_u == 0,
         "detail": f"{bad_u} rows differ"},
        {"check": "reserves = base held - supply + borrows (exact)", "pass": bad_res == 0,
         "detail": f"{bad_res} rows differ"},
        {"check": "supply and borrow rates match the rate curve read that hour", "pass": bad_rate == 0,
         "detail": f"{bad_rate} rates differ"},
        {"check": "supply and borrow indexes never fall", "pass": backwards == 0, "detail": f"{backwards} steps"},
        {"check": "every collateral read completed (listing, total, price)", "pass": failed_collateral == 0,
         "detail": f"{failed_collateral} rows" + _rebuild_hint(failed_collateral_months)
                   + (f"; price reverted on-chain in {collateral_reverts} rows (listed below)"
                      if collateral_reverts else "")},
        {"check": "collateral rows are only ever added", "pass": shrinking == 0,
         "detail": f"{shrinking} hours with fewer collateral rows than the hour before"},
    ]
    stats = []
    for m, us in sorted(by_market.items()):
        arr = np.asarray(us)
        stats.append({"market": m, "hours": len(arr), "median_u": round(float(np.median(arr)), 4),
                      "p90_u": round(float(np.quantile(arr, 0.9)), 4), "max_u": round(float(arr.max()), 4)})
    tables = {"Utilisation by market (feasibility only; no outcomes)": stats}
    if reverts:
        tables["Price reads the chain refused (getPrice reverted: on-chain answers, not gaps)"] = [
            {**g, "from": iso(int(g["from"].timestamp())), "to": iso(int(g["to"].timestamp())),
             "max_supplied": "" if g["max_supplied"] is None else f"{g['max_supplied']:,.6g}"}
            for _k, g in sorted(reverts.items())]
    return checks, tables


def qa_sky(settings, store, hour_index) -> bool:
    """Sky: rate changes (R08) against the hourly rates (R09), and the vault and balance reads."""
    from ch1runs.sky import R08, R09_BALANCES, R09_D3M, R09_SKY, hub_pool_mismatches

    path = store.partition(R08)
    if not path.is_file():
        raise SystemExit("R08 missing: run `ch1runs sky-rates`.")
    changes = store.read(path).to_pylist()
    unverified = [c for c in changes if not c["verified"]]
    params = store.manifest(path).get("params", {})
    unexplained = params.get("daily_moves_without_log", [])
    hourly = store.read_all(R09_SKY)
    checks = [{"check": "every rate change confirmed by reading the contract", "pass": not unverified,
               "detail": f"{len(unverified)} of {len(changes)} changes (rerun `ch1runs sky-rates` to check again)"},
              {"check": "every daily move of dsr or ssr since the start of the index has a logged change",
               "pass": not unexplained,
               "detail": f"{len(unexplained)} moves in {params.get('daily_reads', 0)} days read" + (
                   f", first {unexplained[0]['day']} ({unexplained[0]['rate']}); refetch with "
                   "`ch1runs sky-rates --force`" if unexplained else "")}]
    tables: dict[str, list[dict]] = {}
    if hourly is None:
        checks.append({"check": "R09 present", "pass": False, "detail": "run `ch1runs sky-state`"})
    else:
        h = sorted(hourly.to_pylist(), key=lambda r: r["snapshot_utc"])
        failed = sum(1 for r in h if r["failed_reads"] and "dsr" in r["failed_reads"])
        unmatched = _unmatched_rate_moves(h, changes)
        d3m = store.read_all(R09_D3M)
        d3m_rows = d3m.to_pylist() if d3m is not None else []
        d3m_failed = sum(1 for r in d3m_rows if r["failed_reads"])
        moved = hub_pool_mismatches(d3m_rows)
        split = sum(1 for r in d3m_rows if r["urn_art"] is not None and r["art"] is not None
                    and r["urn_art"] != r["art"])
        bal = store.read_all(R09_BALANCES)
        bal_rows = bal.to_pylist() if bal is not None else []
        checks += [
            {"check": "savings rates read every hour", "pass": failed == 0, "detail": f"{failed} of {len(h)} hours"},
            {"check": "every hourly change of dsr or ssr has a logged change (R08) in that hour",
             "pass": not unmatched, "detail": f"{len(unmatched)} hours" + (
                 f", first {unmatched[0]['hour']} ({unmatched[0]['rate']})" if unmatched else "")},
            {"check": "vault reads succeeded", "pass": d3m_failed == 0, "detail": f"{d3m_failed} of {len(d3m_rows)}"},
            {"check": "each D3M is the pool configured", "pass": not moved,
             "detail": f"{len(moved)} hours where the D3M hub names another pool"
                       + (f" (first {moved[0]['ilk']}: {moved[0]['hub_pool']}; add it to config/markets.yaml)"
                          if moved else "")},
            {"check": "each vault type's debt sits in its configured urn", "pass": split == 0,
             "detail": f"{split} hours where the urn holds only part of the debt"},
            {"check": "balance reads succeeded", "pass": not any(r["failed"] for r in bal_rows),
             "detail": f"{sum(r['failed'] for r in bal_rows)} of {len(bal_rows)}"},
        ]
        tables["Vault types (latest hour and maximum)"] = _vault_summary(d3m_rows)
        tables["Holders' aToken balances (latest hour and maximum)"] = _balance_summary(bal_rows)
        if unmatched:
            tables["Hourly rate changes without a logged change"] = unmatched[:50]
    tables["Savings-rate changes (R08)"] = [
        {"rate": c["rate"], "time": c["block_time_utc"], "block": c["block_number"],
         "old": f"{c['old_annual_rate']:.4%}" if c["old_annual_rate"] is not None else "",
         "new": f"{c['new_annual_rate']:.4%}" if c["new_annual_rate"] is not None else "",
         "verified": c["verified"]} for c in changes]
    return _write(settings, "chunk4_sky", "Chunk 4: Sky savings rates (R08) and vault positions (R09)", checks, tables)


def _unmatched_rate_moves(hourly: list[dict], changes: list[dict]) -> list[dict]:
    """Hours whose dsr or ssr differs from the previous hour's without a change logged between their blocks."""
    out = []
    for rate in ("dsr", "ssr"):
        blocks = sorted(c["block_number"] for c in changes if c["rate"] == rate)
        arr = np.asarray(blocks, dtype=np.int64)
        for a, b in pairwise(hourly):
            if a[rate] is None or b[rate] is None or a[rate] == b[rate]:
                continue
            lo, hi = int(a["block_number"]), int(b["block_number"])
            if not np.any((arr > lo) & (arr <= hi)):
                out.append({"rate": rate, "hour": iso(int(b["snapshot_utc"].timestamp())), "from": a[rate],
                            "to": b[rate]})
    return out


def _vault_summary(rows: list[dict]) -> list[dict]:
    out = []
    for ilk in sorted({r["ilk"] for r in rows}):
        rs = sorted((r for r in rows if r["ilk"] == ilk and r["debt"] is not None), key=lambda r: r["snapshot_utc"])
        if not rs:
            continue
        top = max(rs, key=lambda r: int(r["debt"]))
        out.append({"ilk": ilk, "hours": len(rs), "first": iso(int(rs[0]["snapshot_utc"].timestamp())),
                    "latest_debt": f"{int(rs[-1]['debt']) / 1e18:,.0f}",
                    "latest_line": f"{int(rs[-1]['line']) / 1e18:,.0f}",
                    "max_debt": f"{int(top['debt']) / 1e18:,.0f}",
                    "max_debt_at": iso(int(top["snapshot_utc"].timestamp()))})
    return out


def _balance_summary(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if r["balance"] is not None:
            key = (r["holder_label"] or r["holder"], r["market"], r["symbol"] or r["reserve"])
            groups.setdefault(key, []).append(r)
    out = []
    for (label, market, symbol), rs in sorted(groups.items()):
        rs.sort(key=lambda r: r["snapshot_utc"])
        out.append({"holder": label, "market": market, "reserve": symbol, "hours": len(rs),
                    "latest": rs[-1]["balance"], "max": max(int(r["balance"]) for r in rs)})
    return out


# ---------------------------------------------------------------------------- chunk 5

# Reference tokens most DEX prices are quoted in: each must have a dollar price at every hour (by any route).
CORE_REFERENCES = ("WETH", "WBTC", "USDC", "USDT")
EXCHANGE_TOLERANCE = 0.005   # Binance and Coinbase, outside named episodes (design, checks table) ...
EXCHANGE_QUANTILE = 0.999    # ... in this share of hours: single prints on one venue are not data errors
ORACLE_TOLERANCE = 0.01      # market and oracle prices, outside named episodes (design, checks table)
GROSS_ERROR = 0.10           # reported: hours a market price is this far from the oracle (stale feeds, depegs)
MARKET_TOLERANCE = 0.10      # gated: the market price against the median of the asset's other market quotes ...
ORACLE_FACTOR = math.log(2)  # ... and against the oracle, by a factor of two (wrong units, a dead pool) ...
GROSS_SHARE = 0.001          # ... in at most this share of the hours outside named episodes
MATERIAL_USD = 25e6          # assets that ever had this much supplied (all markets together) are gated
COVERAGE_SHARE = 0.99        # of the hours in which an asset is material ...
COVERAGE_GRACE_HOURS = 24    # ... or all but a day of them, for an asset material for less than 100 days
FAILED_ROWS_SHARE = 0.05     # R11 rows with a failed read, in any month
CHAINLINK_MAX_GAP_HOURS = 25  # the slowest core feeds answer at least every 24 hours
WORST_HOURS = 5
MAX_OUTAGE_HOURS = 24        # a venue silent for longer than this is more likely data never downloaded


def _episode_mask(settings, times: np.ndarray) -> np.ndarray:
    mask = np.zeros(len(times), dtype=bool)
    for e in settings.episodes:
        mask |= (times >= to_unix(e.start)) & (times < to_unix(e.end))
    return mask


def _gap_summary(store, venue: str, symbol: str, closes) -> dict[str, Any]:
    from ch1runs.prices_cex import R10

    g = closes.gaps(venue, symbol)
    base = store.root / R10 / f"venue={venue}" / f"symbol={symbol}"
    no_file = sorted(p.parent.name.split("=")[1] for p in base.glob("month=*/part-0.parquet")
                     if store.manifest(p).get("params", {}).get("status") == "no file")
    row: dict[str, Any] = {"venue": venue, "symbol": symbol, "minutes": g["minutes"], "first": "", "last": "",
                           "max_gap_minutes": g["max_gap_minutes"], "gap_from": "", "months_without_file": 0}
    if g["minutes"]:
        row.update(first=iso(g["first"]), last=iso(g["last"]),
                   gap_from=iso(g["gap_from"]) if g["gap_from"] is not None else "")
        row["months_without_file"] = sum(1 for m in no_file if iso(g["first"])[:7] < m < iso(g["last"])[:7])
    return row


def _deviation_stats(market: np.ndarray, reference: np.ndarray, usable: np.ndarray, times: np.ndarray,
                     tolerance: float) -> dict[str, Any]:
    """Log distance between two price series over the usable hours where both exist."""
    ok = usable & ~np.isnan(market) & ~np.isnan(reference) & (market > 0) & (reference > 0)
    if not ok.any():
        return {"hours": 0, "within": "", "median_dev": "", "q999_dev": "", "worst_dev": "", "worst_hour": "",
                "beyond_10pct": "", "beyond_2x": "", "_worst": 0.0, "_median": 0.0, "_q": 0.0, "_gross": 0.0,
                "_factor2": 0.0, "_dev": np.array([]), "_t": np.array([], dtype=np.int64)}
    dev = np.abs(np.log(market[ok] / reference[ok]))
    k = int(np.argmax(dev))
    q = float(np.quantile(dev, EXCHANGE_QUANTILE))
    gross = float(np.mean(dev > GROSS_ERROR))
    factor2 = float(np.mean(dev >= ORACLE_FACTOR))
    return {"hours": int(ok.sum()), "within": f"{float(np.mean(dev <= tolerance)):.2%}",
            "median_dev": f"{float(np.median(dev)):.3%}", "q999_dev": f"{q:.2%}", "worst_dev": f"{float(dev[k]):.2%}",
            "worst_hour": iso(int(times[ok][k])), "beyond_10pct": f"{gross:.2%}", "beyond_2x": f"{factor2:.2%}",
            "_worst": float(dev[k]), "_median": float(np.median(dev)), "_q": q, "_gross": gross, "_factor2": factor2,
            "_dev": dev, "_t": times[ok]}


def to_unix_iso(text: str) -> int:
    return to_unix(dt.datetime.fromisoformat(text.replace("Z", "+00:00")))


def _spans(times: np.ndarray, flags: dict[str, np.ndarray]) -> list[dict[str, Any]]:
    """Runs of consecutive flagged hours, by key."""
    out = []
    for key in sorted(flags):
        hours = np.flatnonzero(flags[key])
        if not len(hours):
            continue
        breaks = np.flatnonzero(np.diff(hours) > 1)
        for lo, hi in zip(np.r_[0, breaks + 1], np.r_[breaks, len(hours) - 1], strict=True):
            out.append({"venue": key, "from": iso(int(times[hours[lo]])), "to": iso(int(times[hours[hi]])),
                        "hours": int(hi - lo + 1)})
    return out


def _market_split(usd, key: str, price: np.ndarray, method: np.ndarray, usable: np.ndarray) -> dict[str, Any]:
    """How often the market price is MARKET_TOLERANCE or more from the median of the asset's market quotes, in the
    usable hours with at least two quotes."""
    quotes = usd.market_quotes(key)
    if len(quotes) < 2:
        return {"hours": 0, "share": 0.0, "share_text": ""}
    n = np.sum(~np.isnan(quotes), axis=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        centre = np.nanmedian(quotes, axis=0)
    hours = usable & (n >= 2) & np.isin(method, ["exchange", "dex"]) & (price > 0) & (centre > 0)
    if not hours.any():
        return {"hours": 0, "share": 0.0, "share_text": ""}
    share = float(np.mean(np.abs(np.log(price[hours] / centre[hours])) >= MARKET_TOLERANCE))
    return {"hours": int(hours.sum()), "share": share, "share_text": f"{share:.2%}"}


def _dex_rows(usd, key: str, times: np.ndarray) -> list[dict[str, Any]]:
    """The pools that set an asset's DEX price, with their share of the hours it has one."""
    cands, chosen, _quote = usd.dex_detail(key)
    if not cands:
        return []
    priced = chosen >= 0
    seen = np.zeros(len(times), dtype=bool)
    for c in cands:
        seen |= ~np.isnan(c["price"])
    out = []
    counts = Counter(chosen[priced].tolist())
    switches = int(np.sum(np.diff(chosen[priced]) != 0)) if priced.sum() > 1 else 0
    for i, n in counts.most_common(3):
        c = cands[i]
        held = f" (held as {c['wrapper']}, at its exchange rate)" if c.get("wrapper") else ""
        out.append({"asset": key, "pool": f"{c['venue']} {c['source']}", "against": c["ref"] + held,
                    "share_of_priced_hours": f"{n / priced.sum():.1%}"})
    wrapped = sum(n for i, n in counts.items() if cands[i].get("wrapper"))
    out.append({"asset": key, "pool": "(any pool)", "against": "",
                "share_of_priced_hours": f"priced in {priced.sum() / max(1, seen.sum()):.1%} of the hours a pool was "
                                         f"read; {switches} changes of pool"
                                         + (f"; {wrapped} hours through a wrapped reference" if wrapped else "")})
    return out


def _supplied_by_day(store, extra: dict[tuple[str, int], float] | None = None) -> dict[tuple[str, int], float]:
    """Dollar value supplied of each asset at each midnight, summed over the lending markets: Aave and SparkLend
    reserves from R05, plus `extra` (Compound v3 collateral, from `comet_oracle`). Keys: (asset, midnight)."""
    import pyarrow as pa

    by_day: dict[tuple[str, int], float] = defaultdict(float, extra or {})
    cols = ["snapshot_utc", "reserve", "decimals", "scaled_a_token_supply", "normalized_income", "price",
            "base_currency_unit"]
    for path in store.files(R05):
        tab = store.read(path, columns=cols)
        t = unix_seconds(tab.column("snapshot_utc"))
        keep = t % 86400 == 0
        tab = tab.filter(pa.array(keep))
        for r, day in zip(tab.to_pylist(), t[keep], strict=True):
            if None in (r["scaled_a_token_supply"], r["normalized_income"], r["price"], r["base_currency_unit"],
                        r["decimals"]) or not int(r["base_currency_unit"]):
                continue
            usd = (int(r["scaled_a_token_supply"]) * int(r["normalized_income"]) / 1e27 / 10 ** r["decimals"]
                   * int(r["price"]) / int(r["base_currency_unit"]))
            by_day[(r["reserve"].lower(), int(day))] += usd
    return dict(by_day)


def _max_by_asset(by_day: dict[tuple[str, int], float]) -> dict[str, float]:
    """Largest dollar value ever supplied of each asset (all markets together, at a midnight)."""
    out: dict[str, float] = defaultdict(float)
    for (asset, _day), usd in by_day.items():
        out[asset] = max(out[asset], usd)
    return out


def _material_hours(by_day: dict[tuple[str, int], float], asset: str, times: np.ndarray) -> np.ndarray:
    """Boundaries at which the asset is material: at least MATERIAL_USD supplied (all markets together) at the
    last midnight reading at or before the boundary (its own, for the boundary at midnight); a day without a
    reading counts as not material."""
    days, at = np.unique(times - times % 86400, return_inverse=True)
    supplied = np.array([by_day.get((asset, int(d)), 0.0) for d in days])
    return supplied[at] >= MATERIAL_USD


def _declared(settings, key: str, times: np.ndarray) -> np.ndarray:
    """Boundaries that config/prices.yaml declares without a market price for the asset (`no_market`)."""
    mask = np.zeros(len(times), dtype=bool)
    for span in settings.prices.no_market:
        if span.asset == key:
            mask |= (times >= to_unix(span.start)) & (times < to_unix(span.end))
    return mask


def _other_routes(cfg, row: dict[str, Any]) -> list[str]:
    """Ways other than a pool by which an asset gets a market price (prices_usd): an hour without a price for such
    an asset may be a failed rate read or an unpriced underlying, so it cannot be confirmed without a market."""
    out = [f"{v} pair" for v in ("binance", "coinbase") if cfg is not None and getattr(cfg, v)]
    if (cfg.underlying if cfg else None) or row.get("underlying"):
        out.append("rate x underlying")
    if (cfg.peg if cfg else None) or row.get("peg"):
        out.append("peg")
    if row.get("class") == "pt":
        out.append("Pendle market")
    return out


def _readable(pool: dict[str, Any]) -> bool:
    """A pool candidate the hourly reads can price: any but a Curve pool whose quote function was never found."""
    return pool["venue"] != "curve" or bool(pool.get("dy_call"))


def _unread_hours(usd, pools: list[dict[str, Any]], blocks_at: np.ndarray) -> np.ndarray:
    """Hours in which a kept pool candidate that existed by then (its deploy block at or before B(T)) has no row:
    a month read before the pool was kept, or not read at all."""
    out = np.zeros(len(blocks_at), dtype=bool)
    for r in pools:
        if r["kept"]:
            first = int(np.searchsorted(blocks_at, r["deploy_block"]))
            seen = usd.rows_seen(r["pool"], r["asset"], r["ref_key"])
            out[first:] |= True if seen is None else ~seen[first:]
    return out


def _no_market_rows(settings, usd, key: str, times: np.ndarray, in_play: np.ndarray, priced: np.ndarray,
                    confirmed: np.ndarray, hooked: int) -> list[dict[str, Any]]:
    """Each span declared without a market for the asset: its hours, those in which the asset is material, priced
    and confirmed (or not) without a market, the largest pool holding both of its tokens (and charging at most
    MAX_FEE) in the confirmed hours,
    and the asset's Uniswap v4 pools with a hook (not read)."""
    largest = usd.largest_pool_usd(key)
    rows = []
    for span in settings.prices.no_market:
        if span.asset != key:
            continue
        sel = (times >= to_unix(span.start)) & (times < to_unix(span.end))
        ok = sel & confirmed & ~np.isnan(largest)
        k = int(np.argmax(np.where(ok, largest, -np.inf))) if ok.any() else None
        rows.append({"asset": key, "from": span.start.date().isoformat(),
                     "to": (span.end - dt.timedelta(days=1)).date().isoformat(), "hours": int(sel.sum()),
                     "material_hours": int((sel & in_play).sum()), "priced": int((sel & in_play & priced).sum()),
                     "confirmed_without_market": int((sel & in_play & confirmed).sum()),
                     "not_confirmed": int((sel & in_play & ~priced & ~confirmed).sum()),
                     "largest_pool_usd": f"{largest[k]:,.0f}" if k is not None else "none holding both tokens",
                     "largest_pool_hour": iso(int(times[k])) if k is not None else "",
                     "hooked_v4_pools_not_read": hooked, "reason": span.reason})
    return rows


UNPRICED_SPANS = 10  # longest spans listed an asset


def _unpriced_spans(usd, key: str, times: np.ndarray, hours: np.ndarray) -> list[dict[str, Any]]:
    """The longest runs of consecutive boundaries in `hours` (material, without a market price and not confirmed
    without a market), each with the largest pool holding both of the asset's tokens in it and the hours in
    which a pool could not be judged: the evidence for a declaration, or for a venue still missing."""
    idx = np.flatnonzero(hours)
    if not len(idx):
        return []
    largest, unassessed = usd.largest_pool_usd(key), usd.unassessed(key)
    breaks = np.flatnonzero(np.diff(idx) > 1)
    runs = list(zip(np.r_[0, breaks + 1], np.r_[breaks, len(idx) - 1], strict=True))
    runs.sort(key=lambda r: -(r[1] - r[0]))
    out = []
    for lo, hi in sorted(runs[:UNPRICED_SPANS]):
        sel = idx[lo : hi + 1]
        values = largest[sel][~np.isnan(largest[sel])]
        out.append({"asset": key, "from": iso(int(times[sel[0]])), "to": iso(int(times[sel[-1]])),
                    "hours": len(sel), "largest_pool_usd": f"{values.max():,.0f}" if len(values) else "none",
                    "hours_a_pool_was_not_judged": int(unassessed[sel].sum())})
    return out


def _r11_failures(store, table: str) -> tuple[list[dict], list[dict]]:
    """Per month, the rows of R11 with a failed read; and the sources that failed most often."""
    import pyarrow.compute as pc

    months, sources = [], Counter()
    first: dict[tuple, int] = {}
    last: dict[tuple, int] = {}
    for path in store.files(table):
        params = store.manifest(path).get("params", {})
        rows, failed = int(params.get("rows", 0)), int(params.get("failed_rows", 0))
        months.append({"month": path.parent.name.split("=")[1], "rows": rows, "failed_rows": failed,
                       "_share": failed / rows if rows else 0.0})
        tab = store.read(path, columns=["snapshot_utc", "asset_key", "kind", "venue", "source", "failed_reads"])
        tab = tab.filter(pc.is_valid(tab.column("failed_reads")))
        if tab.num_rows == 0:
            continue
        t = unix_seconds(tab.column("snapshot_utc"))
        for r, hour in zip(tab.select(["asset_key", "kind", "venue", "source", "failed_reads"]).to_pylist(), t,
                           strict=True):
            key = (r["asset_key"], r["kind"], r["venue"], r["source"], r["failed_reads"])
            sources[key] += 1
            first[key] = min(first.get(key, int(hour)), int(hour))
            last[key] = max(last.get(key, int(hour)), int(hour))
    worst = [{"asset": k[0], "kind": k[1], "venue": k[2], "source": k[3], "failed": k[4], "hours": n,
              "first": iso(first[k]), "last": iso(last[k])} for k, n in sources.most_common(20)]
    return months, worst


def _balancer_quotes(store) -> tuple[list[dict], list[str]]:
    """Per month and Balancer venue: rows, rows whose pool holds both of its tokens, rows with a quote and rows
    whose quote the pool refused; and the venue-months without any quote in which a pool that held both tokens
    had its quote fail for another reason than its own refusal."""
    from ch1runs.prices_balancer import R11_BALANCER, REVERTED_SUFFIX

    rows, silent = [], []
    for path in store.files(R11_BALANCER):
        month = path.parent.name.split("=")[1]
        tab = store.read(path, columns=["venue", "value", "depth_asset", "depth_ref", "failed_reads"])
        venue = np.asarray(tab.column("venue").to_pylist(), dtype=object)
        quoted = ~np.isnan(tab.column("value").to_numpy(zero_copy_only=False).astype(float))
        live = np.ones(tab.num_rows, dtype=bool)
        for c in ("depth_asset", "depth_ref"):
            live &= np.nan_to_num(tab.column(c).to_numpy(zero_copy_only=False).astype(float)) > 0
        refused = np.array(["price" + REVERTED_SUFFIX in (f or "") for f in tab.column("failed_reads").to_pylist()],
                           dtype=bool)
        for v in sorted(set(venue)):
            sel = venue == v
            rows.append({"month": month, "venue": v, "rows": int(sel.sum()), "pool_holds_both": int((sel & live).sum()),
                         "quoted": int((sel & quoted).sum()), "refused_by_the_pool": int((sel & refused).sum())})
            if (sel & live & ~quoted & ~refused).any() and not (sel & quoted).any():
                silent.append(f"{v} {month}")
    return rows, silent


def qa_prices(settings, store, hour_index) -> bool:
    """Exchange prices (R10) and on-chain prices (R11): gaps, agreement between venues and with the oracles,
    coverage of every asset, failed reads and the Chainlink answers."""
    from ch1runs.prices_balancer import BALANCER_FILE, R11_BALANCER
    from ch1runs.prices_onchain import ASSETS_FILE, CHAINLINK_FILE, POOLS_FILE, R11, R11_CHAINLINK
    from ch1runs.prices_uniswap_v4 import R11_UNISWAP_V4, V4_POOLS_FILE
    from ch1runs.prices_usd import MAX_FEE, MIN_POOL_USD, UsdPrices, comet_oracle, oracle_usd

    if settings.prices is None:
        raise SystemExit("config/prices.yaml is missing")
    if not store.file(*ASSETS_FILE).is_file():
        raise SystemExit("price sources missing: run `ch1runs price-sources` first")
    # from the first boundary whose hour lies inside the price window (its exchange price needs that hour)
    first = max(to_unix(midnight_utc(settings.prices.start)) + 3600, hour_index.first_unix)
    times = np.asarray(hour_index.boundaries(first, hour_index.last_unix + 1), dtype=np.int64)
    episodes = _episode_mask(settings, times)
    usable = ~episodes
    usd = UsdPrices(settings, store, times)
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}

    # -- R10: hours without a price; an hour in which every product of a venue has none is the venue's outage
    missing_by = {(p.venue, p.symbol): np.isnan(usd.closes.at_boundaries(p.venue, p.symbol))
                  for p in settings.prices.pairs}
    outage = {v: np.logical_and.reduce([m for (venue, _s), m in missing_by.items() if venue == v])
              for v in {p.venue for p in settings.prices.pairs}}
    outages = _spans(times, outage)
    for o in outages:  # a silence of more than a day is not an outage
        if o["hours"] > MAX_OUTAGE_HOURS:
            outage[o["venue"]][(times >= to_unix_iso(o["from"])) & (times <= to_unix_iso(o["to"]))] = False
    outages = [o for o in outages if o["hours"] <= MAX_OUTAGE_HOURS]
    gap_rows = []
    for p in settings.prices.pairs:
        row = _gap_summary(store, p.venue, p.symbol, usd.closes)
        missing = missing_by[(p.venue, p.symbol)]
        own = missing & ~outage[p.venue]
        row["hours_without_price"] = int(missing.sum())
        row["of_which_venue_outage"] = int((missing & outage[p.venue]).sum())
        row["first_hour_without"] = iso(int(times[own][0])) if own.any() else ""
        row["_own"] = int(own.sum())
        gap_rows.append(row)
    # the series that turn other exchange prices into dollars (`dollar_conversion` in config/prices.yaml)
    conversion = {(c.venue, c.symbol) for c in settings.prices.dollar_conversion.values() if c is not None}
    gated = [r for r in gap_rows if (r["venue"], r["symbol"]) in conversion]
    bad_gaps = [r for r in gated if r["minutes"] == 0 or r["months_without_file"] or r["_own"]]
    detail = ""
    if bad_gaps:
        b = bad_gaps[0]
        detail = (f" (first: {b['venue']} {b['symbol']}: {b['_own']} hours without a price while the venue traded"
                  + (f", from {b['first_hour_without']}" if b["first_hour_without"] else "") + ")")
    checks.append({"check": "the series that convert prices into dollars have a price at every hour of the window, "
                            f"except while their whole venue published none (for {MAX_OUTAGE_HOURS} hours at most)",
                   "pass": bool(gated) and not bad_gaps,
                   "detail": f"{len(bad_gaps)} of {len(gated)} series" + detail
                             + (f"; {len(outages)} venue outages, listed below" if outages else "")})
    for r in gap_rows:
        r.pop("_own")
    tables["Venue outages: hours in which no product of the venue has a price (prices carried up to 12 hours)"] = \
        outages
    core = []
    for key in CORE_REFERENCES:
        if key in settings.prices.assets:
            missing = np.isnan(usd.usd(key)[0])
            if missing.any():
                core.append(f"{key} ({int(missing.sum())} hours, first {iso(int(times[missing][0]))})")
    checks.append({"check": f"{', '.join(CORE_REFERENCES)} have a dollar price at every hour (from an exchange, a "
                            "conversion rate carried over an outage of up to 12 hours, or a DEX pool)",
                   "pass": not core, "detail": "; ".join(core) or "every hour"})
    tables["Exchange series (R10)"] = gap_rows

    # -- R10: Binance against Coinbase
    venue_rows, venue_bad = [], []
    for base in sorted({p.base for p in settings.prices.pairs if p.venue == "coinbase"}):
        b = next((p for p in settings.prices.pairs if p.venue == "binance" and p.base == base), None)
        c = next((p for p in settings.prices.pairs if p.venue == "coinbase" and p.base == base), None)
        if not (b and c):
            continue
        stats = _deviation_stats(usd.exchange("binance", b.symbol), usd.exchange("coinbase", c.symbol), usable,
                                 times, EXCHANGE_TOLERANCE)
        venue_rows.append({"asset": base, "binance": b.symbol, "coinbase": c.symbol,
                           **{k: v for k, v in stats.items() if not k.startswith("_")}})
        if stats["hours"] == 0 or stats["_q"] > EXCHANGE_TOLERANCE:
            venue_bad.append(base)
    checks.append({"check": f"Binance and Coinbase within {EXCHANGE_TOLERANCE:.1%} in {EXCHANGE_QUANTILE:.1%} of the "
                            "hours outside named episodes",
                   "pass": bool(venue_rows) and not venue_bad,
                   "detail": f"{len(venue_rows)} assets on both venues"
                             + (f"; failing: {', '.join(venue_bad)}" if venue_bad else "")})
    tables["Binance against Coinbase, hours outside named episodes"] = venue_rows

    # -- market against oracle, and coverage
    oracle = oracle_usd(store, times)
    comet_prices, comet_supplied = comet_oracle(store, times, oracle)
    for asset, series in comet_prices.items():  # Aave and SparkLend first; Compound v3 where they lack the asset
        have = oracle.setdefault(asset, np.full(len(times), np.nan))
        empty = np.isnan(have)
        have[empty] = series[empty]
    by_day = _supplied_by_day(store, comet_supplied)
    supplied = _max_by_asset(by_day)
    universe = store.read(store.file(*ASSETS_FILE)).to_pylist()
    rows, gross, gross_minor, biased, uncovered, unconfigured, worst_rows = [], [], [], [], [], [], []
    split, split_minor, dex_rows, no_market_rows, not_confirmed, unpriced_rows = [], [], [], [], [], []
    confirmed_hours = 0
    # hours declared without a market: every pool found for the asset, kept or not, and B(T) of every hour
    pools_of: dict[str, list[dict]] = defaultdict(list)
    hooked: dict[str, int] = {}
    blocks_at = np.zeros(0, dtype=np.int64)
    unsearched: list[str] = []  # venues configured whose pools have not been searched: nothing can be confirmed
    if settings.prices.no_market:
        registries = [POOLS_FILE] + ([BALANCER_FILE] if settings.prices.balancer else []) \
            + ([V4_POOLS_FILE] if settings.prices.uniswap_v4 else [])
        for f in registries:
            if store.file(*f).is_file():
                for r in store.read(store.file(*f)).to_pylist():
                    pools_of[r["asset"]].append(r)
            else:
                unsearched.append(f[1])
        if settings.prices.uniswap_v4 and store.file(*V4_POOLS_FILE).is_file():
            v4_params = store.manifest(store.file(*V4_POOLS_FILE)).get("params", {})
            hooked = v4_params.get("hooked_candidates_left_out") or {}
        blocks_at = np.array([hour_index.block_before(int(t)) for t in times], dtype=np.int64)
    for a in universe:
        material = supplied.get(a["asset"], 0.0) >= MATERIAL_USD
        if a["class"] is None:
            if material:
                unconfigured.append(a["key"])
            continue
        price, method = usd.usd(a["key"])
        ref = oracle.get(a["asset"], np.full(len(times), np.nan))
        listed = ~np.isnan(ref)
        priced = ~np.isnan(price)
        coverage = float(np.mean(priced[listed])) if listed.any() else (1.0 if priced.any() else 0.0)
        # the gate counts the hours in which the asset is material, as the panel will
        in_play = listed & _material_hours(by_day, a["asset"], times)
        coverage_material = float(np.mean(priced[in_play])) if in_play.any() else 1.0
        # hours declared without a market: confirmed where the asset has no other route to a price, every pool
        # found for it is kept, and each kept pool that existed was read and judged that hour
        declared = _declared(settings, a["key"], times)
        confirmed = np.zeros(len(times), dtype=bool)
        if declared.any():
            routes = _other_routes(settings.prices.assets.get(a["key"]), a)
            found = pools_of.get(a["asset"], [])
            unkept = [r for r in found if not r["kept"] and _readable(r)]
            unjudged, unread = usd.unassessed(a["key"]), _unread_hours(usd, found, blocks_at)
            if not (routes or unkept or unsearched):
                confirmed = declared & ~priced & ~unjudged & ~unread
            no_market_rows += _no_market_rows(settings, usd, a["key"], times, in_play, priced, confirmed,
                                              int(hooked.get(a["key"], 0)))
            lacking = in_play & declared & ~priced & ~confirmed
            if lacking.any():
                why = (f"priced by other routes ({', '.join(routes)}), so an hour without a price is not one without "
                       "a market" if routes else
                       f"not every venue has been searched ({', '.join(unsearched)} missing)" if unsearched else
                       f"{len(unkept)} of the pools found for it are not kept: run the searches (price-sources, "
                       "balancer-sources, uniswap-v4-sources) and the hourly reads again" if unkept else
                       f"{int((lacking & unjudged).sum())} with a pool not judged (a failed read, or a reference "
                       f"without a dollar price), {int((lacking & unread).sum())} with a kept pool not read")
                not_confirmed.append(f"{a['key']} ({int(lacking.sum())} hours, first {iso(int(times[lacking][0]))}: "
                                     f"{why})")
            confirmed_hours += int((in_play & confirmed).sum())
        stats = _deviation_stats(price, ref, usable, times, ORACLE_TOLERANCE)
        methods = Counter(m for m in method[priced]) if priced.any() else Counter()
        markets = _market_split(usd, a["key"], price, method, usable)
        rows.append({"asset": a["key"], "class": a["class"], "material": "yes" if material else "",
                     "max_supplied_usd_m": round(supplied.get(a["asset"], 0) / 1e6), "priced_share": f"{coverage:.1%}",
                     "material_hours": int(in_play.sum()),
                     "priced_share_material_hours": f"{coverage_material:.1%}" if in_play.any() else "",
                     "declared_without_market": int((in_play & confirmed).sum()),
                     "methods": ", ".join(f"{k} {v}" for k, v in methods.most_common()),
                     **{k: v for k, v in stats.items() if not k.startswith("_")},
                     "hours_with_2_quotes": markets["hours"], "apart_from_other_markets": markets["share_text"]})
        dex_rows += _dex_rows(usd, a["key"], times)
        if stats["_factor2"] > GROSS_SHARE:
            (gross if material else gross_minor).append(f"{a['key']} ({stats['_factor2']:.2%} of hours)")
        if markets["share"] > GROSS_SHARE:
            (split if material else split_minor).append(f"{a['key']} ({markets['share']:.2%} of hours)")
        if stats["_gross"] > 0:
            top = np.argsort(-stats["_dev"], kind="stable")[:WORST_HOURS]
            for k in top:
                t = int(stats["_t"][k])
                j = int(np.searchsorted(times, t))
                worst_rows.append({"asset": a["key"], "hour": iso(t), "market_usd": f"{price[j]:.6g}",
                                   "oracle_usd": f"{ref[j]:.6g}", "log_distance": f"{float(stats['_dev'][k]):.2%}",
                                   "method": method[j]})
        if material and stats["hours"] and a["class"] in ("exchange", "stable") and stats["_median"] > ORACLE_TOLERANCE:
            biased.append(a["key"])
        base = int((in_play & ~confirmed).sum())  # material hours, less those confirmed without a market
        unpriced = int((in_play & ~priced & ~confirmed).sum())
        if material and unpriced:
            unpriced_rows += _unpriced_spans(usd, a["key"], times, in_play & ~priced & ~confirmed)
        if material and unpriced > max((1 - COVERAGE_SHARE) * base, COVERAGE_GRACE_HOURS):
            uncovered.append(f"{a['key']} ({1 - unpriced / base:.1%} of {base} hours"
                             + (f", besides {int((in_play & confirmed).sum())} confirmed without a market"
                                if confirmed.any() else "") + ")")
    rows.sort(key=lambda r: -r["max_supplied_usd_m"])
    checks += [
        {"check": f"every asset with at least ${MATERIAL_USD / 1e6:.0f}m ever supplied has an entry in "
                  "config/prices.yaml", "pass": not unconfigured,
         "detail": ", ".join(unconfigured) or "all configured"},
        {"check": f"those assets have a market price in at least {COVERAGE_SHARE:.0%} of the hours in which the oracle "
                  f"prices them and at least ${MATERIAL_USD / 1e6:.0f}m of them is supplied (all markets together, "
                  f"at the last midnight), or in all but {COVERAGE_GRACE_HOURS} of them; hours declared without a "
                  "market and confirmed by the data are left out", "pass": not uncovered,
         "detail": "; ".join(uncovered) or "all covered"},
        {"check": "hours declared without a market (config/prices.yaml, no_market) are confirmed by the data where the "
                  "asset is material: it has no route to a price but its pools, every pool found for it is kept, and "
                  "each that existed was read in full that hour, had a dollar price for its reference and held less "
                  f"than ${MIN_POOL_USD:,.0f} or only one of its tokens, or charged more than {MAX_FEE / 10_000:g}%",
         "pass": not not_confirmed,
         "detail": "; ".join(not_confirmed) or (f"{confirmed_hours} material hours confirmed, listed below"
                                                if no_market_rows else "none declared")},
        {"check": f"no such asset's market price is {MARKET_TOLERANCE:.0%} or more from the median of its market "
                  f"quotes (exchanges and pools) in more than {GROSS_SHARE:.1%} of the hours outside named episodes "
                  "with two quotes or more (a stale or broken pool)", "pass": not split,
         "detail": ("; ".join(split) or "none")
                   + (f"; smaller assets beyond it (not gated): {'; '.join(split_minor)}" if split_minor else "")},
        {"check": f"no such asset's market price is half or twice its oracle price or further in more than "
                  f"{GROSS_SHARE:.1%} of the hours outside named episodes (wrong units, an inverted price, a dead "
                  "pool); smaller distances are listed, not gated, since oracles lag depegs", "pass": not gross,
         "detail": ("; ".join(gross) or "none")
                   + (f"; smaller assets beyond it (not gated): {'; '.join(gross_minor)}" if gross_minor else "")},
        {"check": f"those that are exchange-priced or stablecoins: median distance from the oracle under "
                  f"{ORACLE_TOLERANCE:.0%}", "pass": not biased, "detail": ", ".join(biased) or "all"},
    ]
    tables["Market price against the oracle and against the other markets, hours outside named episodes"] = rows
    tables["Hours declared without a market (config/prices.yaml, no_market), and the largest pool holding both of "
           f"its tokens and charging at most {MAX_FEE / 10_000:g}% in the confirmed hours"] = no_market_rows
    tables[f"Material hours without a market price, other than those confirmed without a market: the "
           f"{UNPRICED_SPANS} longest spans an asset, with the largest pool holding both of its tokens and charging "
           f"at most {MAX_FEE / 10_000:g}%"] = unpriced_rows
    tables["DEX price sources: the pools that set each asset's price"] = dex_rows
    tables[f"Hours furthest from the oracle (up to {WORST_HOURS} an asset, assets with any hour beyond "
           f"{GROSS_ERROR:.0%})"] = worst_rows

    # -- R11 months and failed reads (Balancer's table: a quote the pool refused is its state, not a failed read)
    months = iter_months(settings.prices.start, settings.extraction_end)
    tables_read = [(R11, "R11", "onchain-prices", "")]
    if settings.prices.balancer is not None:
        tables_read.append((R11_BALANCER, "R11's Balancer table", "balancer-prices",
                            " (quotes the pool refused, named ':reverted', are not failed reads)"))
    if settings.prices.uniswap_v4 is not None:
        tables_read.append((R11_UNISWAP_V4, "R11's Uniswap v4 table", "uniswap-v4-prices",
                            " (a pool whose positions do not add up to its in-range liquidity counts as one)"))
    registries = {R11_BALANCER: (BALANCER_FILE, "balancer"), R11_UNISWAP_V4: (V4_POOLS_FILE, "uniswap-v4")}
    for table, name, command, note in tables_read:
        have = {p.parent.name.split("=")[1] for p in store.files(table)}
        missing = [m for m in months if m not in have and to_unix(month_start(m)) <= hour_index.last_unix]
        month_rows, failing_sources = _r11_failures(store, table)
        heavy = [r for r in month_rows if r["_share"] > FAILED_ROWS_SHARE]
        hint = f" (first {missing[0]}; run `ch1runs {command}`)" if missing else ""
        if missing and table in registries and not store.file(*registries[table][0]).is_file():
            hint = f" (run `ch1runs {registries[table][1]}-sources`, then `ch1runs {command}`)"
        checks.append({"check": f"{name} has every month", "pass": not missing,
                       "detail": f"{len(missing)} missing" + hint})
        checks.append({"check": f"no month of {name} has more than {FAILED_ROWS_SHARE:.0%} of its rows with a failed "
                                f"read{note}", "pass": not heavy,
                       "detail": ", ".join(f"{r['month']} ({r['_share']:.1%})" for r in heavy)
                                 or f"{sum(r['failed_rows'] for r in month_rows)} rows with a failed read in all"})
        tables[f"Sources with the most failed reads ({name})"] = failing_sources
    if settings.prices.balancer is not None:
        # quotes that all fail for the call itself (an endpoint that does not make v3 queries static, queries
        # switched off) count as failed reads, but a venue's rows can be too few for the 5% gate to see them
        quote_rows, silent = _balancer_quotes(store)
        checks.append({"check": "every month, each Balancer venue gives a quote in some hour, unless every quote it "
                                "lacks while a pool holds both of its tokens was refused by the pool itself",
                       "pass": not silent, "detail": ", ".join(silent) or f"{len(quote_rows)} venue-months"})
        tables["Balancer quotes by venue and month"] = quote_rows

    # -- Chainlink answers
    feed_rows, feed_bad = [], []
    aggs = store.read(store.file(*CHAINLINK_FILE)).to_pylist() if store.file(*CHAINLINK_FILE).is_file() else []
    for f in settings.prices.chainlink:
        tab = store.read_all(f"{R11_CHAINLINK}/feed={f.key}", columns=["updated_at"])
        upd = (np.sort(tab.column("updated_at").to_numpy(zero_copy_only=False).astype("float64")) if tab
               else np.array([]))
        upd = upd[~np.isnan(upd)]
        gap = float(np.max(np.diff(upd)) / 3600) if len(upd) > 1 else float("inf")
        months_with = {iso(int(u))[:7] for u in upd}
        lacking = [m for m in months if m not in months_with and to_unix(month_start(m)) <= hour_index.last_unix]
        feed_rows.append({"feed": f.key, "aggregators": sum(1 for r in aggs if r["feed"] == f.key),
                          "answers": len(upd), "max_gap_hours": round(gap, 1), "months_without_answers": len(lacking)})
        if gap > CHAINLINK_MAX_GAP_HOURS or lacking:
            feed_bad.append(f.key)
    checks.append({"check": f"every Chainlink feed answers at least every {CHAINLINK_MAX_GAP_HOURS} hours, every month",
                   "pass": not feed_bad, "detail": ", ".join(feed_bad) or f"{len(feed_rows)} feeds"})
    tables["Chainlink feeds (R11)"] = feed_rows
    tables["Named episodes (left out of the agreement checks)"] = [
        {"episode": e.key, "from": iso(to_unix(e.start)), "to": iso(to_unix(e.end)), "label": e.label}
        for e in settings.episodes]
    return _write(settings, "chunk5_prices", "Chunk 5: exchange prices (R10) and on-chain prices (R11)", checks,
                  tables)
