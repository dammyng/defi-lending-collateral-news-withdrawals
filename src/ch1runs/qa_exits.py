"""Checks for chunk 12's D7, the wallets' exit histories (exits.py; decided with the author on 30 October 2026,
docs/decisions.md).

`ch1runs qa exits` writes reports/qa/chunk12_exits.md (and .json). It reads D7, D6_outcomes' pure group (its count
of suppliers holding $1 or more: no shock), D1 for a sample of exits, and D7's manifests. The checks, the design's
"weighted sample matches pool totals" among them:

* every market-month D6 has for Aave v3 is built, under the current rules and from its current inputs;
* each pool-hour's `pure_count` is D6_outcomes' count of pure suppliers there;
* every stratum holds one exit and at most 20 controls, all at its pool-hour, and no control exits there;
* every exit starts in hour t + 1, reaches half its feasible exit over the 24 hours, and holds $1 or more; no wallet
  starts two exits from a pool within 24 hours (across months);
* the weights of each pool-hour with an exit add up to its risk set, and its weighted balances to the risk set's
  balance within sampling error (in all, within 5%);
* a sample of exits, re-derived from D1 alone (each transaction's withdrawals net of the same wallet's deposits into
  the pool in it), withdrew what D7 holds;
* the gas cost is known in 99% of rows or more.

Tables: D7 month by month (pools, exits, rows, the median risk set, the gas cost's coverage) and pool by pool (exits,
controls, the weighted balance over the risk set's).
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs import exits as E
from ch1runs import panel as P
from ch1runs.positions import market_months
from ch1runs.qa import _write
from ch1runs.util import iter_months, month_key, unix_seconds

NAME = "chunk12_exits"
SAMPLE = 50                         # exits re-derived from D1
BALANCE_TOLERANCE = 0.05            # the weighted balance over the risk set's, in all
GAS_COVERAGE = 0.99
TOL = 1e-9


def _month(path) -> str:
    return dict(p.split("=", 1) for p in path.parts if "=" in p)["month"]


def _d6_counts(store, market: str, month: str) -> dict[tuple[str, int], int]:
    p = store.partition(P.D6_OUTCOMES, market=market, month=month)
    if not p.is_file():
        return {}
    t = store.read(p, columns=["reserve", "hour_utc", "group", "count"])
    t = t.filter(pc.equal(t["group"], "pure"))
    hrs = unix_seconds(t.column("hour_utc")).tolist()
    return {(r.lower(), h): int(c) for r, h, c in zip(t.column("reserve").to_pylist(), hrs,
                                                       t.column("count").to_pylist(), strict=True)}


def d1_moves(store, market: str, months: list[str], wallets: set[str]) -> list[dict]:
    """D1's aToken withdrawals and deposits by the wallets, in the months (each row with its hour, unix seconds)."""
    from ch1runs.ledger import D1

    out = []
    for m in sorted(set(months)):
        p = store.partition(D1, market=market, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["hour_utc", "transaction_hash", "reserve", "token_type", "owner", "channel",
                                   "scaled_change", "index"])
        keep = pc.and_(pc.is_in(pc.utf8_lower(t["owner"]), pa.array(sorted(wallets))),
                       pc.and_(pc.equal(t["token_type"], "atoken"),
                               pc.is_in(t["channel"], pa.array(["withdrawal", "deposit"]))))
        t = t.filter(keep)
        for r, h in zip(t.to_pylist(), unix_seconds(t.column("hour_utc")).tolist(), strict=True):
            r["hour"] = int(h)
            out.append(r)
    return out


def rederive(moves: list[dict], reserve: str, wallet: str, hour: int, decimals: int) -> float:
    """A wallet's withdrawals from a pool in hours t + 1 to t + 24 (t = `hour`, unix seconds), from D1 alone: in each
    transaction its withdrawals less its deposits into the pool, where positive (tokens)."""
    lo, hi = hour + P.HOUR, hour + (1 + E.WINDOW) * P.HOUR
    net: dict[str, Decimal] = defaultdict(Decimal)
    for r in moves:
        if not (lo <= r["hour"] < hi) or r["owner"].lower() != wallet or r["reserve"].lower() != reserve:
            continue
        tokens = abs(Decimal(r["scaled_change"])) * Decimal(r["index"]) / Decimal(10) ** 27
        net[r["transaction_hash"]] += tokens if r["channel"] == "withdrawal" else -tokens
    return float(sum((v for v in net.values() if v > 0), Decimal(0)) / Decimal(10) ** decimals)


