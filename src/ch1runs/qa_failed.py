"""Checks for chunk 11's R14, the withdrawals that failed (failed.py), and for A5's reading of it (decided with the
author on 29 October 2026, docs/decisions.md).

`ch1runs qa failed` writes reports/qa/chunk11_failed.md (and .json). It reads R14, the manifests of its stored
answers, D6_pools and D6_state (utilisation and spare cash: the pools' state, no outcome and no shock) and the
registry's decimals. The checks:

* R14's months are the design's, every month of the extraction window in which a lending or low-utilisation pool
  passed 95% utilisation in an hour, and no other;
* each month is built from its stored answer under the current rules (`failed.RULES`), and every answer is the same
  query: the code's SQL (for one of the column layouts `traces` can have), with the same dataset, pools and
  selectors, the month's own bounds, and the revert data, which A5 reads;
* no row is malformed, every row is a failed withdrawal (the call failed, or its transaction did), and only a call
  that failed itself has revert data and a reason (rules 2);
* A5's reading: on the Aave-family Pools, the calls that failed with `Panic(0x11)` and stated an amount asked for
  more than D6_state's spare cash at the hour's start at least half the time, and each refusal that is the owner's
  own (health factor, balance, a zero amount, the LTV) at most a tenth of the time, where it has 20 such calls or
  more.

Tables: R14 month by month (the pools above 95%, the calls and how they failed), and the calls that failed themselves
by protocol and cause, pooled over the months, with how many stated an amount and the share of those above the spare
cash. Nothing is shown by pool or by hour: A5's outcomes are built from R14.
"""

from __future__ import annotations

import functools
import itertools
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs import failed as F
from ch1runs.qa import _write
from ch1runs.storage import sha256_text

NAME = "chunk11_failed"
CASH = "Panic(0x11)"                 # how an Aave-family Pool fails a withdrawal above its cash (A5)
OWN = {"26": "a zero amount", "InvalidAmount()": "a zero amount",           # the owner's own refusals: Aave's
       "32": "balance", "NotEnoughAvailableUserBalance()": "balance",       # codes before July 2025, its custom
       "35": "health factor", "HealthFactorLowerThanLiquidationThreshold()": "health factor",  # errors after
       "57": "LTV", "LtvValidationFailed()": "LTV"}
CASH_SHARE = 0.5                     # A5's cause: at least this share above the spare cash
OWN_SHARE = 0.1                      # each of the owner's own refusals: at most this share
OWN_MIN = 20                         # ... where it has this many calls with an amount, matched to D6_state
TOP = 12                             # causes shown a protocol; the rest are "other"
COLUMNS = ["market", "block_timestamp", "asset", "amount", "withdraw_all", "base_asset", "direct", "call_failed",
           "tx_failed", "error", "revert_data", "reason", "malformed"]
STATE_COLUMNS = ["reserve", "hour_utc", "spare_cash"]


def _month(path) -> str:
    return dict(p.split("=", 1) for p in path.parts if "=" in p)["month"]


def cause(reason: str | None, error: str | None) -> str:
    """A failed call's cause for the tables: Panic(0x11), one of the owner's own refusals, else the reason as R14
    names it; a call with no revert data, by its error (out of gas, or none given)."""
    if reason is None:
        return "out of gas" if (error or "").strip().lower() == "out of gas" else "no revert data"
    return OWN.get(reason, reason)


@functools.lru_cache(maxsize=8)
def sql_hashes(dataset: str, revert_data: bool) -> frozenset[str]:
    """The SHA-256s of the code's query (failed.query_sql) for every column layout `traces` can have."""
    keys = list(F.TRACE_COLUMNS)
    out = set()
    for combo in itertools.product(*(F.TRACE_COLUMNS[k] for k in keys)):
        for output in (F.OUTPUT_COLUMN if revert_data else ("",)):
            cols = {**dict(zip(keys, combo, strict=True)), "output": output}
            out.add(sha256_text(F.query_sql(dataset, cols, revert_data)))
    return frozenset(out)


def _decimals(store) -> dict[tuple[str, str], int]:
    """(market, token) -> decimals: the Aave-family reserves, and each Compound v3 market's base token."""
    out: dict[tuple[str, str], int] = {}
    path = store.file("registry", "reserves.parquet")
    if path.is_file():
        for r in store.read(path, columns=["market", "reserve", "decimals"]).to_pylist():
            if r["decimals"] is not None:
                out[(r["market"], r["reserve"].lower())] = int(r["decimals"])
    path = store.file("registry", "comet_markets.parquet")
    if path.is_file():
        for r in store.read(path, columns=["market", "base_token", "base_decimals"]).to_pylist():
            if r["base_decimals"] is not None:
                out[(r["market"], r["base_token"].lower())] = int(r["base_decimals"])
    return out


