"""Checks for chunk 7's ledger (D1), and the sample of routed withdrawals for the hand audit.

`ch1runs qa ledger` writes reports/qa/chunk7_ledger.md (and .json). The design's two checks gate D1 and D2:

* Supply reconciliation: the wallets' scaled aToken balances add up to the scaled total supply that R05 read
  at every hour, exactly (Aave Core, Aave Prime, SparkLend); the debt tokens' too. Compound v3's principals
  are checked against R07's total supply base, within a tolerance (ledger_comet.py explains why).
* Attribution: 100 routed withdrawals chosen at random, checked by hand on Etherscan, all correct. `ch1runs
  ledger-audit` writes the sample (reports/ledger/attribution_audit.csv) once; the checker fills in the
  `correct` column, and this check passes when all 100 say yes.

The other checks read what the build recorded in each month's manifest: every balance increase an event
reported matched the ledger's own balance, every Mint and Burn matched a pool action, no balance went below
zero, and every month was built from its current inputs and the rounding settled for its tokens.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
from collections import Counter
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.decode import R03
from ch1runs.ledger import (
    D1,
    D1_STATE,
    D1_TOTALS,
    DEC,
    ERAS_FILE,
    RAY,
    TokenBook,
    _chain,
    _month_blocks,
    _month_paths,
    _rounding_in,
    load_verdicts,
)
from ch1runs.ledger_comet import TOLERANCE as COMET_TOLERANCE
from ch1runs.qa import _write
from ch1runs.state import TABLE as R05
from ch1runs.util import iter_months

log = logging.getLogger("ch1runs.qa")

AUDIT_FILE = ("ledger", "attribution_audit.csv")
AUDIT_SIZE = 100
AUDIT_SEED = "ch1runs D1 attribution audit"
AUDIT_COLUMNS = ["n", "market", "reserve", "hour_utc", "block_number", "transaction_hash", "etherscan", "owner",
                 "routed_via", "receiver_of_underlying", "tx_from", "atokens", "correct", "note"]
PROBLEMS = ("balance_increase_mismatch", "unmatched", "negative_balance", "no_scaled_balance_fits",
            "transfer_fits_neither_rounding", "amount_outside_rounding")


def _month_of(path) -> str:
    return next(p.split("=", 1)[1] for p in path.parts if p.startswith("month="))


# ---------------------------------------------------------------------------- reconciliation

def _reconcile_month(store, market: str, month: str) -> tuple[list[dict], Counter, list[dict]]:
    """Ledger totals against R05 for one month: per (reserve, token type) the hours compared and the largest
    difference, and the first mismatches."""
    tp, rp = store.partition(D1_TOTALS, market=market, month=month), store.partition(R05, market=market, month=month)
    if not (tp.is_file() and rp.is_file()):
        return [], Counter(), []
    totals = store.read(tp, columns=["snapshot_utc", "token", "token_type", "reserve", "scaled_total"])
    r05 = store.read(rp, columns=["snapshot_utc", "reserve", "a_token", "variable_debt_token", "scaled_a_token_supply",
                                  "scaled_variable_debt_supply", "failed_reads"])
    failed = r05["failed_reads"].to_pylist()
    rows, skipped, mismatches = [], Counter(), []
    for kind, token_col, value_col, code in (("atoken", "a_token", "scaled_a_token_supply", "as"),
                                             ("vdebt", "variable_debt_token", "scaled_variable_debt_supply", "ds")):
        ok = pa.array([not (f and code in f.split(",")) for f in failed])
        skipped[kind] += len(failed) - int(pc.sum(pc.cast(ok, pa.int64())).as_py() or 0)
        want = r05.filter(ok).select(["snapshot_utc", token_col, value_col]).rename_columns(
            ["snapshot_utc", "token", "onchain"])
        want = want.set_column(2, "onchain", pc.cast(want["onchain"], DEC))
        have = totals.filter(pc.equal(totals["token_type"], kind))
        joined = have.join(want, ["snapshot_utc", "token"], join_type="inner")
        if not joined.num_rows:
            continue
        wide = pa.decimal256(40, 0)
        diff = pc.subtract(joined["scaled_total"].cast(wide), joined["onchain"].cast(wide))
        joined = joined.append_column("difference", diff)
        for r in joined.group_by(["reserve", "token_type"]).aggregate([("difference", "min"), ("difference", "max"),
                                                                        ("snapshot_utc", "count")]).to_pylist():
            rows.append({"reserve": r["reserve"], "token_type": r["token_type"], "hours": r["snapshot_utc_count"],
                         "min_difference": int(r["difference_min"]), "max_difference": int(r["difference_max"])})
        bad = joined.filter(pc.not_equal(joined["difference"], pa.scalar(0, wide)))
        for r in bad.slice(0, 5).to_pylist():
            mismatches.append({"market": market, "month": month, "hour": str(r["snapshot_utc"]),
                               "reserve": r["reserve"], "token_type": r["token_type"], "ledger": str(r["scaled_total"]),
                               "onchain": str(r["onchain"]), "difference": str(r["difference"])})
        skipped[f"{kind}_mismatched_hours"] += bad.num_rows
    return rows, skipped, mismatches


# ---------------------------------------------------------------------------- the audit sample

def _symbols(store) -> dict[tuple[str, str], tuple[str, int]]:
    path = store.file("registry", "reserves.parquet")
    if not path.is_file():
        return {}
    return {(r["market"], r["reserve"]): (r["symbol"], int(r["decimals"] or 0)) for r in store.read(path).to_pylist()}


def _audit_key(tx: str, log_index: int, part: int) -> str:
    return hashlib.sha256(f"{AUDIT_SEED}:{tx}:{log_index}:{part}".encode()).hexdigest()


def audit_candidates(store, markets: list[str] | None = None) -> list[dict[str, Any]]:
    """Every routed withdrawal in the Aave-family ledgers, each with its sampling key."""
    out = []
    for path in store.files(D1):
        market = next(p.split("=", 1)[1] for p in path.parts if p.startswith("market="))
        if markets and market not in markets:
            continue
        tab = store.read(path)
        tab = tab.filter(pc.and_(pc.equal(tab["channel"], "withdrawal"), pc.invert(pc.is_null(tab["routed_via"]))))
        for r in tab.to_pylist():
            r["key"] = _audit_key(r["transaction_hash"], r["log_index"], r["part"])
            out.append(r)
    return out


def write_audit_sample(settings, store) -> dict[str, Any]:
    """Write the sample of routed withdrawals for the hand audit, unless one exists (a checked sample is never
    overwritten)."""
    path = settings.reports_dir.joinpath(*AUDIT_FILE)
    if path.is_file():
        return {"status": "exists", "path": str(path), **audit_status(settings, store)}
    candidates = audit_candidates(store)
    if not candidates:
        raise SystemExit("no routed withdrawals in D1: build the ledger first (`ch1runs ledger`).")
    chosen = sorted(candidates, key=lambda r: r["key"])[:AUDIT_SIZE]
    chosen.sort(key=lambda r: (r["block_number"], r["log_index"], r["part"]))
    symbols = _symbols(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=AUDIT_COLUMNS)
        w.writeheader()
        for n, r in enumerate(chosen, 1):
            symbol, decimals = symbols.get((r["market"], r["reserve"]), (None, 0))
            tokens = abs(int(r["scaled_change"])) * int(r["index"]) / RAY / 10**decimals
            w.writerow({"n": n, "market": r["market"], "reserve": symbol or r["reserve"],
                        "hour_utc": str(r["hour_utc"]), "block_number": r["block_number"],
                        "transaction_hash": r["transaction_hash"],
                        "etherscan": f"https://etherscan.io/tx/{r['transaction_hash']}", "owner": r["owner"],
                        "routed_via": r["routed_via"], "receiver_of_underlying": r["counterparty"],
                        "tx_from": r["tx_from"], "atokens": f"{tokens:.6g}", "correct": "", "note": ""})
    notes = path.with_suffix(".md")
    notes.write_text(AUDIT_NOTES.format(size=len(chosen), candidates=len(candidates)))
    return {"status": "written", "path": str(path), "rows": len(chosen), "candidates": len(candidates)}


AUDIT_NOTES = """# Attribution audit (Experimental design v2, D1)

