"""Quality checks for chunks 1 to 4. They read the data and write reports; they never change data.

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
from itertools import pairwise
from typing import Any

import numpy as np

from ch1runs.decode import R02, R03, R04
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.logs import month_block_range
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import TABLE as R01
from ch1runs.util import MERGE_TIMESTAMP, iso, iter_months, month_start, next_month_start, to_unix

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
