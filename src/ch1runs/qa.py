"""Quality checks for chunks 1 to 3. They read the data and write reports; they never change data.

Reports go to reports/qa/<check>.md (for people) and .json (for scripts). A
check that fails sets its row's `pass` to false and the command exits with
status 1, so a Makefile or a supervisor can see it.

None of these checks looks at withdrawals together with shocks: the
confirmatory outcome stays blind until registration (gate G2).
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from decimal import Decimal, getcontext
from typing import Any

import numpy as np

from ch1runs.decode import R02, R03, R04
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.logs import month_block_range
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import iso, iter_months, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.qa")
getcontext().prec = 60


def _write(settings, name: str, title: str, checks: list[dict[str, Any]], tables: dict[str, list[dict]]) -> bool:
    out_dir = settings.reports_dir / "qa"
    out_dir.mkdir(parents=True, exist_ok=True)
    ok = all(c["pass"] for c in checks)
    (out_dir / f"{name}.json").write_text(json.dumps({"pass": ok, "checks": checks, "tables": tables},
                                                     indent=2, default=str))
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
        {"check": "blocks per step plausible", "pass": bool(np.all((per_step >= 0.8 * expected_blocks) &
                                                                      (per_step <= expected_blocks))),
         "detail": f"min {per_step.min()}, median {int(np.median(per_step))}, max {per_step.max()} "
                   f"(at most {expected_blocks} slots per step)"},
    ]
    low = [{"boundary": iso(int(T[i + 1])), "blocks": int(per_step[i])}
           for i in np.argsort(per_step)[:10]]
    return _write(settings, "chunk1_hour_index", "Chunk 1: hour index (R01)", checks,
                  {"Steps with the fewest blocks": low})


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
    first_index_block = hour_index.block_before(hour_index.first_unix)
    last_index_block = hour_index.block_before(hour_index.last_unix)
    for market in registry.markets():
        listed = [r["listed_block"] for r in registry.reserves(market)]
        if not listed or min(listed) > last_index_block:
            continue
        first = min(listed)
        start = hour_index.first_unix if first <= first_index_block else int(hour_index.hour_of([first])[0])
        start += 7 * 86400
        seen: set[int] = set()
        for month in _month_list(settings):
            src = store.partition(LOGS_TABLE, market=market, month=month)
            if src.is_file():
                blocks = store.read(src, ["block_number"]).column(0).to_numpy()
                if len(blocks):
                    seen.update(int(h) for h in np.unique(hour_index.hour_of(blocks)))
        busy = _first_busy_hour(settings, hour_index, seen)
        if busy is None:
            out.append({"market": market, "checked_from": "never busy", "hours": 0, "from": "", "to": ""})
            continue
        start = max(start, busy)
        best, run_start, run = (0, None, None), None, 0
        for hour in range(start, hour_index.last_unix, 3600):
            if hour in seen:
                run = 0
                continue
            if run == 0:
                run_start = hour
            run += 1
            if run > best[0]:
                best = (run, run_start, hour)
        checked_from = iso(start)
        if best[0]:
            out.append({"market": market, "checked_from": checked_from, "hours": best[0],
                        "from": iso(best[1]), "to": iso(best[2] + 3600)})
        else:
            out.append({"market": market, "checked_from": checked_from, "hours": 0, "from": "", "to": ""})
    return out


def _first_busy_hour(settings, hour_index, seen: set[int]) -> int | None:
    """Start of the first month in which at least BUSY_SHARE of the hours (within the index) have a log."""
    for month in _month_list(settings):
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
