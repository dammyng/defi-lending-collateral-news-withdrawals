"""Gate G2 (Experimental design v2, "Gates": the analysis code and the pilot-based numbers are registered at G2):
the record of what is registered, and the check that it still holds.

The record, docs/g2_record.json (`ch1runs g2 --write`), holds:

* the data it runs on: the data tag whose message records the data folder's CHECKSUMS.sha256, with its commit and
  the two SHA-256s (CHECKSUMS.sha256 and reports/data_report.md);
* the blinding's fingerprint (docs/blinding_fingerprint.txt), which the number and salt must match at unblinding,
  and the tag that lifts the blinding, `code-g2`;
* the registered test as the code states it: the windows, equation (1)'s terms, beta's term, the fixed effects, the
  errors and their bandwidth, the level, the sample rule, H1-P, the pre-shock placebo, randomisation inference, the
  decision rule and what each outcome reads as, and the secondary analyses' settings;
* the pilot-based numbers: the smallest effect of interest, computed from the pilot (`confirmatory.sesoi`), and the
  power the notebooks report (not recomputed here), with the widening rule's verdict;
* the SHA-256 of every file that makes the test (`frozen_files`): the analysis package and notebooks 03 and 04, every
  ch1runs module they import at any remove (most of the pipeline: the robustness set's S1 without one collateral is
  recomputed with shocks.py, which imports the tables it reads), the configuration and requirements-analysis.txt; a
  notebook by its cells' sources, so that its outputs do not count, and not the package's __init__, which holds
  only the version. Notebook 04's `WINDOW = "pilot"`, which becomes "confirmatory" for its one run after G2, does
  not count either (`G3_SETTING`).

`ch1runs g2` checks it: the record is what the code and the files give now; the data folder is the tagged data; the
blinding's secret still matches the fingerprint the record holds; the smallest effect of interest comes out the same
from the pilot; and, once the tag `code-g2` exists, the tag holds this record and these files, and its message the
record's SHA-256. Before the tag that last check is pending, not failed.

The steps (docs/pipeline.md, gate G2): commit the code; `ch1runs g2 --write`; commit docs/g2_record.json; `ch1runs
g2`, every check passing and the tag's pending; `git tag -a code-g2` with the record's SHA-256 in its message; `ch1runs
g2` again. The tag lifts the blinding (`blinding.may_unblind`): from then on a change to any file of the record is a
deviation, for the design's deviations log.
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import math
import platform
import re
from pathlib import Path
from typing import Any

from ch1runs import __version__
from ch1runs.analysis import blinding
from ch1runs.util import data_tags, git

RECORD = ("docs", "g2_record.json")
TAG = blinding.UNBLIND_TAG
SEEDS = ("src/ch1runs/analysis/*.py", "notebooks/03_pilot_regression.ipynb", "notebooks/04_confirmatory_test.ipynb")
OTHER = ("config/*.yaml", "requirements-analysis.txt")     # with the modules the seeds import (`frozen_files`)
G3_SETTING = ("notebooks/04_confirmatory_test.ipynb",       # its window: the pilot until G2, then the confirmatory
              re.compile(r'^WINDOW = "(?:pilot|confirmatory)"$', re.MULTILINE))   # window for the run of G3
WRITTEN = ("version", "written_utc", "written_at_commit", "environment")   # when and where: not compared
WIDENING = 0.80          # the design: below 80% power at the smallest effect of interest, SparkLend's and Compound
                         # v3's lending pools join the primary sample at G2
# The power the notebooks report on data v2.2 (power.Simulation, 1,000 draws each, from the realised regressors of
# the confirmatory window and the pilot's noise, no outcome beside a shock): not recomputed by the check.
REPORTED = {
    "source": "notebook 03, sections 17 and 19 (the primary sample); notebook 04, sections 7 (H1-P), 26 (the "
              "replication) and 28 (the second look); run on data v2.2",
    "primary sample, the pilot's noise": {"power": 0.937, "minimum detectable effect": 0.78},
    "primary sample, each pool's noise at its spread in the confirmatory window": {"power": 0.97,
                                                                                   "minimum detectable effect": 0.73},
    "primary sample, noise three times as large in the 1% of hours with the largest adverse moves": {
        "power": 0.63, "minimum detectable effect": 1.21},
    "H1-P's override, every low-utilisation pool": {"a response the size of the bound caught": 0.82,
                                                    "false alarms with no response": 0.016},
    "H1-P's equivalence with no response (reported, not read)": {"every low-utilisation pool": 0.78,
                                                                 "the three with 100 or more suppliers": 0.01},
    "the replication (SparkLend's and Compound v3's lending pools; its rule's 90% interval)": {
        "power": 0.69, "minimum detectable effect": 1.16},
    "the second look (every market's lending pools; a 90% interval)": {"power": 1.0, "minimum detectable effect": 0.47},
    "units": "minimum detectable effects as multiples of the smallest effect of interest",
}
DECISION_RULE = [
    "1. Not supported (override): H1-P's response significantly positive (its 95% interval above zero, on every "
    "low-utilisation pool), or the pre-shock placebo significant at 5%.",
    "2. beta's 95% interval below the smallest effect of interest: 'Support, below the smallest effect of interest' "
    "if it also lies above zero and randomisation's p is below 0.05; otherwise 'Precise null'.",
    "3. beta's 95% interval above zero (and reaching the smallest effect of interest): 'Support' if randomisation's "
    "p is below 0.05; otherwise 'Inconclusive', naming what failed.",
    "4. Otherwise, the interval holding both zero and the smallest effect of interest: 'Inconclusive'.",
]


# ---------------------------------------------------------------------------- what the record holds

def record_path(settings) -> Path:
    return Path(settings.root).joinpath(*RECORD)


def _code(name: str, text: str) -> str:
    """A file's Python: a notebook's code cells, without IPython's magics and shell lines."""
    if name.endswith(".ipynb"):
        text = "\n".join("".join(c["source"]) if isinstance(c["source"], list) else c["source"]
                         for c in json.loads(text)["cells"] if c["cell_type"] == "code")
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(("%", "!")))


