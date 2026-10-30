"""H3's registration (decided with the author on 30 October 2026, docs/decisions.md): the record of H3 as frozen,
docs/g2h3_record.json, and its check (`ch1runs g2h3`), as the secondary family's (secondary/record.py) for H1-S, H2
and H4.

The record holds the data (the tag that records the data folder's CHECKSUMS.sha256, data v2.2), D7's freeze (the tag
`exits-v*` that records CHECKSUMS_D7.sha256), the SHA-256s of G2's and G2s's records (H1's and the family's
registrations, unchanged), H3's settings as the code states them, and the SHA-256 of every file H3's test is made
of: the h3 package and notebook 07, every ch1runs module they import at any remove (the analysis and secondary
packages and D7's builder among them), the configuration and requirements-analysis.txt. Notebook 07 counts by its
cells' sources, its `WINDOW` aside (the pilot until the tag, then the confirmatory window for the one run).

The steps: commit the code; `ch1runs g2h3 --write`; commit docs/g2h3_record.json; `ch1runs g2h3` (every check
passing, the tag's pending); `git tag -a code-g2h3` with the record's SHA-256 in its message; then notebook 07 runs
once on the confirmatory window, and completes the family's Holm table.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import platform
import re
from pathlib import Path
from typing import Any

from ch1runs import __version__, exits
from ch1runs.analysis import g2
from ch1runs.h3 import claims
from ch1runs.secondary import common
from ch1runs.secondary import record as g2s
from ch1runs.util import git

RECORD = ("docs", "g2h3_record.json")
TAG = claims.TAG
NOTEBOOK = "notebooks/07_h3_claims.ipynb"
SEEDS = ("src/ch1runs/h3/*.py", NOTEBOOK)
OTHER = g2.OTHER
WINDOW_LINE = re.compile(r'^WINDOW = "(?:pilot|confirmatory)"$', re.MULTILINE)


def record_path(settings) -> Path:
    return Path(settings.root).joinpath(*RECORD)


def digest(name: str, content: bytes) -> str:
    """As g2.digest; notebook 07's `WINDOW` does not count either."""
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


def d7_identity(settings) -> dict[str, Any] | None:
    """D7's freeze: the tag `exits-v*` whose message records the data folder's CHECKSUMS_D7.sha256 (the newest, if
    several do), its commit, the SHA-256 and the number of files listed. None when no tag records it."""
    path = Path(settings.data_dir) / exits.CHECKSUMS
    have = g2._sha256(path)
    if not have:
        return None
    names = (git(settings.root, "tag", "--list", exits.TAGS) or "").split()
    for name in sorted(names, key=lambda t: [int(x) for x in re.findall(r"\d+", t)], reverse=True):
        message = git(settings.root, "tag", "--list", "--format=%(contents)", name) or ""
        hit = re.search(re.escape(exits.CHECKSUMS) + r"\s+([0-9a-f]{64})", message)
        if hit and hit.group(1) == have:
            return {"tag": name, "commit": (git(settings.root, "rev-list", "-n", "1", name) or "").strip() or None,
                    "checksums_sha256": have,
                    "files": sum(1 for line in path.read_text().splitlines() if line.strip())}
    return None


def d7_files_ok(settings) -> list[str]:
    """The D7 files that do not match CHECKSUMS_D7.sha256, or are missing (empty: all match)."""
    root = Path(settings.data_dir)
    path = root / exits.CHECKSUMS
    if not path.is_file():
        return [exits.CHECKSUMS]
    bad = []
    for line in path.read_text().splitlines():
        if line.strip():
            sha, name = line.split(None, 1)
            if g2._sha256(root / name.strip()) != sha:
                bad.append(name.strip())
    return bad


def specification(settings) -> dict[str, Any]:
    """H3's settings as the code states them."""
    return {
        "equation_4": {
            "outcome": "e: D7's share_feasible, the share of the wallet's feasible exit (the smaller of its balance "
                       "and spare cash at the start of hour t) withdrawn in hours t + 1 to t + 24, at most 1",
            "terms": list(claims.EQ4), "statistic": claims.TARGET, "labels": dict(claims.LABELS),
            "types": dict(claims.TYPES), "other_types": "other", "fixed_effects": "pool x hour",
            "weights": "D7's sampling weights (1 for an exit; the pool-hour's non-exits at risk over its controls "
                       "drawn, for a control)",
            "errors": "Driscoll-Kraay, Bartlett kernel, scores added over each hour's pools",
            "bandwidth_hours": claims.BANDWIDTH, "critical_values": "fixed-b, at the sample's bandwidth over its span",
            "prediction": claims.PREDICTION},
        "sample": {"markets": common.markets("confirmatory"),
                   "pool_hours": "those equation (1)'s sample rule keeps with S1 and U present (A6, A5's hours above "
                                 "99% utilisation, before entry, the pools of few suppliers); H1's primary sample",
                   "rows": "D7's rows of those pool-hours with e, the weight and every term present"},
        "checks": ["a conditional logit on the exit indicator, each exit's stratum its own, unweighted, with the same "
                   "errors over the strata's hours", "every Aave v3 lending pool"],
        "d7": {"table": exits.D7, "controls": exits.CONTROLS, "exit_share": exits.EXIT_SHARE,
               "window_hours": exits.WINDOW, "sit_out_hours": exits.SIT_OUT, "history_hours": exits.HISTORY_HOURS,
               "gas_units": exits.GAS_UNITS, "rules": exits.RULES, "checksums": exits.CHECKSUMS},
        "family": list(common.FAMILY), "tests": "each registered statistic two-sided at 5%; Holm's adjustment over "
                                                "the family (H1-S, H2 and H4 as registered by code-g2s and run in G3s)",
        "level": claims.LEVEL, "tag": TAG,
    }


