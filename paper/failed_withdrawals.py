"""Online Appendix A: how much the withdrawals that failed for lack of cash add to the outcome.

For the pre-specified sample, and for the sample with the hours above 99 per cent utilisation kept, it prints the
pool-hours in which failed withdrawals add to the 24-hour outcome and the mean addition in those hours, then the same
for the hours above 99 per cent.

    python paper/failed_withdrawals.py
"""
import pandas as pd
from ch1runs.analysis import confirmatory, estimation, panel
from ch1runs.config import load_settings
settings = load_settings()
W = "confirmatory"; M = confirmatory.markets(W)
lending = panel.load_panel(settings, window=W, pools="lending", markets=M, group="pure", outcome=None, unblind=True)
est = estimation.sample(lending)
full = estimation.sample(lending, keep_full=True)
keys = ["pool", "hour_utc"]
for name, e in (("registered sample", est), ("full hours kept", full)):
    d = e[keys].merge(lending[keys + ["outflow_24h", "outflow_24h_with_failed", "utilisation"]], on=keys, how="left", validate="one_to_one")
    add = (d["outflow_24h_with_failed"] - d["outflow_24h"]).clip(lower=0)
    pos = add > 1e-12
    print(f"{name}: {len(d):,} pool-hours; failed withdrawals add to the outcome in {pos.sum():,} ({pos.mean():.2%}); "
          f"mean addition where positive {add[pos].mean():.4%} of balance; median {add[pos].median():.4%}; max {add.max():.2%}; "
          f"mean over all {add.mean():.5%}; mean outcome {d['outflow_24h'].mean():.3%}")
    hi = d["utilisation"] > 0.99
    if hi.any():
        print(f"   in hours above 99%: {hi.sum():,}; addition where positive there {add[hi & pos].mean():.3%}; share positive {pos[hi].mean():.1%}")
