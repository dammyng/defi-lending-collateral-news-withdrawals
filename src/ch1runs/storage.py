"""Parquet storage with atomic writes and a JSON manifest beside every file.

Layout (all under the data directory):

    source/   exact copies of what the RPC endpoint returned (raw logs)
    raw/      R-tables: typed rows decoded from source/ or read from contracts
    registry/ market and reserve registries
    derived/  D-tables (chunks 7 onwards)

Every Parquet file `x.parquet` has a manifest `x.parquet.json` recording rows,
columns, SHA-256, the code version, the parameters used and the inputs read.
A file without a manifest is treated as incomplete and rebuilt.
"""

from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import os
import platform
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from ch1runs import __version__

PARQUET_OPTIONS = {"compression": "zstd", "compression_level": 6, "use_dictionary": True, "write_statistics": True}


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _git(*args: str) -> str | None:
    """Output of a git command run in the package folder, or None outside a repository."""
    try:
        out = subprocess.run(["git", *args], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip()


@functools.lru_cache(maxsize=1)
def code_identity() -> dict[str, Any]:
    """Version, commit and environment recorded in every manifest (read once per run)."""
    commit = _git("rev-parse", "HEAD")
    status = _git("status", "--porcelain", "--untracked-files=no")
    return {
        "package": "ch1runs",
        "version": __version__,
        "git_commit": commit or None,
        "git_dirty": (status != "") if status is not None else None,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "pyarrow": pa.__version__,
    }


class Store:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ paths
    def partition(self, table: str, **parts: str) -> Path:
        """data/<table>/<k=v>/.../part-0.parquet (Hive-style, readable by DuckDB and Arrow)."""
        path = self.root / table
        for key, value in parts.items():
            path = path / f"{key}={value}"
        return path / "part-0.parquet"

    def file(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @staticmethod
    def manifest_path(path: Path) -> Path:
        return path.with_name(path.name + ".json")

    def relative(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    # ------------------------------------------------------------------ write
    def write(
        self,
        table: pa.Table,
        path: Path,
        *,
        name: str,
        params: dict[str, Any] | None = None,
        inputs: Iterable[Path] = (),
    ) -> dict[str, Any]:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        pq.write_table(table, tmp, **PARQUET_OPTIONS)
        os.replace(tmp, path)
        manifest = {
            "table": name,
            "path": self.relative(path),
            "rows": table.num_rows,
            "columns": table.schema.names,
            "schema": [f"{f.name}: {f.type}" for f in table.schema],
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "created_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "code": code_identity(),
            "params": params or {},
            "inputs": [{"path": self.relative(p), "sha256": self.manifest(p).get("sha256")} for p in inputs],
        }
        mpath = self.manifest_path(path)
        mtmp = mpath.with_name(mpath.name + ".tmp")
        mtmp.write_text(json.dumps(manifest, indent=2, sort_keys=True, default=str))
        os.replace(mtmp, mpath)
        return manifest

    # ------------------------------------------------------------------ read
    def manifest(self, path: Path) -> dict[str, Any]:
        mpath = self.manifest_path(path)
        if not mpath.is_file():
            return {}
        return json.loads(mpath.read_text())

    def is_complete(self, path: Path, expect: dict[str, Any] | None = None, verify_hash: bool = False) -> bool:
        """True when the file and its manifest exist and the manifest params include `expect`."""
        if not path.is_file():
            return False
        manifest = self.manifest(path)
        if not manifest:
            return False
        if expect:
            params = manifest.get("params", {})
            if any(params.get(k) != v for k, v in expect.items()):
                return False
        return not verify_hash or sha256_file(path) == manifest.get("sha256")

    def read(self, path: Path, columns: list[str] | None = None) -> pa.Table:
        return pq.read_table(path, columns=columns)

    def files(self, table: str) -> list[Path]:
        base = self.root / table
        return sorted(base.rglob("part-*.parquet")) if base.exists() else []

    def read_all(self, table: str, columns: list[str] | None = None) -> pa.Table | None:
        paths = self.files(table)
        if not paths:
            return None
        return pa.concat_tables([pq.read_table(p, columns=columns) for p in paths], promote_options="default")

    # ------------------------------------------------------------------ deposit
    def write_checksums(self, exclude: Iterable[str] = ()) -> Path:
        """CHECKSUMS.sha256 over every Parquet file, for a deposit (check with `sha256sum -c`).

        Each file is hashed again and compared with its manifest, so a file changed or
        damaged after it was written stops the deposit instead of entering it.
        """
        skip = tuple(exclude)
        lines, bad = [], []
        for path in sorted(self.root.rglob("*.parquet")):
            rel = self.relative(path)
            if skip and rel.startswith(skip):
                continue
            digest = sha256_file(path)
            recorded = self.manifest(path).get("sha256")
            if recorded and recorded != digest:
                bad.append(rel)
            lines.append(f"{digest}  {rel}")
        if bad:
            raise SystemExit(f"{len(bad)} files differ from their manifests (first: {bad[0]}); rebuild them first")
        out = self.root / "CHECKSUMS.sha256"
        out.write_text("\n".join(lines) + ("\n" if lines else ""))
        return out
