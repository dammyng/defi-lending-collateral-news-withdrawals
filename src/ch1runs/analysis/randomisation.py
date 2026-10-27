"""Randomisation inference for equation (1) (Experimental design v2, "Inference, power and decision rules": S1 is
shifted for all pools together by whole days, circularly within the window, keeping each pool's utilisation path;
the statistic is the studentised t, two-sided; docs/decisions.md, 27 October 2026).

It checks the inference under the sharp null: S1 has no effect on any pool's outflow in any hour. Were that so, the
outflows would have been what they were whatever the timing of S1, so S1's path moved in time against everything
else gives draws of the statistic with nothing there. Where the actual statistic falls among them is the p-value.

* What moves: S1 and its 24-hour sum (`s1`, `s1_prev24`), for all pools together, by whole days, circularly within
  the window (the end wraps round to the start). The terms with utilisation are recomputed with each pool's own
  utilisation, which stays where it is, as do S2, the depeg, the outcomes and the other controls. Whole days keep
  S1's hours of the day against the outflows' hours of the day; one shift for all pools keeps S1's moves across
  pools together.
* Which shifts: every whole number of days that puts S1 at least 30 days from its true alignment on either side,
  wrapping round: D - 59 of them in a window of D days (124 in the pilot's 183). All of them, rather than the
  design's 1,000 drawn at random, which a window of D days cannot supply: it has only D - 1 distinct shifts, and
  taking every one gives exactly the distribution that random draws would approximate. The 30 days keep the true
  alignment and its neighbours out: while S1 is blinded, so that the reference set says nothing about the result;
  after, so that it holds no shift that keeps part of a real effect (an episode lasts days, and each outcome spans
  24 hours), and so that the test run after unblinding is the one rehearsed on the pilot.
* While blinded, the panel's S1 already sits at one of these alignments, the secret one: the reference set is the
  others, the observed statistic is itself a draw with nothing there, and its p-value is noise. The statistics come
  back sorted, so nothing in their order points to the secret. The blinding counts its days in the hours in which
  a pool has S1 (`panel.blind_shocks`), so where a pool lacks S1 some of it sits nearer its own hours than the
  shift says, by up to the hours it lacks: a blinded panel is refused if a pool lacks S1 in more than 9 days of the
  window (`blinding.MIN_DAYS` - `blinding.CLEAR_DAYS`), which keeps every shift's S1 at least 21 days from its own
  hours (23 in the pilot, whose first week has none; decided on 27 October 2026). Pools listed during the
  confirmatory window lack more: there the test runs after unblinding, on S1 that has not been moved.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

import numpy as np
import pandas as pd

from ch1runs.analysis import blinding, panel

S1_COLUMNS = ["s1", "s1_prev24"]
BUFFER_DAYS = blinding.MIN_DAYS        # days either side of the true alignment left out of the reference set
DAY = pd.Timedelta(days=1)


def window_days(df: pd.DataFrame) -> int:
    """The number of days in the panel's window."""
    span = df.attrs["end"] - df.attrs["start"]
    if span % DAY:
        raise ValueError("the window is not a whole number of days")
    return int(span // DAY)


def shift_s1(df: pd.DataFrame, days: int) -> pd.DataFrame:
    """A copy of the panel with S1 and its 24-hour sum moved forward by `days` whole days (back if negative), for all
    pools together, circularly within the window, and the terms with utilisation recomputed; nothing else moves.
    In a blinded panel S1 moves on from where the blinding put it.

    For null_statistics, which leaves out the shifts near the true alignment. While S1 is blinded, do not estimate
    on panels shifted by hand: some shifts would put S1 back beside the withdrawals that followed it."""
    start, end = df.attrs["start"], df.attrs["end"]
    source = panel.shift_circular(df["hour_utc"], start, end, -days)          # where each row's S1 comes from
    want = pd.DataFrame({"pool": df["pool"].to_numpy(), "source": source.astype(df["hour_utc"].dtype).to_numpy()})
    have = df[["pool", "hour_utc", *S1_COLUMNS]].rename(columns={"hour_utc": "source"})
    moved = want.merge(have, on=["pool", "source"], how="left")
    if len(moved) != len(df):
        raise ValueError("the panel has more than one row for a pool and hour")
    out = df.copy()
    for c in S1_COLUMNS:
        out[c] = moved[c].to_numpy()
    panel.shock_terms(out)
    out.attrs = dict(df.attrs)
    return out


def _shifts(settings, df: pd.DataFrame, buffer_days: int) -> list[int]:
    """The shifts, in days on from where the panel's S1 is, that put S1 at least `buffer_days` from its true
    alignment on either side. Private: while S1 is blinded, the list depends on the secret."""
    n = window_days(df)
    if df.attrs.get("blinded", True):
        # While blinded: exactly the blinding's 30 days, in a window long enough for any secret to lie outside them,
        # so that neither the number of shifts nor a refusal depends on the secret
        if buffer_days != blinding.MIN_DAYS:
            raise ValueError(f"while S1 is blinded the reference set leaves out exactly {blinding.MIN_DAYS} days "
                             "either side of the true alignment")
        if n < blinding.MAX_DAYS + blinding.MIN_DAYS:
            raise ValueError(f"a window of {n} days is too short for randomisation inference while S1 is blinded")
        room = 24 * (blinding.MIN_DAYS - blinding.CLEAR_DAYS)              # the most hours a pool may lack S1
        have = df.loc[df["s1"].notna(), "pool"].value_counts()            # pools with no S1 at all: nothing moves
        thin = sorted(str(p) for p, k in have.items() if k < 24 * n - room)
        if thin:
            raise ValueError(f"while S1 is blinded, randomisation inference needs each pool's S1 in all but "
                             f"{room // 24} days of the window, or some shift would bring part of it near its own "
                             f"hours: {', '.join(thin)}")
        base = blinding.shift_days(settings)
    else:
        if not blinding.may_unblind(settings):
            raise PermissionError(f"the panel says it is not blinded, but the repository has no tag "
                                  f"`{blinding.UNBLIND_TAG}`")
        if not 0 <= buffer_days <= n // 2:                # 0 or 1: every shift
            raise ValueError(f"the days left out either side must be between 0 and {n // 2}")
        base = 0
    return [k for k in range(1, n) if min((base + k) % n, n - (base + k) % n) >= buffer_days]


def null_statistics(settings, df: pd.DataFrame, statistic: Callable[[pd.DataFrame], object], *,
                    buffer_days: int = BUFFER_DAYS) -> pd.DataFrame:
    """The statistic on the panel with S1 at every alignment of the reference set (the module's head): one row per
    shift, sorted by value, so that the order says nothing about the shift. `statistic` takes a panel and returns a
    number (the column `statistic`) or a mapping of named numbers, such as beta, its standard error and t. Takes
    as long as `statistic` does, times the number of shifts (D - 59 in a window of D days, one fewer while
    blinded)."""
    rows = []
    for k in _shifts(settings, df, buffer_days):
        value = statistic(shift_s1(df, k))
        if isinstance(value, (Mapping, pd.Series)):
            rows.append({str(name): float(v) for name, v in dict(value).items()})
        else:
            rows.append({"statistic": float(value)})
    out = pd.DataFrame(rows)
    return out.sort_values(list(out.columns), ignore_index=True)


def p_value(observed: float, null) -> float:
    """Two-sided: the share of the reference set, with the observed statistic counted in, at least as far from zero
    as the observed one, (1 + #{|t_k| >= |t|}) / (1 + N)."""
    null = np.asarray(null, dtype=float)
    if np.isnan(null).any() or np.isnan(observed):
        raise ValueError("a statistic is missing")
    return float((1 + np.sum(np.abs(null) >= abs(observed))) / (1 + len(null)))


def critical_value(null, level: float = 0.05) -> float:
    """The reference set's critical value: p_value(t, null) < level exactly when |t| is larger than it (infinite
    when the set is too small to reject at `level`)."""
    a = np.sort(np.abs(np.asarray(null, dtype=float)))[::-1]                 # the farthest from zero first
    m = int(np.ceil(round(level * (1 + len(a)) - 1, 9))) - 1                 # the most that may be as far out
    return float(a[m]) if 0 <= m < len(a) else float("inf")
