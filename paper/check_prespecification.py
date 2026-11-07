"""The checks of the pre-specification, in a few seconds, from a clone of the git bundle with the deposited data.

1. The tags' dates: the frozen data, the registered code (`code-g2`) and the test's one run (`result-g3`), then the
   secondary family's code (`code-g2s`), D7's freeze (`exits-v1`) and H3's code (`code-g2h3`).
2. The blinding: the secret in data/blinding/ matches the fingerprint committed on 27 October 2026.
3. The gates' own checks, as `ch1runs g2`, `ch1runs g2s` and `ch1runs g2h3` run them: each record against the code,
   the data, the blinding and its tag.
4. The executed notebooks of the three confirmatory runs against the SHA-256s recorded for them.

In November 2026 the history was rewritten with git filter-repo to correct commit metadata. That changed every
commit hash but no file, date or tag message. The gates' records name the data's commits by their old hashes, so the
check of the data's identity fails as it stands. This script runs that check again with the old hashes translated by
docs/commit_map.txt and reports both.

    python paper/check_prespecification.py
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

from ch1runs.analysis import blinding, g2
from ch1runs.config import load_settings
from ch1runs.h3 import record as h3r
from ch1runs.secondary import record as g2s

ORDER = ["data-v2.2", "code-g2", "result-g3", "code-g2s", "exits-v1", "code-g2h3"]


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()


def sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def show(name: str, checks: list[dict]) -> list[str]:
    print(f"\n{name}: {sum(c['pass'] for c in checks)} of {len(checks)} checks pass")
    for c in checks:
        print(f"  {'pass' if c['pass'] else 'FAIL'}  {c['check']}")
    return [c["check"] for c in checks if not c["pass"]]


def main():
    settings = load_settings()
    root = Path(settings.root)
    old_to_new = dict(line.split() for line in (root / "docs" / "commit_map.txt").read_text().splitlines()[1:]
                      if line.strip())
    new_to_old = {new: old for old, new in old_to_new.items()}

    print("1. The tags, in the order of their dates (UTC, as git recorded them)")
    for tag in sorted(ORDER, key=lambda t: git(root, "tag", "--list", "--format=%(taggerdate:unix)", t) or "0"):
        when = git(root, "tag", "--list", "--format=%(taggerdate:iso8601)", tag) or "missing"
        print(f"  {when}  {tag}")
    text = (root / "docs" / "blinding_fingerprint.txt").read_text()
    drawn = re.search(r"^drawn (\S+)", text, re.M)
    print(f"  the blinding's fingerprint was drawn at {drawn.group(1) if drawn else '?'} "
          "(docs/blinding_fingerprint.txt); git dates are set by the author's machine, and the fingerprint was not "
          "sent to anyone at the time, so these dates are not independent evidence")

    print("\n2. The blinding")
    print(f"  the secret matches the committed fingerprint: {blinding.check(settings)} "
          f"(shift {blinding.shift_days(settings)} days)")

    print("\n3. The gates' records, as the gates check them")
    gates = [("ch1runs g2 (docs/g2_record.json)", g2.check), ("ch1runs g2s (docs/g2s_record.json)", g2s.check),
             ("ch1runs g2h3 (docs/g2h3_record.json)", h3r.check)]
    failed = {name: show(name, fn(settings)) for name, fn in gates}

    if any(failed.values()):
        print("\n   The same checks with the records' old commit hashes translated by docs/commit_map.txt:")
        data_identity, d7_identity = g2.data_identity, h3r.d7_identity

        def translated(fn):
            def wrapped(s):
                r = fn(s)
                return dict(r, commit=new_to_old.get(r.get("commit"), r.get("commit"))) if r else r
            return wrapped

        g2.data_identity, h3r.d7_identity = translated(data_identity), translated(d7_identity)
        try:
            for name, fn in gates:
                if failed[name]:
                    again = {c["check"]: c["pass"] for c in fn(settings)}
                    for check in failed[name]:
                        print(f"  {'pass' if again.get(check) else 'FAIL'}  {name.split(' (')[0]}: {check}")
        finally:
            g2.data_identity, h3r.d7_identity = data_identity, d7_identity
        rec = json.loads((root / "docs" / "g2_record.json").read_text())["data"]
        print(f"  for example, the record names {rec['tag']} at {rec['commit'][:8]}, which the map gives as "
              f"{old_to_new.get(rec['commit'], '?')[:8]}; git gives {git(root, 'rev-list', '-n', '1', rec['tag'])[:8]}")

    print("\n4. The executed notebooks of the confirmatory runs")
    reports = Path(settings.reports_dir)
    recorded = {"g3_04_confirmatory_test.ipynb": re.search(r"sha256 ([0-9a-f]{64})",
                                                           git(root, "tag", "--list", "--format=%(contents)",
                                                               "result-g3"))}
    notes = (root / "docs" / "pipeline.md").read_text()
    for name in ("05_secondary_hypotheses.ipynb", "07_h3_claims.ipynb"):
        recorded[name] = re.search(r"`reports/" + re.escape(name) + r"`, sha256\s+([0-9a-f]{64})", notes)
    for name, hit in recorded.items():
        have = sha256(reports / name)
        where = "the tag result-g3" if name.startswith("g3") else "docs/pipeline.md"
        print(f"  {'pass' if hit and have == hit.group(1) else 'FAIL'}  {name} as {where} records it"
              + ("" if have else f" (not found in {reports}: set CH1RUNS_REPORTS_DIR to data/reports)"))


if __name__ == "__main__":
    main()