def _module_file(root: Path, module: str) -> str | None:
    parts = module.split(".")
    for path in (Path("src", *parts).with_suffix(".py"), Path("src", *parts, "__init__.py")):
        if (root / path).is_file():
            return path.as_posix()
    return None


def imports(root: Path, name: str) -> set[str]:
    """The ch1runs modules a file imports, anywhere in it (inside functions too)."""
    out = set()
    for node in ast.walk(ast.parse(_code(name, (Path(root) / name).read_text()))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names if a.name.split(".")[0] == "ch1runs"}
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "ch1runs":
            out.add(node.module)
            out |= {f"{node.module}.{a.name}" for a in node.names if _module_file(root, f"{node.module}.{a.name}")}
    return out


def frozen_files(root: Path) -> list[str]:
    """The files of the record, as paths in the repository: the seeds (`SEEDS`), every ch1runs module they import
    at any remove but the package's __init__, and `OTHER`."""
    root = Path(root)
    seeds = [p.relative_to(root).as_posix() for pattern in SEEDS for p in sorted(root.glob(pattern)) if p.is_file()]
    found, todo = set(seeds), list(seeds)
    while todo:
        for module in imports(root, todo.pop()):
            path = _module_file(root, module)
            if path and path != "src/ch1runs/__init__.py" and path not in found:
                found.add(path)
                todo.append(path)
    other = [p.relative_to(root).as_posix() for pattern in OTHER for p in sorted(root.glob(pattern)) if p.is_file()]
    return sorted(found) + other


