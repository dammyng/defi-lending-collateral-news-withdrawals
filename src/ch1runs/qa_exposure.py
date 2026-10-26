"""Checks for chunk 9's exposure shares and near-liquidation debt (D4).

`ch1runs qa exposure` writes reports/qa/chunk9_exposure.md (and .json):

* every market-month of D4 built from its current inputs;
* the design's check "shares sum to one per pool-day" (with the debt backed by nothing as a share of its own);
* each pool's debt in D4 equals the protocol's own total at the snapshot, to rounding: Aave-family variable debt
  (R05's scaled total at its index) plus stable debt; in Compound v3, the accounts' debt principals at R07's
  borrow index, which add up to R07's total borrow base with the debt no account holds (D1_comet_debt_totals;
  docs/decisions.md, known gaps), whose largest share is listed;
* the hourly shares are shares: within [0, 1], and what enters a zone in an hour is no more than lay outside it;
* the design's hand check: the largest collateral of the main pools on five dates, listed for comparison with
  public risk dashboards (reports/hand_checks/d4_largest_collateral.csv). The worksheet is written once and
  never overwritten, since it is filled in by hand; if D4's figures change, the new ones go to
  d4_largest_collateral_current.csv beside it, and the report says so; it also says how far the worksheet is
  filled in and whether the README's pass rule is met (`d4_verdict`);
* for S2, how often a pool's debt crosses each line (within 5% of liquidation, into liquidation, underwater) in
  stablecoin and other pools, by market prices and by oracle prices.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from ch1runs import exposure as X
from ch1runs.qa import _write
from ch1runs.util import iso, iter_months, unix_seconds

HAND_DATES = ("2024-04-01", "2024-12-01", "2025-06-01", "2026-01-01", "2026-09-01")
MAIN_POOLS = ("WETH", "USDC", "USDT", "DAI", "USDe", "USDS")
STABLE = frozenset({"USDC", "USDT", "DAI", "USDe", "USDS", "RLUSD", "PYUSD", "GHO", "LUSD", "FRAX", "crvUSD",
                    "USDtb", "USDG"})
SHARE_TOLERANCE = 1e-9
DEBT_TOLERANCE = 1e-9
BIG_POOL_USD = 5e7


def _symbols(store) -> dict[str, str]:
    from ch1runs.comet import ASSETS_FILE, MARKETS_FILE

    out = {}
    path = store.file("registry", "reserves.parquet")
    if path.is_file():
        out.update({r["reserve"].lower(): r["symbol"] for r in store.read(path).to_pylist()})
    for f, key, sym in ((ASSETS_FILE, "asset", "symbol"), (MARKETS_FILE, "base_token", "base_symbol")):
        if store.file(*f).is_file():
            for r in store.read(store.file(*f)).to_pylist():
                out.setdefault(r[key].lower(), r[sym])
    out[X.UNBACKED] = "(nothing)"
    return out


def _aave_totals(store, market: str, month: str) -> dict[tuple[int, str], float]:
    """(midnight, reserve) -> the reserve's debt in dollars, from R05's totals."""
    rows = X._at_snapshot(store, store.partition(X.R05, market=market, month=month),
                          ["reserve", "scaled_variable_debt_supply", "normalized_variable_debt", "stable_debt_supply",
                           "price", "base_currency_unit", "decimals"])
    out = {}
    for day, t in rows.items():
        for r in t.to_pylist():
            if not r["price"] or not r["base_currency_unit"] or r["decimals"] is None:
                continue
            debt = (int(r["scaled_variable_debt_supply"] or 0) * int(r["normalized_variable_debt"] or 0) / X.RAY
                    + int(r["stable_debt_supply"] or 0))
            price = int(r["price"]) / int(r["base_currency_unit"])
            out[(day, r["reserve"].lower())] = debt / 10 ** r["decimals"] * price
    return out


def _comet_totals(store, market: str, month: str, base: str, decimals: int
                  ) -> tuple[dict[tuple[int, str], float], dict[tuple[int, str], float]]:
    """(midnight, base) -> the accounts' debt in dollars (their principals at R07's borrow index: D1_comet_debt_totals'
    `scaled_total`, which adds the amount no account holds so as to equal R07's total borrow base, less that
    amount), and that amount as a share of the total."""
    from ch1runs.comet import R07
    from ch1runs.comet_debt import DEBT_TOTALS

    states = X._at_snapshot(store, store.partition(R07, month=month), ["market", "base_borrow_index"])
    totals = X._at_snapshot(store, store.partition(DEBT_TOTALS, market=market, month=month),
                            ["scaled_total", "unattributed"])
    usd = X._base_usd(store, month, base)
    out, hidden = {}, {}
    for day, t in states.items():
        index = next((int(r["base_borrow_index"]) for r in t.to_pylist()
                      if r["market"] == market and r["base_borrow_index"] is not None), None)
        tot = totals.get(day)
        if index is None or tot is None or not tot.num_rows or day not in usd:
            continue
        r = tot.to_pylist()[0]
        total, nobody = int(r["scaled_total"]), int(r["unattributed"])
        out[(day, base)] = (total - nobody) * index / X.COMET_INDEX / 10**decimals * usd[day]
        if total:
            hidden[(day, base)] = nobody / total
    return out, hidden


WORKSHEET_KEYS = ("date", "market", "pool", "pool_debt_usd_m", "collateral_1", "collateral_2", "collateral_3")


def _write_rows(path, rows: list[dict]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _keep_worksheet(path, rows: list[dict]) -> str:
    """Write the hand check's worksheet if there is none; keep one that exists (it is filled in by hand), and
    write D4's current figures beside it when they differ from the worksheet's."""
    if not rows:
        return "no main pool on the hand check's dates"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        _write_rows(path, rows)
        return "written"
    with path.open(newline="") as fh:
        kept = [tuple((r.get(k) or "").strip() for k in WORKSHEET_KEYS) for r in csv.DictReader(fh)]
    now = [tuple(str(r.get(k) if r.get(k) is not None else "").strip() for k in WORKSHEET_KEYS) for r in rows]
    side = path.with_name("d4_largest_collateral_current.csv")
    if kept == now:
        return "kept; its figures are D4's as built now"
    _write_rows(side, rows)
    differ = sum(1 for a, b in zip(kept, now, strict=False) if a != b) + abs(len(kept) - len(now))
    return (f"kept; {differ} of its rows differ from D4 as built now, whose figures are in {side.name}: the checks "
            "made on the worksheet refer to the figures it shows")


ANSWERS = ("yes", "close", "consistent", "no", "no source")
FIGURES = ("yes", "close")                    # answers resting on a source's figures
WAYS = {"aave_core": "Aave", "aave_prime": "Aave", "sparklend": "SparkLend"}   # Compound v3: comet_*


def _answer(text: str | None) -> str:
    """What a `matches_dashboard` cell answers: one of ANSWERS, `blank`, or `other`."""
    t = (text or "").strip().lower()
    if not t:
        return "blank"
    if t.startswith("no source"):
        return "no source"
    for a in ("yes", "close", "consistent"):
        if t.startswith(a):
            return a
    return "no" if t == "no" or t.startswith(("no;", "no:", "no ", "no,")) else "other"


def d4_verdict(path) -> tuple[str, bool | None]:
    """The hand check's pass rule (tools/hand_checks/README.md) on the filled worksheet: no row reads `no`, and a
    row with figures (`yes` or `close`) supports each protocol's way of building D4 (Aave, SparkLend, Compound v3).
    (detail, met), met None while nothing is filled in."""
    if not path.is_file():
        return "not written yet", None
    with path.open(newline="", encoding="utf-8-sig") as fh:
        got = list(csv.DictReader(fh))
    answers = [(WAYS.get(r.get("market", ""), "Compound v3"), _answer(r.get("matches_dashboard"))) for r in got]
    tally = Counter(a for _w, a in answers)
    filled = len(got) - tally.get("blank", 0)
    if not filled:
        return f"0 of {len(got)} rows filled in", None
    backed = {w: any(a in FIGURES for w_, a in answers if w_ == w) for w in ("Aave", "SparkLend", "Compound v3")}
    words = ", ".join(f"{tally[a]} {a}" for a in (*ANSWERS, "other", "blank") if tally.get(a))
    lacking = [w for w, ok in backed.items() if not ok]
    met = not tally.get("no") and not lacking and not tally.get("other")
    why = ("the pass rule is met" if met else
           "a row reads `no`: trace it in D4 before G1" if tally.get("no") else
           f"a word other than the README's: {tally['other']} rows" if tally.get("other") else
           f"no row with figures (`yes` or `close`) yet for {' and '.join(lacking)}")
    return f"{filled} of {len(got)} rows filled in ({words}): {why}", met


def qa_exposure(settings, store, hour_index) -> bool:
    from ch1runs.positions import market_months

    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    sym = _symbols(store)
    comets = {}
    if settings.comets:
        from ch1runs.comet import MARKETS_FILE, CometRegistry

        if store.file(*MARKETS_FILE).is_file():
            reg = CometRegistry.from_store(store)
            comets = {m: reg.market(m) for m in settings.comets if reg.market(m) is not None}
    every = iter_months(settings.state_start, settings.extraction_end)
    stale, missing, bad_sum, debt_rows, bad_hours = [], [], [], [], []
    worst_sum = 0.0
    hand: list[dict] = []
    cross: dict[str, Counter] = defaultdict(Counter)
    for market in list(settings.markets) + list(settings.comets):
        have = set(market_months(settings, store, market))
        comet = comets.get(market)
        worst = {"pool-days": 0, "largest_difference": 0.0, "at": ""}
        for month in every:
            if month not in have:
                continue
            paths = X.month_inputs(settings, store, market, month, comet)
            digest = X._digest(store, paths, {**X._rules(), "market": market, "month": month})
            daily = store.partition(X.D4, market=market, month=month)
            hourly = store.partition(X.D4_HOURLY, market=market, month=month)
            if not (daily.is_file() and hourly.is_file()):
                missing.append(f"{market} {month}")
                continue
            if not all(store.is_complete(p, {"digest": digest}) for p in (daily, hourly)):
                stale.append(f"{market} {month}")
            t = store.read(daily)
            day = unix_seconds(t.column("snapshot_utc"))
            res = np.asarray(t.column("reserve").to_pylist(), dtype=object)
            col = np.asarray(t.column("collateral").to_pylist(), dtype=object)
            share = t.column("share").to_numpy(zero_copy_only=False)
            pool_debt = t.column("pool_debt_usd").to_numpy(zero_copy_only=False)
            sums: dict[tuple[int, str], float] = defaultdict(float)
            debts: dict[tuple[int, str], float] = {}
            for d, r, s, p in zip(day.tolist(), res.tolist(), share.tolist(), pool_debt.tolist(), strict=True):
                sums[(d, r)] += s
                debts[(d, r)] = p
            for key, s in sums.items():
                worst_sum = max(worst_sum, abs(s - 1))
                if abs(s - 1) > SHARE_TOLERANCE:
                    bad_sum.append(f"{market} {sym.get(key[1], key[1])} {iso(key[0])[:10]} ({s:.6f})")
            if comet:
                totals, hidden = _comet_totals(store, market, month, comet["base_token"].lower(),
                                               int(comet["base_decimals"]))
                for part in hidden.values():
                    if abs(part) > abs(worst.get("unattributed", 0.0)):
                        worst["unattributed"] = part
            else:
                totals = _aave_totals(store, market, month)
            for key, p in debts.items():
                want = totals.get(key)
                if want:
                    worst["pool-days"] += 1
                    diff = abs(p / want - 1)
                    if diff > worst["largest_difference"]:
                        worst.update(largest_difference=diff, at=f"{sym.get(key[1], key[1])} {iso(key[0])[:10]}")
            # the design's hand check: the largest collateral of the main pools on five dates
            for date in HAND_DATES:
                if not date.startswith(month):
                    continue
                on = [i for i in range(t.num_rows) if iso(int(day[i]))[:10] == date]
                by: dict[str, list[int]] = defaultdict(list)
                for i in on:
                    by[res[i]].append(i)
                for r, idx in sorted(by.items(), key=lambda kv: -pool_debt[kv[1][0]]):
                    if sym.get(r) not in MAIN_POOLS:
                        continue
                    idx.sort(key=lambda i: -share[i])
                    top = [f"{sym.get(col[i], col[i])} {share[i]:.1%}" for i in idx[:3]]
                    hand.append({"date": date, "market": market, "pool": sym.get(r, r),
                                 "pool_debt_usd_m": round(float(pool_debt[idx[0]]) / 1e6, 1),
                                 **{f"collateral_{n + 1}": top[n] if n < len(top) else "" for n in range(3)},
                                 "matches_dashboard": "", "dashboard_and_date_read": ""})
            h = store.read(hourly)
            hres = np.asarray(h.column("reserve").to_pylist(), dtype=object)
            hdebt = h.column("pool_debt_usd").to_numpy(zero_copy_only=False)
            for src in ("", "_oracle"):
                for z in X.ZONES:
                    level = h.column(f"{z}{src}").to_numpy(zero_copy_only=False)
                    enter = h.column(f"{z}_in{src}").to_numpy(zero_copy_only=False)
                    leave = h.column(f"{z}_out{src}").to_numpy(zero_copy_only=False)
                    off = (level < -1e-12) | (level > 1 + 1e-12) | (enter > 1 - level + 1e-9) | (leave > level + 1e-9)
                    if off.any():
                        bad_hours.append(f"{market} {month} {z}{src} ({int(off.sum())} hours)")
                    big = hdebt > BIG_POOL_USD
                    stable = np.array([sym.get(r) in STABLE for r in hres], dtype=bool)
                    for kind, sel in (("stablecoin pools", big & stable), ("other pools", big & ~stable)):
                        c = cross[f"{kind}|{z}|{'oracle' if src else 'market'}"]
                        c["hours"] += int(sel.sum())
                        c["over_1pct"] += int((enter[sel] > 0.01).sum())
                        c["over_10pct"] += int((enter[sel] > 0.10).sum())
                        c["sum"] += float(enter[sel].sum())
        if worst["pool-days"]:
            debt_rows.append({"market": market, "pool_days": worst["pool-days"],
                              "largest_relative_difference": f"{worst['largest_difference']:.2e}", "at": worst["at"],
                              "largest_share_no_account_holds": f"{worst.get('unattributed', 0.0):.2%}"
                              if comet else ""})
    checks.append({"check": "every market-month of D4 is built from its current inputs (D2, D5, R04, R05, R07)",
                   "pass": not missing and not stale,
                   "detail": (f"missing: {', '.join(missing[:5])}; " if missing else "")
                             + (f"stale: {', '.join(stale[:5])}" if stale else "all current")})
    checks.append({"check": "shares sum to one per pool-day (the design's check), the debt backed by nothing "
                            "included", "pass": not bad_sum,
                   "detail": "; ".join(bad_sum[:5]) or f"largest difference {worst_sum:.1e}"})
    bad = [r for r in debt_rows if float(r["largest_relative_difference"]) > DEBT_TOLERANCE]
    checks.append({"check": f"each pool's debt equals the protocol's own total at the snapshot, to "
                            f"{DEBT_TOLERANCE:.0e}: R05's in the Aave-family markets; in Compound v3, the accounts' "
                            "principals, which add up "
                            "to R07's total borrow base with the debt no account holds (D1_comet_debt_totals), its "
                            "largest share listed",
                   "pass": not bad,
                   "detail": "; ".join(f"{r['market']} {r['largest_relative_difference']} at {r['at']}"
                                       for r in bad) or "all within"})
    tables["Pool debt against the protocols' totals"] = debt_rows
    checks.append({"check": "the hourly zones are shares (within 0 and 1), and what enters or leaves a zone in an hour "
                            "is no more than lay outside or inside it", "pass": not bad_hours,
                   "detail": "; ".join(bad_hours[:5]) or "all"})
    out = settings.reports_dir / "hand_checks" / "d4_largest_collateral.csv"
    kept = _keep_worksheet(out, hand)
    checks.append({"check": "the hand check's worksheet (reports/hand_checks/d4_largest_collateral.csv) is written "
                            "once and never overwritten; how far it is filled in, against the pass rule "
                            "(tools/hand_checks/README.md)", "pass": True,
                   "detail": f"{kept}; {d4_verdict(out)[0]}" if out.is_file() else kept})
    tables["The design's hand check: the largest collateral of the main pools (compare with public risk dashboards; "
           "reports/hand_checks/d4_largest_collateral.csv)"] = [
        {k: v for k, v in r.items() if k not in ("matches_dashboard", "dashboard_and_date_read")} for r in hand]
    rows = []
    for key in sorted(cross):
        kind, z, src = key.split("|")
        c = cross[key]
        if c["hours"]:
            rows.append({"pools": kind, "line": {"zone": "within 5% of liquidation", "liq": "open to liquidation",
                                                 "under": "underwater"}[z], "prices": src, "pool_hours": c["hours"],
                         "hours_over_1pct_entering": f"{c['over_1pct'] / c['hours']:.3%}",
                         "hours_over_10pct_entering": c["over_10pct"], "sum_of_shares_entering": round(c["sum"], 1)})
    tables[f"S2's lines: how often debt crosses them (pools with over ${BIG_POOL_USD / 1e6:.0f}m of debt)"] = rows
    return _write(settings, "chunk9_exposure", "Chunk 9: exposure shares and near-liquidation debt (D4)", checks,
                  tables)