def qa_exits(settings, store) -> bool:
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    files = store.files(E.D7)
    if not files:
        raise SystemExit("D7 missing: run `ch1runs exit-histories` (after `ch1runs panel`).")
    every = set(iter_months(settings.state_start, settings.extraction_end))
    missing, stale = [], []
    for market in E.MARKETS:
        if market not in settings.markets:
            continue
        for month in sorted(set(market_months(settings, store, market)) & every):
            path = store.partition(E.D7, market=market, month=month)
            if not path.is_file():
                missing.append(f"{market} {month}")
                continue
            man = store.manifest(path).get("params", {})
            want = P._digest(store, E.inputs(settings, store, market, month),
                             {"rules": E.RULES, "market": market, "month": month,
                              "pools": sorted(E.lending_pools(store, market)), "controls": E.CONTROLS,
                              "exit_share": E.EXIT_SHARE, "window": E.WINDOW, "sit_out": E.SIT_OUT,
                              "history_hours": E.HISTORY_HOURS, "gas_units": E.GAS_UNITS})
            if man.get("rules") != E.RULES or man.get("digest") != want:
                stale.append(f"{market} {month}")
    checks.append({"check": "every market-month D6 has for Aave v3 is built, under the current rules and from its "
                            "current inputs", "pass": not missing and not stale,
                   "detail": "; ".join(x for x in (f"missing: {', '.join(missing[:6])}" if missing else "",
                                                   f"stale: {', '.join(stale[:6])}" if stale else "") if x)
                             or f"{len(files)} market-months"})

    count_bad, n_hours = [], 0
    strata_bad = Counter()
    exit_bad = Counter()
    weight_bad, gas_known, rows_all = [], 0, 0
    wb_num, wb_den = defaultdict(float), defaultdict(float)
    by_month, per_pool = [], defaultdict(Counter)
    exits_all: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    sample_pool: list[tuple] = []
    stored: dict[tuple, float] = {}
    decimals = _decimals(store)
    for path in files:
        market = dict(p.split("=", 1) for p in path.parts if "=" in p)["market"]
        month = _month(path)
        tab = store.read(path)
        hours = unix_seconds(tab.column("hour_utc")).tolist()
        rows = tab.to_pylist()
        if not rows:
            by_month.append({"market": market, "month": month, "pools": 0, "exits": 0, "rows": 0,
                             "median risk set": "", "gas cost known": ""})
            continue
        d6 = _d6_counts(store, market, month)
        ph: dict[tuple[str, int], dict[str, float]] = {}
        strata: dict[str, list[int]] = defaultdict(list)
        exiting = set()
        for i, r in enumerate(rows):
            key = (r["reserve"], hours[i])
            agg = ph.setdefault(key, {"pure_count": r["pure_count"], "at_risk": r["at_risk"], "weight": 0.0,
                                      "wbal": 0.0, "risk_balance": r["risk_balance"]})
            agg["weight"] += r["weight"]
            agg["wbal"] += r["weight"] * r["balance"]
            strata[r["stratum"]].append(i)
            if r["exit"]:
                exiting.add((r["reserve"], hours[i], r["wallet"]))
            rows_all += 1
            gas_known += int(r["gas_usd"] is not None and np.isfinite(r["gas_usd"]))
            per_pool[(market, r["reserve"], r["symbol"])]["exits" if r["exit"] else "controls"] += 1
        for (res, h), agg in ph.items():
            n_hours += 1
            got = d6.get((res.lower(), h))
            if got is None or got != agg["pure_count"]:
                count_bad.append(f"{market} {res[:8]} {h}: D7 {agg['pure_count']}, D6 {got}")
            if abs(agg["weight"] - agg["at_risk"]) > TOL * max(1.0, agg["at_risk"]):
                weight_bad.append(f"{market} {res[:8]} {h}: {agg['weight']:.6g} vs {agg['at_risk']}")
            wb_num[(market, res)] += agg["wbal"]
            wb_den[(market, res)] += agg["risk_balance"]
        for idx in strata.values():
            n_exit = sum(1 for i in idx if rows[i]["exit"])
            if n_exit != 1:
                strata_bad["not one exit"] += 1
            if len(idx) - n_exit > E.CONTROLS:
                strata_bad["more than 20 controls"] += 1
            if len({(rows[i]["reserve"], hours[i]) for i in idx}) != 1:
                strata_bad["rows at more than one pool-hour"] += 1
        for i, r in enumerate(rows):
            h = hours[i]
            if not r["exit"]:
                strata_bad["a control that exits at its pool-hour"] += int((r["reserve"], h, r["wallet"]) in exiting)
                continue
            exit_bad["share of the feasible exit under half"] += int(r["share_feasible"] < E.EXIT_SHARE - 1e-12)
            exit_bad["no withdrawal in hour t + 1"] += int(r["withdrawn_first_hour"] <= 0)
            exit_bad["under $1"] += int(r["balance_usd"] < E.FLOOR_USD * (1 - 1e-9))
            exits_all[(market, r["reserve"], r["wallet"])].append(h)
            stored[(market, r["reserve"], r["wallet"], h)] = r["withdrawn_24h_uncapped"]
            key = hashlib.sha256(f"{market}|{r['reserve']}|{h}|{r['wallet']}".encode()).hexdigest()
            sample_pool.append((key, market, r["reserve"], r["wallet"], h))
        risk = sorted(a["at_risk"] for a in ph.values())
        known = sum(1 for r in rows if r["gas_usd"] is not None and np.isfinite(r["gas_usd"]))
        by_month.append({"market": market, "month": month, "pools": len({r["reserve"] for r in rows}),
                         "exits": sum(1 for r in rows if r["exit"]), "rows": len(rows),
                         "median risk set": int(risk[len(risk) // 2]), "gas cost known": f"{known / len(rows):.1%}"})
    checks.append({"check": "each pool-hour's pure_count is D6_outcomes' count of pure suppliers holding $1 or more",
                   "pass": not count_bad, "detail": "; ".join(count_bad[:5]) or f"{n_hours} pool-hours"})
    checks.append({"check": "every stratum holds one exit and at most 20 controls at its pool-hour, and no control "
                            "exits there", "pass": not sum(strata_bad.values()),
                   "detail": ", ".join(f"{k}: {v}" for k, v in strata_bad.items() if v) or "as they should"})
    twice = 0
    for hs in exits_all.values():
        hs.sort()
        twice += int((np.diff(hs) <= E.SIT_OUT * P.HOUR).sum()) if len(hs) > 1 else 0
    exit_bad["two exits from a pool within 24 hours"] = twice
    checks.append({"check": "every exit starts in hour t + 1, reaches half its feasible exit over the 24 hours and "
                            "holds $1 or more; no wallet starts two exits from a pool within 24 hours",
                   "pass": not sum(exit_bad.values()),
                   "detail": ", ".join(f"{k}: {v}" for k, v in exit_bad.items() if v)
                             or f"{sum(len(v) for v in exits_all.values())} exits"})
    ratio = sum(wb_num.values()) / sum(wb_den.values()) if sum(wb_den.values()) > 0 else np.nan
    checks.append({"check": "the weights of each pool-hour with an exit add up to its risk set, and its weighted "
                            f"balances to the risk set's balance within {BALANCE_TOLERANCE:.0%} in all (the design's "
                            "weighted sample matching pool totals)",
                   "pass": not weight_bad and np.isfinite(ratio) and abs(ratio - 1) <= BALANCE_TOLERANCE,
                   "detail": ("; ".join(weight_bad[:4]) + "; " if weight_bad else "")
                             + f"weighted balance over the risk set's: {ratio:.3f}"})
    sample = sorted(sample_pool)[:SAMPLE]
    bad = []
    moves: dict[str, list[dict]] = {}
    for m in {x[1] for x in sample}:
        mine = [x for x in sample if x[1] == m]
        months = [month_key(h + k * P.HOUR) for *_x, h in mine for k in (1, E.WINDOW)]
        moves[m] = d1_moves(store, m, months, {x[3] for x in mine})
    for _key, m, r, w, h in sample:
        got = rederive(moves[m], r.lower(), w, h, decimals.get((m, r.lower()), 18))
        want = stored[(m, r, w, h)]
        if abs(got - want) > 1e-9 * max(1.0, abs(want)):
            bad.append(f"{w[:10]} {r[:8]} {h}: D1 {got:.6g}, D7 {want:.6g}")
    checks.append({"check": f"a sample of exits ({len(sample)}, by hash), re-derived from D1 alone, withdrew what D7 "
                            "holds over hours t + 1 to t + 24", "pass": not bad,
                   "detail": "; ".join(bad[:4]) or f"{len(sample)} exits match"})
    share = gas_known / rows_all if rows_all else np.nan
    checks.append({"check": f"the gas cost is known in {GAS_COVERAGE:.0%} of rows or more",
                   "pass": bool(rows_all == 0 or share >= GAS_COVERAGE), "detail": f"{share:.2%} of {rows_all} rows"})
    tables["D7 month by month"] = by_month
    tables["pool by pool"] = [{"market": m, "pool": s, "exits": n["exits"], "controls": n["controls"],
                               "weighted balance over the risk set's": f"{wb_num[(m, r)] / wb_den[(m, r)]:.3f}"
                               if wb_den[(m, r)] > 0 else ""} for (m, r, s), n in sorted(per_pool.items())]
    return _write(settings, NAME, "Chunk 12: D7, the wallets' exit histories", checks, tables)


def _decimals(store) -> dict[tuple[str, str], int]:
    path = store.file("registry", "reserves.parquet")
    if not path.is_file():
        return {}
    t = store.read(path, columns=["market", "reserve", "decimals"]).to_pylist()
    return {(r["market"], r["reserve"].lower()): int(r["decimals"]) for r in t if r["decimals"] is not None}