def digest(name: str, content: bytes) -> str:
    """A file's SHA-256; a notebook's, of its cells' kinds and sources only, so that outputs, execution counts and
    metadata do not count, nor notebook 04's window (`G3_SETTING`)."""
    if name.endswith(".ipynb"):
        cells = [[c["cell_type"], "".join(c["source"]) if isinstance(c["source"], list) else c["source"]]
                 for c in json.loads(content)["cells"]]
        if name == G3_SETTING[0]:
            cells = [[kind, G3_SETTING[1].sub('WINDOW = "<the window of G2 or G3>"', text)] for kind, text in cells]
        content = json.dumps(cells, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(content).hexdigest()


def file_digests(root: Path) -> dict[str, str]:
    return {name: digest(name, (Path(root) / name).read_bytes()) for name in frozen_files(root)}


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def data_identity(settings) -> dict[str, Any] | None:
    """The data tag whose message records the data folder's CHECKSUMS.sha256 (the newest, if several do): its name,
    commit and the SHA-256s it records, with the number of files the checksums list. None when no tag does."""
    sums = Path(settings.data_dir) / "CHECKSUMS.sha256"
    have = _sha256(sums)
    for t in data_tags(settings.root):
        if have and t["checksums_sha256"] == have:
            return {**t, "files": sum(1 for line in sums.read_text().splitlines() if line.strip())}
    return None


def specification(settings) -> dict[str, Any]:
    """The registered test as the code states it (the module's head)."""
    import pandas as pd

    from ch1runs.analysis import confirmatory, data, estimation, inference, randomisation, replication

    day = pd.Timedelta(days=1)
    return {
        "windows": {k: [str(a.date()), str((b - day).date())] for k, (a, b) in data.windows(settings).items()},
        "equation_1": {
            "outcome": "y: the pure suppliers' outflow over hours t+1 to t+24, each wallet's withdrawals capped at its "
                       "balance at the start of t, over the group's balance then (D6_outcomes' outflow_24h)",
            "terms": list(estimation.EQ1), "beta": estimation.TARGET, "fixed_effects": list(estimation.FE),
            "errors": "Driscoll-Kraay, Bartlett kernel", "bandwidth_hours": estimation.BANDWIDTH,
            "critical_values": "fixed-b, at the sample's bandwidth over its span", "level": confirmatory.LEVEL},
        "sample": {
            "markets": confirmatory.markets("confirmatory"), "pools": "lending",
            "few_suppliers": "pools with fewer than 100 non-intermediated suppliers before entry left out (D6_pools)",
            "utilisation_left_out_above": estimation.FULL,
            "excluded": "A6 as written: from a freeze, a pause or a change to the pool's supply or borrow cap to 24 "
                        "hours after it",
            "entry": "from the hour each pool enters", "every_variable_present": True},
        "h1p": {"pools": "every low-utilisation pool (keep_few)", "markets": confirmatory.markets("confirmatory"),
                "response": "phi + beta x U-bar, U-bar the sample's mean utilisation in units of 10 points",
                "override": "the response's 95% interval above zero: H1 not supported",
                "equivalence": "reported, not read: the 90% interval inside +/- the bound, and the narrowest band, on "
                               "every low-utilisation pool and on those with 100 or more suppliers",
                "bound": "the smallest effect of interest"},
        "placebo": {"terms": list(confirmatory.PLACEBO),
                    "outcome": "y taken 25 hours earlier: the outflow over hours t-24 to t-1",
                    "utilisation": "at t (read by the override); at t-25 (reported beside it)"},
        "randomisation": {"statistic": "beta's t, two-sided", "moved": list(randomisation.S1_COLUMNS),
                          "shifts": "every whole day at least buffer_days from the true alignment, for all pools "
                                    "together, circularly within the window",
                          "buffer_days": randomisation.BUFFER_DAYS},
        "decision_rule": DECISION_RULE, "readings": dict(confirmatory.READINGS),
        "smallest_effect_of_interest": {"share_of_the_pilot_mean": confirmatory.SESOI_SHARE,
                                        "pilot_markets": list(confirmatory.PILOT_MARKETS),
                                        "per": "1% adverse move (S1), per 10 points of utilisation"},
        "secondary": {"horizons_hours": list(replication.HORIZONS), "bandwidth": "twice the horizon",
                      "wild_bootstrap": {"reps": inference.REPS, "seed": inference.SEED},
                      "bandwidths_hours": list(inference.BANDWIDTHS)},
        "blinding": {"rule": blinding.RULE, "days": [blinding.MIN_DAYS, blinding.MAX_DAYS],
                     "clear_days": blinding.CLEAR_DAYS, "lifted_by_tag": TAG},
    }


def pilot_numbers(settings) -> dict[str, float]:
    """The smallest effect of interest, from the pilot (confirmatory.sesoi), and the pilot mean it is 10% of."""
    from ch1runs.analysis import confirmatory

    value = confirmatory.sesoi(settings)
    return {"smallest_effect_of_interest": value, "pilot_mean_outflow_24h": value / confirmatory.SESOI_SHARE}


def power_numbers() -> dict[str, Any]:
    power = REPORTED["primary sample, the pilot's noise"]["power"]
    return {"reported": REPORTED, "widening_rule": {
        "rule": f"power below {WIDENING:.0%} at the smallest effect of interest: SparkLend's and Compound v3's "
                "lending pools join the primary sample at G2",
        "power": power, "triggered": power < WIDENING}}


def build(settings) -> dict[str, Any]:
    """The record as the code, the files and the data give it now."""
    import numpy as np
    import pandas as pd

    root = Path(settings.root)
    return {
        "record": "Gate G2: the analysis code and the pilot-based numbers (Experimental design v2)",
        "data": data_identity(settings),
        "blinding_fingerprint": blinding.committed(settings),
        "registered": specification(settings),
        "pilot": pilot_numbers(settings),
        "power": power_numbers(),
        "files": file_digests(root),
        "version": __version__,
        "written_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "written_at_commit": (git(root, "rev-parse", "HEAD") or "").strip() or None,
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__},
    }


