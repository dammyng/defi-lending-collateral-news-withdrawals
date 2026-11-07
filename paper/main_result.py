"""The letter's main result: equation (1) on the confirmatory window (Table 2, panel A).

It loads the panel and keeps the pool-hours as notebook 04 does, estimates equation (1) and prints beta, its
standard error and its fixed-b 95% interval beside the result the git tag `result-g3` recorded on 29 October 2026
and the smallest effect of interest. It also prints the other rows of Table 2's panel A. The panel is unblinded only
when the repository has the tag `code-g2`, so run it from a clone of the git bundle, not from a plain copy of the
code. Notebook 04 adds the randomisation inference, the placebo and the decision rule, which take longer; its
executed copy is data/reports/g3_04_confirmatory_test.ipynb.

    python paper/main_result.py          # under a minute on a laptop
"""
import re
import subprocess
import time

from ch1runs.analysis import confirmatory, estimation, panel
from ch1runs.config import load_settings

# Table 2, panel A: each row with the decimals the table shows
ROWS = [("s_u", "S x U (beta)", 5), ("s", "S", 5), ("u10", "U", 5), ("s2_u", "Debt pushed near liquidation x U", 5),
        ("y_prev24", "Outflow, previous day", 4), ("y_prev168", "Outflow, previous week", 4)]


def registered(root) -> dict:
    """The numbers in the message of the tag result-g3."""
    msg = subprocess.run(["git", "-C", str(root), "tag", "--list", "--format=%(contents)", "result-g3"],
                         capture_output=True, text=True).stdout
    hit = re.search(r"beta (-?[\d.]+), 95% interval (-?[\d.]+) to (-?[\d.]+); SESOI ([\d.]+)", msg)
    if not hit:
        return {}
    return dict(zip(("beta", "lower", "upper", "sesoi"), hit.groups()))


def main():
    t0 = time.time()
    settings = load_settings()
    window = "confirmatory"
    confirmatory.check_window(settings, window)
    lending = panel.load_panel(settings, window=window, pools="lending", markets=confirmatory.markets(window),
                               group="pure", outcome=None, unblind=True)
    est = estimation.sample(lending)
    beta, fit = confirmatory.h1(est)
    sesoi = confirmatory.sesoi(settings)
    print(f"Equation (1): {len(est):,} pool-hours kept, pools {', '.join(sorted(est['pool'].unique()))} "
          f"({time.time() - t0:.0f}s)")
    print(f"  {'':34s} {'coefficient':>12s} {'(s.e.)':>10s}")
    for name, label, dp in ROWS:
        row = fit.table.loc[name]
        print(f"  {label:34s} {row['coefficient']:12.{dp}f} {row['se']:10.{dp}f}")
    print(f"  beta's fixed-b 95% interval: [{beta.lower:.5f}, {beta.upper:.5f}] (critical value {beta.cv:.3f})")
    print(f"  smallest effect of interest: {sesoi:.5f}")
    inside = -sesoi < beta.lower and beta.upper < sesoi
    print(f"  the interval excludes the smallest effect of interest and its negative: {inside}")

    reg = registered(settings.root)
    if reg:
        now = {"beta": round(beta.value, 5), "lower": round(beta.lower, 5), "upper": round(beta.upper, 5),
               "sesoi": round(sesoi, 5)}
        same = all(abs(now[k] - float(reg[k])) < 5e-6 for k in reg)
        print(f"  the tag result-g3 recorded beta {reg['beta']}, interval [{reg['lower']}, {reg['upper']}], "
              f"smallest effect {reg['sesoi']}: {'the same' if same else 'DIFFERENT'}")
    else:
        print("  the tag result-g3 is not in this repository: clone the git bundle to compare")


if __name__ == "__main__":
    main()
