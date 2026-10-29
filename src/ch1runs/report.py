"""The data report for the freeze (gate G1; Experimental design v2, W9: "data report; freeze v2.0").

`ch1runs report` writes reports/data_report.md (and .json) from what is already there: the QA reports in
reports/qa/, the manifest of every table, the hand checks' worksheets in reports/hand_checks/ and
docs/decisions.md. It reads no table and changes nothing, so it can be run at any time; run `ch1runs qa all` first
so that the QA reports describe the data as they are.

What it says:

* the study window and the code: the versions and commits that built the data, and the files built from a tree
  with uncommitted changes;
* every table: files, rows, bytes, months, and when it was last built;
* every QA report: whether it passes, and whether a file it checks was built after it was written (stale);
* the design's eleven checks ("passing all eleven freezes data v2.0"), each with the QA checks that carry it, and
  for the exposure shares the hand check of the largest collateral;
* the hand checks: the routed withdrawals (chunk 7), the pure suppliers (chunk 8, from the endpoint), the largest
  collateral (D4) and the deposit addresses (D6), each against its pass rule;
* the open questions and known gaps of docs/decisions.md;
* whether the data may be frozen: every QA report passes and is current, the eleven checks are met and the hand
  checks pass. Then `ch1runs checksums` and a git tag freeze them (docs/pipeline.md, the freeze).

Once frozen, the report and CHECKSUMS.sha256 are what the data tag's message records: `ch1runs report` and `ch1runs
checksums` refuse to write over either while a tag records it (`refuse_frozen`; `--force` writes all the same, and
the data are then frozen again under a new tag).
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ch1runs import __version__
from ch1runs.storage import code_identity, sha256_file
from ch1runs.util import data_tags

log = logging.getLogger("ch1runs.report")

# The QA reports, in the order of the chunks, and the tables each one checks (path prefixes in the data folder): a
# report is stale when one of these files was built after the report was written.
REPORTS: dict[str, tuple[str, ...]] = {
    "chunk1_hour_index": ("raw/R01_",),
    "chunk2_logs": ("source/logs/", "source/registry_logs/", "raw/R02_", "raw/R03_", "raw/R04_",
                    "registry/reserves", "registry/market_addresses"),
    "chunk3_state": ("raw/R05_",),
    "chunk4_comet": ("source/comet_logs/", "raw/R06_", "raw/R07_", "registry/comet_"),
    "chunk4_sky": ("source/sky_logs/", "raw/R08_", "raw/R09_"),
    "chunk5_prices": ("raw/R10_", "raw/R11_", "source/uniswap_v4_logs/", "registry/price_", "registry/balancer_",
                      "registry/chainlink_", "registry/pendle_", "registry/uniswap_v4_"),
    "chunk6_tx_meta": ("raw/R13_", "source/bigquery_tx_meta/"),
    "chunk6_morpho": ("raw/R19_", "source/morpho_logs/"),
    "chunk6_issuance": ("raw/R12_stablecoin_", "source/stablecoin_logs/"),
    "chunk6_governance": ("raw/R18_", "source/governance_"),
    "chunk6_labels": ("raw/R15_", "source/R15_"),
    "chunk6_transfers": ("raw/R12_withdrawal_", "raw/R12_forward_", "source/bigquery_transfers/hop=1/",
                         "source/bigquery_transfers/hop=2/"),
    "chunk7_ledger": ("derived/D1_ledger/", "derived/D1_state/", "derived/D1_hourly_totals/",
                      "derived/D1_token_eras"),
    "chunk8_positions": ("derived/D1_comet_debt", "derived/D2_", "derived/D3_"),
    "chunk9_exposure": ("derived/D4_",),
    "chunk9_returns": ("derived/D5_",),
    "chunk9_panel": ("derived/D6_state/", "derived/D6_outcomes/", "derived/D6_pools", "derived/D6_bot_links"),
    "chunk9_shocks": ("derived/D6_shocks/",),
    "chunk10_destinations": ("raw/R12_exchange_wallets", "raw/R12_destination_probes", "raw/R12_ether_",
                             "source/bigquery_transfers/hop=3/", "derived/D6_deposit_addresses",
                             "derived/D6_destinations/"),
    "chunk11_failed": ("raw/R14_", "source/bigquery_failed/"),
}

# The design's eleven checks (Data collection, part 2), each with the QA checks that carry it: (report, the start
# of the check's text).
DESIGN_CHECKS: list[dict[str, Any]] = [
    {"check": "Supply reconciliation", "gates": "D2",
     "rule": "Wallets' scaled balances sum to scaled total supply at every hour end, to rounding",
     "evidence": [("chunk7_ledger", "supply reconciliation:"),
                  ("chunk7_ledger", "Compound v3: the accounts' supply principals sum"),
                  ("chunk8_positions", "the positions open at each month's end are the ledger's balances")]},
    {"check": "Indexes and rates", "gates": "D6", "rule": "Values from logs equal hourly eth_call values",
     "evidence": [("chunk9_panel", "the design's index and rate check")]},
    {"check": "Spare cash", "gates": "D6",
     "rule": "Supply minus borrows matches the on-chain cash or virtual balance within 0.01%",
     "evidence": [("chunk9_panel", "the design's spare-cash check")]},
    {"check": "Coverage", "gates": "D1",
     "rule": "No missing blocks or hours; daily log counts match BigQuery within 0.1%",
     "evidence": [("chunk1_hour_index", "every grid boundary present"),
                  ("chunk2_logs", "every month has its raw logs"),
                  ("chunk4_comet", "every month after deployment has its raw logs"),
                  ("chunk6_tx_meta", "no lending log missing from the stored logs"),
                  ("chunk6_tx_meta", "daily counts of lending logs match BigQuery within 0.1%")]},
    {"check": "Attribution", "gates": "D1",
     "rule": "100 random routed withdrawals checked by hand on Etherscan, all correct",
     "evidence": [("chunk7_ledger", "attribution: 100 random routed withdrawals"),
                  ("chunk7_ledger", "attribution by router")]},
    {"check": "Pure suppliers", "gates": "D3",
     "rule": "50 random pure-supplier hours show zero debt on all three protocols by eth_call (100 hours under "
             "$1.50, from 25 October)",
     "evidence": [("chunk8_positions", "pure-supplier status both ways")]},
    {"check": "Exchange prices", "gates": "D5",
     "rule": "No gap over an hour; Binance and Coinbase within 0.5% outside named episodes",
     "evidence": [("chunk5_prices", "the series that convert prices into dollars have a price at every hour"),
                  ("chunk5_prices", "WETH, WBTC, USDC, USDT have a dollar price at every hour"),
                  ("chunk5_prices", "Binance and Coinbase within 0.5%")]},
    {"check": "On-chain prices", "gates": "D5",
     "rule": "DEX, oracle and exchange prices within 1% outside named episodes; PT and BTC-wrapper prices "
             "checked against the oracle",
     "evidence": [("chunk5_prices", "no such asset's market price is 10% or more from the median"),
                  ("chunk5_prices", "no such asset's market price is half or twice its oracle price"),
                  ("chunk5_prices", "those that are exchange-priced or stablecoins: median distance from the oracle")]},
    {"check": "Exposure shares", "gates": "D4",
     "rule": "Shares sum to one per pool-day; largest collateral matches public risk dashboards on 5 dates",
     "evidence": [("chunk9_exposure", "shares sum to one per pool-day")], "hand": "d4"},
    {"check": "Time", "gates": "All",
     "rule": "Every timestamp in UTC from block headers; hour = block time rounded down",
     "evidence": [("chunk1_hour_index", "block before each boundary is earlier than it"),
                  ("chunk1_hour_index", "next block is at or after the boundary"),
                  ("chunk1_hour_index", "blocks never go backwards"),
                  ("chunk6_tx_meta", "12 transactions a month")]},
    {"check": "Published figures", "gates": "D6",
     "rule": "Core spare cash falls from $9.77bn to $5.75bn over 18 to 19 Apr 2026, and WETH reaches 99.85% on "
             "15 Feb 2026, each within 1%",
     "evidence": [("chunk9_panel", "the design's published figures")]},
]


def _utc(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    try:
        return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    except ValueError:
        return None


def _iso(t: dt.datetime | None) -> str:
    return t.strftime("%Y-%m-%d %H:%M UTC") if t else ""


def manifests(store) -> list[dict[str, Any]]:
    """Every table file's manifest, with its path in the data folder."""
    out = []
    for m in sorted(store.root.rglob("*.parquet.json")):
        try:
            d = json.loads(m.read_text())
        except ValueError:
            d = {}
        rel = store.relative(m)[: -len(".json")]
        out.append({"path": rel, "table": _table(rel), "rows": d.get("rows") or 0, "bytes": d.get("bytes") or 0,
                    "created": _utc(d.get("created_utc")), "code": d.get("code") or {},
                    "month": next((p.split("=", 1)[1] for p in rel.split("/") if p.startswith("month=")), None)})
    return out