def _spare_cash(store, market: str, month: str) -> dict[tuple[str, int], float]:
    """(reserve, hour as Unix seconds) -> D6_state's spare cash at the hour's start, in tokens."""
    path = store.partition(F.D6_STATE, market=market, month=month)
    if not path.is_file():
        return {}
    t = store.read(path, columns=STATE_COLUMNS)
    hours = pc.cast(pc.cast(t["hour_utc"], pa.timestamp("s", tz="UTC")), pa.int64()).to_pylist()
    return {(str(r).lower(), int(h)): c for r, h, c in zip(t["reserve"].to_pylist(), hours,
                                                           t["spare_cash"].to_pylist(), strict=True)
            if h is not None and c is not None and np.isfinite(c)}


def _protocol(settings, market: str) -> str:
    if market in settings.markets:
        return "Aave family"
    return "Compound v3" if market in settings.comets else "other"


def qa_failed(settings, store) -> bool:
    if not store.files(F.R14):
        raise SystemExit("R14 missing: run `ch1runs failed-withdrawals` first (chunk 11)")
    want = F.full_months(store, settings)
    parts = {_month(p): p for p in store.files(F.R14)}
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}

    # -- the months
    missing, extra = sorted(set(want) - set(parts)), sorted(set(parts) - set(want))
    checks.append({"check": "R14's months are the design's: every month of the extraction window in which a lending "
                            "or low-utilisation pool passed 95% utilisation in an hour (D6_state, D6_pools), and no "
                            "other",
                   "pass": not missing and not extra,
                   "detail": (f"missing: {', '.join(missing)}; " if missing else "")
                             + (f"not the design's: {', '.join(extra)}" if extra else f"{len(parts)} months")})

    # -- built from the answers, under the current rules; one query
    no_answer, stale, keys = [], [], {}
    for m, out in sorted(parts.items()):
        src = store.partition(F.SOURCE, month=m)
        if not src.is_file():
            no_answer.append(m)
            continue
        expect = {"month": m, "rules": F.RULES, "answer_sha256": store.manifest(src).get("sha256")}
        if not store.is_complete(out, expect):
            stale.append(m)
        keys[m] = store.manifest(src).get("params", {}).get("query_key", {})
    checks.append({"check": f"every month of R14 is built from its stored answer under the current rules (rules "
                            f"{F.RULES})",
                   "pass": not no_answer and not stale,
                   "detail": (f"no stored answer: {', '.join(no_answer)}; " if no_answer else "")
                             + (f"stale (`ch1runs failed-withdrawals --force` rebuilds them, no query): "
                                f"{', '.join(stale)}" if stale else f"{len(parts) - len(no_answer)} months")})
    tgts = F.targets(settings)
    now = {"targets": [t.address for t in tgts], "selectors": sorted({s for t in tgts for s in t.functions})}
    odd = []
    for m, k in keys.items():
        start, stop = F.bounds(settings, m)
        problems = [f for f in ("targets", "selectors") if k.get(f) != now[f]]
        if (k.get("start"), k.get("stop")) != (start.isoformat(), stop.isoformat()):
            problems.append("bounds")
        if settings.bigquery is None or k.get("dataset") != settings.bigquery.dataset:
            problems.append("dataset")
        if k.get("sql_sha256") not in sql_hashes(k.get("dataset") or "", bool(k.get("revert_data"))):
            problems.append("SQL")
        if problems:
            odd.append(f"{m} ({', '.join(problems)})")
    checks.append({"check": "every answer is the code's query: its SQL (for one of the column layouts of `traces`), "
                            "the configured dataset, every market's pool and withdrawal selectors, and the month's "
                            "bounds",
                   "pass": bool(keys) and not odd,
                   "detail": "; ".join(odd) or f"{len(keys)} answers"})
    plain = sorted(m for m, k in keys.items() if not k.get("revert_data"))
    checks.append({"check": "every answer has the revert data, from which A5 reads the failures for want of cash",
                   "pass": bool(keys) and not plain,
                   "detail": f"without: {', '.join(plain)}" if plain else f"{len(keys)} answers"})

    # -- the rows, and A5's reading
    decimals = _decimals(store)
    by_month, malformed, not_failed, stray = [], 0, 0, 0
    tally: dict[tuple[str, str], Counter] = defaultdict(Counter)
    unnamed: Counter = Counter()
    for m, path in sorted(parts.items()):
        t = store.read(path, columns=COLUMNS).to_pylist()
        cash_by_market: dict[str, dict] = {}
        for r in t:
            malformed += bool(r["malformed"])
            not_failed += not (r["call_failed"] or r["tx_failed"])
            stray += (not r["call_failed"]) and (r["revert_data"] is not None or r["reason"] is not None)
            if not r["call_failed"]:
                continue
            c = cause(r["reason"], r["error"])
            if c.startswith("0x") and len(c) == 10:
                unnamed[c] += 1
            key = (_protocol(settings, r["market"]), c)
            n = tally[key]
            n["calls"] += 1
            if r["amount"] is None or r["withdraw_all"] or r["base_asset"] is False:
                continue
            n["with an amount"] += 1
            dec = decimals.get((r["market"], (r["asset"] or "").lower()))
            if r["market"] not in cash_by_market:
                cash_by_market[r["market"]] = _spare_cash(store, r["market"], m)
            hour = int(r["block_timestamp"].timestamp()) // 3600 * 3600
            spare = cash_by_market[r["market"]].get(((r["asset"] or "").lower(), hour))
            if dec is None or spare is None:
                continue
            n["matched"] += 1
            n["above"] += int(r["amount"]) / 10 ** dec > spare
        by_month.append({"month": m, "pools above 95%": ", ".join(want.get(m, [])) or "none",
                         "calls": len(t), "failed themselves": sum(bool(r["call_failed"]) for r in t),
                         "only the transaction failed": sum(bool(r["tx_failed"] and not r["call_failed"]) for r in t),
                         "through contracts": sum(not r["direct"] for r in t),
                         "malformed": sum(bool(r["malformed"]) for r in t)})
    checks.append({"check": "no row is malformed (each call's function, asset, amount, owner, receiver and place in "
                            "its transaction read)", "pass": malformed == 0,
                   "detail": f"{malformed} malformed of {sum(r['calls'] for r in by_month)}"})
    checks.append({"check": "every row is a failed withdrawal: the call failed, or its transaction did",
                   "pass": not_failed == 0, "detail": f"{not_failed} rows that neither did"})
    checks.append({"check": "only a call that failed itself has revert data and a reason (rules 2: a call that went "
                            "through in a failed transaction returned its amount)", "pass": stray == 0,
                   "detail": f"{stray} calls that went through with revert data or a reason"})

    cash = tally.get(("Aave family", CASH), Counter())
    share = cash["above"] / cash["matched"] if cash["matched"] else None
    own = {c: tally.get(("Aave family", c), Counter()) for c in sorted(set(OWN.values()))}
    own_bad = [f"{c} ({n['above']} of {n['matched']})" for c, n in own.items()
               if n["matched"] >= OWN_MIN and n["above"] / n["matched"] > OWN_SHARE]
    own_shares = [f"{c} {n['above'] / n['matched']:.0%} of {n['matched']}" for c, n in own.items() if n["matched"]]
    checks.append({"check": f"A5's reading: on the Aave-family Pools, the calls that failed with {CASH} and stated an "
                            f"amount asked for more than D6_state's spare cash at the hour's start at least "
                            f"{CASH_SHARE:.0%} of the time, and each of the owner's own refusals (health factor, "
                            f"balance, a zero amount, the LTV) at most {OWN_SHARE:.0%} of the time where it has "
                            f"{OWN_MIN} or more",
                   "pass": (share is None or share >= CASH_SHARE) and not own_bad,
                   "detail": (f"{CASH}: none with an amount matched to D6_state" if share is None else
                              f"{CASH}: {share:.0%} of {cash['matched']} above")
                             + (f"; the owner's own: {', '.join(own_shares)}" if own_shares else "")
                             + (f"; too often above: {', '.join(own_bad)}" if own_bad else "")})

    rows = []
    for proto in sorted({p for p, _ in tally}):
        mine = sorted(((c, n) for (p, c), n in tally.items() if p == proto), key=lambda x: -x[1]["calls"])
        rest = Counter()
        for i, (c, n) in enumerate(mine):
            if i < TOP:
                rows.append(_cause_row(proto, c, n))
            else:
                rest.update(n)
        if rest:
            rows.append(_cause_row(proto, f"other ({len(mine) - TOP} causes)", rest))
    tables["R14 month by month"] = by_month
    tables["the calls that failed themselves, by protocol and cause (all months)"] = rows
    tables["reasons not named (selectors of errors not in failed.ERRORS)"] = [
        {"selector": s, "calls": n} for s, n in unnamed.most_common(TOP)]
    return _write(settings, NAME, "Chunk 11: R14, the withdrawals that failed, and A5's reading of it", checks,
                  tables)


def _cause_row(protocol: str, name: str, n: Counter) -> dict[str, Any]:
    return {"protocol": protocol, "cause": name, "calls": n["calls"], "with an amount": n["with an amount"],
            "matched to D6_state": n["matched"],
            "above the spare cash": f"{n['above'] / n['matched']:.0%}" if n["matched"] else ""}
