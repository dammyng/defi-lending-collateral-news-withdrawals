"""Online Appendix, Table A2, panel H: equation (1) for the leveraged wallets' 24-hour outflow, a secondary outcome.

The leveraged wallets' outflow was named a secondary outcome on 25 October 2026 (docs/decisions.md) and estimated on
6 November 2026 with notebook 04's code, changing only the group. The script first runs the non-borrowing lenders'
group ("pure"), which reproduces the registered result, then the leveraged wallets' ("levered"). The window, the
markets, the sample rule, the regressors, the fixed effects and the inference are notebook 04's. For each group it
also prints a tenth of the pilot's mean outflow, the rule that set the smallest effect of interest.

    python paper/leveraged_outcome.py      # under a minute
"""
import time
from ch1runs.analysis import confirmatory, estimation, panel
from ch1runs.config import load_settings

t0 = time.time()
settings = load_settings()
W = "confirmatory"
confirmatory.check_window(settings, W)
M = confirmatory.markets(W)
for group in ("pure", "levered"):
    lend = panel.load_panel(settings, window=W, pools="lending", markets=M, group=group, outcome=None, unblind=True)
    est = estimation.sample(lend)
    beta, fit = confirmatory.h1(est)
    print(f"== {group}: {', '.join(lend.attrs['pools'])}; {len(lend):,} pool-hours, {len(est):,} kept "
          f"({time.time() - t0:.0f}s)")
    print(f"   beta = {beta.value:.6f}, se {beta.se:.6f}, cv {beta.cv:.3f}, 95% [{beta.lower:.6f}, {beta.upper:.6f}]")
    print(f"   mean y {est['y'].mean():.6f}; dropped: {', '.join(fit.dropped) or 'none'}")
    print(fit.table.round(6).to_string())
    pil = panel.load_panel(settings, window="pilot", pools="lending", markets=confirmatory.markets("pilot"),
                           group=group, outcome=None, unblind=False)
    pe = estimation.sample(pil)
    print(f"   pilot mean y {pe['y'].mean():.6f} -> a tenth: {0.10 * pe['y'].mean():.6f} ({time.time() - t0:.0f}s)")
