"""Checks for chunk 6's transaction metadata (R13). They read the data and write a report; they change nothing.

`ch1runs qa tx` writes reports/qa/chunk6_tx_meta.md (and .json). Most checks read what `tx-meta` recorded in
each month's manifest when it compared BigQuery's answer with the stored logs and the endpoint; the rest read
R13 itself.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.bq import gib
from ch1runs.comet import LOGS_TABLE as COMET_LOGS
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.qa import _write
from ch1runs.tx_meta import R13, SAMPLE, SOURCE, TOLERANCE

log = logging.getLogger("ch1runs.qa")

BIG = pa.decimal256(60, 0)  # room for sums and differences of 38-digit amounts


def _month_of(path) -> str:
    return next(p.split("=", 1)[1] for p in path.parts if p.startswith("month="))


def _stored_months(store) -> dict[str, list]:
    """Month -> the stored log files of chunks 2 and 4 for it."""
    out: dict[str, list] = {}
    for table in (LOGS_TABLE, COMET_LOGS):
        for path in store.files(table):
            out.setdefault(_month_of(path), []).append(path)
    return out


def _inconsistent(table: pa.Table) -> dict[str, pa.Array]:
    """Masks of R13 rows that break a rule every transaction obeys."""
    n_logs = pc.list_value_length(table["lending_logs"])
    base = pc.cast(table["base_fee_per_gas"], BIG)
    effective = pc.cast(table["effective_gas_price"], BIG)
    capped = pc.greater_equal(table["transaction_type"], pa.scalar(2, pa.int8()))
    headroom = pc.subtract(pc.cast(table["max_fee_per_gas"], BIG), base)
    paid = pc.add(base, pc.cast(pc.min_element_wise(pc.cast(table["max_priority_fee_per_gas"], BIG),
                                                    pc.cast(headroom, BIG)), BIG))
    return {
        "a transaction with lending logs did not succeed": pc.and_(pc.greater(n_logs, 0),
                                                                 pc.not_equal(table["status"], 1)),
        "gas used above the gas limit": pc.greater(table["gas_used"], table["gas_limit"]),
        "effective gas price below the base fee": pc.less(effective, base),
        "effective gas price is not base fee + min(priority cap, fee cap - base fee)": pc.and_kleene(
            capped, pc.invert(pc.fill_null(pc.equal(pc.cast(paid, BIG), effective), False))),
    }


def qa_tx(settings, store) -> bool:
    stored = _stored_months(store)
    months = sorted(m for m in stored if m <= settings.extraction_end.strftime("%Y-%m"))
    checks: list[dict[str, Any]] = []
    by_month, days, missing_stored, missing_bq, inconsistent = [], [], [], [], []
    absent, stale, not_in_r13, sampled_short = [], [], [], []
    rule_counts: Counter = Counter()
    seen: Counter = Counter()
    billed = n_days = 0
    for month in months:
        path, src = store.partition(R13, month=month), store.partition(SOURCE, month=month)
        man, src_man = store.manifest(path), store.manifest(src)
        if not man or not path.is_file() or not src_man:
            absent.append(month)
            continue
        p = man["params"]
        n_days += int(p.get("days") or 0)
        billed += int((src_man.get("params", {}).get("job") or {}).get("bytes_billed") or 0)
        # R13 must have been built from the stored logs as they are now, and from every one of them.
        recorded = {i["path"]: i["sha256"] for i in man.get("inputs", [])}
        now = {store.relative(f): store.manifest(f).get("sha256") for f in stored[month]}
        answer_changed = recorded.get(store.relative(src)) != src_man.get("sha256")
        if answer_changed or any(recorded.get(f) != h for f, h in now.items()):
            stale.append(month)
        table = store.read(path)
        listed = table["transaction_hash"].to_pylist()
        for h in listed:  # every row counted, so a transaction twice in one month shows too
            seen[h] += 1
        hashes = set(listed)
        log_txs: set[str] = set()
        for f in stored[month]:
            log_txs |= set(store.read(f, columns=["transaction_hash"])["transaction_hash"].to_pylist())
        lacking = log_txs - hashes
        if lacking:
            not_in_r13.append({"month": month, "transactions": len(lacking), "first": sorted(lacking)[0]})
        # The sample: as many as asked for (or every candidate), each a row of R13 that BigQuery supplied.
        sampled = p.get("sampled") or []
        from_bq = set(table.filter(pc.equal(table["source"], "bigquery"))["transaction_hash"].to_pylist())
        dropped = int(p.get("other_markets_configurator") or 0)  # sampled, then dropped as another market's
        if len(sampled) != min(SAMPLE, int(p.get("sample_pool") or 0)) or \
                len([h for h in sampled if h not in from_bq]) > dropped:
            sampled_short.append(month)
        for name, mask in _inconsistent(table).items():
            n = int(pc.sum(pc.cast(pc.fill_null(mask, False), pa.int64())).as_py() or 0)
            rule_counts[name] += n
            if n:
                hits = table.filter(pc.fill_null(mask, False)).slice(0, 5)
                inconsistent += [{"month": month, "rule": name, "transaction_hash": h}
                                 for h in hits["transaction_hash"].to_pylist()]
        for d in p.get("day_differences", []):
            a, b = d["stored"], d["bigquery"]
            days.append({"month": month, "day": d["day"], "stored": a, "bigquery": b,
                         "beyond 0.1%": abs(a - b) > TOLERANCE * max(a, b)})
        missing_stored += [{"month": month, **x} for x in p.get("missing_in_stored_logs", {}).get("first", [])]
        missing_bq += [{"month": month, **x} for x in p.get("missing_in_bigquery", {}).get("first", [])]
        by_month.append({
            "month": month, "transactions": p.get("transactions"), "from_endpoint": p.get("from_endpoint"),
            "failed": p.get("failed"), "calls_without_lending_logs": p.get("without_lending_logs"),
            "logs_stored": p.get("logs_stored"), "logs_bigquery": p.get("logs_bigquery"),
            "missing_from_stored_logs": p.get("missing_in_stored_logs", {}).get("count"),
            "missing_from_bigquery": p.get("missing_in_bigquery", {}).get("count"),
            "days_beyond_0.1%": len(p.get("days_beyond_tolerance", [])),
            "gib_billed": gib(int((src_man.get("params", {}).get("job") or {}).get("bytes_billed") or 0)),
        })
    duplicates = sum(1 for n in seen.values() if n > 1)
    beyond = [d for d in days if d["beyond 0.1%"]]
    n_missing_stored = sum(r["missing_from_stored_logs"] or 0 for r in by_month)
    n_missing_bq = sum(r["missing_from_bigquery"] or 0 for r in by_month)
    price = settings.bigquery.price_usd_per_tib if settings.bigquery else 6.25
    checks += [
        {"check": "every month with stored lending logs has R13, built from BigQuery's stored answer",
         "pass": not absent and bool(months),
         "detail": f"{len(months) - len(absent)} of {len(months)} months" + (f"; missing: {', '.join(absent[:12])}"
                                                                            if absent else "")},
        {"check": "R13 was built from the stored logs as they are now (rerun `ch1runs tx-meta` after `logs` or "
                  "`comet-logs` rebuilt a month)", "pass": not stale,
         "detail": "all current" if not stale else f"stale: {', '.join(stale[:12])}"},
        {"check": "every transaction of the stored lending logs is in R13", "pass": not not_in_r13,
         "detail": "all" if not not_in_r13 else f"{sum(r['transactions'] for r in not_in_r13)} missing"},
        {"check": "one row per transaction", "pass": duplicates == 0,
         "detail": f"{len(seen)} transactions" + (f"; {duplicates} more than once" if duplicates else "")},
        {"check": "no lending log missing from the stored logs (BigQuery's logs and the receipts read from the "
                  "endpoint, against chunks 2 and 4)", "pass": n_missing_stored == 0,
         "detail": f"{n_missing_stored} missing" + (": fetch those months again with `ch1runs logs --force` or "
                                                     "`comet-logs --force`, then rerun `tx-meta`"
                                                     if n_missing_stored else "")},
        {"check": "daily counts of lending logs match BigQuery within 0.1% (Experimental design v2, coverage)",
         "pass": not beyond,
         "detail": f"{n_days} days; {len(days)} differ, "
                   f"{len(beyond)} by more than 0.1%; {n_missing_bq} stored logs missing from BigQuery"},
        {"check": f"{SAMPLE} transactions a month (or all, if fewer), chosen by hash, were read from the endpoint "
                  "and agreed with BigQuery in every field (`tx-meta` stops at a disagreement)",
         "pass": not sampled_short,
         "detail": "every month" if not sampled_short else f"sample incomplete: {', '.join(sampled_short[:12])}"},
    ]
    for name in ("a transaction with lending logs did not succeed", "gas used above the gas limit",
                 "effective gas price below the base fee",
                 "effective gas price is not base fee + min(priority cap, fee cap - base fee)"):
        checks.append({"check": f"no row where {name}", "pass": rule_counts[name] == 0,
                       "detail": f"{rule_counts[name]} rows"})
    spend = [{"months": len(by_month), "gib_billed": gib(billed),
              "usd_at_list_price": round(billed / (1 << 40) * price, 2)}]
    return _write(settings, "chunk6_tx_meta", "Chunk 6: transaction metadata (R13)", checks, {
        "Transactions and logs by month": by_month,
        "Days whose counts of lending logs differ (stored logs against BigQuery)": days,
        "Logs missing from the stored logs (first 20 a month)": missing_stored,
        "Stored logs missing from BigQuery (first 20 a month)": missing_bq,
        "Transactions of the stored logs missing from R13": not_in_r13,
        "Rows breaking a rule (first 5 a month and rule)": inconsistent,
        "BigQuery spend (R13 queries)": spend,
    })
