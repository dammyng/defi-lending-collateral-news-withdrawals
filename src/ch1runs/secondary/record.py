"""The secondary family's registration (decided with the author on 29 October 2026, docs/decisions.md): the record of
H1-S, H2 and H4 as frozen, docs/g2s_record.json, and its check (`ch1runs g2s`), as analysis/g2.py's for H1.

The record holds the data (the tag that records the data folder's checksums), the G2 record's SHA-256 (H1's
registration, unchanged), the family's settings as the code states them, and the SHA-256 of every file the three
tests are made of: the secondary package and notebook 05, every ch1runs module they import at any remove (the
analysis package G2 froze among them), the configuration and requirements-analysis.txt. Notebook 05 counts by its
cells' sources, its `WINDOW` aside (the pilot until the tag, then the confirmatory window for the one run).

The steps: commit the code; `ch1runs g2s --write`; commit docs/g2s_record.json; `ch1runs g2s` (every check passing,
the tag's pending); `git tag -a code-g2s` with the record's SHA-256 in its message; then notebook 05 runs once on the
confirmatory window. H3 follows to the design's written specification, with a record of its own.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import platform
import re
from pathlib import Path
from typing import Any

from ch1runs import __version__
from ch1runs.analysis import g2
from ch1runs.secondary import common, coverage, events, kink
from ch1runs.util import git

RECORD = ("docs", "g2s_record.json")
TAG = common.TAG
NOTEBOOK = "notebooks/05_secondary_hypotheses.ipynb"
SEEDS = ("src/ch1runs/secondary/*.py", NOTEBOOK)
OTHER = g2.OTHER
WINDOW_LINE = re.compile(r'^WINDOW = "(?:pilot|confirmatory)"$', re.MULTILINE)


def record_path(settings) -> Path:
    return Path(settings.root).joinpath(*RECORD)


def digest(name: str, content: bytes) -> str:
    """As g2.digest; notebook 05's `WINDOW` does not count either."""
    if name == NOTEBOOK:
        cells = [[c["cell_type"], WINDOW_LINE.sub('WINDOW = "<the window>"', "".join(c["source"])
                                                  if isinstance(c["source"], list) else c["source"])]
                 for c in json.loads(content)["cells"]]
        return hashlib.sha256(json.dumps(cells, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return g2.digest(name, content)


def frozen_files(root: Path) -> list[str]:
    """The seeds (`SEEDS`), every ch1runs module they import at any remove but the package's __init__, and
    `OTHER`."""
    root = Path(root)
    seeds = [p.relative_to(root).as_posix() for pattern in SEEDS for p in sorted(root.glob(pattern)) if p.is_file()]
    found, todo = set(seeds), list(seeds)
    while todo:
        for module in g2.imports(root, todo.pop()):
            path = g2._module_file(root, module)
            if path and path != "src/ch1runs/__init__.py" and path not in found:
                found.add(path)
                todo.append(path)
    other = [p.relative_to(root).as_posix() for pattern in OTHER for p in sorted(root.glob(pattern)) if p.is_file()]
    return sorted(found) + other


def file_digests(root: Path) -> dict[str, str]:
    return {name: digest(name, (Path(root) / name).read_bytes()) for name in frozen_files(root)}


def specification(settings) -> dict[str, Any]:
    """The family's settings as the code states them."""
    return {
        "family": list(common.FAMILY), "tests": "each registered statistic two-sided at 5%; Holm's adjustment over "
                                                "the family, H3's p counting as 1 until it is in",
        "sample": {"markets": common.markets("confirmatory"),
                   "pools": "lending, with 100 or more non-intermediated suppliers before entry (H1's primary "
                            "sample)", "robustness": "every Aave v3 lending pool",
                   "beside": common.REPLICATION_MARKETS},
        "H1-S": {"terms": coverage.EQ1B, "statistic": coverage.TARGET, "C": "coverage_shortfall, in levels",
                 "checks": ["log C", "log hours of cover in place of C", "every Aave v3 lending pool",
                            "SparkLend and Compound v3 beside"], "prediction": coverage.PREDICTION},
        "H2": {"bins": dict(kink.LABELS), "terms": kink.EQ2, "statistic": kink.CONTRAST,
               "equation_3": {"terms": kink.EQ3, "oracle_regime": kink.ORACLE}, "prediction": kink.PREDICTION},
        "H4": {"window_hours": [int(events.K[0]), int(events.K[-1])], "reference": events.REFERENCE,
               "quantile": events.QUANTILE, "s_quantile": events.S_QUANTILE, "governance_hours": events.GOV_HOURS,
               "separation_hours": events.SEPARATION, "utilisation_band": events.UTIL_BAND,
               "controls": events.CONTROLS, "outcome": events.OUTCOME,
               "sample": "the primary sample's pools; every Aave v3 lending pool and SparkLend's pools beside",
               "aave_family": list(events.AAVE_FAMILY),          # the markets whose borrowers D1 records
               "flat_rate": "utilisation after the event (the start of hour 1) below the kink, R05's optimal usage "
                            "ratio at that hour",
               "median_rule": "the design's wording, a post-event slope strictly below the primary sample's median, "
                              "reported beside",
               "checks": ["steep-rate events (above the kink)", "all events", "the design's median rule",
                          "controls at the same hour of the day", "every Aave v3 lending pool", "SparkLend beside",
                          "the pre-trend (one degree of freedom; jointly where the stacks outnumber 23)",
                          "S1 after flat-rate events"],
               "statistic": "sum of theta over hours 1 to 24 for flat-rate events, theta centred on the 24 hours "
                            "before; errors clustered by stack", "prediction": events.PREDICTION},
        "bandwidth_hours": common.BANDWIDTH, "level": common.LEVEL, "tag": TAG,
    }


def build(settings) -> dict[str, Any]:
    import numpy as np
    import pandas as pd

    root = Path(settings.root)
    return {
        "record": "The secondary family's registration: H1-S, H2 and H4 (Experimental design v2), H3 to follow",
        "data": g2.data_identity(settings),
        "g2_record_sha256": g2._sha256(g2.record_path(settings)),
        "registered": specification(settings),
        "files": file_digests(root),
        "version": __version__,
        "written_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "written_at_commit": (git(root, "rev-parse", "HEAD") or "").strip() or None,
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__},
    }


def tagged(root: Path) -> bool:
    return git(root, "rev-parse", "-q", "--verify", f"refs/tags/{TAG}") is not None


def write(settings) -> dict[str, Any]:
    """Write docs/g2s_record.json from the committed code; refused once the tag exists, with files of the record not
    committed, or on data no tag records."""
    root = Path(settings.root)
    if tagged(root):
        raise SystemExit(f"the tag {TAG} exists: the family is registered and its record frozen with it")
    dirty = [n for n, d in file_digests(root).items()
             if (blob := g2._at(root, "HEAD", n)) is None or digest(n, blob) != d]
    if dirty:
        raise SystemExit(f"commit these first, so that the record names committed code: {', '.join(dirty)}")
    if g2.data_identity(settings) is None:
        raise SystemExit("no data tag records this data folder's CHECKSUMS.sha256: freeze the data first")
    rec = build(settings)
    path = record_path(settings)
    path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
    sha = g2._sha256(path)
    name = "/".join(RECORD)
    return {"written": str(path), "sha256": sha, "files": len(rec["files"]), "data": rec["data"]["tag"],
            "next": [f"git add {name} && git commit -m 'G2s record'", "ch1runs g2s   (every check passing, the "
                     "tag's pending)", f'git tag -a {TAG} -m "G2s: the secondary family\'s code (H1-S, H2, H4) '
                     f'registered; {name} sha256 {sha}; {rec["data"]["tag"]}"', "ch1runs g2s"]}


def check(settings) -> list[dict[str, Any]]:
    """The record against the code, the files, the data, H1's record and the tag."""
    root, path = Path(settings.root), record_path(settings)
    if not path.is_file():
        return [{"check": "the record exists (docs/g2s_record.json)", "pass": False,
                 "detail": "not written yet: `ch1runs g2s --write`, after committing the code"}]
    rec = json.loads(path.read_text())
    diff = g2._differences(rec.get("registered", {}), specification(settings))
    checks = [{"check": "the family's settings are the code's", "pass": not diff,
               "detail": f"differs: {', '.join(diff)}" if diff else "as recorded"}]
    files, now = rec.get("files", {}), file_digests(root)
    changed = sorted(n for n in files if n in now and now[n] != files[n])
    gone, added = sorted(set(files) - set(now)), sorted(set(now) - set(files))
    checks.append({"check": "every file of the record is as recorded", "pass": not (changed or gone or added),
                   "detail": "; ".join(x for x in (f"changed: {', '.join(changed)}" if changed else "",
                                                   f"missing: {', '.join(gone)}" if gone else "",
                                                   f"not in the record: {', '.join(added)}" if added else "") if x)
                             or f"{len(files)} files"})
    ident = g2.data_identity(settings)
    checks.append({"check": "the data folder is the tagged data the record names", "pass": ident is not None
                   and g2._same(ident, rec.get("data")),
                   "detail": ident["tag"] if ident else "no data tag records this folder's CHECKSUMS.sha256"})
    g2sha = g2._sha256(g2.record_path(settings))
    checks.append({"check": "H1's record (docs/g2_record.json) is the one the family's names",
                   "pass": g2sha is not None and g2sha == rec.get("g2_record_sha256"),
                   "detail": "unchanged" if g2sha == rec.get("g2_record_sha256") else "changed since"})
    name, sha = "/".join(RECORD), g2._sha256(path)
    if not tagged(root):
        head = g2._at(root, "HEAD", name)
        committed = head is not None and head == path.read_bytes()
        checks.append({"check": f"the tag {TAG} holds this record and its files", "pass": False, "pending": True,
                       "detail": (f"not tagged yet; the record is committed: tag it with git tag -a {TAG} -m "
                                  f"\"G2s: ...; {name} sha256 {sha}\"") if committed else
                       f"not tagged yet; commit {name} first"})
        return checks
    problems = []
    blob = g2._at(root, TAG, name)
    if blob is None or blob != path.read_bytes():
        problems.append("the record at the tag is not this one")
    for f, d in files.items():
        at = g2._at(root, TAG, f)
        if at is None or digest(f, at) != d:
            problems.append(f"{f} differs at the tag")
    if sha not in (git(root, "tag", "--list", "--format=%(contents)", TAG) or ""):
        problems.append("the tag's message does not carry the record's sha256")
    checks.append({"check": f"the tag {TAG} holds this record and its files, and its message the record's sha256",
                   "pass": not problems, "detail": "; ".join(problems[:6]) if problems else
                   f"{len(files)} files and the record as at the tag"})
    return checks
