"""The secondary family's registered statistics and Holm's adjustment (Experimental design v2, "Inference, power and
decision rules": H1-S, H2, H3 and H4 form one Holm-adjusted family, each with one registered statistic; decided with
the author on 29 October 2026, docs/decisions.md: each two-sided at 5%, H3 to follow).

Until H3 is in, its p-value counts as 1, which leaves the others' adjusted p-values as large as they can be once it
arrives: a rejection now stands then.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.secondary import common, coverage, events, kink

STATISTICS = {
    "H1-S": ("beta_c on S x coverage shortfall (equation 1b)", coverage.PREDICTION),
    "H2": ("beta more than 3 pp above the kink less beta from 5 pp below to it (equation 2)", kink.PREDICTION),
    "H3": ("beta_w on S x log balance x U (equation 4; to follow)", "+"),
    "H4": ("the sum of theta over hours 1 to 24, flat-rate events below the kink (equation 5)", events.PREDICTION),
}


def table(results: dict[str, dict | None]) -> pd.DataFrame:
    """One row per hypothesis of the family: its statistic, prediction, value, standard error, t, two-sided p,
    Holm-adjusted p, whether it is rejected at 5% and whether its sign is the predicted one."""
    p = {h: (results.get(h) or {}).get("p") for h in common.FAMILY}
    adjusted = common.holm(p)
    rows = []
    for h in common.FAMILY:
        what, sign = STATISTICS[h]
        r = results.get(h) or {}
        value = r.get("value", np.nan)
        rows.append({"hypothesis": h, "statistic": what, "predicted sign": sign, "value": value,
                     "se": r.get("se", np.nan), "t": r.get("t", np.nan), "p (two-sided)": r.get("p", np.nan),
                     "Holm-adjusted p": adjusted[h] if r.get("p") is not None else np.nan,
                     "rejected at 5%": bool(r.get("p") is not None and adjusted[h] < common.LEVEL),
                     "sign as predicted": (bool(np.sign(value) == (1 if sign == "+" else -1))
                                           if np.isfinite(value) else None),
                     "note": r.get("note", "" if r else "not run yet")})
    return pd.DataFrame(rows).set_index("hypothesis")


def run(settings, window: str = "pilot", group: str = "pure") -> dict:
    """The three hypotheses run so far and the family's table."""
    parts = {"H1-S": coverage.run(settings, window, group), "H2": kink.run(settings, window, group),
             "H4": events.run(settings, window, group)}
    return {"parts": parts, "table": table({h: parts[h]["registered"] for h in parts})}
