"""Checks for chunk 9's asset returns (D5) and the episodes of oracle divergence.

`ch1runs qa returns` writes reports/qa/chunk9_returns.md (and .json). The design's own checks on prices
("Exchange prices", "On-chain prices", gating D5) are chunk 5's (`qa prices`, reports/qa/chunk5_prices.md):
D5 reads the same prices. These checks add:

* every month of D5 and D5_five_minute built from its current inputs, with every asset of the price universe in
  every hour, and the episodes table built from the current D5;
* slicing: in sample months, D5's prices equal those read again over a slice three days wider (the month build
  reads a day of lead-in only);
* the material assets have a market price in at least 99% of the hours they are material, or in all but 24 of
  them, besides hours declared without a market (as `qa prices` asks);
* no material asset moves by half or double in an hour outside the episodes (named and added by the rule), and
  the largest moves are listed;
* the 5-minute bars add up to the hour: where an exchange set an asset's price and its own series traces it,
  the twelve 5-minute returns sum to the hourly return in every hour whose marks are all priced;
* the oracle gaps found and the episodes the rule adds, listed.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow.compute as pc

from ch1runs import returns as RT
from ch1runs.prices_onchain import ASSETS_FILE
from ch1runs.prices_usd import UsdPrices, months_around
from ch1runs.qa import COVERAGE_GRACE_HOURS, COVERAGE_SHARE, _declared, _write
from ch1runs.util import iso, unix_seconds

LARGEST = 20
SLICE_WIDER = 3 * 86400
MOVE_LIMIT = math.log(2)
SUM_TOLERANCE = 1e-9
SUM_SHARE = 0.999


def _sample_months(months: list[str]) -> list[str]:
    picks = [months[0], months[len(months) // 2], "2026-04" if "2026-04" in months else months[-1]]
    return sorted(set(picks))


def _episode_mask(episodes: list[dict], t: np.ndarray) -> np.ndarray:
    mask = np.zeros(len(t), dtype=bool)
    for e in episodes:
        mask |= (t >= e["start"]) & (t < e["end"])
    return mask


def qa_returns(settings, store, hour_index) -> bool:
    if settings.prices is None or not store.file(*ASSETS_FILE).is_file():
        raise SystemExit("prices missing: run chunk 5 first")
    months = RT.d5_months(settings)
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    universe = [r for r in store.read(store.file(*ASSETS_FILE)).to_pylist() if r["class"] is not None]

    # -- every month current, every asset in every hour
    stale, missing, short = [], [], []
    for m in months:
        digest, _inputs, hours, _times = RT.month_digest(settings, store, hour_index, m)
        paths = [store.partition(RT.D5, month=m), store.partition(RT.D5_FIVE, month=m)]
        if not all(p.is_file() for p in paths):
            missing.append(m)
            continue
        if not all(store.is_complete(p, {"digest": digest}) for p in paths):
            stale.append(m)
        rows = store.manifest(paths[0]).get("rows", 0)
        if rows != len(universe) * len(hours):
            short.append(f"{m} ({rows} rows for {len(universe)} assets x {len(hours)} hours)")
    checks.append({"check": "every month of D5 and D5_five_minute is built from its current inputs (R05, R07, R10, "
                            "R11, the price registries, config/prices.yaml)",
                   "pass": not missing and not stale,
                   "detail": (f"missing: {', '.join(missing)}; " if missing else "")
                             + (f"stale: {', '.join(stale)}" if stale else f"{len(months)} months")})
    checks.append({"check": "every asset of the price universe has a row in every hour", "pass": not short,
                   "detail": "; ".join(short[:5]) or f"{len(universe)} assets"})
    if missing:
        return _write(settings, "chunk9_returns", "Chunk 9: asset returns (D5) and episodes", checks, tables)
    ep_digest, _paths, _extra = RT.episodes_digest(settings, store, months)
    current = store.is_complete(store.file(*RT.EPISODES_FILE), {"digest": ep_digest})
    checks.append({"check": "the episodes table is built from the current D5 and config/episodes.yaml",
                   "pass": current, "detail": "current" if current else "run `ch1runs returns`"})
    episodes = RT.load_episodes(store) if store.file(*RT.EPISODES_FILE).is_file() else []

    # -- slicing: the month build against a wider read
    diffs = []
    for m in _sample_months(months):
        _digest, _inputs, hours, times = RT.month_digest(settings, store, hour_index, m)
        wide = np.asarray(hour_index.boundaries(int(times[0]) - SLICE_WIDER, int(times[-1]) + 1), dtype=np.int64)
        usd = UsdPrices(settings, store, wide, months=months_around(wide, 3600))
        t = store.read(store.partition(RT.D5, month=m), columns=["key", "hour_utc", "price_usd"])
        keys = np.asarray(t.column("key").to_pylist(), dtype=object)
        hrs = unix_seconds(t.column("hour_utc"))
        got = t.column("price_usd").to_numpy(zero_copy_only=False).astype(float)
        worst, n_diff = 0.0, 0
        for key in np.unique(keys):
            sel = keys == key
            want = usd.usd(str(key))[0][np.searchsorted(wide, hrs[sel])]
            a, b = got[sel], want
            both = ~np.isnan(a) & ~np.isnan(b)
            n_diff += int((np.isnan(a) != np.isnan(b)).sum())
            if both.any():
                rel = np.abs(a[both] / b[both] - 1)
                n_diff += int((rel > 1e-12).sum())
                worst = max(worst, float(rel.max()))
        diffs.append({"month": m, "asset_hours": len(got), "differing": n_diff, "largest_relative_difference":
                      f"{worst:.1e}"})
    checks.append({"check": f"in {len(diffs)} sample months, D5's prices equal those read again over a slice three "
                            "days wider", "pass": all(d["differing"] == 0 for d in diffs),
                   "detail": ", ".join(f"{d['month']}: {d['differing']} differ" for d in diffs)})
    tables["Prices read again over a wider slice"] = diffs

    # -- coverage, moves, oracle gaps, the 5-minute bars
    cover: dict[str, Counter] = defaultdict(Counter)
    moves: list[dict] = []
    big: list[str] = []
    gaps: dict[str, dict] = {}
    sums = Counter()
    for m in months:
        t = store.read(store.partition(RT.D5, month=m), columns=[
            "key", "hour_utc", "price_usd", "price_method", "log_return", "path", "material", "below_oracle",
            "oracle_gap"])
        keys = np.asarray(t.column("key").to_pylist(), dtype=object)
        hrs = unix_seconds(t.column("hour_utc"))
        price = t.column("price_usd").to_numpy(zero_copy_only=False).astype(float)
        r = t.column("log_return").to_numpy(zero_copy_only=False).astype(float)
        material = np.asarray(t.column("material").to_numpy(zero_copy_only=False), dtype=bool)
        below = np.asarray(t.column("below_oracle").to_numpy(zero_copy_only=False), dtype=bool)
        gap = t.column("oracle_gap").to_numpy(zero_copy_only=False).astype(float)
        method = np.asarray(t.column("price_method").to_pylist(), dtype=object)
        path = np.asarray(t.column("path").to_pylist(), dtype=object)
        outside = ~_episode_mask(episodes, hrs)
        for key in np.unique(keys[material]):
            sel = (keys == key) & material
            declared = _declared(settings, str(key), hrs[sel])
            cover[key]["material_hours"] += int(sel.sum())
            cover[key]["declared"] += int(declared.sum())
            cover[key]["unpriced"] += int((np.isnan(price[sel]) & ~declared).sum())
        sel = material & outside & ~np.isnan(r)
        for k in np.flatnonzero(sel & (np.abs(np.nan_to_num(r)) >= MOVE_LIMIT)):
            big.append(f"{keys[k]} {iso(int(hrs[k]))} ({math.expm1(r[k]):+.0%})")
        order = np.flatnonzero(sel)[np.argsort(-np.abs(r[sel]), kind="stable")[:LARGEST]]
        moves += [{"asset": keys[k], "hour": iso(int(hrs[k])), "move": f"{math.expm1(r[k]):+.1%}",
                   "method": method[k], "_abs": abs(float(r[k]))} for k in order]
        for k in np.flatnonzero(below):
            g = gaps.setdefault(keys[k], {"hours": 0, "first": int(hrs[k]), "last": int(hrs[k]), "deepest": 0.0})
            g["hours"] += 1
            g["last"] = int(hrs[k])
            g["deepest"] = min(g["deepest"], float(gap[k]))
        # the 5-minute bars of the asset's own exchange series, against its hourly return
        five = store.read(store.partition(RT.D5_FIVE, month=m), columns=["path", "hour_utc", "r5"])
        fp = np.asarray(five.column("path").to_pylist(), dtype=object)
        fh = unix_seconds(five.column("hour_utc"))
        flat = pc.list_flatten(five.column("r5")).to_numpy(zero_copy_only=False).astype(float)
        r5 = flat.reshape(-1, RT.BARS) if len(flat) else np.zeros((0, RT.BARS))
        index = {(fp[i], int(fh[i])): i for i in range(len(fp))}
        own = (method == "exchange") & np.array([bool(p) for p in path])
        for k in np.flatnonzero(own & ~np.isnan(r)):
            i = index.get((path[k], int(hrs[k])))
            if i is None or np.isnan(r5[i]).any():
                continue
            sums["hours"] += 1
            if abs(float(r5[i].sum()) - float(r[k])) > SUM_TOLERANCE:
                sums["apart"] += 1
    uncovered = []
    cover_rows = []
    for key, c in sorted(cover.items(), key=lambda kv: -kv[1]["unpriced"]):
        base = c["material_hours"] - c["declared"]
        cover_rows.append({"asset": key, "material_hours": c["material_hours"], "declared_without_market":
                           c["declared"], "unpriced": c["unpriced"],
                           "priced_share": f"{1 - c['unpriced'] / base:.2%}" if base else ""})
        if c["unpriced"] > max((1 - COVERAGE_SHARE) * base, COVERAGE_GRACE_HOURS):
            uncovered.append(f"{key} ({c['unpriced']} of {base} hours)")
    checks.append({"check": f"material assets have a market price in at least {COVERAGE_SHARE:.0%} of the hours they "
                            f"are material, or in all but {COVERAGE_GRACE_HOURS} of them, besides hours declared "
                            "without a market", "pass": not uncovered,
                   "detail": "; ".join(uncovered) or f"{len(cover)} material assets"})
    tables["Material assets: hours without a market price"] = [r for r in cover_rows if r["unpriced"]
                                                               or r["declared_without_market"]]
    checks.append({"check": "no material asset's market price halves or doubles within an hour outside the episodes "
                            "(named, and added by the rule)", "pass": not big,
                   "detail": "; ".join(big[:10]) or "none"})
    moves.sort(key=lambda x: -x["_abs"])
    for x in moves:
        x.pop("_abs")
    tables[f"The {LARGEST} largest hourly moves of material assets outside the episodes"] = moves[:LARGEST]
    share = 1 - sums["apart"] / sums["hours"] if sums["hours"] else 0.0
    checks.append({"check": "where an exchange set an asset's price, its twelve 5-minute returns add up to the hourly "
                            f"return in at least {SUM_SHARE:.1%} of the hours whose marks are all priced",
                   "pass": sums["hours"] > 0 and share >= SUM_SHARE,
                   "detail": f"{sums['hours'] - sums['apart']} of {sums['hours']} hours"})
    tables["Hours a material collateral asset traded 5% or more below its oracle"] = [
        {"asset": k, "hours": g["hours"], "first": iso(g["first"]), "last": iso(g["last"]),
         "deepest": f"{math.expm1(g['deepest']):.1%}"} for k, g in sorted(gaps.items(), key=lambda kv: kv[1]["first"])]
    if store.file(*RT.EPISODES_FILE).is_file():
        rows = store.read(store.file(*RT.EPISODES_FILE)).to_pylist()
        tables["Episodes: named, and added by the oracle-divergence rule"] = [
            {"episode": r["episode"], "source": r["source"], "first_day": r["first_day"], "last_day": r["last_day"],
             "flagged_hours": r["flagged_hours"] or "",
             "deepest": f"{math.expm1(r['deepest_gap']):.1%}" if r["deepest_gap"] is not None else "",
             "absorbed_runs": r["absorbed"] or ""} for r in rows]
    return _write(settings, "chunk9_returns", "Chunk 9: asset returns (D5) and episodes", checks, tables)
