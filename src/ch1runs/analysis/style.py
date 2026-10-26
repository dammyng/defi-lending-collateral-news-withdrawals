"""The charts' look, the same in every notebook: the reference palette of the data-visualisation guide (eight
categorical hues in a fixed order, assigned by entity and never cycled; a one-hue blue ramp for magnitude; grey
for context), thin lines, solid hairline grids, no top or right frame, one y-axis per chart, and compact number
formats ($1.2bn, 34%).

`apply()` sets matplotlib's defaults; the helpers below draw titles, notes, small multiples and an emphasis
chart (one series in colour, the others in grey).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import matplotlib as mpl
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED = SERIES
SURFACE = "#fcfcfb"
INK = "#0b0b0b"           # titles, values
INK2 = "#52514e"          # subtitles, labels
MUTED = "#898781"         # axes' text, notes
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
CONTEXT = "#c3c2b7"       # the series that are context, not the story
BLUES = {100: "#cde2fb", 200: "#9ec5f4", 300: "#6da7ec", 400: "#3987e5", 450: "#2a78d6", 500: "#256abf",
         600: "#184f95", 700: "#0d366b"}
CLASS = {"lending": BLUE, "low utilisation": ORANGE, "design placebo (too thin)": AQUA, "neither": CONTEXT}
GROUP = {"pure": BLUE, "levered": ORANGE, "sky": AQUA, "treasury": YELLOW}
DESTINATION = {"lending": BLUE, "same_pool": ORANGE, "exchange": AQUA, "swap": YELLOW, "held": MAGENTA,
               "unidentified": CONTEXT, "unobserved": MUTED}        # what is not known, in grey


def apply() -> None:
    """Set matplotlib's defaults to the notebooks' style."""
    mpl.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "figure.figsize": (9, 4), "figure.dpi": 110, "figure.constrained_layout.use": True,
        "font.family": "sans-serif",
        "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
        "font.size": 10, "axes.titlesize": 12, "axes.titleweight": "semibold", "axes.titlelocation": "left",
        "axes.titlecolor": INK, "axes.labelcolor": INK2, "axes.labelsize": 9.5, "text.color": INK,
        "axes.edgecolor": AXIS, "axes.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8, "grid.linestyle": "-",
        "axes.axisbelow": True, "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelsize": 8.5,
        "ytick.labelsize": 8.5, "xtick.major.size": 0, "ytick.major.size": 0,
        "axes.prop_cycle": mpl.cycler(color=SERIES),
        "lines.linewidth": 1.6, "lines.solid_capstyle": "round", "lines.solid_joinstyle": "round",
        "lines.markersize": 5, "patch.linewidth": 0,
        "legend.frameon": False, "legend.fontsize": 8.5, "legend.labelcolor": INK2,
        "hist.bins": 60,
    })


# ---------------------------------------------------------------------------- numbers

def usd(x: float, digits: int = 1) -> str:
    """$1.2bn, $340m, $12k, $950 (no trailing zeros)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return ""
    a, sign = abs(x), "-" if x < 0 else ""
    for size, unit in ((1e9, "bn"), (1e6, "m"), (1e3, "k")):
        if a >= size:
            v = a / size
            txt = f"{v:.{digits}f}".rstrip("0").rstrip(".") if digits and v < 100 else f"{v:.0f}"
            return f"{sign}${txt}{unit}"
    return f"{sign}${a:.0f}"


def pct(x: float, digits: int = 0) -> str:
    """0.123 -> 12%."""
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.{digits}f}%"


def count(x: float, digits: int = 1) -> str:
    """1,234 -> 1.2k; 120,000 -> 120k; 1,500,000 -> 1.5m."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return ""
    a, sign = abs(x), "-" if x < 0 else ""
    for size, unit in ((1e9, "bn"), (1e6, "m"), (1e3, "k")):
        if a >= size:
            v = a / size
            return sign + (f"{v:.{digits}f}".rstrip("0").rstrip(".") if v < 100 else f"{v:.0f}") + unit
    return f"{sign}{a:.0f}"


def usd_axis(ax, axis: str = "y", digits: int = 2) -> None:
    """Axis ticks in dollars ($250m, $1.25bn)."""
    fmt = FuncFormatter(lambda v, _p: usd(v, digits))
    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(fmt)


def count_axis(ax, axis: str = "y") -> None:
    """Axis ticks as compact counts (12k, 1.5m)."""
    fmt = FuncFormatter(lambda v, _p: count(v))
    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(fmt)


def pct_axis(ax, axis: str = "y", digits: int = 0) -> None:
    """Axis ticks as per cent of shares (0.25 -> 25%)."""
    fmt = FuncFormatter(lambda v, _p: f"{100 * v:.{digits}f}%")
    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(fmt)


def date_axis(ax, axis: str = "x") -> None:
    """Dates as compact ticks (2024, Apr, Jul, ...)."""
    loc = mdates.AutoDateLocator(minticks=3, maxticks=7)
    target = ax.xaxis if axis == "x" else ax.yaxis
    target.set_major_locator(loc)
    target.set_major_formatter(mdates.ConciseDateFormatter(loc, show_offset=False))


def fmt(df, formats: dict):
    """A copy of a table with some columns turned into text for reading ({column: function or format string})."""
    out = df.copy()
    for col, f in formats.items():
        if col in out:
            out[col] = [("" if v is None or v != v else (f(v) if callable(f) else f.format(v))) for v in out[col]]
    return out


# ---------------------------------------------------------------------------- layout

def titles(ax, title: str, subtitle: str | None = None) -> None:
    """A left-aligned title and, under it, a subtitle in the secondary ink."""
    ax.set_title(title + ("\n" if subtitle else ""), loc="left")
    if subtitle:
        ax.text(0, 1.015, subtitle, transform=ax.transAxes, color=INK2, fontsize=9, va="bottom", ha="left")


def note(fig, text: str) -> None:
    """A source or reading note under the figure, in the muted ink."""
    fig.text(0.0, -0.02, text, color=MUTED, fontsize=8, ha="left", va="top", wrap=True)


def small_multiples(n: int, ncols: int = 3, width: float = 3.4, height: float = 2.2, sharex: bool = True,
                    sharey: bool = False):
    """A grid of n small charts: (figure, list of n axes); the spare cells are hidden."""
    nrows = max(1, math.ceil(n / ncols))
    fig, axes = plt.subplots(nrows, ncols, figsize=(width * ncols, height * nrows), sharex=sharex, sharey=sharey,
                             squeeze=False)
    flat = [a for row in axes for a in row]
    for a in flat[n:]:
        a.set_visible(False)
    return fig, flat[:n]


def emphasis(ax, x: Sequence, series: dict[str, Sequence], highlight: str | Iterable[str], *,
             colours: Sequence[str] = SERIES) -> None:
    """Every series in grey as context, the highlighted one(s) in colour, each labelled at its end."""
    keys = [highlight] if isinstance(highlight, str) else list(highlight)
    for name, y in series.items():
        if name not in keys:
            ax.plot(x, y, color=CONTEXT, linewidth=1.0, zorder=1)
    for i, name in enumerate(keys):
        y = series[name]
        ax.plot(x, y, color=colours[i % len(colours)], linewidth=1.8, zorder=3)
        last = next((v for v in reversed(list(y)) if v == v), None)
        if last is not None:
            ax.annotate(name, (x[-1], last), xytext=(4, 0), textcoords="offset points", color=INK2, fontsize=8.5,
                        va="center")
