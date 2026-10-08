import pyarrow as pa
import pytest

from ch1runs.storage import Store, sha256_file


def test_write_manifest_and_completion(tmp_path):
    store = Store(tmp_path)
    path = store.partition("raw/T", market="m", month="2024-01")
    table = pa.table({"x": [1, 2, 3]})
    man = store.write(table, path, name="T", params={"a": 1})
    assert man["rows"] == 3 and man["sha256"] == sha256_file(path)
    assert store.is_complete(path, {"a": 1}, verify_hash=True)
    assert not store.is_complete(path, {"a": 2})
    assert store.read_all("raw/T").num_rows == 3
    out = store.write_checksums()
    assert man["sha256"] in out.read_text()


def test_checksums_skip_source_and_catch_damaged_files(tmp_path):
    store = Store(tmp_path)
    kept = store.partition("raw/T", month="2024-01")
    raw = store.partition("source/logs", market="m", month="2024-01")
    store.write(pa.table({"x": [1]}), kept, name="T")
    store.write(pa.table({"x": [2]}), raw, name="logs")
    text = store.write_checksums(exclude=("source/",)).read_text()
    assert "raw/T/" in text and "source/" not in text
    kept.write_bytes(kept.read_bytes() + b"x")  # damage a file after it was written
    with pytest.raises(SystemExit):
        store.write_checksums()


def test_missing_manifest_means_incomplete(tmp_path):
    store = Store(tmp_path)
    path = store.partition("raw/T", month="2024-02")
    store.write(pa.table({"x": [1]}), path, name="T")
    store.manifest_path(path).unlink()
    assert not store.is_complete(path)