def _table(rel: str) -> str:
    """The table a file belongs to: its folder under raw/, derived/, registry/ or source/ (or the file itself)."""
    parts = rel.split("/")
    return "/".join(parts[:2]).removesuffix(".parquet") if len(parts) > 1 else rel


def qa_reports(settings) -> dict[str, dict[str, Any]]:
    out = {}
    for p in sorted((Path(settings.reports_dir) / "qa").glob("*.json")):
        try:
            r = json.loads(p.read_text())
        except ValueError:
            continue
        written = _utc(r.get("written_utc")) or dt.datetime.fromtimestamp(p.stat().st_mtime, dt.UTC)
        out[p.stem] = {"pass": bool(r.get("pass")), "checks": r.get("checks", []), "written": written}
    return out


def _find(report: dict | None, start: str) -> dict | None:
    for c in (report or {}).get("checks", []):
        if c.get("check", "").startswith(start):
            return c
    return None


def d6_verdict(path: Path) -> tuple[str, bool | None]:
    """The deposit addresses' hand check against its pass rule (45 of the 50 read `deposit`)."""
    from ch1runs.qa_destinations import PASS_SHARE, _pattern

    if not path.is_file():
        return "not written yet", None
    with path.open(newline="", encoding="utf-8-sig") as fh:
        got = list(csv.DictReader(fh))
    words = Counter(_pattern(r.get("pattern")) for r in got)
    filled = len(got) - words.get("blank", 0)
    if not filled:
        return f"0 of {len(got)} rows filled in", None
    need = math.ceil(PASS_SHARE * len(got) - 1e-9)
    met = words.get("deposit", 0) >= need
    tally = ", ".join(f"{n} {w}" for w, n in sorted(words.items(), key=lambda kv: -kv[1]))
    done = met or filled == len(got)
    return (f"{filled} of {len(got)} rows filled in ({tally}); {need} `deposit` needed: "
            f"{'the pass rule is met' if met else 'not met' if done else 'not finished'}"), (met if done else None)


