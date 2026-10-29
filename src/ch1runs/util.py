"""Small helpers shared by every chunk: time, months, hex, naming and the data freezes' git tags."""

from __future__ import annotations

import datetime as dt
import logging
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

UTC = dt.UTC
ZERO_ADDRESS = "0x" + "0" * 40

# The Merge (first proof-of-stake block). After it, block timestamps move in
# 12-second slots, which the hour index relies on for its fast path.
MERGE_BLOCK = 15_537_394
MERGE_TIMESTAMP = 1_663_224_179
SLOT_SECONDS = 12

log = logging.getLogger("ch1runs")


def setup_logging(verbose: int = 0) -> None:
    level = logging.DEBUG if verbose > 0 else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # The HTTP library logs every request with its full URL, which can contain an API key: keep it quiet.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


# --------------------------------------------------------------------------- time

def parse_date(value: str | dt.date) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def midnight_utc(day: dt.date) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, tzinfo=UTC)


def to_unix(moment: dt.datetime) -> int:
    if moment.tzinfo is None:
        raise ValueError("naive datetime; every time in this project is UTC")
    return int(moment.timestamp())


def from_unix(seconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(seconds), tz=UTC)


def unix_seconds(column):
    """Unix seconds (a NumPy int64 array) of an Arrow timestamp column, whatever its unit: Parquet stores
    second timestamps as milliseconds, so a column written as timestamp[s] reads back as timestamp[ms]."""
    import numpy as np
    import pyarrow as pa

    factor = {"s": 1, "ms": 1000, "us": 1_000_000, "ns": 1_000_000_000}[column.type.unit]
    return np.asarray(column.cast(pa.int64()).to_numpy(zero_copy_only=False), dtype=np.int64) // factor


def iso(seconds: int) -> str:
    return from_unix(seconds).strftime("%Y-%m-%dT%H:%M:%SZ")


def month_key(seconds: int) -> str:
    return from_unix(seconds).strftime("%Y-%m")


def month_start(month: str) -> dt.datetime:
    year, mon = (int(x) for x in month.split("-"))
    return dt.datetime(year, mon, 1, tzinfo=UTC)


def next_month_start(month: str) -> dt.datetime:
    start = month_start(month)
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def iter_months(first: dt.date, last: dt.date) -> list[str]:
    """Months touched by the inclusive date range [first, last], as 'YYYY-MM'."""
    if last < first:
        return []
    out, cur = [], dt.date(first.year, first.month, 1)
    while cur <= last:
        out.append(cur.strftime("%Y-%m"))
        cur = dt.date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
    return out


def boundary_grid(start: dt.datetime, stop: dt.datetime, minutes: int) -> list[int]:
    """Unix times from start to stop inclusive, every `minutes`."""
    if 60 % minutes and minutes % 60:
        raise ValueError("grid_minutes must divide an hour or be a whole number of hours")
    step = minutes * 60
    first, last = to_unix(start), to_unix(stop)
    if first % step:
        raise ValueError("grid start must sit on the grid")
    return list(range(first, last + 1, step))


# --------------------------------------------------------------------------- hex

def to_hex(n: int) -> str:
    return hex(int(n))


def hex_to_int(value: str | int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    return int(value, 16)


def norm_address(address: str) -> str:
    a = address.strip().lower()
    if not re.fullmatch(r"0x[0-9a-f]{40}", a):
        raise ValueError(f"not an address: {address!r}")
    return a


def chunked(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


# --------------------------------------------------------------------------- names

_SNAKE_1 = re.compile(r"(.)([A-Z][a-z]+)")
_SNAKE_2 = re.compile(r"([a-z0-9])([A-Z])")


def snake(name: str) -> str:
    """camelCase to snake_case: onBehalfOf -> on_behalf_of, useATokens -> use_a_tokens."""
    s = _SNAKE_1.sub(r"\1_\2", name)
    s = _SNAKE_2.sub(r"\1_\2", s)
    return s.lower()


def bytes32_text(value: str) -> str:
    """Render a bytes32 hex id as text when it is printable ASCII (e.g. 'POOL')."""
    raw = bytes.fromhex(value[2:]).rstrip(b"\x00")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return value
    return text if text.isprintable() and text else value


DATA_TAGS = "data-v*"      # the data freezes' tags (docs/pipeline.md, the freeze)


def git(root: Path | str, *args: str) -> str | None:
    """A git command's output in the repository at `root`, or None (no git, not a repository, or it failed)."""
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60,
                             check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def data_tags(root: Path | str) -> list[dict]:
    """The data freezes' tags in the repository at `root`, newest first: each with its commit and the SHA-256s its
    message records, of CHECKSUMS.sha256 and of reports/data_report.md (None where it records neither). Empty
    without git or outside a repository."""
    out = []
    for name in (git(root, "tag", "--list", DATA_TAGS) or "").split():
        message = git(root, "tag", "--list", "--format=%(contents)", name) or ""
        sums = re.search(r"CHECKSUMS\.sha256\s+([0-9a-f]{64})", message)
        report = re.search(r"data_report\.md\s+([0-9a-f]{64})", message)
        out.append({"tag": name, "commit": (git(root, "rev-list", "-n", "1", name) or "").strip() or None,
                    "checksums_sha256": sums.group(1) if sums else None,
                    "data_report_sha256": report.group(1) if report else None})
    return sorted(out, key=lambda t: [int(x) for x in re.findall(r"\d+", t["tag"])], reverse=True)
