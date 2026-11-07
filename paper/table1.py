"""Table 1 of the letter: the sample, by pool, and the row for all pools.

It reads the panel the main test uses (the pool-hours notebook 04 keeps) and prints each column of Table 1. Medians
are over hours. The row for all pools gives the hours summed, the median over hours of the five pools' combined
balance, and the other columns pooled over every pool-hour. It writes table1.csv to <reports>/paper/.

    python paper/table1.py
"""
from pathlib import Path

import pandas as pd

from ch1runs.analysis import confirmatory, estimation, panel
from ch1runs.config import load_settings


def main():
    settings = load_settings()
    window = "confirmatory"
    lending = panel.load_panel(settings, window=window, pools="lending", markets=confirmatory.markets(window),
                               group="pure", outcome=None, unblind=True)
    est = estimation.sample(lending)
    keys = ["pool", "hour_utc"]
    cols = keys + ["count", "balance", "price_usd", "supply_usd", "utilisation", "kink"]
    d = est[keys + ["y", "u10", "s"]].merge(lending[cols], on=keys, how="left", validate="one_to_one")
    assert len(d) == len(est) and d["utilisation"].notna().all()
    assert ((d["u10"] - d["utilisation"] * 10).abs() < 1e-9).all(), "utilisation does not match the test's U"
    d["usd_m"] = d["balance"] * d["price_usd"] / 1e6
    d["share"] = d["usd_m"] * 1e6 / d["supply_usd"]
    d["above"] = d["utilisation"] > d["kink"]

    g = d.groupby("pool")
    t = pd.DataFrame({
        "pool-hours": g.size(),
        "number": g["count"].median(),
        "$m": g["usd_m"].median(),
        "share (%)": g["share"].median() * 100,
        "U (%)": g["utilisation"].mean() * 100,
        "above kink (%)": g["above"].mean() * 100,
        "outflow (%)": g["y"].mean() * 100,
        "S, p99 (%)": g["s"].quantile(0.99),
    })
    t.loc["All"] = {
        "pool-hours": len(d), "number": float("nan"),
        "$m": d.groupby("hour_utc")["usd_m"].sum().median(),
        "share (%)": float("nan"),
        "U (%)": d["utilisation"].mean() * 100, "above kink (%)": d["above"].mean() * 100,
        "outflow (%)": d["y"].mean() * 100, "S, p99 (%)": d["s"].quantile(0.99),
    }
    fmt = {"pool-hours": "{:,.0f}", "number": "{:,.0f}", "$m": "{:,.0f}", "share (%)": "{:.0f}", "U (%)": "{:.1f}",
           "above kink (%)": "{:.1f}", "outflow (%)": "{:.2f}", "S, p99 (%)": "{:.2f}"}
    shown = t.apply(lambda c: c.map(lambda v: "" if pd.isna(v) else fmt[c.name].format(v)))
    pd.set_option("display.width", 200)
    print(shown.to_string())
    out = Path(settings.reports_dir) / "paper"
    out.mkdir(parents=True, exist_ok=True)
    t.to_csv(out / "table1.csv")
    print("written", out / "table1.csv")


if __name__ == "__main__":
    main()