{size} routed withdrawals, drawn at random (by hash, so the draw can be repeated) from the {candidates} in the
ledger. For each row of attribution_audit.csv:

1. Open the `etherscan` link and look at the ERC-20 transfers of the transaction.
2. Check that the aToken of `reserve` moved from `owner` to `routed_via`, and that `routed_via` then
   withdrew it (aTokens burnt: a transfer to the zero address; the underlying sent to `receiver_of_underlying`)
   in the same transaction, for about `atokens` tokens.
3. Write `yes` in `correct` if `owner` is the wallet whose aTokens left, `no` otherwise, and say why in `note`.

`ch1runs qa ledger` passes the attribution check when every row says yes. Do not reorder or delete rows: a
new sample is drawn only if this file is moved away.
"""


def audit_status(settings, store) -> dict[str, Any]:
    path = settings.reports_dir.joinpath(*AUDIT_FILE)
    if not path.is_file():
        return {"rows": 0, "checked": 0, "correct": 0, "wrong": 0, "missing_from_ledger": 0}
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    answers = [str(r.get("correct", "")).strip().lower() for r in rows]
    present = set()
    wanted = {r["transaction_hash"] for r in rows}
    for path_d1 in store.files(D1):
        tab = store.read(path_d1, columns=["transaction_hash", "owner", "routed_via", "channel"])
        tab = tab.filter(pc.is_in(tab["transaction_hash"], pa.array(sorted(wanted))))
        for r in tab.to_pylist():
            if r["channel"] == "withdrawal" and r["routed_via"]:
                present.add((r["transaction_hash"], r["owner"], r["routed_via"]))
    missing = sum((r["transaction_hash"], r["owner"], r["routed_via"]) not in present for r in rows)
    return {"rows": len(rows), "checked": sum(a in ("yes", "no") for a in answers),
            "correct": answers.count("yes"), "wrong": answers.count("no"), "missing_from_ledger": missing}


# ---------------------------------------------------------------------------- the checks

def _qa_comet(settings, store, missing: list, stale: list) -> tuple[list[dict], int]:
    """Compound v3 markets: months built from current inputs, the stats the build recorded, the reconciliation."""
    from ch1runs.comet import R06, R07
    from ch1runs.ledger_comet import _chain as comet_chain
    from ch1runs.ledger_comet import reconcile_comet
    from ch1runs.timeindex import TABLE as R01
    from ch1runs.tx_meta import R13
    from ch1runs.util import next_month_start

    rows, negative = [], 0
    for market in sorted(settings.comets):
        months = iter_months(settings.comet_history_start or settings.index_start, settings.extraction_end)
        present = [m for m in months if store.is_complete(store.partition(R06, market=market, month=m))]
        if not present:
            continue
        if not store.partition(D1, market=market, month=present[0]).is_file():
            missing.append(f"{market} (not built)")
            continue
        months = months[months.index(present[0]):]
        chain, stats = "", Counter()
        for month in months:
            nxt = next_month_start(month).strftime("%Y-%m")
            paths = {"R06": store.partition(R06, market=market, month=month), "R07": store.partition(R07, month=month),
                     "R07_next": store.partition(R07, month=nxt), "R13": store.partition(R13, month=month),
                     "R01": store.partition(R01, month=month)}
            chain = comet_chain(chain, market, month, {k: store.manifest(q).get("sha256") for k, q in paths.items()})
            outs = [store.partition(t, market=market, month=month) for t in (D1, D1_STATE, D1_TOTALS)]
            if not all(q.is_file() for q in outs):
                missing.append(f"{market} {month}")
                continue
            if any(store.manifest(q).get("params", {}).get("chain") != chain for q in outs):
                stale.append(f"{market} {month}")
            stats.update(store.manifest(outs[0]).get("params", {}).get("stats", {}))
        negative += stats.get("negative_balance", 0)
        rows.append({**reconcile_comet(store, market), "events_exact_index": stats.get("events_exact_index", 0),
                     "events_interpolated_index": stats.get("events_interpolated_index", 0),
                     "whole_balances_left": stats.get("whole_balance_left", 0),
                     "rounding_corrections": stats.get("rounding_corrections", 0),
                     "rounding_correction_units": stats.get("rounding_correction_units", 0),
                     "negative_balance": stats.get("negative_balance", 0)})
    return rows, negative


def qa_ledger(settings, store) -> bool:
    from ch1runs.registry import Registry
    from ch1runs.timeindex import HourIndex

    registry = Registry.from_store(store)
    hour_index = HourIndex.from_store(store)
    verdicts = load_verdicts(store)
    eras_path = store.file(*ERAS_FILE)
    eras_rows = store.read(eras_path).to_pylist() if eras_path.is_file() else []
    checks: list[dict[str, Any]] = []
    by_market, recon_rows, mismatches, problems, eras_table = [], [], [], [], []
    stale, missing, totals = [], [], Counter()
    routers: Counter = Counter()
    aave_markets = [m for m in registry.markets() if m in settings.markets]
    for market in aave_markets:
        months = iter_months(settings.history_start, settings.extraction_end)
        present = [m for m in months if store.is_complete(store.partition(R03, market=market, month=m))]
        if not present:
            continue
        book = TokenBook.from_store(store, registry, market, verdicts.get(market))
        months = months[months.index(present[0]):]
        chain, channels, stats = "", Counter(), Counter()
        rows_total = 0
        recon: dict[tuple[str, str], dict] = {}
        for month in months:
            paths = _month_paths(store, market, month)
            inputs = {k: store.manifest(p).get("sha256") for k, p in paths.items()}
            blocks = _month_blocks(hour_index, month)
            chain = _chain(chain, market, month, inputs, _rounding_in(book, blocks) if blocks else [])
            outs = [store.partition(t, market=market, month=month) for t in (D1, D1_STATE, D1_TOTALS)]
            if not all(p.is_file() for p in outs):
                missing.append(f"{market} {month}")
                continue
            man = store.manifest(outs[0])
            if any(store.manifest(p).get("params", {}).get("chain") != chain for p in outs):
                stale.append(f"{market} {month}")
            p = man.get("params", {})
            rows_total += int(p.get("rows") or 0)
            channels.update(p.get("channels", {}))
            stats.update(p.get("stats", {}))
            for kind, examples in p.get("problems", {}).items():
                problems += [{"market": market, "month": month, "problem": kind, **{k: str(v) for k, v in e.items()}}
                             for e in examples[:3]]
            for r in p.get("routers", []):
                routers[(market, r["channel"], r["router"])] += int(r["rows"])
            rows, skipped, bad = _reconcile_month(store, market, month)
            totals.update(skipped)
            mismatches += bad
            for r in rows:
                key = (r["reserve"], r["token_type"])
                agg = recon.setdefault(key, {"market": market, "reserve": r["reserve"], "token_type": r["token_type"],
                                             "hours": 0, "min_difference": 0, "max_difference": 0})
                agg["hours"] += r["hours"]
                agg["min_difference"] = min(agg["min_difference"], r["min_difference"])
                agg["max_difference"] = max(agg["max_difference"], r["max_difference"])
        symbols = {r["reserve"]: r["symbol"] for r in registry.reserves(market)}
        for agg in recon.values():
            recon_rows.append({**agg, "symbol": symbols.get(agg["reserve"])})
        for e in eras_rows:
            if e["market"] == market and (json.loads(e["evidence"]) or e["era"]):
                eras_table.append({"market": market, "token": e["token"], "symbol": symbols.get(e["reserve"]),
                                   "token_type": e["token_type"], "era": e["era"], "from_block": e["from_block"],
                                   "rounding": e["rounding"], "decided_by": e["decided_by"], "evidence": e["evidence"]})
        by_market.append({"market": market, "months": len(months), "rows": rows_total,
                          **{k: stats.get(k, 0) for k in PROBLEMS},
                          "routed_withdrawals": stats.get("routed_withdrawal", 0),
                          "routed_deposits": stats.get("routed_deposit", 0),
                          "channels": ", ".join(f"{k} {v}" for k, v in sorted(channels.items()))})
    comet_rows, comet_negative = _qa_comet(settings, store, missing, stale)
    n = {k: sum(r[k] for r in by_market) for k in PROBLEMS}
    a_hours = sum(r["hours"] for r in recon_rows if r["token_type"] == "atoken")
    d_hours = sum(r["hours"] for r in recon_rows if r["token_type"] == "vdebt")
    a_bad, d_bad = totals["atoken_mismatched_hours"], totals["vdebt_mismatched_hours"]
    audit = audit_status(settings, store)
    checks += [
        {"check": "every month of every market with decoded logs has its ledger, built from its current inputs and the "
                  "settled rounding (rerun `ch1runs ledger` after any earlier step changed a month)",
         "pass": bool(by_market or comet_rows) and not missing and not stale,
         "detail": f"{len(by_market) + len(comet_rows)} markets"
                   + (f"; missing: {', '.join(missing[:6])}" if missing else "")
                   + (f"; stale: {', '.join(stale[:6])}" if stale else "")},
        {"check": "supply reconciliation: wallets' scaled aToken balances sum to R05's scaled total supply at every "
                  "hour, exactly (Experimental design v2)", "pass": a_hours > 0 and a_bad == 0,
         "detail": f"{a_hours} reserve-hours compared, {a_bad} differ; {totals['atoken']} hours R05 could not read"},
        {"check": "debt reconciliation: wallets' scaled variable debt sums to R05's scaled variable debt at every "
                  "hour, exactly", "pass": d_hours > 0 and d_bad == 0,
         "detail": f"{d_hours} reserve-hours compared, {d_bad} differ; {totals['vdebt']} hours R05 could not read"},
        {"check": "every balance increase an event reported equals the interest the ledger's balance earned",
         "pass": n["balance_increase_mismatch"] == 0, "detail": f"{n['balance_increase_mismatch']} events"},
        {"check": "every Mint and Burn matches the pool action that follows it", "pass": n["unmatched"] == 0,
         "detail": f"{n['unmatched']} events"},
        {"check": "no balance below zero", "pass": n["negative_balance"] == 0,
         "detail": f"{n['negative_balance']} events"},
        {"check": "every v3.5 event fits a scaled balance", "pass": n["no_scaled_balance_fits"] == 0,
         "detail": f"{n['no_scaled_balance_fits']} events"},
        {"check": "every rounding test fits one of the two rules (half up to v3.4; v3.5's)",
         "pass": n["transfer_fits_neither_rounding"] == 0 and n["amount_outside_rounding"] == 0,
         "detail": f"{n['transfer_fits_neither_rounding']} transfers, {n['amount_outside_rounding']} amounts"},
        {"check": "Compound v3: the accounts' supply principals sum to R07's total supply base within "
                  f"{COMET_TOLERANCE:g} of it at every hour (between R07's hourly reads the index follows utilisation)",
         "pass": all(r["hours_beyond_tolerance"] == 0 for r in comet_rows),
         "detail": "; ".join(f"{r['market']}: {r['hours']} hours, at most {r['max_share_apart']:.2g} apart"
                             for r in comet_rows) or "no Compound v3 ledger"},
        {"check": "Compound v3: no principal below zero by more than the index's possible error allows",
         "pass": comet_negative == 0,
         "detail": f"{comet_negative} events"},
        {"check": f"attribution: {AUDIT_SIZE} random routed withdrawals checked by hand on Etherscan, all correct "
                  "(Experimental design v2; `ch1runs ledger-audit` writes the sample)",
         "pass": audit["rows"] == AUDIT_SIZE and audit["correct"] == AUDIT_SIZE and not audit["missing_from_ledger"],
         "detail": f"{audit['checked']} of {audit['rows'] or AUDIT_SIZE} checked, {audit['correct']} correct, "
                   f"{audit['wrong']} wrong" + (f"; {audit['missing_from_ledger']} no longer in the ledger"
                                                if audit["missing_from_ledger"] else "")},
    ]
    top = [{"market": m, "channel": c, "routed_via": a, "rows": k} for (m, c, a), k in routers.most_common(20)]
    return _write(settings, "chunk7_ledger", "Chunk 7: ledger of balance changes (D1)", checks, {
        "Markets": by_market,
        "Compound v3 markets": comet_rows,
        "Reconciliation by reserve (difference = ledger minus R05, in scaled units)": sorted(
            recon_rows, key=lambda r: (r["market"], r["symbol"] or "", r["token_type"])),
        "Hours whose totals differ (first 5 a month)": mismatches,
        "Routers (contracts the most routed rows passed through)": top,
        "Implementation eras and their rounding": eras_table,
        "Problems (first 3 a month and kind)": problems,
    })
