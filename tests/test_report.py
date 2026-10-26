"""The data report (report.py): the design's eleven checks from the QA reports, stale reports, the hand checks and
the verdict, on a small data folder and QA reports written by hand."""

import csv
import json

import pyarrow as pa

from ch1runs import report as RP
from ch1runs.qa import _write
from ch1runs.qa_exposure import d4_verdict

D4_COLUMNS = ["date", "market", "pool", "pool_debt_usd_m", "collateral_1", "collateral_2", "collateral_3",
              "matches_dashboard", "dashboard_and_date_read"]


def _path(prefix):
    if prefix.endswith("/"):
        return prefix + "month=2023-10/part-0.parquet"
    if prefix.endswith("_"):
        return prefix + "x/month=2023-10/part-0.parquet"
    return prefix + ".parquet"


def _data(store):
    """A file in every table a QA report checks."""
    for prefixes in RP.REPORTS.values():
        store.write(pa.table({"x": [1, 2]}), store.root / _path(prefixes[0]), name="x")


def _qa(settings, *, fail=None, skip=(), when=None):
    """Every QA report the data report reads, with the checks the design's eleven rest on: all passing but `fail`;
    the reports in `skip` not written; `when`: the time they say they were written."""
    starts: dict[str, list[str]] = {}
    for d in RP.DESIGN_CHECKS:
        for rep, start in d["evidence"]:
            starts.setdefault(rep, []).append(start)
    for name in RP.REPORTS:
        if name in skip:
            continue
        checks = [{"check": f"{s} (as the report words it)", "pass": s != fail} for s in starts.get(name, [])]
        _write(settings, name, name, [*checks, {"check": "another check", "pass": True}], {})
        if when:
            p = settings.reports_dir / "qa" / f"{name}.json"
            p.write_text(json.dumps(json.loads(p.read_text()) | {"written_utc": when}))


def _hand(settings, d4=("yes; WETH", "yes; wstETH", "yes; WBTC"), deposits=50):
    out = settings.reports_dir / "hand_checks"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "d4_largest_collateral.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=D4_COLUMNS)
        w.writeheader()
        for market, answer in zip(("aave_core", "sparklend", "comet_usdc"), d4, strict=True):
            w.writerow({"date": "2026-09-01", "market": market, "pool": "USDC", "pool_debt_usd_m": "100",
                        "collateral_1": "WETH 50.0%", "matches_dashboard": answer, "dashboard_and_date_read": "x"})
    with (out / "d6_deposit_addresses.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["address", "pattern", "label_seen", "checked"])
        w.writeheader()
        for i in range(50):
            w.writerow({"address": f"0x{i:040x}", "pattern": "deposit: sweeps" if i < deposits else "",
                        "label_seen": "none", "checked": "26 Oct 2026 KD"})


def test_the_data_may_be_frozen_when_every_check_holds(settings, store):
    _data(store)
    _qa(settings)
    _hand(settings)
    out = RP.build_report(settings, store)
    assert out["ready_to_freeze"] and out["reasons"] == []
    r = json.loads((settings.reports_dir / "data_report.json").read_text())
    assert [d["result"] for d in r["design_checks"]] == ["met"] * 11
    assert {h["result"] for h in r["hand_checks"]} == {"met"}
    assert r["data"]["files"] == len(RP.REPORTS) and all(t["checked_by_qa"] == "yes" for t in r["tables"])
    assert "**Ready to freeze: yes.**" in (settings.reports_dir / "data_report.md").read_text()


def test_what_keeps_the_data_from_being_frozen(settings, store):
    _data(store)
    _qa(settings, fail="the design's spare-cash check", skip=("chunk4_sky",), when="2020-01-01T00:00:00Z")
    _hand(settings, d4=("yes; WETH", "yes; wstETH", "no source"), deposits=30)
    out = RP.build_report(settings, store)
    assert not out["ready_to_freeze"]
    assert out["reasons"][0] == "QA reports not passing or missing: chunk4_sky, chunk9_panel"
    assert out["reasons"][1].startswith("QA reports older than files they check: chunk1_hour_index, chunk2_logs")
    r = json.loads((settings.reports_dir / "data_report.json").read_text())
    got = {d["design_check"]: d["result"] for d in r["design_checks"]}
    assert got["Spare cash"] == "not met" and got["Coverage"] == "stale"
    hand = {h["hand_check"].split(" (")[0].split(":")[0]: h for h in r["hand_checks"]}
    assert hand["the largest collateral"]["result"] == "not met"
    assert hand["deposit addresses"]["result"] == "not done"


def test_the_exposure_check_waits_for_its_hand_check(settings, store):
    _data(store)
    _qa(settings)
    _hand(settings, d4=("yes; WETH", "yes; wstETH", "no source"))
    RP.build_report(settings, store)
    r = json.loads((settings.reports_dir / "data_report.json").read_text())
    (ex,) = [d for d in r["design_checks"] if d["design_check"] == "Exposure shares"]
    assert ex["result"] == "not met" and ex["carried_by"].endswith(
        "3 of 3 rows filled in (2 yes, 1 no source): no row with figures (`yes` or `close`) yet for Compound v3")


def test_the_hand_check_s_words(tmp_path):
    p = tmp_path / "d4.csv"
    with p.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=D4_COLUMNS)
        w.writeheader()
        for market, answer in (("aave_core", "close"), ("aave_prime", "no; wstETH 41%"), ("sparklend", "yes"),
                               ("comet_usdc", "consistent"), ("comet_weth", "")):
            w.writerow({"market": market, "matches_dashboard": answer})
    text, met = d4_verdict(p)
    assert met is False and text == ("4 of 5 rows filled in (1 yes, 1 close, 1 consistent, 1 no, 1 blank): a row "
                                     "reads `no`: trace it in D4 before G1")


def test_the_open_questions_and_known_gaps(settings):
    docs = settings.root / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "decisions.md").write_text(
        "# Decisions\n\n## Known gaps in the data\n\n* **Gap one.** It is.\n* **Gap two** (D4). It is too.\n\n"
        "## Open questions\n\n* **Answered already.** Answered on 25 October 2026: yes.\n* **Long title (before\n"
        "  G2).** Answered on 26 October 2026 (a).\n* **Still open (before G2).** To decide.\n"
        "* **Answered late.** Some words.\n  More words. Answered on 25 October 2026 by a rule.\n"
        "* **Open, with a part answered.** To confirm. (Answered on 24 October: one part.)\n")
    questions, gaps = RP.open_items(settings)
    assert questions == ["Still open (before G2)", "Open, with a part answered"] and gaps == ["Gap one", "Gap two"]
