"""Quality checks for the wallet labels (R15, chunk 6).

The labels rest on reading code with a deployless eth_call, so the checks first hold that method to the chain:
a sample of its reads must equal what eth_getCode gives. Then every wallet must have its code read at every
month start around its activity, every change of code must be located, every contract must have been asked what
it is, and every wallet must carry a label from before its first event to after its last.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow.parquet as pq

from ch1runs.qa import _write
from ch1runs.util import month_start, to_unix

log = logging.getLogger("ch1runs.qa_labels")


def qa_labels(settings, store, hour_index) -> bool:
    from ch1runs.labels import (
        NO_CODE,
        R15,
        R15_CHANGES,
        R15_CHECK,
        R15_INTERFACES,
        R15_PROBES,
        R15_UNIVERSE,
        SAMPLE,
        _boundary,
        _configured,
        _contract_intervals,
        _inputs,
        _months,
        _sha,
    )

    upath = store.partition(R15_UNIVERSE)
    if not upath.is_file():
        raise SystemExit("R15 is missing: run `ch1runs labels` first")
    stale_universe = store.manifest(upath).get("params", {}).get("inputs_sha256") != _sha(_inputs(store), store)
    months, spans, universe = _months(store, hour_index)
    starts = np.array([s for s, _e in spans.values()])
    ends = np.array([e for _s, e in spans.values()])
    addresses = np.array(list(spans))
    missing, failed, read = [], 0, 0
    for k, month in enumerate(months):
        chosen = sorted(addresses[(starts <= k) & (ends >= k)].tolist())
        if not chosen:
            continue
        path = store.partition(R15_PROBES, month=month)
        expect = {"block": _boundary(hour_index, to_unix(month_start(month))),
                  "addresses_sha256": hashlib.sha256(",".join(chosen).encode()).hexdigest()}
        if not store.is_complete(path, expect):
            missing.append(month)
            continue
        params = store.manifest(path).get("params", {})
        failed += int(params.get("failed", 0))
        read += int(params.get("addresses", 0))
    unlocated, by_month, change_rows = [], [], []
    for k in range(len(months) - 1):
        month, nxt = months[k], months[k + 1]
        a, b = store.partition(R15_PROBES, month=month), store.partition(R15_PROBES, month=nxt)
        if not (a.is_file() and b.is_file()):
            continue
        path = store.partition(R15_CHANGES, month=month)
        expect = {"probes": [store.manifest(a).get("sha256"), store.manifest(b).get("sha256")],
                  "universe": store.manifest(upath).get("sha256"), "no_code": NO_CODE}
        if not store.is_complete(path, expect):
            unlocated.append(month)
            continue
        rows = pq.read_table(path).to_pylist()
        change_rows += rows
        params = store.manifest(path).get("params", {})
        failed += int(params.get("failed", 0))
        located = {r["address"] for r in rows}
        if params.get("changed", 0) > len(located):
            unlocated.append(month)
        if rows:
            p = Counter(r["precision"] for r in rows)
            by_month.append({"month": month, "wallets changed": params.get("changed", 0), "changes": len(rows),
                             "to the event": p.get("event", 0), "to the day": p.get("day", 0)})
    not_to_event = [r for r in change_rows if r["events_that_day"] and r["precision"] != "event"]
    check_path = store.partition(R15_CHECK)
    sample = pq.read_table(check_path).to_pylist() if check_path.is_file() else []
    disagree = [r for r in sample if not r["agrees"]]
    wanted = _contract_intervals(store)
    ipath = store.partition(R15_INTERFACES)
    interfaces = {(r["address"], r["code_hash"]) for r in pq.read_table(ipath).to_pylist()} if ipath.is_file() \
        else set()
    unasked = [k for k in wanted if k not in interfaces]
    lpath = store.partition(R15)
    labels = pq.read_table(lpath).to_pylist() if lpath.is_file() else []
    by_address: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in labels:
        by_address[r["address"]].append(r)
    uncovered = []
    for u in universe.to_pylist():
        rows = sorted(by_address.get(u["address"], []), key=lambda r: r["interval"])
        if (not rows or rows[0]["observed_from_block"] > u["first_block"]
                or rows[-1]["valid_to_block"] < u["last_block"]):
            uncovered.append(u["address"])
    configured = _configured(settings)
    in_universe = set(universe["address"].to_pylist())
    misnamed = [{"address": a, "configured": t, "labelled": sorted({r["type"] for r in by_address.get(a, [])})}
                for a, (t, _d, _s) in sorted(configured.items())
                if a in in_universe and {r["type"] for r in by_address.get(a, [])} != {t}]
    checks = [
        {"check": "the wallets are those of the ledger (D1) and of Compound v3's positions (R06) as they are now",
         "pass": not stale_universe, "detail": f"{universe.num_rows} wallets"
         + ("; run `ch1runs labels` again" if stale_universe else "")},
        {"check": "every month start has the code of every wallet active around it (from the month of its first "
                  "event to the one after its last)", "pass": not missing,
         "detail": f"{len(months)} month starts, {read:,} reads" + (f"; missing or stale: {', '.join(missing[:6])}"
                                                                    if missing else "")},
        {"check": "every read of code succeeded (month starts, days and events)", "pass": failed == 0,
         "detail": f"{failed} failed"},
        {"check": "the probe agrees with eth_getCode on a sample (half with code, half without, and changes)",
         "pass": bool(sample) and not disagree and len(sample) >= min(SAMPLE, read),
         "detail": f"{len(sample)} compared, {len(disagree)} disagree"},
        {"check": "every change of code between two month starts is located to the day, and to the event where the "
                  "wallet had events that day", "pass": not unlocated and not not_to_event,
         "detail": f"{len(change_rows)} changes; {len(unlocated)} months not located, {len(not_to_event)} "
                   "changes with events that day not located to the event"},
        {"check": "every stretch of contract code has been asked what it is", "pass": not unasked,
         "detail": f"{len(wanted)} stretches, {len(unasked)} not asked"},
        {"check": "every wallet has a label from before its first event to after its last", "pass": bool(labels)
         and not uncovered, "detail": f"{len(by_address)} wallets labelled, {len(uncovered)} not covered"},
        {"check": "the D3M and Liquidity Layer accounts of config/markets.yaml are labelled as such",
         "pass": not misnamed, "detail": f"{len(configured)} configured, {len(misnamed)} labelled otherwise"},
    ]
    tables = _tables(labels, universe, by_address)
    tables["Changes of code by month"] = by_month
    tables["Sample against eth_getCode, disagreeing"] = [
        {"address": r["address"], "block": r["block_number"], "probe": r["code_hash"],
         "eth_getCode": r["get_code_hash"]} for r in disagree]
    tables["Configured accounts labelled otherwise"] = misnamed
    return _write(settings, "chunk6_labels", "Chunk 6: wallet labels (R15)", checks, tables)


def _tables(labels, universe, by_address) -> dict[str, list[dict[str, Any]]]:
    events = dict(zip(universe["address"].to_pylist(), universe["events"].to_pylist(), strict=True))
    latest = {a: max(rows, key=lambda r: r["interval"]) for a, rows in by_address.items()}
    kinds, kind_events = Counter(), Counter()
    for a, r in latest.items():
        kinds[r["type"]] += 1
        kind_events[r["type"]] += events.get(a, 0)
    total = sum(kind_events.values()) or 1
    out = {"Wallets by type (their latest label)": [
        {"type": k, "wallets": n, "events": kind_events[k], "share of events": f"{kind_events[k] / total:.1%}"}
        for k, n in kinds.most_common()]}
    details = Counter((r["type"], r["detail"]) for r in latest.values() if r["type"] in ("safe", "erc4337_account",
                                                                                          "proxy_wallet"))
    out["Smart wallets by kind"] = [{"type": t, "detail": d, "wallets": n} for (t, d), n in details.most_common(30)]
    delegates = Counter(r["delegate"] for r in labels if r["type"] == "eip7702_delegated")
    out["EIP-7702 delegates (the 20 most used)"] = [{"delegate": d, "wallets": n} for d, n in delegates.most_common(20)]
    other = [(events.get(a, 0), a, r) for a, r in latest.items() if r["type"] == "contract"]
    out["Unnamed contracts with the most events (to name in config/labels.yaml, with a source)"] = [
        {"address": a, "events": e, "minimal proxy of": r["implementation"] or "", "code hash": r["code_hash"]}
        for e, a, r in sorted(other, reverse=True)[:30]]
    impls = Counter(r["implementation"] for r in latest.values() if r["type"] == "contract" and r["implementation"])
    out["Minimal proxies among the unnamed contracts, by implementation"] = [
        {"implementation": i, "wallets": n} for i, n in impls.most_common(15)]
    vaults = Counter(r["detail"] for r in latest.values() if r["type"] == "vault")
    out["Vaults by asset"] = [{"detail": d, "wallets": n} for d, n in vaults.most_common(15)]
    out["Labels by confidence"] = [{"confidence": c, "rows": n}
                                   for c, n in Counter(r["confidence"] for r in labels).most_common()]
    return out


__all__ = ["qa_labels"]
