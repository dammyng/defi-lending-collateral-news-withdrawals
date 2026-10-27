"""Randomisation inference by whole-day shifts: what leaving out the shifts within 30 days of the observed alignment
costs (docs/decisions.md, 27 October 2026; ch1runs.analysis.randomisation).

With every shift, the test is exact if the true alignment is equally likely to be any of the D (the random-phase
model): the observed statistic's rank among all D is then uniform. Leaving out its neighbours breaks that symmetry,
so the size can drift from the nominal level when the statistic changes slowly from one shift to the next. This
measures the drift, and the power either way, on synthetic hourly series with no connection to the study's data:

* the shock: calm, with stress episodes of about three days, about one a month, in which it is large and
  heavy-tailed (Student t with 3 degrees of freedom);
* the outcome: the next 24 hours' sum of a withdrawal series that is persistent (AR(1), half-life 12 hours) and has
  episodes of its own; under the null it has no link to the shock, under the alternative each hour's shock adds
  `beta` times itself to the next hour's withdrawals;
* the statistic: the t of the least-squares slope of the outcome on the shock, with Newey-West errors (Bartlett
  kernel, 48 hours), for every whole-day shift of the shock, circularly.

Size is the share of phases, each taken as the truth in turn, whose p-value is at or below the level, averaged over
series; power is the share of series whose true phase is rejected.

    python tools/simulations/shift_buffer.py            # about a minute and a half
"""

import numpy as np

BANDWIDTH = 48
BUFFER = 30
LEVELS = (0.01, 0.05, 0.10)


def episodes(rng, T, per_day, mean_days):
    """Hours inside episodes that start with probability `per_day` a day and last about `mean_days` days."""
    on = np.zeros(T, bool)
    t = 0
    while t < T:
        if rng.random() < per_day / 24:
            length = int(rng.exponential(mean_days * 24)) + 6
            on[t:t + length] = True
            t += length
        t += 1
    return on


def series(rng, days, beta=0.0):
    T = 24 * days
    shock = np.abs(rng.standard_t(3, T)) * np.where(episodes(rng, T, 1 / 30, 3), 4.0, 0.5)
    noise = rng.standard_normal(T) * np.where(episodes(rng, T, 1 / 20, 2), 3.0, 1.0)
    w = np.empty(T)
    phi, acc = 0.5 ** (1 / 12), 0.0
    for i in range(T):
        acc = phi * acc + noise[i]
        w[i] = acc
    w = w + beta * np.roll(shock, 1)                     # a shock raises the next hour's withdrawals
    c = np.concatenate([[0.0], np.cumsum(np.concatenate([w, w[:24]]))])
    outcome = c[np.arange(T) + 25] - c[np.arange(T) + 1]   # withdrawals over hours t+1 to t+24, circularly
    return shock, outcome


def t_every_shift(shock, outcome, days):
    y = outcome - outcome.mean()
    t = np.empty(days)
    for o in range(days):
        x = np.roll(shock, 24 * o)
        x = x - x.mean()
        sxx = x @ x
        b = (x @ y) / sxx
        u = x * (y - b * x)
        s = u @ u
        for lag in range(1, BANDWIDTH):
            s += 2 * (1 - lag / BANDWIDTH) * (u[lag:] @ u[:-lag])
        t[o] = b / (np.sqrt(s) / sxx)
    return t


def p_values(t, days):
    """Each phase's p-value taken as the truth: against every other shift, and against those 30 days or more away."""
    a = np.abs(t)
    far = np.array([o for o in range(1, days) if min(o, days - o) >= BUFFER])
    every = np.array([(a >= a[p]).sum() / days for p in range(days)])
    away = np.array([(1 + (a[(p + far) % days] >= a[p]).sum()) / (1 + len(far)) for p in range(days)])
    return every, away


def run(rng, days, n, beta):
    every_, away_, step = [], [], []
    for _ in range(n):
        t = t_every_shift(*series(rng, days, beta), days)
        every, away = p_values(t, days)
        if beta == 0:
            every_.append([(every <= x).mean() for x in LEVELS])
            away_.append([(away <= x).mean() for x in LEVELS])
        else:
            every_.append([every[0] <= x for x in LEVELS])
            away_.append([away[0] <= x for x in LEVELS])
        step.append(np.corrcoef(t, np.roll(t, 1))[0, 1])
    what = "size" if beta == 0 else f"power, beta = {beta}"
    print(f"{days} days, {n} series, {what}; t's correlation between shifts a day apart {np.mean(step):.2f}")
    for name, v in (("every shift", every_), (f">= {BUFFER} days away", away_)):
        rates = zip(LEVELS, np.mean(v, axis=0), strict=True)
        print(f"  {name:>17}: " + "  ".join(f"{x:.0%}: {r:.3f}" for x, r in rates))


if __name__ == "__main__":
    rng = np.random.default_rng(20261027)
    run(rng, 183, 200, 0.0)           # the pilot's window
    run(rng, 913, 40, 0.0)            # the confirmatory window
    run(rng, 913, 40, 0.2)
    run(rng, 913, 40, 0.4)
