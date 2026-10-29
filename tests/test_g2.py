"""Gate G2 (analysis/g2.py): the record of the registered analysis and its check, on a repository made for the test
(git), the pilot's numbers stubbed; the record's files against the modules the analysis imports; and the guard on the
data files a data tag records (report.refuse_frozen). Needs git and the analysis packages."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("pandas")
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

from ch1runs import cli, report  # noqa: E402
from ch1runs.analysis import blinding, g2  # noqa: E402
from ch1runs.util import data_tags  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
NB = {"cells": [{"cell_type": "markdown", "id": "a", "metadata": {}, "source": ["# A notebook"]},
                {"cell_type": "code", "id": "b", "metadata": {}, "execution_count": None, "outputs": [],
                 "source": ["x = 1\n", "x"]}],
      "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
PILOT = {"smallest_effect_of_interest": 0.00173, "pilot_mean_outflow_24h": 0.0173}


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout


def _sha(path):
    return g2._sha256(Path(path))


@pytest.fixture()
def repo(settings, monkeypatch):
    """A repository with the record's kinds of files, a blinding drawn for the test, and data frozen as data-v1.0."""
    root = Path(settings.root)
    for name, text in (("src/ch1runs/analysis/estimation.py", "from ch1runs.config import x\nEQ1 = []\n"),
                       ("src/ch1runs/config.py", "from ch1runs import util\n"), ("src/ch1runs/util.py", "# u\n"),
                       ("src/ch1runs/__init__.py", "__version__ = '0'\n"), ("src/ch1runs/cli.py", "# not imported\n"),
                       ("config/study.yaml", "windows: {}\n"), ("requirements-analysis.txt", "pandas\n"),
                       (".gitignore", "data/\nreports/\n")):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    (root / "notebooks").mkdir()
    for name in ("03_pilot_regression", "04_confirmatory_test"):
        (root / "notebooks" / f"{name}.ipynb").write_text(json.dumps(NB))
    blinding.draw(settings)
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    (Path(settings.data_dir) / "CHECKSUMS.sha256").write_text("ab  raw/x.parquet\ncd  raw/y.parquet\n")
    Path(settings.reports_dir).mkdir(parents=True, exist_ok=True)
    (Path(settings.reports_dir) / "data_report.md").write_text("# The data report\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "code")
    sums, rep = _sha(Path(settings.data_dir) / "CHECKSUMS.sha256"), _sha(Path(settings.reports_dir) / "data_report.md")
    _git(root, "tag", "-a", "data-v1.0", "-m", f"Data v1.0; CHECKSUMS.sha256 {sums}, data_report.md {rep}")
    monkeypatch.setattr(g2, "pilot_numbers", lambda s: dict(PILOT))
    return root


def _by_start(checks):
    return {c["check"].split(" (")[0].split(",")[0]: c for c in checks}


def test_a_notebook_counts_by_its_cells_sources_only():
    run = json.loads(json.dumps(NB))
    run["cells"][1]["outputs"] = [{"output_type": "execute_result", "data": {"text/plain": "1"}}]
    run["cells"][1]["execution_count"] = 3
    run["metadata"] = {"kernelspec": {"name": "python3"}}
    a, b = (g2.digest("n.ipynb", json.dumps(x).encode()) for x in (NB, run))
    edited = json.loads(json.dumps(NB))
    edited["cells"][1]["source"] = ["x = 2\n", "x"]
    assert a == b != g2.digest("n.ipynb", json.dumps(edited).encode())
    nb04 = "notebooks/04_confirmatory_test.ipynb"
    setting = json.loads(json.dumps(NB))
    setting["cells"][1]["source"] = ['WINDOW = "pilot"\n', "GROUP = 'pure'"]
    g3 = json.loads(json.dumps(setting))
    g3["cells"][1]["source"] = ['WINDOW = "confirmatory"\n', "GROUP = 'pure'"]
    other = json.loads(json.dumps(setting))
    other["cells"][1]["source"] = ['WINDOW = "pilot"\n', "GROUP = 'levered'"]
    d = {k: g2.digest(nb04, json.dumps(v).encode()) for k, v in (("pilot", setting), ("g3", g3), ("other", other))}
    assert d["pilot"] == d["g3"] != d["other"]                       # G3's one change does not count; others do
    assert g2.digest("notebooks/03_pilot_regression.ipynb", json.dumps(setting).encode()) != g2.digest(
        "notebooks/03_pilot_regression.ipynb", json.dumps(g3).encode())
    assert g2.digest("a.py", b"x") == g2.digest("b.py", b"x") != g2.digest("a.py", b"y")


def test_the_record_holds_every_module_the_analysis_and_its_notebooks_import(tmp_path):
    """The seeds (the analysis package, notebooks 03 and 04), every ch1runs module they import at any remove, inside
    functions too and through `from ch1runs import x`, but not the package's __init__ nor a module none imports."""
    root = tmp_path
    files = {"src/ch1runs/__init__.py": "__version__ = '0'\n",
             "src/ch1runs/analysis/__init__.py": "",
             "src/ch1runs/analysis/a.py": "def f():\n    from ch1runs import shocks\n    return shocks\n",
             "src/ch1runs/shocks.py": "import ch1runs.storage\nfrom ch1runs.util import x\n",
             "src/ch1runs/storage.py": "", "src/ch1runs/util.py": "", "src/ch1runs/ledger.py": "",
             "src/ch1runs/cli.py": "from ch1runs import ledger\n", "config/study.yaml": "",
             "notebooks/03_pilot_regression.ipynb": json.dumps({**NB, "cells": [
                 {"cell_type": "code", "source": ["%matplotlib inline\n", "from ch1runs.analysis import a\n"]}]}),
             "notebooks/04_confirmatory_test.ipynb": json.dumps(NB)}
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    assert g2.frozen_files(root) == [
        "notebooks/03_pilot_regression.ipynb", "notebooks/04_confirmatory_test.ipynb",
        "src/ch1runs/analysis/__init__.py", "src/ch1runs/analysis/a.py", "src/ch1runs/shocks.py",
        "src/ch1runs/storage.py", "src/ch1runs/util.py", "config/study.yaml"]
    real = set(g2.frozen_files(REPO))
    assert {"src/ch1runs/analysis/g2.py", "src/ch1runs/config.py", "src/ch1runs/shocks.py",
            "notebooks/04_confirmatory_test.ipynb", "config/study.yaml", "requirements-analysis.txt"} <= real
    assert not {"src/ch1runs/__init__.py", "src/ch1runs/cli.py", "src/ch1runs/qa_failed.py"} & real


def test_the_data_tags_are_read_newest_first_with_their_hashes(repo, settings):
    _git(repo, "tag", "-a", "data-v1.10", "-m", "Data v1.10, recording nothing")
    _git(repo, "tag", "-a", "data-v1.2", "-m", "Data v1.2")
    tags = data_tags(repo)
    assert [t["tag"] for t in tags] == ["data-v1.10", "data-v1.2", "data-v1.0"]
    assert tags[2]["checksums_sha256"] == _sha(Path(settings.data_dir) / "CHECKSUMS.sha256")
    assert tags[0]["checksums_sha256"] is None and tags[2]["commit"] == _git(repo, "rev-parse", "HEAD").strip()
    assert data_tags(repo / "nowhere") == []
    ident = g2.data_identity(settings)
    assert ident["tag"] == "data-v1.0" and ident["files"] == 2


def test_the_record_is_written_from_committed_code_then_checked_then_tagged(repo, settings):
    checks = g2.check(settings)
    assert len(checks) == 1 and not checks[0]["pass"] and "--write" in checks[0]["detail"]
    est = repo / "src/ch1runs/analysis/estimation.py"
    est.write_text("EQ1 = ['s']\n")
    with pytest.raises(SystemExit, match=r"commit these first.*estimation\.py"):
        g2.write(settings)
    _git(repo, "checkout", "--", "src/ch1runs/analysis/estimation.py")
    out = g2.write(settings)
    rec = json.loads(g2.record_path(settings).read_text())
    assert out["sha256"] == _sha(g2.record_path(settings)) and out["data"] == "data-v1.0"
    assert set(rec["files"]) == {"src/ch1runs/analysis/estimation.py", "src/ch1runs/config.py", "src/ch1runs/util.py",
                                 "config/study.yaml", "requirements-analysis.txt",
                                 "notebooks/03_pilot_regression.ipynb", "notebooks/04_confirmatory_test.ipynb"}
    assert rec["pilot"] == PILOT and rec["blinding_fingerprint"] == blinding.committed(settings)
    assert rec["registered"]["equation_1"]["beta"] == "s_u" and not rec["power"]["widening_rule"]["triggered"]
    assert any(out["sha256"] in step and step.startswith("git tag -a code-g2") for step in out["next"])

    checks = g2.check(settings)
    assert all(c["pass"] for c in checks[:-1]) and checks[-1].get("pending")
    assert "commit docs/g2_record.json first" in checks[-1]["detail"]
    _git(repo, "add", "docs/g2_record.json")
    _git(repo, "commit", "-q", "-m", "G2 record")
    assert f"sha256 {out['sha256']}" in g2.check(settings)[-1]["detail"]

    _git(repo, "tag", "-a", "code-g2", "-m", f"G2; docs/g2_record.json sha256 {out['sha256']}; data-v1.0")
    checks = g2.check(settings)
    assert all(c["pass"] and not c.get("pending") for c in checks) and blinding.may_unblind(settings)
    with pytest.raises(SystemExit, match="G2 is passed"):
        g2.write(settings)

    (repo / "notebooks" / "04_confirmatory_test.ipynb").write_text(json.dumps(
        {**NB, "cells": [*NB["cells"], {"cell_type": "code", "id": "c", "metadata": {}, "execution_count": None,
                                        "outputs": [], "source": ["y = 2"]}]}))
    (repo / "src/ch1runs/analysis/new.py").write_text("# added after G2\n")
    checks = _by_start(g2.check(settings))
    files = checks["every file of the record is as recorded"]
    assert not files["pass"] and "changed: notebooks/04_confirmatory_test.ipynb" in files["detail"]
    assert "not in the record: src/ch1runs/analysis/new.py" in files["detail"]
    assert checks["the tag code-g2 holds this record and its files"]["pass"]       # the tag keeps what was registered


def test_the_check_fails_on_other_data_another_secret_or_another_pilot_number(repo, settings, monkeypatch):
    g2.write(settings)
    (Path(settings.reports_dir) / "data_report.md").write_text("# Written again\n")
    blinding.secret_path(settings).write_text(json.dumps({"shift_days": 40, "salt": "00", "drawn_utc": "x"}))
    monkeypatch.setattr(g2, "pilot_numbers", lambda s: {**PILOT, "smallest_effect_of_interest": 0.002})
    checks = _by_start(g2.check(settings))
    assert "not the one the tag records" in checks["the data folder is the tagged data the record names"]["detail"]
    assert not checks["the blinding's secret matches the fingerprint the record holds"]["pass"]
    assert not checks["the smallest effect of interest comes out the same from the pilot"]["pass"]
    (Path(settings.data_dir) / "CHECKSUMS.sha256").write_text("ef  raw/z.parquet\n")
    assert "no data tag records" in _by_start(g2.check(settings))[
        "the data folder is the tagged data the record names"]["detail"]
    with pytest.raises(SystemExit, match="no data tag records"):
        g2.write(settings)


def test_the_files_a_data_tag_records_are_not_written_over(repo, settings):
    path = Path(settings.reports_dir) / "data_report.md"
    with pytest.raises(SystemExit, match=r"data-v1\.0 records"):
        report.refuse_frozen(settings, path)
    report.refuse_frozen(settings, path, force=True)
    report.refuse_frozen(settings, Path(settings.reports_dir) / "absent.md")
    with pytest.raises(SystemExit, match=r"data-v1\.0 records"):
        report.refuse_frozen(settings, Path(settings.data_dir) / "CHECKSUMS.sha256")
    path.write_text("# not frozen\n")
    report.refuse_frozen(settings, path)
    args = cli.build_parser().parse_args(["checksums", "--force"])
    assert args.force and cli.build_parser().parse_args(["report"]).force is False
    assert cli.build_parser().parse_args(["g2", "--write"]).write