# ---------------------------------------------------------------------------- writing it

def _at(root: Path, rev: str, name: str) -> bytes | None:
    """A file as committed at `rev` (no filters: a notebook as stored), or None."""
    import subprocess

    try:
        out = subprocess.run(["git", "-C", str(root), "show", f"{rev}:{name}"], capture_output=True, timeout=60,
                             check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def tagged(root: Path) -> bool:
    return git(root, "rev-parse", "-q", "--verify", f"refs/tags/{TAG}") is not None


def uncommitted(root: Path) -> list[str]:
    """The files of the record that differ from HEAD (or are not committed)."""
    out = []
    for name, d in file_digests(root).items():
        blob = _at(root, "HEAD", name)
        if blob is None or digest(name, blob) != d:
            out.append(name)
    return out


def write(settings) -> dict[str, Any]:
    """Write docs/g2_record.json from the committed code; refused once the tag `code-g2` exists, with files of the
    record not committed, on data no tag records, or with the blinding's secret not matching its fingerprint."""
    root = Path(settings.root)
    if tagged(root):
        raise SystemExit(f"the tag {TAG} exists: G2 is passed and its record is frozen with it")
    dirty = uncommitted(root)
    if dirty:
        raise SystemExit(f"commit these first, so that the record names committed code: {', '.join(dirty)}")
    if data_identity(settings) is None:
        raise SystemExit("no data tag records this data folder's CHECKSUMS.sha256: freeze the data first "
                         "(docs/pipeline.md, the freeze)")
    if not blinding.check(settings):
        raise SystemExit("the blinding's secret does not match docs/blinding_fingerprint.txt: find out why first")
    rec = build(settings)
    path = record_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
    sha = _sha256(path)
    return {"written": str(path), "sha256": sha, "files": len(rec["files"]), "data": rec["data"]["tag"],
            "smallest_effect_of_interest": rec["pilot"]["smallest_effect_of_interest"],
            "next": [f"git add {'/'.join(RECORD)} && git commit -m 'G2 record'",
                     "ch1runs g2   (every check passing, the tag's pending)",
                     f'git tag -a {TAG} -m "G2: the analysis code and the pilot-based numbers registered; '
                     f'{"/".join(RECORD)} sha256 {sha}; {rec["data"]["tag"]}"',
                     "ch1runs g2   (the tag's check passing too)"]}


# ---------------------------------------------------------------------------- checking it

def _same(a: Any, b: Any) -> bool:
    return json.loads(json.dumps(a)) == json.loads(json.dumps(b))


def _differences(old: dict, new: dict) -> list[str]:
    return sorted(k for k in set(old) | set(new) if not _same(old.get(k), new.get(k)))


def check(settings) -> list[dict[str, Any]]:
    """The checks of the module's head, each with `pass`, `detail` and, for the tag before it exists, `pending`."""
    root = Path(settings.root)
    path = record_path(settings)
    if not path.is_file():
        return [{"check": "the record exists (docs/g2_record.json)", "pass": False,
                 "detail": "not written yet: `ch1runs g2 --write`, after committing the code"}]
    rec = json.loads(path.read_text())
    checks: list[dict[str, Any]] = []

    spec = specification(settings)
    diff = _differences(rec.get("registered", {}), spec)
    checks.append({"check": "the registered test is the one the code states (windows, equation (1), sample, H1-P, "
                            "placebo, randomisation, decision rule, secondary settings, blinding)",
                   "pass": not diff, "detail": f"differs: {', '.join(diff)}" if diff else "as recorded"})
    power = power_numbers()
    checks.append({"check": "the power reported, and the widening rule's verdict, are the code's",
                   "pass": _same(rec.get("power"), power),
                   "detail": f"power {power['widening_rule']['power']:.0%} at the smallest effect of interest: the "
                             f"widening rule is {'triggered' if power['widening_rule']['triggered'] else 'not'} "
                             "triggered"})

    files, now = rec.get("files", {}), file_digests(root)
    changed = sorted(n for n in files if n in now and now[n] != files[n])
    gone, added = sorted(set(files) - set(now)), sorted(set(now) - set(files))
    checks.append({"check": "every file of the record is as recorded (the analysis package and the modules it "
                            "imports, the configuration, requirements-analysis.txt, notebooks 03 and 04 by their "
                            "cells)",
                   "pass": not (changed or gone or added),
                   "detail": "; ".join(x for x in (f"changed: {', '.join(changed)}" if changed else "",
                                                   f"missing: {', '.join(gone)}" if gone else "",
                                                   f"not in the record: {', '.join(added)}" if added else "") if x)
                             or f"{len(files)} files"})

    ident = data_identity(settings)
    report_now = _sha256(Path(settings.reports_dir) / "data_report.md")
    ok = ident is not None and _same(ident, rec.get("data")) and report_now == ident.get("data_report_sha256")
    checks.append({"check": "the data folder is the tagged data the record names (CHECKSUMS.sha256 and "
                            "reports/data_report.md as the tag's message records them)",
                   "pass": ok,
                   "detail": (f"{ident['tag']}: {ident['files']:,} files" if ok else
                              "no data tag records this folder's CHECKSUMS.sha256" if ident is None else
                              f"the record names {(rec.get('data') or {}).get('tag')}, the folder is {ident['tag']}"
                              if not _same(ident, rec.get("data")) else
                              "reports/data_report.md is not the one the tag records")
                             + "; `sha256sum -c CHECKSUMS.sha256` in the data folder checks the files themselves"})

    fp = blinding.committed(settings)
    try:
        secret_ok = blinding.check(settings)
    except SystemExit:
        secret_ok = False
    checks.append({"check": "the blinding's secret matches the fingerprint the record holds",
                   "pass": bool(fp) and fp == rec.get("blinding_fingerprint") and secret_ok,
                   "detail": ("matches" if secret_ok else "the secret does not match docs/blinding_fingerprint.txt")
                             + ("" if fp == rec.get("blinding_fingerprint") else
                                "; the fingerprint is not the record's")})

    pilot, was = pilot_numbers(settings), rec.get("pilot") or {}
    same = all(math.isclose(pilot[k], was.get(k, math.nan), rel_tol=1e-9) for k in pilot)
    checks.append({"check": "the smallest effect of interest comes out the same from the pilot",
                   "pass": same, "detail": f"{pilot['smallest_effect_of_interest']:.6f} (the record: "
                                           f"{was.get('smallest_effect_of_interest', math.nan):.6f}); the pilot mean "
                                           f"{pilot['pilot_mean_outflow_24h']:.4%}"})
    checks.append(_tag_check(root, rec, path))
    return checks


def _tag_check(root: Path, rec: dict, path: Path) -> dict[str, Any]:
    name = "/".join(RECORD)
    sha = _sha256(path)
    if not tagged(root):
        head = _at(root, "HEAD", name)
        committed = head is not None and head == path.read_bytes()
        return {"check": f"the tag {TAG} holds this record and its files", "pass": False, "pending": True,
                "detail": (f"not tagged yet; the record is committed: tag it with git tag -a {TAG} -m \"G2: ...; "
                           f"{name} sha256 {sha}\"" if committed else
                           f"not tagged yet; commit {name} first")}
    blob = _at(root, TAG, name)
    problems = []
    if blob is None or blob != path.read_bytes():
        problems.append("the record at the tag is not this one")
    for f, d in rec.get("files", {}).items():
        at = _at(root, TAG, f)
        if at is None or digest(f, at) != d:
            problems.append(f"{f} differs at the tag")
    message = git(root, "tag", "--list", "--format=%(contents)", TAG) or ""
    if sha not in message:
        problems.append("the tag's message does not carry the record's sha256")
    return {"check": f"the tag {TAG} holds this record and its files, and its message the record's sha256",
            "pass": not problems, "detail": "; ".join(problems[:6]) + (" ..." if len(problems) > 6 else "")
            if problems else f"{len(rec.get('files', {}))} files and the record as at the tag"}
