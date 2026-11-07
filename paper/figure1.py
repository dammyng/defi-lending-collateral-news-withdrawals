"""Figure 1 of the letter: the five pools' utilisation and collateral news.

Descriptive only: it reads utilisation, the rate model's kink and S, never the outcome. It is the script that made
the letter's figure, with only the output folder changed: it writes el_fig1.pdf to <reports>/paper/ and prints the
numbers the caption uses.

    python paper/figure1.py
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

from ch1runs.analysis import confirmatory, estimation, panel  # noqa: E402
from ch1runs.config import load_settings  # noqa: E402

POOLS = ["Core DAI", "Core USDC", "Core USDT", "Core WETH", "Prime WETH"]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"     # text primary, text secondary, gridlines
LINE, BAND = "#2a78d6", "#cde2fb"                     # blue 450 and 100
P50, P90, P99 = "#86b6ef", "#2a78d6", "#104281"       # blue 250, 450, 650 (sequential)


def main():
    settings = load_settings()
    window = "confirmatory"
    lending = panel.load_panel(settings, window=window, pools="lending", markets=confirmatory.markets(window),
                               group="pure", outcome=None, unblind=True)
    est = estimation.sample(lending)

    d = lending[lending["pool"].isin(POOLS) & ~lending["before_entry"].astype(bool)].copy()
    d["day"] = d["hour_utc"].dt.tz_convert(None).dt.floor("D")
    daily = d.groupby(["pool", "day"]).agg(mean=("utilisation", "mean"), lo=("utilisation", "min"),
                                           hi=("utilisation", "max"), kink=("kink", "mean"))
    pos = est[est["s"] > 0]
    q = pos.groupby("pool")["s"].quantile([0.5, 0.9, 0.99]).unstack()
    share = est.groupby("pool")["s"].apply(lambda x: (x > 0).mean())
    print("share of hours with S > 0:", share.round(3).to_dict())
    print("percentiles of S when positive:\n", q.round(3))
    print("days:", daily.index.get_level_values("day").min().date(), "to", daily.index.get_level_values("day").max().date())

    plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.edgecolor": INK2,
                         "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
                         "axes.linewidth": 0.6, "xtick.major.width": 0.6, "ytick.major.width": 0.6,
                         "xtick.major.size": 2.5, "ytick.major.size": 2.5, "pdf.fonttype": 42,
                         "mathtext.fontset": "dejavuserif"})
    fig = plt.figure(figsize=(5.3, 3.7))
    gs = fig.add_gridspec(len(POOLS), 2, width_ratios=[2.6, 1.5], wspace=0.1, hspace=0.24,
                          left=0.215, right=0.985, top=0.82, bottom=0.085)
    xmax = float(q[0.99].max()) * 1.12
    a0 = b0 = None
    for i, pool in enumerate(POOLS):
        a = fig.add_subplot(gs[i, 0], sharex=a0)
        a0 = a0 or a
        x = daily.loc[pool]
        a.fill_between(x.index, x["lo"] * 100, x["hi"] * 100, color=BAND, lw=0)
        a.plot(x.index, x["mean"] * 100, color=LINE, lw=0.9)
        a.plot(x.index, x["kink"] * 100, color=INK2, lw=0.7, ls=(0, (3, 2)))
        a.set_ylim(50, 101)
        a.set_yticks([60, 80, 100])
        a.grid(axis="y", color=GRID, lw=0.5)
        a.set_axisbelow(True)
        a.spines[["top", "right"]].set_visible(False)
        a.set_ylabel(pool, rotation=0, ha="right", va="center", color=INK, fontsize=8, labelpad=4)
        a.tick_params(labelbottom=(i == len(POOLS) - 1))

        b = fig.add_subplot(gs[i, 1], sharex=b0)
        b0 = b0 or b
        r = q.loc[pool]
        b.plot([r[0.5], r[0.99]], [0, 0], color=GRID, lw=1.6, solid_capstyle="round", zorder=1)
        for k, c in ((0.5, P50), (0.9, P90), (0.99, P99)):
            b.scatter([r[k]], [0], s=18, color=c, edgecolors="white", linewidths=0.6, zorder=3)
        b.set_xlim(0, xmax)
        b.set_ylim(-1, 1)
        b.set_yticks([])
        b.grid(axis="x", color=GRID, lw=0.5)
        b.set_axisbelow(True)
        b.spines[["top", "right", "left"]].set_visible(False)
        b.tick_params(labelbottom=(i == len(POOLS) - 1))
    a0.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1]))
    a0.xaxis.set_minor_locator(mdates.MonthLocator(bymonth=[7]))
    a0.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))

    xa, xb = a0.get_position().x0, b0.get_position().x0
    fig.text(xa, 0.965, "(a) Utilisation (%)", color=INK, fontsize=8.5, ha="left", va="top")
    fig.text(xb, 0.965, "(b) $S$ when positive (%)", color=INK, fontsize=8.5, ha="left", va="top")
    fig.legend(handles=[Line2D([], [], color=LINE, lw=0.9, label="daily mean"),
                        Patch(facecolor=BAND, lw=0, label="daily range"),
                        Line2D([], [], color=INK2, lw=0.7, ls=(0, (3, 2)), label="kink")],
               loc="upper left", bbox_to_anchor=(xa - 0.008, 0.935), ncol=3, frameon=False, fontsize=7.5,
               handlelength=1.6, columnspacing=1.2, labelcolor=INK2)
    fig.legend(handles=[Line2D([], [], marker="o", ls="", color=c, markeredgecolor="white", markersize=4.5, label=l)
                        for c, l in ((P50, "p50"), (P90, "p90"), (P99, "p99"))],
               loc="upper left", bbox_to_anchor=(xb - 0.02, 0.935), ncol=3, frameon=False, fontsize=7.5,
               handletextpad=0.05, columnspacing=0.45, labelcolor=INK2)
    out = Path(settings.reports_dir) / "paper" / "el_fig1.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out)
    print("written", out)


if __name__ == "__main__":
    main()
