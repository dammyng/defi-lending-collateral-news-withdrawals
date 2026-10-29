"""Equation (1)'s registered test (chunk 11; Experimental design v2, "Hypotheses" and "Inference, power and decision
rules"): H1's estimate and interval, H1-P's test of equivalence, the pre-shock placebo and the decision rule, with
the three cases the design's table leaves open decided with the author on 27 October 2026, and the primary sample
and H1-P's part in the rule decided with the author on 29 October 2026 (docs/decisions.md).
Notebook 04 runs it; randomisation inference's p comes from randomisation.py. To be registered at G2 with
estimation.py and randomisation.py.

* H1: beta, the coefficient on S1 x U in equation (1) on Aave v3's lending pools with 100 or more
  non-intermediated suppliers before they entered (`estimation.sample`; all of them is the robustness check), with
  its Driscoll-Kraay standard error (48 hours) and the fixed-b critical value c of its sample; its 95% interval is
  beta +/- c x se.
* H1-P: equation (1) on the low-utilisation pools, and their response to a 1% adverse move at their mean
  utilisation, phi + beta x U-bar, with its standard error from the coefficients' covariance. Significantly
  positive, the design's override, when its 95% interval lies above zero, on every low-utilisation pool: there a
  thin pool can only count against H1. Equivalent to zero when both one-sided tests reject at 5% against a bound
  of the smallest effect of interest, read as a response to a 1% move, that is, when its 90% interval lies inside
  +/- the bound; since 29 October 2026 that is reported, with the narrowest band it shows (`Equivalence.band`), on
  every low-utilisation pool and on those with 100 or more suppliers, and no longer decides Support: on the three
  well-populated pools it would be shown 1% of the time even with no response.
* The pre-shock placebo (assumption A3): equation (1) with its outcome-based terms taken 25 hours earlier, so that
  the outcome is the outflow over the 24 hours before t (hours t-24 to t-1) and the lagged outflows and the
  balance are those before it; the shock terms stay at t, S1's own 24-hour sum among them. Significant when beta's
  t in it passes the 5% fixed-b critical value. Beside it, reported and not read by the decision (decided with the
  author on 29 October 2026): the same with utilisation taken 25 hours earlier too, in u10 and its products, so
  that no withdrawal of the placebo's own window moves it (`placebo(..., utilisation="t-25")`).
* The decision, in this order (the design's table, and the cases it leaves open as decided):
  1. Not supported (override): H1-P's response significantly positive, or the placebo significant.
  2. Beta's 95% interval below the smallest effect of interest: "Support, below the smallest effect of interest" if
     it also lies above zero and randomisation's p is below 0.05; otherwise "Precise null".
  3. Beta's interval above zero (and reaching the smallest effect of interest): "Support" if randomisation's p is
     below 0.05; otherwise "Inconclusive", naming what failed.
  4. Otherwise, the interval holding both zero and the smallest effect of interest: "Inconclusive".
* The smallest effect of interest: 10% of the mean 24-hour outflow in the pilot's estimation sample (Aave Core's
  lending pools, pure suppliers), per 1% adverse move, per 10 points of utilisation ("the mean is read from the
  pilot; nothing else is").
* Until G2 only the pilot runs, blinded (`check_window`): the design computes no confirmatory outcome before the
  analysis code is registered.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ch1runs.analysis import blinding, estimation, panel, randomisation
from ch1runs.analysis.power import AAVE_V3

PILOT_MARKETS = ["aave_core"]       # the pilot is Aave Core only (Aave Prime opened in July 2024)
SESOI_SHARE = 0.10                  # of the pilot's mean daily outflow
LEVEL = 0.05
HOUR = pd.Timedelta(hours=1)
PLACEBO = ["s", "u10", "s_u", "s2", "s2_u", "s_prev24", "s_prev24_u", "y_prev24_before", "y_prev168_before",
           "log_balance_before", "own_depeg", "net_issuance_24h"]
READINGS = {
    "Support": "utilisation amplifies the response to bad news beyond the loss per deposit; with H1-S also positive, "
               "read as complementarity",
    "Support, below the smallest effect of interest": "utilisation amplifies the response to bad news beyond the loss "
               "per deposit, but by less than the smallest effect that matters",
    "Precise null": "no run incentive of meaningful size below full utilisation; the rate design may be offsetting "
                    "it, which H2 and H4 then probe",
    "Inconclusive": "reported as inconclusive; a pooled run with the replication pools follows, labelled as a second "
                    "look",
    "Not supported (override)": "H1 is not supported, whatever beta shows",
}
_CV: dict = {}


def check_window(settings, window: str) -> None:
    """Refuse any window but the pilot before gate G2 (the repository's tag `code-g2`)."""
    if window != "pilot" and not blinding.may_unblind(settings):
        raise PermissionError(f"the {window} window waits for gate G2: the design computes no confirmatory outcome "
                              f"before the analysis code is registered (no tag `{blinding.UNBLIND_TAG}` yet)")


def markets(window: str) -> list[str]:
    """The primary sample's markets: Aave Core in the pilot, Aave v3 (Core and Prime) after it."""
    return PILOT_MARKETS if window == "pilot" else AAVE_V3


def critical_values(fit: estimation.Fit, bandwidth: int = estimation.BANDWIDTH) -> dict:
    """The fixed-b critical values for a fit's sample, at 0.95 (two-sided 5%) and 0.90 (each one-sided test at 5%).
    The simulation depends on b only through round(b x 1,000), so its results are kept for the session."""
    m = max(1, round(bandwidth / fit.hours * 1000))
    if m not in _CV:
        _CV[m] = estimation.fixed_b_critical_values(m / 1000, (0.95, 0.90))
    return _CV[m]


def sesoi(settings, outcome: str | None = None) -> float:
    """The smallest effect of interest: 10% of the mean outcome in the pilot's estimation sample of equation (1)
    (Aave Core's lending pools, pure suppliers). The sample is the same blinded or not: the hours without S1 are
    those without the 7-day lag."""
    p = panel.load_panel(settings, window="pilot", pools="lending", markets=PILOT_MARKETS, group="pure",
                         outcome=outcome)
    return SESOI_SHARE * float(estimation.sample(p)["y"].mean())


@dataclass(frozen=True)
class Estimate:
    """A coefficient with its standard error and the 5% fixed-b critical value of its sample."""
    name: str
    value: float
    se: float
    cv: float

    @property
    def t(self) -> float:
        return self.value / self.se

    @property
    def lower(self) -> float:
        return self.value - self.cv * self.se

    @property
    def upper(self) -> float:
        return self.value + self.cv * self.se

    @property
    def significant(self) -> bool:
        return abs(self.t) > self.cv


@dataclass(frozen=True)
class Equivalence:
    """H1-P: the response at the mean utilisation, its standard error, the bound and the two critical values."""
    value: float
    se: float
    bound: float
    cv90: float                     # each one-sided test at 5%
    cv95: float                     # two-sided at 5%
    u_bar: float                    # the mean utilisation, in units of 10 points

    @property
    def lower90(self) -> float:
        return self.value - self.cv90 * self.se

    @property
    def upper90(self) -> float:
        return self.value + self.cv90 * self.se

    @property
    def equivalent(self) -> bool:
        return -self.bound < self.lower90 and self.upper90 < self.bound

    @property
    def positive(self) -> bool:
        return self.value - self.cv95 * self.se > 0

    @property
    def band(self) -> float:
        """The narrowest band the two one-sided tests show the response inside: the 90% interval's farther end
        from zero (equivalence at any bound wider than this; the counterpart of a p-value)."""
        return max(-self.lower90, self.upper90)


def h1(est: pd.DataFrame, bandwidth: int = estimation.BANDWIDTH) -> tuple[Estimate, estimation.Fit]:
    """Beta in equation (1) on the pool-hours kept (`estimation.sample`), with the fit."""
    f = estimation.fit(est, bandwidth=bandwidth)
    if estimation.TARGET in f.dropped:
        raise ValueError("S1 x U has no variation left once the fixed effects are out: beta cannot be estimated")
    row = f.table.loc[estimation.TARGET]
    return Estimate("beta", float(row["coefficient"]), float(row["se"]), critical_values(f, bandwidth)[0.95]), f


def h1p(est: pd.DataFrame, bound: float, bandwidth: int = estimation.BANDWIDTH) -> tuple[Equivalence, estimation.Fit]:
    """H1-P on the low-utilisation pools' pool-hours kept: phi + beta x U-bar against +/- `bound`."""
    f = estimation.fit(est, bandwidth=bandwidth)
    u_bar = float(est["u10"].mean())
    value, se = f.combination({"s": 1.0, estimation.TARGET: u_bar})
    cv = critical_values(f, bandwidth)
    return Equivalence(value, se, bound, cv[0.90], cv[0.95], u_bar), f


def placebo_frame(df: pd.DataFrame, utilisation: str = "t") -> pd.DataFrame:
    """The panel with the placebo's outcome, `y_pre`, the outcome 25 hours earlier, which covers hours t-24 to t-1
    (for the 24-hour outflow, the panel's y_prev24), and its outcome-based controls from 25 hours earlier too: the
    outflows over the 24 hours and the 7 days before that day, and the log balance at its start. With
    `utilisation="t-25"`, utilisation 25 hours earlier as well: u10 and its products with S1, S2 and S1's 24-hour
    sum, the shocks themselves staying at t."""
    if utilisation not in ("t", "t-25"):
        raise ValueError(f"utilisation is taken at 't' or 't-25', not {utilisation!r}")
    d = df.copy()
    cols = ["pool", "hour_utc", "y", "y_prev24", "y_prev168", "log_balance"]
    cols += ["u10"] if utilisation == "t-25" else []
    back = d[cols].rename(columns={"y": "y_pre", "y_prev24": "y_prev24_before", "y_prev168": "y_prev168_before",
                                   "log_balance": "log_balance_before", "u10": "u10_before"})
    back["hour_utc"] = back["hour_utc"] + 25 * HOUR
    d = d.merge(back, on=["pool", "hour_utc"], how="left")
    if utilisation == "t-25":
        d["u10"] = d.pop("u10_before")
        d["s_u"], d["s2_u"], d["s_prev24_u"] = d["s"] * d["u10"], d["s2"] * d["u10"], d["s_prev24"] * d["u10"]
    d.attrs = dict(df.attrs)
    return d


def placebo(df: pd.DataFrame, bandwidth: int = estimation.BANDWIDTH,
            utilisation: str = "t") -> tuple[Estimate, estimation.Fit]:
    """The pre-shock placebo: beta's coefficient with the outcome taken before the shock (`placebo_frame`); the
    decision reads it with utilisation at t, as in equation (1), and reports it with utilisation at t-25."""
    est = estimation.sample(placebo_frame(df, utilisation), PLACEBO, y="y_pre")
    f = estimation.fit(est, PLACEBO, y="y_pre", bandwidth=bandwidth)
    if estimation.TARGET in f.dropped:
        raise ValueError("S1 x U has no variation left in the placebo's sample")
    row = f.table.loc[estimation.TARGET]
    name = "placebo" if utilisation == "t" else "placebo, utilisation at t-25"
    return Estimate(name, float(row["coefficient"]), float(row["se"]), critical_values(f, bandwidth)[0.95]), f


def beta_t(p: pd.DataFrame) -> float:
    """Beta's t on a panel: the statistic of randomisation inference."""
    f = estimation.fit(estimation.sample(p))
    return float(f.table.loc[estimation.TARGET, "t"])


def randomisation_p(settings, df: pd.DataFrame) -> tuple[float, pd.DataFrame]:
    """Randomisation inference's two-sided p for beta's t (randomisation.py: every whole-day shift 30 days or more
    from the true alignment), and the shifts' statistics, sorted."""
    null = randomisation.null_statistics(settings, df, beta_t)
    return randomisation.p_value(beta_t(df), null["statistic"]), null


@dataclass(frozen=True)
class Decision:
    """The decision rule's outcome, what the chapter then claims, why, and every condition it read."""
    outcome: str
    reading: str
    why: str
    conditions: pd.DataFrame


def decide(beta: Estimate, ri_p: float, eq: Equivalence, pre: Estimate, sesoi_value: float,
           eq_few: Equivalence | None = None) -> Decision:
    """The design's decision rule (the module's head): `eq` is H1-P on every low-utilisation pool, whose override
    the rule reads; its equivalence, and `eq_few`'s on the pools with 100 or more suppliers, are reported in the
    conditions (`read` False), not read."""
    rows = [
        ("beta's 95% interval lies above zero", f"{beta.lower:.5f} to {beta.upper:.5f}", beta.lower > 0, True),
        ("randomisation's p is below 0.05", f"{ri_p:.3f}", ri_p < LEVEL, True),
        ("H1-P: the response is not significantly positive",
         f"{eq.value:.5f} - {eq.cv95:.3f} x {eq.se:.5f} = {eq.value - eq.cv95 * eq.se:.5f}", not eq.positive, True),
        ("the pre-shock placebo is not significant at 5%", f"t = {pre.t:.2f}, critical value {pre.cv:.3f}",
         not pre.significant, True),
        ("beta's 95% interval lies below the smallest effect of interest",
         f"upper end {beta.upper:.5f}, smallest effect {sesoi_value:.5f}", beta.upper < sesoi_value, True),
        ("H1-P: the response's 90% interval lies inside the bound (every low-utilisation pool)",
         f"{eq.lower90:.5f} to {eq.upper90:.5f}, bound +/-{eq.bound:.5f}; narrowest band +/-{eq.band:.5f}",
         eq.equivalent, False),
    ]
    if eq_few is not None:
        rows.append(("H1-P: the same, the pools with 100 or more suppliers",
                     f"{eq_few.lower90:.5f} to {eq_few.upper90:.5f}; narrowest band +/-{eq_few.band:.5f}",
                     eq_few.equivalent, False))
    table = pd.DataFrame(rows, columns=["condition", "value", "holds", "read"]).set_index("condition")
    override = [r for r, ok in (("H1-P's response is significantly positive", eq.positive),
                                ("the pre-shock placebo is significant", pre.significant)) if ok]
    failed = [r for r, ok in (("randomisation's p is not below 0.05", ri_p < LEVEL),) if not ok]
    if override:
        outcome, why = "Not supported (override)", "; ".join(override)
    elif beta.upper < sesoi_value:
        if beta.lower > 0 and not failed:
            outcome, why = ("Support, below the smallest effect of interest",
                            "beta's interval lies between zero and the smallest effect of interest")
        else:
            outcome, why = "Precise null", "beta's interval excludes every effect at or above the smallest one"
    elif beta.lower > 0:
        outcome, why = ("Support", "every condition met") if not failed else ("Inconclusive", "; ".join(failed))
    else:
        outcome, why = "Inconclusive", "beta's interval holds both zero and the smallest effect of interest"
    return Decision(outcome, READINGS[outcome], why, table)


@dataclass
class Result:
    """Everything the registered test computes (`run`)."""
    window: str
    sesoi: float
    beta: Estimate
    fit: estimation.Fit
    h1p: Equivalence
    h1p_fit: estimation.Fit
    placebo: Estimate
    ri_p: float
    null: pd.DataFrame
    decision: Decision
    samples: dict
    placebo_lagged: Estimate | None = None      # utilisation at t-25: reported, not read by the decision
    h1p_few: Equivalence | None = None          # H1-P on the pools with 100 or more suppliers: reported


def run(settings, window: str = "pilot", group: str = "pure", outcome: str | None = None) -> Result:
    """The registered test in one call: blinded on the pilot until G2, unblinded on the confirmatory window after."""
    check_window(settings, window)
    unblind = window != "pilot"
    kw = {"window": window, "markets": markets(window), "group": group, "outcome": outcome, "unblind": unblind}
    lending = panel.load_panel(settings, pools="lending", **kw)
    low = panel.load_panel(settings, pools="low utilisation", **kw)
    value = sesoi(settings, outcome)
    est = estimation.sample(lending)
    beta, f = h1(est)
    est_low = estimation.sample(low, keep_few=True)          # the override: every low-utilisation pool
    eq, f_low = h1p(est_low, value)
    try:                                                       # reported: the pools with 100 or more suppliers
        eq_few, _ = h1p(estimation.sample(low), value)
    except (ValueError, IndexError):                          # fewer than two such pools: nothing to report
        eq_few = None
    pre, _ = placebo(lending)
    pre_lagged, _ = placebo(lending, utilisation="t-25")
    ri_p, null = randomisation_p(settings, lending)
    decision = decide(beta, ri_p, eq, pre, value, eq_few)
    samples = {"lending": len(est), "low utilisation": len(est_low),
               "hours above 99% left out": est.attrs.get("full_hours_left_out", 0),
               "pools left out for few suppliers": est.attrs.get("pools_left_out_few_suppliers", [])}
    return Result(window, value, beta, f, eq, f_low, pre, ri_p, null, decision, samples, pre_lagged, eq_few)


def summary(r: Result) -> pd.DataFrame:
    """The registered numbers of a run, one row each."""
    rows = {
        "smallest effect of interest": r.sesoi,
        "beta": r.beta.value, "beta's standard error": r.beta.se, "fixed-b critical value": r.beta.cv,
        "95% interval, lower": r.beta.lower, "95% interval, upper": r.beta.upper,
        "randomisation p": r.ri_p,
        "H1-P: response at the mean utilisation": r.h1p.value, "H1-P: its standard error": r.h1p.se,
        "H1-P: 90% interval, lower": r.h1p.lower90, "H1-P: 90% interval, upper": r.h1p.upper90,
        "H1-P: narrowest band": r.h1p.band,
        "placebo: beta": r.placebo.value, "placebo: t": r.placebo.t,
    }
    if r.h1p_few is not None:
        rows["H1-P, 100 or more suppliers: narrowest band"] = r.h1p_few.band
    if r.placebo_lagged is not None:
        rows.update({"placebo, utilisation at t-25: beta": r.placebo_lagged.value,
                     "placebo, utilisation at t-25: t": r.placebo_lagged.t})
    return pd.Series(rows, name=r.window).to_frame()