def build(settings) -> dict[str, Any]:
    import numpy as np
    import pandas as pd

    root = Path(settings.root)
    return {
        "record": "H3's registration (Experimental design v2, equation (4)), the last of the secondary family",
        "data": g2.data_identity(settings),
        "d7": d7_identity(settings),
        "g2_record_sha256": g2._sha256(g2.record_path(settings)),
        "g2s_record_sha256": g2._sha256(g2s.record_path(settings)),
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
    """Write docs/g2h3_record.json from the committed code; refused once the tag exists, with files of the record
    not committed, on data no tag records, or before D7's freeze."""
    root = Path(settings.root)
    if tagged(root):
        raise SystemExit(f"the tag {TAG} exists: H3 is registered and its record frozen with it")
    dirty = [n for n, d in file_digests(root).items()
             if (blob := g2._at(root, "HEAD", n)) is None or digest(n, blob) != d]
    if dirty:
        raise SystemExit(f"commit these first, so that the record names committed code: {', '.join(dirty)}")
    if g2.data_identity(settings) is None:
        raise SystemExit("no data tag records this data folder's CHECKSUMS.sha256: freeze the data first")
    if d7_identity(settings) is None:
        raise SystemExit(f"no tag {exits.TAGS} records this data folder's {exits.CHECKSUMS}: freeze D7 first "
                         "(docs/pipeline.md, chunk 12)")
    rec = build(settings)
    path = record_path(settings)
    path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
    sha = g2._sha256(path)
    name = "/".join(RECORD)
    return {"written": str(path), "sha256": sha, "files": len(rec["files"]), "data": rec["data"]["tag"],
            "d7": rec["d7"]["tag"],
            "next": [f"git add {name} && git commit -m 'G2s, H3: the record'", "ch1runs g2h3   (every check "
                     "passing, the tag's pending)", f'git tag -a {TAG} -m "G2s, H3: H3\'s code registered; {name} '
                     f'sha256 {sha}; {rec["data"]["tag"]}; {rec["d7"]["tag"]}"', "ch1runs g2h3"]}


def check(settings) -> list[dict[str, Any]]:
    """The record against the code, the files, the data, D7, G2's and G2s's records and the tag."""
    root, path = Path(settings.root), record_path(settings)
    if not path.is_file():
        return [{"check": "the record exists (docs/g2h3_record.json)", "pass": False,
                 "detail": "not written yet: `ch1runs g2h3 --write`, after committing the code"}]
    rec = json.loads(path.read_text())
    diff = g2._differences(rec.get("registered", {}), specification(settings))
    checks = [{"check": "H3's settings are the code's", "pass": not diff,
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
    d7, bad = d7_identity(settings), d7_files_ok(settings)
    checks.append({"check": "D7 is the frozen D7 the record names, its files as CHECKSUMS_D7.sha256 lists them",
                   "pass": d7 is not None and g2._same(d7, rec.get("d7")) and not bad,
                   "detail": (f"{d7['tag']}: {d7['files']} files" if d7 else f"no {exits.TAGS} tag records "
                              f"{exits.CHECKSUMS}") + (f"; not as listed: {', '.join(bad[:3])}" if bad else "")})
    for label, p, key in (("G2's record (docs/g2_record.json)", g2.record_path(settings), "g2_record_sha256"),
                          ("G2s's record (docs/g2s_record.json)", g2s.record_path(settings), "g2s_record_sha256")):
        sha = g2._sha256(p)
        checks.append({"check": f"{label} is the one H3's names", "pass": sha is not None and sha == rec.get(key),
                       "detail": "unchanged" if sha == rec.get(key) else "changed since"})
    name, sha = "/".join(RECORD), g2._sha256(path)
    if not tagged(root):
        head = g2._at(root, "HEAD", name)
        committed = head is not None and head == path.read_bytes()
        checks.append({"check": f"the tag {TAG} holds this record and its files", "pass": False, "pending": True,
                       "detail": (f"not tagged yet; the record is committed: tag it with git tag -a {TAG} -m "
                                  f"\"G2s, H3: ...; {name} sha256 {sha}\"") if committed else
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