def _sections(text: str, heading: str) -> list[str]:
    """The bold titles of the bullets under a `## heading` of docs/decisions.md."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m:
        return []
    return [b for b in re.split(r"^\* ", m.group(1), flags=re.M)[1:]]


def open_items(settings) -> tuple[list[str], list[str]]:
    """The open questions not yet answered, and the known gaps, from docs/decisions.md (their bold titles)."""
    p = Path(settings.root) / "docs" / "decisions.md"
    if not p.is_file():
        return [], []
    text = p.read_text()

    def title(b: str) -> str:
        t = re.match(r"\*\*(.+?)\*\*", b)
        return (t.group(1) if t else b.split("\n", 1)[0]).strip().rstrip(".")

    # answered: "Answered on" anywhere in the bullet, but not in brackets (the answer to a part of it)
    questions = [title(b) for b in _sections(text, "Open questions") if not re.search(r"(?<!\()Answered on", b)]
    gaps = [title(b) for b in _sections(text, "Known gaps in the data")]
    return questions, gaps


def refuse_frozen(settings, path: Path, force: bool = False) -> None:
    """Stop before writing over a file whose SHA-256 a data tag's message records (CHECKSUMS.sha256 and
    reports/data_report.md once frozen), unless `force`: the tag would be left naming a file that no longer
    exists."""
    if force or not Path(path).is_file():
        return
    digest = sha256_file(Path(path))
    for t in data_tags(settings.root):
        if digest in (t["checksums_sha256"], t["data_report_sha256"]):
            raise SystemExit(f"{Path(path).name} is the file the tag {t['tag']} records (sha256 {digest[:12]}...): "
                             "written again, it would leave the tag naming a file that no longer exists. Leave it, "
                             "or pass --force and freeze the data again under a new tag (docs/pipeline.md, the "
                             "freeze)")


def build_report(settings, store) -> dict[str, Any]:
    """Write reports/data_report.md and .json (the module's head); returns the verdict."""
    from ch1runs.qa_exposure import d4_verdict

    files = manifests(store)
    reports = qa_reports(settings)
    hand_dir = Path(settings.reports_dir) / "hand_checks"
    # QA reports: pass, and current (no file they check built after them)
    rep_rows, stale_names = [], []
    for name, prefixes in REPORTS.items():
        r = reports.get(name)
        mine = [f for f in files if f["path"].startswith(prefixes)]
        newer = [f for f in mine if r and f["created"] and f["created"] > r["written"]]
        if r and newer:
            stale_names.append(name)
        rep_rows.append({"report": name, "result": ("PASS" if r["pass"] else "FAIL") if r else "missing",
                         "checks": len(r["checks"]) if r else 0,
                         "failing": sum(not c.get("pass") for c in r["checks"]) if r else 0,
                         "written": _iso(r["written"]) if r else "", "files_checked": len(mine),
                         "built_after_it": len(newer), "stale": "yes" if newer else ""})
    # the hand checks
    d4_text, d4_met = d4_verdict(hand_dir / "d4_largest_collateral.csv")
    d6_text, d6_met = d6_verdict(hand_dir / "d6_deposit_addresses.csv")
    hand = [
        {"hand_check": "routed withdrawals (chunk 7): 100 random and 5 per busiest router, on Etherscan",
         "result": _evidence(reports, [("chunk7_ledger", "attribution: 100 random routed withdrawals"),
                                       ("chunk7_ledger", "attribution by router")])[0],
         "detail": "reports/ledger/attribution_audit*.csv; `qa ledger`"},
        {"hand_check": "pure suppliers (chunk 8): debt read from the endpoint on sampled hours",
         "result": _evidence(reports, [("chunk8_positions", "pure-supplier status both ways")])[0],
         "detail": "`qa positions`"},
        {"hand_check": "the largest collateral (D4) against public sources on five dates",
         "result": {True: "met", False: "not met", None: "not done"}[d4_met], "detail": d4_text},
        {"hand_check": "deposit addresses (D6): 50 sampled, on Etherscan",
         "result": {True: "met", False: "not met", None: "not done"}[d6_met], "detail": d6_text},
    ]
    # the design's eleven checks
    design_rows = []
    for d in DESIGN_CHECKS:
        result, detail = _evidence(reports, d["evidence"])
        stale = sorted({rep for rep, _s in d["evidence"] if rep in stale_names})
        if result == "met" and stale:
            result, detail = "stale", f"{detail}; re-run the QA of {', '.join(stale)}"
        if d.get("hand") == "d4" and result == "met" and d4_met is not True:
            result, detail = "not met", f"{detail}; the hand check: {d4_text}"
        design_rows.append({"design_check": d["check"], "gates": d["gates"], "rule": d["rule"], "result": result,
                            "carried_by": detail})
    # the tables
    by_table: dict[str, dict[str, Any]] = {}
    for f in files:
        t = by_table.setdefault(f["table"], {"table": f["table"], "files": 0, "rows": 0, "bytes": 0, "months": set(),
                                             "last_built": None, "versions": Counter()})
        t["files"] += 1
        t["rows"] += f["rows"]
        t["bytes"] += f["bytes"]
        if f["month"]:
            t["months"].add(f["month"])
        if f["created"] and (t["last_built"] is None or f["created"] > t["last_built"]):
            t["last_built"] = f["created"]
        t["versions"][f["code"].get("version") or "?"] += 1
    covered = {f["table"] for f in files if any(f["path"].startswith(p) for ps in REPORTS.values() for p in ps)}
    table_rows = [{"table": t["table"], "files": t["files"], "rows": t["rows"], "mb": round(t["bytes"] / 1e6, 1),
                   "months": f"{min(t['months'])} to {max(t['months'])} ({len(t['months'])})" if t["months"] else "",
                   "last_built": _iso(t["last_built"]),
                   "built_by": ", ".join(f"{v} ({n})" for v, n in sorted(t["versions"].items())),
                   "checked_by_qa": "yes" if t["table"] in covered else "no"}
                  for t in sorted(by_table.values(), key=lambda t: t["table"])]
    dirty = [f["path"] for f in files if f["code"].get("git_dirty")]
    no_commit = [f["path"] for f in files if not f["code"].get("git_commit")]
    commits = Counter((f["code"].get("git_commit") or "")[:7] for f in files)
    questions, gaps = open_items(settings)
    failing = [r["report"] for r in rep_rows if r["result"] != "PASS"]
    unmet = [r["design_check"] for r in design_rows if r["result"] != "met"]
    hands = [h["hand_check"] for h in hand if h["result"] != "met"]
    reasons = ([f"QA reports not passing or missing: {', '.join(failing)}"] if failing else []) \
        + ([f"QA reports older than files they check: {', '.join(stale_names)} (`ch1runs qa all`)"]
           if stale_names else []) \
        + ([f"design checks not met: {', '.join(unmet)}"] if unmet else []) \
        + ([f"hand checks not met: {'; '.join(hands)}"] if hands else [])
    ready = not reasons
    code = code_identity()
    out = {
        "written_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "version": __version__,
        "code": code, "ready_to_freeze": ready, "reasons": reasons,
        "window": {"state_start": str(settings.state_start), "extraction_end": str(settings.extraction_end),
                   "history_start": str(settings.history_start),
                   **{k: f"{w.start} to {w.end}" for k, w in settings.windows.items()}},
        "markets": sorted(settings.markets) + sorted(settings.comets),
        "data": {"files": len(files), "rows": sum(f["rows"] for f in files),
                 "gb": round(sum(f["bytes"] for f in files) / 1e9, 2),
                 "gb_without_source": round(sum(f["bytes"] for f in files if not f["path"].startswith("source/"))
                                            / 1e9, 2),
                 "built_from_uncommitted_code": len(dirty), "without_a_commit": len(no_commit),
                 "commits": dict(commits.most_common(10))},
        "design_checks": design_rows, "qa_reports": rep_rows, "hand_checks": hand, "tables": table_rows,
        "open_questions": questions, "known_gaps": gaps,
    }
    path = Path(settings.reports_dir) / "data_report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, default=str))
    (Path(settings.reports_dir) / "data_report.md").write_text(_markdown(out))
    log.info("data report: %s (reports/data_report.md)", "ready to freeze" if ready else "not yet")
    return {"report": str(path.with_suffix(".md")), "ready_to_freeze": ready, "reasons": reasons}


def _evidence(reports: dict, items: list[tuple[str, str]]) -> tuple[str, str]:
    """Whether every QA check in `items` is there and passes: (`met`, `not met` or `no evidence`, detail)."""
    found, missing, failed = [], [], []
    for rep, start in items:
        c = _find(reports.get(rep), start)
        if c is None:
            missing.append(f"{rep}: “{start}…”")
        elif not c.get("pass"):
            failed.append(f"{rep}: {c['check'][:80]}")
        else:
            found.append(rep)
    result = "no evidence" if missing else ("not met" if failed else "met")
    detail = "; ".join(f"{rep}" for rep in dict.fromkeys(found)) or ""
    if failed:
        detail = "failing: " + "; ".join(failed)
    if missing:
        detail = "not found: " + "; ".join(missing)
    return result, detail


def _table_md(rows: list[dict]) -> list[str]:
    if not rows:
        return ["(none)"]
    cols = list(rows[0])
    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    lines += ["| " + " | ".join(str(r.get(c, "")).replace("|", "/") for c in cols) + " |" for r in rows]
    return lines


def _markdown(r: dict[str, Any]) -> str:
    d = r["data"]
    head = [f"# Data report (ch1runs {r['version']})", "",
            f"Written {r['written_utc'].replace('T', ' ').replace('Z', ' UTC')} from the QA reports, the tables' "
            "manifests, the hand checks and docs/decisions.md (`ch1runs report`).", "",
            f"**Ready to freeze: {'yes' if r['ready_to_freeze'] else 'not yet'}.**"
            + ("" if r["ready_to_freeze"] else " " + " ".join(f"{x}." for x in r["reasons"])), "",
            "## The data", "",
            f"Window: state from {r['window']['state_start']} to {r['window']['extraction_end']} (event history from "
            f"{r['window']['history_start']}); "
            + "; ".join(f"{k} {v}" for k, v in r["window"].items() if k not in ("state_start", "extraction_end",
                                                                                 "history_start")) + ".",
            f"Markets: {', '.join(r['markets'])}.", "",
            f"{d['files']:,} files, {d['rows']:,} rows, {d['gb']} GB ({d['gb_without_source']} GB without `source/`, "
            "which the code rebuilds). Built from commits " + ", ".join(f"{c or '?'} ({n})" for c, n in
                                                                          d["commits"].items())
            + f"; {d['built_from_uncommitted_code']} files from a tree with uncommitted changes, "
              f"{d['without_a_commit']} without a commit recorded.", ""]
    body = ["## The design's eleven checks", "", "\"Passing all eleven freezes data v2.0\" (Experimental design v2, "
            "Data collection, part 2).", "", *_table_md(r["design_checks"]), "",
            "## Hand checks", "", *_table_md(r["hand_checks"]), "",
            "## QA reports", "", "A report is stale when a file it checks was built after it was written: run "
            "`ch1runs qa all` again before the freeze.", "", *_table_md(r["qa_reports"]), "",
            "## Tables", "", *_table_md(r["tables"]), "",
            "## Open questions (docs/decisions.md)", "", *([f"* {q}" for q in r["open_questions"]] or ["(none)"]), "",
            "## Known gaps (docs/decisions.md)", "", *([f"* {g}" for g in r["known_gaps"]] or ["(none)"]), "",
            "## The freeze", "", "When the report says yes: `ch1runs checksums` (CHECKSUMS.sha256 in the data folder, "
            "every file checked against its manifest), commit the report, and tag the commit "
            "(`git tag -a data-v2.0`): docs/pipeline.md.", ""]
    return "\n".join(head + body)
