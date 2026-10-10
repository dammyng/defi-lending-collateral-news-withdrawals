import numpy as np
import pyarrow as pa

from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.qa import _longest_gaps
from ch1runs.registry import Registry
from ch1runs.timeindex import HourIndex
from ch1runs.util import to_unix

from conftest import utc

T0 = to_unix(utc(2024, 1, 1))


def _world(store, days: int, active):
    """`days` days of hourly boundaries from T0; one log in every hour h (counted from T0) with active(h)."""
    times = np.arange(T0, T0 + days * 86400 + 1, 3600)
    blocks = 1_000_000 + (times - T0) // 12  # B(T): 300 blocks an hour
    index = HourIndex(times, blocks)
    registry = Registry(
        [{"market": "m", "role": "pool", "address": "0x" + "11" * 20, "reserve": None,
          "valid_from_block": 1_000_000, "source": "config"}],
        [{"market": "m", "reserve": "0x" + "22" * 20, "listed_block": 1_000_000, "dropped_block": None}],
    )
    by_month: dict[str, list[int]] = {}
    for h, t in enumerate(times[:-1]):
        if active(h):
            month = "2024-01" if t < to_unix(utc(2024, 2, 1)) else "2024-02"
            by_month.setdefault(month, []).append(int(index.block_before(int(t))) + 1)
    for month, log_blocks in by_month.items():
        store.write(pa.table({"block_number": pa.array(log_blocks, pa.int64())}),
                    store.partition(LOGS_TABLE, market="m", month=month), name="source_logs")
    return index, registry


def test_gap_check_flags_a_silent_day(settings, store):
    # 30 silent hours on days 8 and 9: after the first week, so they count.
    index, registry = _world(store, 10, lambda h: not 7 * 24 + 10 <= h < 7 * 24 + 40)
    gaps = _longest_gaps(settings, store, registry, index)
    assert gaps == [{"market": "m", "checked_from": "2024-01-08T00:00:00Z", "hours": 30,
                     "from": "2024-01-08T10:00:00Z", "to": "2024-01-09T16:00:00Z"}]


def test_gap_check_ignores_the_first_week(settings, store):
    index, registry = _world(store, 10, lambda h: not 24 <= h < 72)  # two silent days in week one
    assert _longest_gaps(settings, store, registry, index)[0]["hours"] == 0


def test_gap_check_waits_for_a_soft_launch(settings, store):
    # January: a few test transactions (as SparkLend in April 2023); February: activity every hour.
    index, registry = _world(store, 41, lambda h: h in (30, 500) or h >= 31 * 24)
    gap = _longest_gaps(settings, store, registry, index)[0]
    assert gap["checked_from"] == "2024-02-01T00:00:00Z" and gap["hours"] == 0
    # The same launch followed by a silent day in February is still caught.
    index, registry = _world(store, 41, lambda h: h in (30, 500) or (h >= 31 * 24 and not 35 * 24 <= h < 36 * 24 + 2))
    assert _longest_gaps(settings, store, registry, index)[0]["hours"] == 26


def test_hour_check_tolerates_network_incidents_but_not_anomalies(settings, store):
    """Hours with ~72% of slots filled (as on 4 Dec 2025) pass and are listed; half the slots empty fails."""
    import json

    from ch1runs.qa import qa_hours
    from ch1runs.timeindex import TABLE as R01
    from ch1runs.timeindex import Boundary, boundaries_table

    def write(counts):
        t0, block, rows = to_unix(utc(2025, 12, 4)), 23_000_000, []
        for i in range(len(counts) + 1):
            t = t0 + 3600 * i
            rows.append(Boundary(t, block, t - 5, t + 7))
            block += counts[i] if i < len(counts) else 0
        store.write(boundaries_table(rows), store.partition(R01, month="2025-12"), name="R01_hour_blocks")

    write([296, 295, 217, 216, 298])
    assert qa_hours(settings, store)
    report = json.loads((settings.reports_dir / "qa" / "chunk1_hour_index.json").read_text())
    listed = report["tables"]["Steps after the Merge with fewer than 80% of slots filled (network incidents)"]
    assert [(r["step_start"], r["blocks"]) for r in listed] == [("2025-12-04T02:00:00Z", 217),
                                                                ("2025-12-04T03:00:00Z", 216)]
    write([296, 140, 298])
    assert not qa_hours(settings, store)
