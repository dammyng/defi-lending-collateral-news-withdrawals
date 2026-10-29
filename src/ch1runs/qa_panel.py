"""Checks for chunk 9's pool x hour panel (D6), in two reports that never read the shocks and the outcomes
together (the blinding, docs/decisions.md, 25 October 2026).

`ch1runs qa panel` writes reports/qa/chunk9_panel.md (and .json), from D6_state, D6_outcomes and D6_pools with
their raw inputs:

* every market-month built from its current inputs, with one row per pool and hour (state) and per pool, hour
  and group (outcomes);
* the design's spare-cash check: supply minus borrows matches the on-chain cash or virtual balance within 0.01%
  (Aave-family pools: with the treasury's accrued share, less the deficit; Compound v3: with its reserves), in
  pools holding $1m or more;
* the design's index and rate check: the stored indexes and rates read by `eth_call` (R05) equal those of the
  last ReserveDataUpdated log (R02) at or before each hour's block, in sample months (Compound v3 logs carry no
  index: its values come from `eth_call` alone);
* the design's published figures, each within 1%: Aave Core's WETH utilisation reaches 99.85% on 15 February
  2026; Core's available liquidity falls from $9.77bn at 17:00 UTC on 18 April 2026 to $5.75bn at 22:00 on 19
  April, and WETH's from $689m at 17:00 to $1.5m by 19:00 (Glassnode). Glassnode measures the aToken's
  balance of the underlying, and labels each hour by its start with the value at its end (WETH's $689m is
  R05's at 18:00); its total covers ten reserves, inferred: the article names seven (WETH, USDT, USDC, wstETH,
  WBTC, AAVE, DAI) and says the rest moved less than 10%, and these with LINK, rETH and cbETH, the market's
  first reserves, match both totals;
* the wallets' balances add up to the pool's supply and the groups partition them; utilisation within [0, 1.05];
* the outcomes are shares: within [0, 1] where capped, growing with the horizon, the uncapped at least the
  capped; empty exactly where the window runs past the data's last hour or nothing was held; the outcomes'
  balances are the state's;
* A5's outflows with the withdrawals that failed for want of cash (29 October 2026): within [the 24-hour outflow,
  1], the strict one between the two, empty exactly where the 24-hour outflow is;
* the outflow kept out (26 October 2026, (b)): within [0, the 24-hour outflow], empty exactly where its 48-hour
  window runs past the data or nothing was held; what the build found put back within 24 hours, pool by pool,
  equals a recomputation from D1 apart from the build in sample months; a table of how much of the 24-hour
  outflow it leaves, by lending pool and group;
* same-transaction round trips (26 October 2026): what D6_state nets out of each pool's withdrawals equals what
  D1 says the same wallets deposited back in the same transactions, recomputed apart from the build in sample
  months; no flow below zero; a table of what was netted, by pool;
* the 5-minute timing outcome: twelve shares per row, never rising from bar 0 to bar 11, the last at least the
  24-hour outflow, within [0, 1], and empty exactly where the 24-hour outflow is;
* D6_bot_links (0.12.0) built from all of R12's months and the config as they are now; tables of the named bots'
  funders and of the share of the pure balance the group `pure_no_bots` leaves out, pool by pool;
* D6_pools: each pool's class under the design's frozen rules, against the design's sample table.

`ch1runs qa shocks` writes reports/qa/chunk9_shocks.md (and .json), from D6_shocks with D4, D5 and D6_pools:

* every market-month built from its current inputs, one row per pool and hour;
* S1 recomputed apart from the build (each pool-hour from the day's D4 shares and the hour's D5 returns, the 5%
  rule included) for the largest and a random sample of hours: equal to 1e-9;
* the shocks are in range: S1 and the favourable move not negative and not both positive, the S2 columns shares
  in per cent, S2 missing exactly where S1 is, the fill versions equal to the rest where nothing is unpriced,
  the 5-minute bar present only in adverse hours whose bars account for half the move;
* tables, not checks: the pools that miss S1 most after listing, and the agreement of market and oracle S1.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs import panel as P
from ch1runs import shocks as K
from ch1runs.qa import _write
from ch1runs.util import iso, iter_months, midnight_utc, month_key, month_start, to_unix, unix_seconds

ETHERSCAN = "https://etherscan.io/address/"
LISTED_BOTS = 30

SPARE_TOLERANCE = 1e-4
SPARE_MIN_USD = 1e6
BALANCE_TOLERANCE = 1e-6
PUBLISHED_TOLERANCE = 0.01
GLASSNODE = ("WETH", "USDT", "USDC", "wstETH", "WBTC", "AAVE", "DAI", "LINK", "rETH", "cbETH")
INDEX_SAMPLE = ("2024-08", "2025-04", "2025-10", "2026-04")
S1_SAMPLE_TOP, S1_SAMPLE_RANDOM = 20, 20
S1_TOLERANCE = 1e-9
_RAY = 10**27


def _utc(*a) -> int:
    return to_unix(dt.datetime(*a, tzinfo=dt.UTC))


def _f(col) -> np.ndarray:
    return P._num(col)


def _join(keys_a: np.ndarray, hours_a: np.ndarray, keys_b: np.ndarray, hours_b: np.ndarray
          ) -> tuple[np.ndarray, np.ndarray]:
    """For each (key, hour) of a, the row of b with the same, and whether there is one."""
    names = {k: i for i, k in enumerate(sorted(set(keys_a.tolist()) | set(keys_b.tolist())))}
    ka = np.array([names[k] for k in keys_a.tolist()], dtype=np.int64) * 2**34 + np.asarray(hours_a, dtype=np.int64)
    kb = np.array([names[k] for k in keys_b.tolist()], dtype=np.int64) * 2**34 + np.asarray(hours_b, dtype=np.int64)
    if not len(kb):
        return np.zeros(len(ka), dtype=np.int64), np.zeros(len(ka), dtype=bool)
    order = np.argsort(kb, kind="stable")
    pos = np.minimum(np.searchsorted(kb[order], ka), len(kb) - 1)
    return order[pos], kb[order][pos] == ka


def _ok(x) -> bool:
    return x is not None and x == x


def _comets(settings, store) -> dict[str, dict]:
    if not settings.comets:
        return {}
    from ch1runs.comet import MARKETS_FILE, CometRegistry

    if not store.file(*MARKETS_FILE).is_file():
        return {}
    reg = CometRegistry.from_store(store)
    return {m: reg.market(m) for m in settings.comets if reg.market(m) is not None}


def _months(settings, store, market: str) -> list[str]:
    from ch1runs.positions import market_months

    have = set(market_months(settings, store, market))
    return [m for m in iter_months(settings.state_start, settings.extraction_end) if m in have]


# ---------------------------------------------------------------------------- the state's checks

def _spare_gaps(store, market: str, month: str, st: pa.Table, comet: dict | None
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per state row: the cash D6 counts less what the accounts say it should be (tokens), the cash D6 counts less
    the protocol's own (R05's virtual balance or the aToken's balance; R07's base balance), and the supply in
    dollars. Aave-family accounts at the indexes of the reserve's last update, when the cash last moved: supply and
    the treasury's accrued share at the liquidity index, less variable debt at the borrow index, stable debt and
    the deficit; Compound v3: total supply less total borrow plus reserves."""
    res = np.asarray(st.column("reserve").to_pylist(), dtype=object)
    hrs = unix_seconds(st.column("hour_utc"))
    spare = _f(st.column("spare_cash"))
    want, cash = np.full(len(res), np.nan), np.full(len(res), np.nan)
    if comet is None:
        r = store.read(store.partition(P.R05, market=market, month=month), columns=[
            "snapshot_utc", "reserve", "decimals", "scaled_a_token_supply", "accrued_to_treasury", "liquidity_index",
            "scaled_variable_debt_supply", "variable_borrow_index", "stable_debt_supply", "deficit",
            "virtual_accounting_enabled", "virtual_underlying_balance", "underlying_balance_of_a_token"])
        rr = np.asarray([x.lower() for x in r.column("reserve").to_pylist()], dtype=object)
        dec = 10.0 ** _f(r.column("decimals"))
        z = {c: np.nan_to_num(_f(r.column(c))) for c in ("scaled_a_token_supply", "accrued_to_treasury",
                                                         "liquidity_index", "scaled_variable_debt_supply",
                                                         "variable_borrow_index", "stable_debt_supply", "deficit")}
        acct = ((z["scaled_a_token_supply"] + z["accrued_to_treasury"]) * z["liquidity_index"] / _RAY
                - z["scaled_variable_debt_supply"] * z["variable_borrow_index"] / _RAY - z["stable_debt_supply"]
                - z["deficit"]) / dec
        vb = _f(r.column("virtual_underlying_balance"))
        virt = (_f(r.column("virtual_accounting_enabled")) > 0) & np.isfinite(vb)
        held = np.where(virt, vb, _f(r.column("underlying_balance_of_a_token"))) / dec
    else:
        from ch1runs.comet import R07

        r = store.read(store.partition(R07, month=month), columns=["snapshot_utc", "market", "total_supply",
                                                                   "total_borrow", "reserves", "base_balance"])
        r = r.filter(pc.equal(r.column("market"), market))
        dec = 10.0 ** int(comet["base_decimals"])
        acct = (_f(r.column("total_supply")) - _f(r.column("total_borrow")) + _f(r.column("reserves"))) / dec
        held = _f(r.column("base_balance")) / dec
        rr = np.full(r.num_rows, comet["base_token"].lower(), dtype=object)
    j, ok = _join(res, hrs, rr, unix_seconds(r.column("snapshot_utc")))
    want[ok], cash[ok] = acct[j[ok]], held[j[ok]]
    return spare - want, spare - cash, _f(st.column("supply")) * _f(st.column("price_usd"))


def _index_mismatches(store, market: str, month: str) -> tuple[int, int, int, int, list[str]]:
    """(reserve-hours compared, mismatches, without a log before them, moved on without a log, examples): R05's
    stored indexes and rates against the last ReserveDataUpdated log at or before each hour's block. Where the
    rates agree and the stored indexes are ahead of the log's, the reserve's state was brought forward by a call
    that emits no ReserveDataUpdated: counted apart, not as a mismatch."""
    from ch1runs.decode import R02

    prev = month_key(to_unix(month_start(month)) - 1)
    cols = ["reserve", "block_number", "log_index", "liquidity_index", "variable_borrow_index", "liquidity_rate",
            "variable_borrow_rate"]
    logs = []
    for m in (prev, month):
        p = store.partition(R02, market=market, month=m)
        if p.is_file():
            t = store.read(p, columns=["event", *cols])
            logs.append(t.filter(pc.equal(t.column("event"), "ReserveDataUpdated")).select(cols))
    if not logs:
        return 0, 0, 0, 0, []
    ev = pa.concat_tables(logs)
    r5 = store.read(store.partition(P.R05, market=market, month=month),
                    columns=["snapshot_utc", "block_number", "reserve", "liquidity_index", "variable_borrow_index",
                             "current_liquidity_rate", "current_variable_borrow_rate"])
    er = np.asarray([x.lower() for x in ev.column("reserve").to_pylist()], dtype=object)
    eb = ev.column("block_number").to_numpy(zero_copy_only=False).astype(np.int64)
    el = ev.column("log_index").to_numpy(zero_copy_only=False).astype(np.int64)
    evals = [np.asarray(ev.column(c).to_pylist(), dtype=object) for c in cols[3:]]
    rr = np.asarray([x.lower() for x in r5.column("reserve").to_pylist()], dtype=object)
    rb = r5.column("block_number").to_numpy(zero_copy_only=False).astype(np.int64)
    rvals = [np.asarray(r5.column(c).to_pylist(), dtype=object) for c in ("liquidity_index", "variable_borrow_index",
                                                                          "current_liquidity_rate",
                                                                          "current_variable_borrow_rate")]
    rh = unix_seconds(r5.column("snapshot_utc"))
    compared = bad = orphan = ahead = 0
    examples: list[str] = []
    for reserve in np.unique(rr):
        e = np.flatnonzero(er == reserve)
        order = e[np.lexsort((el[e], eb[e]))]
        blocks = eb[order]
        rows = np.flatnonzero(rr == reserve)
        at = np.searchsorted(blocks, rb[rows], side="right") - 1
        for i, k in zip(rows.tolist(), at.tolist(), strict=True):
            if k < 0:
                orphan += 1
                continue
            j = order[k]
            compared += 1
            same = [str(rv[i]) == str(evv[j]) for rv, evv in zip(rvals, evals, strict=True)]
            if all(same):
                continue
            if same[2] and same[3] and all(int(rvals[n][i] or 0) >= int(evals[n][j] or 0) for n in (0, 1)):
                ahead += 1
                continue
            bad += 1
            if len(examples) < 3:
                examples.append(f"{market} {reserve[:10]} {iso(int(rh[i]))}")
    return compared, bad, orphan, ahead, examples


def _published(settings, store) -> tuple[list[dict], bool | None]:
    """The design's published figures: rows of (figure, published, ours, difference), and whether all are within
    1% (None when the data window does not reach them)."""
    rows: list[dict] = []
    if "aave_core" not in settings.markets or to_unix(midnight_utc(settings.state_start)) > _utc(2026, 2, 15) \
            or to_unix(midnight_utc(settings.extraction_end)) < _utc(2026, 4, 19):
        return rows, None
    feb = store.partition(P.D6_STATE, market="aave_core", month="2026-02")
    apr = store.partition(P.R05, market="aave_core", month="2026-04")
    if not (feb.is_file() and apr.is_file()):
        return rows, False
    t = store.read(feb, columns=["symbol", "hour_utc", "utilisation"])
    h = unix_seconds(t.column("hour_utc"))
    sym = np.asarray(t.column("symbol").to_pylist(), dtype=object)
    u = _f(t.column("utilisation"))
    sel = (sym == "WETH") & (h >= _utc(2026, 2, 15)) & (h < _utc(2026, 2, 16))
    peak = float(np.nanmax(u[sel])) if sel.any() else float("nan")
    rows.append({"figure": "Aave Core WETH utilisation, highest hour of 15 Feb 2026", "published": "99.85%",
                 "ours": f"{peak:.4%}", "difference": f"{peak / 0.9985 - 1:+.2%}", "tolerance": "1%",
                 "pass": abs(peak / 0.9985 - 1) <= PUBLISHED_TOLERANCE})
    r = store.read(apr, columns=["snapshot_utc", "symbol", "underlying_balance_of_a_token", "decimals", "price",
                                 "base_currency_unit"])
    rh = unix_seconds(r.column("snapshot_utc"))
    rs = np.asarray(r.column("symbol").to_pylist(), dtype=object)
    usd = (_f(r.column("underlying_balance_of_a_token")) / 10.0 ** _f(r.column("decimals"))
           * _f(r.column("price")) / _f(r.column("base_currency_unit")))

    def cash(when: int, symbols) -> float:
        s = (rh == when) & np.isin(rs, list(symbols))
        return float(np.nansum(usd[s]))

    for label, when, symbols, published, tol in (
            ("Core available liquidity (ten reserves), 17:00 UTC 18 Apr 2026", _utc(2026, 4, 18, 18), GLASSNODE,
             9.77e9, PUBLISHED_TOLERANCE),
            ("Core available liquidity (ten reserves), 22:00 UTC 19 Apr 2026", _utc(2026, 4, 19, 23), GLASSNODE,
             5.75e9, PUBLISHED_TOLERANCE),
            ("WETH available liquidity, 17:00 UTC 18 Apr 2026", _utc(2026, 4, 18, 18), ("WETH",), 689e6,
             PUBLISHED_TOLERANCE),
            ("WETH available liquidity, 19:00 UTC 18 Apr 2026", _utc(2026, 4, 18, 20), ("WETH",), 1.5e6,
             0.05 / 1.5)):
        ours = cash(when, symbols)
        rows.append({"figure": label, "published": f"${published / 1e9:.2f}bn" if published > 1e9
                     else f"${published / 1e6:.1f}m", "ours": f"${ours / 1e9:.3f}bn" if published > 1e9
                     else f"${ours / 1e6:.2f}m", "difference": f"{ours / published - 1:+.2%}",
                     "tolerance": f"{tol:.1%}" if tol != PUBLISHED_TOLERANCE else "1%",
                     "pass": abs(ours / published - 1) <= tol + 1e-12})
    return rows, all(r["pass"] for r in rows)


def _round_trips_from_d1(store, market: str, month: str, comet: dict | None) -> dict[str, float]:
    """Tokens withdrawn and deposited back by the same wallet in the same pool and transaction, by reserve, over
    the month: D1's supply rows, counted apart from the panel's code."""
    from ch1runs.ledger import D1

    p = store.partition(D1, market=market, month=month)
    if not p.is_file():
        return {}
    if comet is not None:
        dec = {comet["base_token"].lower(): int(comet["base_decimals"])}
    else:
        dec = {r["reserve"].lower(): int(r["decimals"]) for r in store.read(store.file("registry", "reserves.parquet"),
                                                                       columns=["market", "reserve", "decimals"])
               .to_pylist() if r["market"] == market}
    scale = P.COMET_SCALE if comet is not None else P.RAY
    t = store.read(p, columns=["transaction_hash", "reserve", "token_type", "owner", "channel", "scaled_change",
                               "index"])
    t = t.filter(pc.and_(pc.is_in(t["token_type"], pa.array(["atoken", "base"])),
                         pc.is_in(t["channel"], pa.array(["withdrawal", "deposit"]))))
    drawn: dict[tuple, float] = defaultdict(float)
    put: dict[tuple, float] = defaultdict(float)
    for h, r, o, ch, sc, ix in zip(*(t.column(c).to_pylist() for c in ("transaction_hash", "reserve", "owner",
                                                                      "channel", "scaled_change", "index")),
                                   strict=True):
        r = r.lower()
        a = abs(float(sc)) * (float(ix) / scale if ix is not None else 1.0) / 10 ** dec.get(r, 18)
        (drawn if ch == "withdrawal" else put)[(r, o, h)] += a
    out: dict[str, float] = defaultdict(float)
    for k, w in drawn.items():
        if k in put:
            out[k[0]] += min(w, put[k])
    return out



def _put_back_from_d1(store, market: str, month: str, comet: dict | None, frame, reserves: set[str]
                      ) -> dict[str, list[float]]:
    """By reserve: the tokens withdrawn in the month's hours, net of same-transaction round trips, and what of them
    the same wallet put back into the same pool after them, in their hour or the 24 after (each deposit to the
    wallet's earliest withdrawals still open, first in first out, once): D1's supply rows of the three months before
    to the month after, transaction by transaction, counted apart from the panel's code."""
    from collections import deque

    from ch1runs.ledger import D1

    if comet is not None:
        dec = {comet["base_token"].lower(): int(comet["base_decimals"])}
    else:
        dec = {r["reserve"].lower(): int(r["decimals"]) for r in store.read(store.file("registry", "reserves.parquet"),
                                                                       columns=["market", "reserve", "decimals"])
               .to_pylist() if r["market"] == market}
    scale = P.COMET_SCALE if comet is not None else P.RAY
    txs: dict[tuple, list] = {}           # (owner, reserve, transaction): [block, first log, hour, out, in]
    for m in [*P._months_back(month, 3), frame.next_month]:
        p = store.partition(D1, market=market, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["block_number", "log_index", "hour_utc", "transaction_hash", "reserve",
                                   "token_type", "owner", "channel", "scaled_change", "index"])
        t = t.filter(pc.and_(pc.is_in(t["token_type"], pa.array(["atoken", "base"])),
                             pc.is_in(t["channel"], pa.array(["withdrawal", "deposit"]))))
        hours = (unix_seconds(t.column("hour_utc")) // P.HOUR).tolist()
        for b, li, h, tx, r, o, ch, sc, ix in zip(*(t.column(c).to_pylist() for c in (
                "block_number", "log_index")), hours, *(t.column(c).to_pylist() for c in (
                "transaction_hash", "reserve", "owner", "channel", "scaled_change", "index")), strict=True):
            r = r.lower()
            if r not in reserves:
                continue
            a = abs(float(sc)) * (float(ix) / scale if ix is not None else 1.0) / 10 ** dec.get(r, 18)
            e = txs.setdefault((o, r, tx), [b, li, h, 0.0, 0.0])
            if (b, li) < (e[0], e[1]):
                e[0], e[1] = b, li
            e[3 if ch == "withdrawal" else 4] += a
    lists: dict[tuple, list] = defaultdict(list)
    for (o, r, _tx), (b, li, h, w, d) in txs.items():
        lists[(o, r)].append((b, li, h, max(w - d, 0.0), max(d - w, 0.0)))
    lo = frame.T0 // P.HOUR
    hi = lo + frame.H
    out: dict[str, list[float]] = {r: [0.0, 0.0] for r in reserves}
    for (_o, r), evs in lists.items():
        evs.sort()
        open_: deque = deque()
        drawn: list[list[float]] = []         # [hour, amount, left] of each withdrawal
        for _b, _li, h, w, d in evs:
            if w > 0:
                drawn.append([h, w, w])
                open_.append(drawn[-1])
            while d > 0 and open_:
                x = open_[0]
                if h - x[0] > P.PUT_BACK_HOURS:
                    open_.popleft()
                    continue
                take = min(d, x[2])
                x[2] -= take
                d -= take
                if x[2] <= 1e-12 * x[1]:
                    x[2] = 0.0
                    open_.popleft()
        for h, w, left in drawn:
            if lo <= h < hi:
                out[r][0] += w
                out[r][1] += w - left
    return out

def qa_panel(settings, store, hour_index) -> bool:
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    netted: dict[tuple[str, str], Counter] = defaultdict(Counter)
    rt_rows: list[dict] = []
    comets = _comets(settings, store)
    pools_by_market = K.pools_of(settings, store)
    missing, stale, bad_rows = [], [], []
    spare = {"rows": 0, "big": 0, "unmatched": 0, "own_differs": 0}
    spare_bad: list[dict] = []
    spare_steady: list[dict] = []
    sums = {"rows": 0, "bad_all": 0, "worst_all": 0.0, "bad_groups": 0, "worst_groups": 0.0, "subset": 0,
            "util": 0, "unknown_hours": 0}
    oc = Counter()
    index_rows = []
    linked = defaultdict(Counter)        # (market, pool): dollar-hours of the pure and of the bots' wallets among them
    kept_by: dict[tuple, Counter] = defaultdict(Counter)   # (market, reserve, group): the outflow and what it keeps
    pb_rows: list[dict] = []
    symbols = {(m, r): sym for m, d in pools_by_market.items() for r, sym in d.items()}
    for market in list(settings.markets) + list(settings.comets):
        pools = pools_by_market.get(market)
        if pools is None:
            continue
        comet = comets.get(market)
        months = _months(settings, store, market)
        for month in months:
            frame = P.Frame(settings, hour_index, month)
            if not frame.H:
                continue
            paths = P.month_inputs(settings, store, market, month, comet)
            a5 = P.a5_inputs(store, month, frame.next_month) if comet is None else []     # R14, for A5
            digest, o_digest = P.digests(store, paths, market, month, pools, a5)
            ps = store.partition(P.D6_STATE, market=market, month=month)
            po = store.partition(P.D6_OUTCOMES, market=market, month=month)
            if not (ps.is_file() and po.is_file()):
                missing.append(f"{market} {month}")
                continue
            if not (store.is_complete(ps, {"digest": digest}) and store.is_complete(po, {"digest": o_digest})):
                stale.append(f"{market} {month}")
            st = store.read(ps)
            out = store.read(po)
            here = P.present(store, market, frame, pools, comet is not None)
            want = len(here) * frame.H
            keys = set(zip(st.column("reserve").to_pylist(), unix_seconds(st.column("hour_utc")).tolist(),
                           strict=True))
            if st.num_rows != want or len(keys) != want or out.num_rows != want * len(P.GROUPS) \
                    or set(st.column("reserve").to_pylist()) != set(here):
                bad_rows.append(f"{market} {month} ({st.num_rows} state rows, {out.num_rows} outcome rows, "
                                f"{want} pool-hours)")
            # the design's spare-cash check, pool by pool
            gap, own, supply_usd = _spare_gaps(store, market, month, st, comet)
            supply = _f(st.column("supply"))
            res = np.asarray(st.column("reserve").to_pylist(), dtype=object)
            sym_ = np.asarray(st.column("symbol").to_pylist(), dtype=object)
            hrs_ = unix_seconds(st.column("hour_utc"))
            spare["rows"] += st.num_rows
            spare["own_differs"] += int((np.abs(np.nan_to_num(own, nan=np.inf)) > 1e-9 * np.maximum(supply, 1)).sum())
            for r_ in np.unique(res):
                sel = (res == r_) & (supply_usd >= SPARE_MIN_USD)
                if not sel.any():
                    continue
                spare["big"] += int(sel.sum())
                spare["unmatched"] += int(np.isnan(gap[sel]).sum())
                with np.errstate(divide="ignore", invalid="ignore"):
                    rel = np.abs(gap[sel]) / supply[sel]
                off = np.nan_to_num(rel) > SPARE_TOLERANCE
                if not off.any():
                    continue
                g = gap[sel]
                steady = (np.nanmax(g) - np.nanmin(g)) <= SPARE_TOLERANCE * np.nanmax(supply[sel])
                above = bool(np.nanmin(np.where(off, g, np.inf)) > 0)
                i = int(np.nanargmax(rel))
                row = {"market": market, "pool": str(sym_[sel][i]), "month": month, "hours_beyond": int(off.sum()),
                       "largest": f"{rel[i]:.2e}", "at": iso(int(hrs_[sel][i])),
                       "cash_beyond_the_accounts": round(float(np.nanmedian(g)), 2),
                       "cash": "above the accounts" if above else "below the accounts",
                       "steady": "yes" if steady else "no"}
                (spare_steady if (steady or above) else spare_bad).append(row)
            # balances
            supply, all_bal = _f(st.column("supply")), _f(st.column("all_balance"))
            parts = sum(_f(st.column(f"{c}_balance")) for c in ("pure", "levered", "sky", "treasury"))
            pure = _f(st.column("pure_balance"))
            unknown = _f(st.column("unknown_status_wallets")) > 0
            has = supply > 0
            with np.errstate(divide="ignore", invalid="ignore"):
                d_all = np.abs(all_bal - supply) / supply
                d_grp = np.abs(parts - all_bal) / all_bal
            sums["rows"] += int(has.sum())
            sums["bad_all"] += int((has & (d_all > BALANCE_TOLERANCE)).sum())
            sums["worst_all"] = max(sums["worst_all"], float(np.nanmax(np.where(has, d_all, 0.0))) if has.any()
                                    else 0.0)
            known = has & ~unknown & (all_bal > 0)
            sums["bad_groups"] += int((known & (d_grp > BALANCE_TOLERANCE)).sum())
            sums["worst_groups"] = max(sums["worst_groups"], float(np.nanmax(np.where(known, d_grp, 0.0)))
                                       if known.any() else 0.0)
            sums["unknown_hours"] += int((has & unknown).sum())
            for c in ("pure_strict_balance", "pure_direct_balance", "pure_no_bots_balance"):
                sums["subset"] += int((_f(st.column(c)) > pure * (1 + 1e-9) + 1e-9).sum())
            price_ = _f(st.column("price_usd"))
            gone = np.nan_to_num((pure - _f(st.column("pure_no_bots_balance"))) * price_)
            for r_ in np.unique(res):
                sel = res == r_
                c_ = linked[(market, str(sym_[sel][0]))]
                c_["pure"] += float(np.nansum(pure[sel] * price_[sel]))
                c_["linked"] += float(gone[sel].sum())
                c_["hours"] += int(sel.sum())
                c_["hours_with"] += int((gone[sel] > 0).sum())
            u = _f(st.column("utilisation"))
            top = np.inf if comet is not None else 1.05     # Compound v3 can lend its reserves: above one is real
            sums["util"] += int((has & ((u < -1e-12) | (u > top))).sum())
            # outcomes
            group = np.asarray(out.column("group").to_pylist(), dtype=object)
            oh = unix_seconds(out.column("hour_utc"))
            ores = np.asarray(out.column("reserve").to_pylist(), dtype=object)
            bal = _f(out.column("balance"))
            flows = {h: _f(out.column(f"outflow_{h}h")) if f"outflow_{h}h" in out.column_names
                     else np.full(out.num_rows, np.nan) for h in P.HORIZONS}     # a horizon missing: rebuild
            for h, v in flows.items():
                oc["out_of_range"] += int(((v < -1e-12) | (v > 1 + 1e-9)).sum())
                late = oh + (h + 1) * P.HOUR > frame.last
                held = bal > 0
                oc["empty_wrongly"] += int((~late & held & np.isnan(v)).sum())
                oc["filled_wrongly"] += int((late & ~np.isnan(v)).sum())
            for a, b in zip(P.HORIZONS, P.HORIZONS[1:], strict=False):
                oc["not_growing"] += int((flows[b] < flows[a] - 1e-12).sum())
            unc = _f(out.column("outflow_24h_uncapped"))
            oc["uncapped_below"] += int((unc < flows[24] - 1e-12).sum())
            # A5's outflows with the withdrawals that failed for want of cash (29 October 2026)
            if "outflow_24h_with_failed" in out.column_names:
                wf, ws = _f(out.column("outflow_24h_with_failed")), _f(out.column("outflow_24h_with_failed_strict"))
                oc["a5_above"] += int((wf > flows[24] + 1e-12).sum())
                oc["a5_above_strict"] += int((ws > flows[24] + 1e-12).sum())
                oc["a5_out_of_range"] += int(((wf < flows[24] - 1e-12) | (wf > 1 + 1e-9) | (ws < flows[24] - 1e-12)
                                              | (ws > wf + 1e-12)).sum())
                oc["a5_null_mismatch"] += int((np.isnan(wf) != np.isnan(flows[24])).sum()
                                              + (np.isnan(ws) != np.isnan(flows[24])).sum())
            else:
                oc["a5_missing"] += out.num_rows
            # the outflow kept out (26 October 2026, (b))
            ko = _f(out.column("outflow_24h_kept_out")) if "outflow_24h_kept_out" in out.column_names \
                else np.full(out.num_rows, np.nan)
            late48 = oh + (24 + P.PUT_BACK_HOURS + 1) * P.HOUR > frame.last
            oc["kept_rows"] += int((~np.isnan(ko)).sum())
            oc["kept_out_of_range"] += int(((ko < -1e-12) | (ko > flows[24] + 1e-9)).sum())
            oc["kept_empty_wrongly"] += int((~late48 & (bal > 0) & np.isnan(ko)).sum())
            oc["kept_filled_wrongly"] += int((late48 & ~np.isnan(ko)).sum())
            gk = group
            for r_ in np.unique(ores):
                for g_ in P.GROUPS:
                    sel = (ores == r_) & (gk == g_) & ~np.isnan(ko) & ~np.isnan(flows[24]) & (bal > 0)
                    if sel.any():
                        c_ = kept_by[(market, str(r_).lower(), g_)]
                        c_["outflow"] += float(flows[24][sel].sum())
                        c_["kept"] += float(ko[sel].sum())
                        c_["hours"] += int(sel.sum())
            if month in {months[0], months[-1], *INDEX_SAMPLE}:
                built = {k.lower(): v for k, v in ((store.manifest(po).get("params") or {}).get("put_back")
                                                   or {}).items()}
                want = _put_back_from_d1(store, market, month, comet, frame, set(built) | set(pools))
                for r_ in sorted(set(built) | set(want)):
                    ours = built.get(r_, [0.0, 0.0])
                    theirs = want.get(r_, [0.0, 0.0])
                    agree = all(abs(a - b) <= 1e-9 * max(1.0, abs(b)) for a, b in zip(ours, theirs, strict=True))
                    pb_rows.append({"market": market, "pool": symbols.get((market, r_), r_), "month": month,
                                    "withdrawn_in_D6": round(ours[0], 6), "withdrawn_from_D1": round(theirs[0], 6),
                                    "put_back_in_D6": round(ours[1], 6), "put_back_from_D1": round(theirs[1], 6),
                                    "agrees": "yes" if agree else "no"})
            ex = _f(out.column("exit_share_24h"))
            oc["exit_out_of_range"] += int(((ex < -1e-12) | (ex > 1 + 1e-12)).sum())
            oc["rows"] += out.num_rows
            # the outcomes' balances are the state's
            state_bal = {g_: _f(st.column(f"{g_}_balance")) for g_ in P.GROUPS}
            idx, found = _join(ores, oh, np.asarray(st.column("reserve").to_pylist(), dtype=object),
                               unix_seconds(st.column("hour_utc")))
            oc["balance_differs"] += int((~found).sum())
            for g_ in P.GROUPS:
                m = (group == g_) & found
                want_b = state_bal[g_][idx[m]]
                oc["balance_differs"] += int((~np.isclose(bal[m], want_b, rtol=1e-12, atol=1e-12)
                                              & ~(np.isnan(bal[m]) & np.isnan(want_b))).sum())
            # same-transaction round trips (26 October 2026)
            wd_st, rt_st = _f(st.column("withdrawn")), _f(st.column("withdrawn_round_trips"))
            oc["negative_flows"] += int(((wd_st < -1e-12) | (rt_st < -1e-12)
                                         | (_f(st.column("deposited")) < -1e-12)).sum())
            for r_ in np.unique(res):
                c_ = netted[(market, str(sym_[res == r_][0]))]
                c_["withdrawn"] += float(np.nansum(wd_st[res == r_]))
                c_["round_trips"] += float(np.nansum(rt_st[res == r_]))
            if month in {months[0], months[-1], *INDEX_SAMPLE}:
                want = _round_trips_from_d1(store, market, month, comet)
                for r_ in np.unique(res):
                    ours, theirs = float(np.nansum(rt_st[res == r_])), want.get(str(r_).lower(), 0.0)
                    rt_rows.append({"market": market, "pool": str(sym_[res == r_][0]), "month": month,
                                    "netted_in_D6": round(ours, 6), "from_D1": round(theirs, 6),
                                    "agrees": "yes" if abs(ours - theirs) <= 1e-9 * max(1.0, theirs) else "no"})
            # the 5-minute timing outcome
            fb = out.column("outflow_24h_from_bar").combine_chunks()
            filled = ~np.asarray(fb.is_null().to_numpy(zero_copy_only=False), dtype=bool)
            lens = np.asarray(pc.list_value_length(fb).fill_null(0).to_numpy(zero_copy_only=False))
            oc["bar_null_mismatch"] += int((filled != ~np.isnan(flows[24])).sum())
            oc["bar_length"] += int((filled & (lens != P.BARS)).sum())
            if filled.any() and not oc["bar_length"]:
                vals = np.asarray(fb.flatten().to_numpy(zero_copy_only=False), dtype=float).reshape(-1, P.BARS)
                f24 = flows[24][filled]
                oc["bar_rising"] += int((np.diff(vals, axis=1) > 1e-12).sum())
                oc["bar_below"] += int((vals[:, -1] < f24 - 1e-12).sum())
                oc["bar_out_of_range"] += int(((vals < -1e-12) | (vals > 1 + 1e-9)).sum())
                oc["bar_rows"] += int(filled.sum())
                oc["bar_rows_with_more"] += int((vals[:, 0] > f24 + 1e-12).sum())
        # the design's index and rate check, in sample months
        if comet is None:
            sample = sorted({*([months[0], months[-1]] if months else []), *[m for m in INDEX_SAMPLE if m in months]})
            for month in sample:
                n, bad, orphan, ahead, ex = _index_mismatches(store, market, month)
                index_rows.append({"market": market, "month": month, "reserve_hours": n, "mismatches": bad,
                                   "indexes_ahead_of_the_log": ahead, "without_an_earlier_log": orphan,
                                   "examples": "; ".join(ex)})
    checks.append({"check": "every market-month of D6_state and D6_outcomes is built from its current inputs",
                   "pass": not missing and not stale,
                   "detail": (f"missing: {', '.join(missing[:5])}; " if missing else "")
                             + (f"stale: {', '.join(stale[:5])}" if stale else "all current")})
    checks.append({"check": "one row per pool and hour (state) and per pool, hour and group (outcomes)",
                   "pass": not bad_rows, "detail": "; ".join(bad_rows[:5]) or "all"})
    checks.append({"check": f"the design's spare-cash check: supply minus borrows matches the cash or virtual "
                            f"balance within {SPARE_TOLERANCE:.2%} of supply (Aave-family: at the indexes of the "
                            "last update, with the treasury's accrued share, less stable debt and the deficit; "
                            "Compound v3: with its reserves), in pools holding "
                            f"${SPARE_MIN_USD / 1e6:.0f}m or more. Cash above the accounts (tokens sent to the "
                            "pool, which suppliers can withdraw; supply and debt reconcile apart, in D2) and steady "
                            "differences are listed, not failed; cash below the accounts that moves fails",
                   "pass": not spare_bad and spare["unmatched"] == 0 and spare["own_differs"] == 0,
                   "detail": f"{sum(r['hours_beyond'] for r in spare_bad)} pool-hours beyond in "
                             f"{len(spare_bad)} pool-months, of {spare['big']:,}; listed: {len(spare_steady)} "
                             f"pool-months ({', '.join(sorted({r['market'] + ' ' + r['pool'] for r in spare_steady}))}"
                             f"); {spare['unmatched']} without state; {spare['own_differs']} where D6's cash is not "
                             "the protocol's"})
    tables["Spare cash beyond the accounts (pool-months beyond the tolerance)"] = spare_bad + spare_steady
    bad_index = [r for r in index_rows if r["mismatches"]]
    compared = sum(r["reserve_hours"] for r in index_rows)
    checks.append({"check": "the design's index and rate check: R05's stored indexes and rates equal those of the "
                            "last ReserveDataUpdated log before each hour (sample months; Compound v3 has no such "
                            "log)", "pass": compared > 0 and not bad_index,
                   "detail": (f"{sum(r['mismatches'] for r in index_rows)} of "
                              f"{sum(r['reserve_hours'] for r in index_rows):,} reserve-hours differ"
                              + (f": {bad_index[0]['examples']}" if bad_index else "")
                              + f"; {sum(r['indexes_ahead_of_the_log'] for r in index_rows)} with the indexes "
                                "brought forward by a call that emits no log (rates equal)")})
    tables["Indexes and rates against the logs"] = index_rows
    pub, pub_ok = _published(settings, store)
    checks.append({"check": "the design's published figures (Aave Core, February and April 2026), each within 1%",
                   "pass": pub_ok is None or pub_ok,
                   "detail": "; ".join(f"{r['figure']}: {r['ours']} against {r['published']}" for r in pub)
                             or ("outside the data window" if pub_ok is None else "February or April 2026 not built")})
    tables["Published figures"] = pub
    checks.append({"check": f"the wallets' balances add up to the pool's supply (to {BALANCE_TOLERANCE:.0e}), and "
                            "the groups partition the wallets whose status is known",
                   "pass": sums["bad_all"] == 0 and sums["bad_groups"] == 0 and sums["subset"] == 0,
                   "detail": f"{sums['bad_all']} pool-hours off supply (largest {sums['worst_all']:.1e}); "
                             f"{sums['bad_groups']} off the groups' sum (largest {sums['worst_groups']:.1e}); "
                             f"{sums['subset']} with a pure subset above the pure balance; {sums['unknown_hours']} "
                             "pool-hours with wallets of unknown status"})
    checks.append({"check": "utilisation within [0, 1.05] where something is supplied (Compound v3: not below 0; "
                            "it lends its reserves too)", "pass": sums["util"] == 0,
                   "detail": f"{sums['util']} pool-hours outside"})
    checks.append({"check": "the outcomes are shares: capped outflows within [0, 1], growing with the horizon, the "
                            "uncapped at least the capped, exits within [0, 1]",
                   "pass": not (oc["out_of_range"] or oc["not_growing"] or oc["uncapped_below"]
                                or oc["exit_out_of_range"]),
                   "detail": f"{oc['out_of_range']} out of range, {oc['not_growing']} shrinking with the horizon, "
                             f"{oc['uncapped_below']} uncapped below capped, {oc['exit_out_of_range']} exits out of "
                             f"range, of {oc['rows']:,} rows"})
    checks.append({"check": "A5's outflows with the withdrawals that failed for want of cash: within [the 24-hour "
                            "outflow, 1], the strict one between the two, empty exactly where the 24-hour outflow is",
                   "pass": not (oc["a5_out_of_range"] or oc["a5_null_mismatch"] or oc["a5_missing"]),
                   "detail": f"{oc['a5_above']:,} rows above the 24-hour outflow ({oc['a5_above_strict']:,} strict); "
                             f"{oc['a5_out_of_range']} out of range, {oc['a5_null_mismatch']} empty where the outflow "
                             f"is not (or the other way), {oc['a5_missing']:,} rows without the columns (rebuild: "
                             "`ch1runs panel`)"})
    checks.append({"check": "outflows are empty exactly where the window runs past the data's last hour or the "
                            "group held nothing", "pass": not (oc["empty_wrongly"] or oc["filled_wrongly"]),
                   "detail": f"{oc['empty_wrongly']} empty with a full window and a balance, {oc['filled_wrongly']} "
                             "filled past the last hour"})
    checks.append({"check": "the outcomes' balances are the state's group balances", "pass": oc["balance_differs"] == 0,
                   "detail": f"{oc['balance_differs']} rows differ"})
    bad_rt = [r for r in rt_rows if r["agrees"] == "no"]
    checks.append({"check": "withdrawals are net of same-transaction round trips: what D6_state nets out of each pool "
                            "equals the deposits back in the same transactions recomputed from D1 (sample months, to "
                            "1e-9), and no withdrawal, deposit or round trip is below zero",
                   "pass": bool(rt_rows) and not bad_rt and oc["negative_flows"] == 0,
                   "detail": f"{len(bad_rt)} of {len(rt_rows)} pool-months differ; {oc['negative_flows']} pool-hours "
                             f"below zero; {len([c for c in netted.values() if c['round_trips'] > 0])} of "
                             f"{len(netted)} pools with round trips (the table: tokens netted out, by pool)"})
    tables["Same-transaction round trips netted out of withdrawals, by pool (tokens; largest 25)"] = [
        {"market": m, "pool": s, "withdrawn_net": round(c["withdrawn"], 2), "round_trips": round(c["round_trips"], 2),
         "share_of_gross": f"{c['round_trips'] / (c['withdrawn'] + c['round_trips']):.2%}"}
        for (m, s), c in sorted(netted.items(), key=lambda kv: -kv[1]["round_trips"] / max(
            kv[1]["withdrawn"] + kv[1]["round_trips"], 1e-30))[:25] if c["round_trips"] > 0]
    tables["Round trips recomputed from D1 (sample months)"] = [r for r in rt_rows if r["from_D1"] or r["netted_in_D6"]]
    checks.append({"check": "the 5-minute timing outcome: twelve shares per row, never rising from bar 0 to bar 11, "
                            "the last at least the 24-hour outflow, within [0, 1], and empty exactly where the "
                            "24-hour outflow is",
                   "pass": not (oc["bar_null_mismatch"] or oc["bar_length"] or oc["bar_rising"] or oc["bar_below"]
                                or oc["bar_out_of_range"]),
                   "detail": f"{oc['bar_null_mismatch']} empty where the 24-hour outflow is not (or the other way), "
                             f"{oc['bar_length']} not of twelve, {oc['bar_rising']} rising, {oc['bar_below']} below "
                             f"the 24-hour outflow, {oc['bar_out_of_range']} out of range, of {oc['bar_rows']:,} rows; "
                             f"{oc['bar_rows_with_more']:,} rows where withdrawals within hour t add to it"})
    bad_pb = [r for r in pb_rows if r["agrees"] == "no"]
    checks.append({"check": "the outflow kept out (26 October 2026, (b)): within [0, the 24-hour outflow], empty "
                            "exactly where its 48-hour window runs past the data's last hour or the group held "
                            "nothing, and what was put back within 24 hours, by pool, equals a recomputation from D1 "
                            "apart from the build (sample months, to 1e-9)",
                   "pass": oc["kept_rows"] > 0 and not (oc["kept_out_of_range"] or oc["kept_empty_wrongly"]
                                                        or oc["kept_filled_wrongly"]) and bool(pb_rows) and not bad_pb,
                   "detail": f"{oc['kept_out_of_range']} out of range, {oc['kept_empty_wrongly']} empty with a full "
                             f"window and a balance, {oc['kept_filled_wrongly']} filled past the last hour, of "
                             f"{oc['kept_rows']:,} rows filled; {len(bad_pb)} of {len(pb_rows)} pool-months differ "
                             "from D1"})
    kept_rows = []
    for (m, r, g), c in sorted(kept_by.items(), key=lambda kv: (kv[0][2] != "pure", kv[0][0], kv[0][1], kv[0][2])):
        if g in ("pure", "levered") and c["hours"] and c["outflow"] > 0:
            kept_rows.append({"market": m, "pool": symbols.get((m, r), r), "group": g, "hours": c["hours"],
                              "mean_outflow_24h": f"{c['outflow'] / c['hours']:.3%}",
                              "mean_kept_out": f"{c['kept'] / c['hours']:.3%}",
                              "kept_out_of_outflow": f"{c['kept'] / c['outflow']:.1%}"})
    tables["The 24-hour outflow and what it keeps out once what is put back within 24 hours is netted, by pool "
           "(pure and levered; means over the hours both are filled)"] = kept_rows
    tables["What was put back within 24 hours: the build against D1 (sample months; tokens)"] = pb_rows
    _bot_checks(settings, store, checks, tables, linked)
    pools_file = store.file(*P.POOLS_FILE)
    if pools_file.is_file():
        rows = []
        for r in sorted(store.read(pools_file).to_pylist(), key=lambda r: (r["class"], r["market"], r["symbol"])):
            named = r["design_names"] or ""
            rows.append({"market": r["market"], "pool": r["symbol"], "class": r["class"], "design": named,
                         "agrees": "" if not named else ("yes" if named.split(",")[0] == r["class"] else "no"),
                         "measured": f"{iso(int(r['measure_from_utc'].timestamp()))[:10]} to "
                                     f"{iso(int(r['measure_to_utc'].timestamp()))[:10]}",
                         "borrowing_on": f"{r['borrowing_on_share']:.0%}",
                         "mean_supply_usd_m": round(r["mean_supply_usd"] / 1e6, 1)
                         if r["mean_supply_usd"] == r["mean_supply_usd"] else "",
                         "median_u": round(r["median_utilisation"], 3)
                         if r["median_utilisation"] == r["median_utilisation"] else "",
                         "p90_u": round(r["p90_utilisation"], 3) if r["p90_utilisation"] == r["p90_utilisation"]
                         else "",
                         "non_intermediated_suppliers": r["non_intermediated_suppliers_median"]})
        tables["D6_pools: the design's frozen rules against its sample table"] = rows
        checks.append({"check": "D6_pools is built", "pass": True,
                       "detail": ", ".join(f"{k} {v}" for k, v in sorted(Counter(r["class"] for r in rows).items()))})
    else:
        checks.append({"check": "D6_pools is built", "pass": False, "detail": "run `ch1runs panel` for all markets"})
    return _write(settings, "chunk9_panel", "Chunk 9: the pool x hour panel, state and outcomes (D6)", checks, tables)


def _bot_checks(settings, store, checks: list[dict], tables: dict, linked: dict) -> None:
    """D6_bot_links is current, and how much of the pure balance the group `pure_no_bots` leaves out."""
    from ch1runs import bots as BT

    path = store.file(*BT.BOT_LINKS_FILE)
    named = BT.named_bots(settings)
    digest = BT.links_digest(store, named, BT.inputs(store))
    params = store.manifest(path).get("params", {}) if path.is_file() else {}
    checks.append({"check": "D6_bot_links (the wallets linked to the named MEV bots, for the group `pure_no_bots`) "
                            "is built from all of R12's months and config/destinations.yaml as they are now",
                   "pass": store.is_complete(path, {"digest": digest, "rules": BT.RULES}),
                   "detail": (f"{params.get('bots')} bots, {params.get('creators')} creators, {params.get('funders')} "
                              f"funders ({params.get('funders_in_one_month')} in one month only); R12 read: "
                              f"{params.get('r12_months') or 'none'}") if params else "not built: `ch1runs bot-links`"})
    if path.is_file():
        t = store.read(path)
        rows = []
        for b in sorted(named):
            f = t.filter(pc.and_(pc.equal(t["bot"], b), pc.equal(t["link"], "funder")))
            months = Counter(f.column("wallet").to_pylist())
            rows.append({"bot": b, "creator": named[b] or "", "funders": len(months),
                         "funders_in_one_month": sum(1 for v in months.values() if v == 1),
                         "payments": int(pc.sum(f["payments"]).as_py() or 0), "page": f"{ETHERSCAN}{b}"})
        tables["The named MEV bots and the wallets linked to them (D6_bot_links): funders paid a bot in the block "
               "of their withdrawal, or had the withdrawal paid to it"] = rows
    tot = Counter()
    for c in linked.values():
        tot.update(c)
    out = [{"market": mk, "pool": sym, "pure_usd_m": round(c["pure"] / max(c["hours"], 1) / 1e6, 3),
            "left_out": f"{c['linked'] / c['pure']:.2%}" if c["pure"] > 0 else "",
            "hours_with_a_linked_wallet": f"{c['hours_with'] / max(c['hours'], 1):.1%}"}
           for (mk, sym), c in sorted(linked.items(), key=lambda kv: -kv[1]["linked"]) if c["linked"] > 0][:LISTED_BOTS]
    if tot["pure"] > 0:
        out.append({"market": "all", "pool": "all", "pure_usd_m": round(tot["pure"] / max(tot["hours"], 1) / 1e6, 3),
                    "left_out": f"{tot['linked'] / tot['pure']:.2%}",
                    "hours_with_a_linked_wallet": f"{tot['hours_with'] / max(tot['hours'], 1):.1%}"})
    tables["The pure balance that `pure_no_bots` leaves out, by pool (dollar-hours at the hour's price; the 30 "
           "pools where it leaves out most, then all pools)"] = out


# ---------------------------------------------------------------------------- the shocks' checks

def _recompute_s1(store, market: str, month: str, rows: list[tuple[str, int]]) -> dict[tuple[str, int], float]:
    """S1 for the given (pool, hour)s straight from D4's shares and D5's returns (NaN where the 5% rule leaves it
    missing): 100 x max(0, -sum over priced collateral of share x (r_k - r_pool))."""
    from ch1runs.exposure import D4, UNBACKED
    from ch1runs.returns import D5

    days = {t - t % P.DAY for _r, t in rows}
    shares: dict[tuple[str, int], dict[str, float]] = defaultdict(dict)
    have_days: set[int] = set()
    for m in sorted({month_key(d) for d in days}):
        p = store.partition(D4, market=market, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["reserve", "collateral", "snapshot_utc", "share"])
        for r, k, d, s in zip(t.column("reserve").to_pylist(), t.column("collateral").to_pylist(),
                              unix_seconds(t.column("snapshot_utc")).tolist(), t.column("share").to_pylist(),
                              strict=True):
            have_days.add(int(d))
            if int(d) in days and k != UNBACKED:
                shares[(r, int(d))][k] = s
    want = {t for _r, t in rows}
    ret: dict[tuple[str, int], float] = {}
    t = store.read(store.partition(D5, month=month), columns=["asset", "hour_utc", "log_return"])
    hrs = unix_seconds(t.column("hour_utc"))
    keep = np.isin(hrs, list(want))
    for a, h, x in zip(np.asarray(t.column("asset").to_pylist(), dtype=object)[keep].tolist(), hrs[keep].tolist(),
                       t.column("log_return").to_numpy(zero_copy_only=False).astype(float)[keep].tolist(),
                       strict=True):
        ret[(a, int(h))] = x
    out = {}
    for r, h in rows:
        d = h - h % P.DAY
        own = ret.get((r, h))
        s = shares.get((r, d))
        if s is None:
            s = {} if d in have_days else None
        if s is None or not _ok(own):
            out[(r, h)] = float("nan")
            continue
        unpriced = sum(w for k, w in s.items() if not _ok(ret.get((k, h))))
        if unpriced > K.UNPRICED_LIMIT:
            out[(r, h)] = float("nan")
            continue
        x = sum(w * (ret[(k, h)] - own) for k, w in s.items() if _ok(ret.get((k, h))))
        out[(r, h)] = 100 * max(0.0, -x)
    return out


def qa_shocks(settings, store, hour_index) -> bool:
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    pools_by_market = K.pools_of(settings, store)
    listed: dict[tuple[str, str], int] = {}
    sym: dict[tuple[str, str], str] = {}
    pools_file = store.file(*P.POOLS_FILE)
    if pools_file.is_file():
        for r in store.read(pools_file).to_pylist():
            listed[(r["market"], r["reserve"])] = int(r["listed_utc"].timestamp()) if r["listed_utc"] else 0
            sym[(r["market"], r["reserve"])] = r["symbol"]
    missing, stale, bad_rows = [], [], []
    c = Counter()
    worst_s1, worst_at = 0.0, ""
    miss: dict[tuple[str, str], Counter] = defaultdict(Counter)
    agree: dict[str, Counter] = defaultdict(Counter)
    rng = np.random.default_rng(20261025)
    for market in list(settings.markets) + list(settings.comets):
        pools = pools_by_market.get(market)
        if pools is None:
            continue
        for month in _months(settings, store, market):
            frame = P.Frame(settings, hour_index, month)
            if not frame.H:
                continue
            p = store.partition(K.D6_SHOCKS, market=market, month=month)
            if not p.is_file():
                missing.append(f"{market} {month}")
                continue
            if not store.is_complete(p, {"digest": K.month_digest(store, market, month, pools)}):
                stale.append(f"{market} {month}")
            t = store.read(p)
            here = P.present(store, market, frame, pools, market not in settings.markets)
            want = len(here) * frame.H
            res = np.asarray(t.column("reserve").to_pylist(), dtype=object)
            hrs = unix_seconds(t.column("hour_utc"))
            if t.num_rows != want or len(set(zip(res.tolist(), hrs.tolist(), strict=True))) != want \
                    or set(res.tolist()) != set(here):
                bad_rows.append(f"{market} {month} ({t.num_rows} rows, {want} pool-hours)")
            v = {f.name: _f(t.column(f.name)) for f in K.SCHEMA if f.name not in ("market", "reserve", "hour_utc")}
            s1, fav = v["s1"], v["favourable"]
            c["rows"] += t.num_rows
            c["negative"] += int(((s1 < 0) | (fav < 0) | (v["s1_fill"] < 0)).sum())
            c["both"] += int(((s1 > 0) & (fav > 0)).sum())
            for col in ("s2", "s2_liq", "s2_underwater", "s2_oracle", "s2_fill", "zone_share", "liq_share"):
                x = v[col]
                c["s2_out_of_range"] += int(((x < -1e-9) | (x > 100 + 1e-9)).sum())
            c["s2_missing_apart"] += int((np.isnan(v["s2"]) != np.isnan(s1)).sum())
            plain = ~np.isnan(s1) & (v["unpriced_share"] == 0)
            c["fill_differs"] += int((plain & ~np.isclose(v["s1_fill"], s1, rtol=1e-12, atol=1e-12)).sum())
            c["fill_s2_differs"] += int((plain & ~np.isclose(v["s2_fill"], v["s2"], rtol=1e-12, atol=1e-12)).sum())
            bar = v["adverse_bar"]
            has_bar = ~np.isnan(bar)
            c["bar_out_of_range"] += int((has_bar & ((bar < 0) | (bar >= K.BARS))).sum())
            c["bar_unfounded"] += int((has_bar & ~((s1 > 0) & (v["timed_share"] >= K.TIMED_FLOOR))).sum())
            c["adverse_hours"] += int((s1 > 0.1).sum())
            c["timed_hours"] += int(((s1 > 0.1) & has_bar).sum())
            # missing S1 after listing, by pool
            for r in np.unique(res):
                sel = (res == r) & (hrs >= listed.get((market, r), 0))
                miss[(market, r)]["hours"] += int(sel.sum())
                miss[(market, r)]["s1"] += int(np.isnan(s1[sel]).sum())
                miss[(market, r)]["s1_fill"] += int(np.isnan(v["s1_fill"][sel]).sum())
            # market against oracle S1
            big = s1 > 1.0
            for kind, sel in (("all pool-hours with S1 above 1%", big),):
                agree[kind]["hours"] += int(sel.sum())
                agree[kind]["oracle_above_half"] += int((sel & (v["s1_oracle"] >= 0.5 * s1)).sum())
                agree[kind]["oracle_zero"] += int((sel & (v["s1_oracle"] == 0)).sum())
            # S1 recomputed apart from the build, for the largest and some random hours
            order = np.argsort(-np.nan_to_num(s1, nan=-1.0))
            pick = set(order[:S1_SAMPLE_TOP].tolist()) | set(rng.choice(t.num_rows, size=min(S1_SAMPLE_RANDOM,
                                                                                               t.num_rows),
                                                                        replace=False).tolist())
            sample = [(res[i], int(hrs[i])) for i in sorted(pick)]
            again = _recompute_s1(store, market, month, sample)
            for i, key in zip(sorted(pick), sample, strict=True):
                a, b = s1[i], again[key]
                c["recomputed"] += 1
                if np.isnan(a) != np.isnan(b) or (not np.isnan(a) and abs(a - b) > S1_TOLERANCE):
                    c["recompute_differs"] += 1
                elif not np.isnan(a) and abs(a - b) > worst_s1:
                    worst_s1, worst_at = abs(a - b), f"{market} {sym.get((market, key[0]), key[0])} {iso(key[1])}"
    checks.append({"check": "every market-month of D6_shocks is built from its current inputs (D4, D5)",
                   "pass": not missing and not stale,
                   "detail": (f"missing: {', '.join(missing[:5])}; " if missing else "")
                             + (f"stale: {', '.join(stale[:5])}" if stale else "all current")})
    checks.append({"check": "one row per pool and hour for the pools with state that month, as in D6_state",
                   "pass": not bad_rows,
                   "detail": "; ".join(bad_rows[:5]) or "all"})
    checks.append({"check": f"S1 recomputed apart from the build from D4's shares and D5's returns, the 5% rule "
                            f"included, for the {S1_SAMPLE_TOP} largest and {S1_SAMPLE_RANDOM} random hours of each "
                            f"market-month: equal to {S1_TOLERANCE:.0e}", "pass": c["recompute_differs"] == 0,
                   "detail": f"{c['recompute_differs']} of {c['recomputed']:,} differ; largest difference "
                             f"{worst_s1:.1e}" + (f" at {worst_at}" if worst_at else "")})
    checks.append({"check": "S1 and the favourable move are not negative, and not both positive in an hour",
                   "pass": c["negative"] == 0 and c["both"] == 0,
                   "detail": f"{c['negative']} negative, {c['both']} both positive, of {c['rows']:,}"})
    checks.append({"check": "the S2 columns are shares in per cent, and S2 is missing exactly where S1 is",
                   "pass": c["s2_out_of_range"] == 0 and c["s2_missing_apart"] == 0,
                   "detail": f"{c['s2_out_of_range']} out of range, {c['s2_missing_apart']} missing apart from S1"})
    checks.append({"check": "the fill versions equal S1 and S2 where nothing is unpriced",
                   "pass": c["fill_differs"] == 0 and c["fill_s2_differs"] == 0,
                   "detail": f"{c['fill_differs']} S1, {c['fill_s2_differs']} S2 rows differ"})
    checks.append({"check": f"the 5-minute bar is within the hour's 12 and present only in adverse hours whose bars "
                            f"account for {K.TIMED_FLOOR:.0%} of the move",
                   "pass": c["bar_out_of_range"] == 0 and c["bar_unfounded"] == 0,
                   "detail": f"{c['timed_hours']:,} of {c['adverse_hours']:,} hours with S1 above 0.1% are timed; "
                             f"{c['bar_out_of_range']} out of range, {c['bar_unfounded']} unfounded"})
    rows = []
    for (market, r), m in sorted(miss.items(), key=lambda kv: -kv[1]["s1"] / max(kv[1]["hours"], 1)):
        if m["hours"] and m["s1"] / m["hours"] > 0.01:
            rows.append({"market": market, "pool": sym.get((market, r), r), "hours_after_listing": m["hours"],
                         "s1_missing": f"{m['s1'] / m['hours']:.1%}",
                         "s1_fill_missing": f"{m['s1_fill'] / m['hours']:.1%}"})
    tables["Pools missing S1 in more than 1% of their hours after listing (assets without a market price above 5% "
           "of exposure, or the pool's own asset unpriced)"] = rows
    tables["Market and oracle S1 (the design's check; not a pass mark)"] = [
        {"hours": k, "count": a["hours"], "oracle_at_least_half": f"{a['oracle_above_half'] / max(a['hours'], 1):.1%}",
         "oracle_zero": f"{a['oracle_zero'] / max(a['hours'], 1):.1%}"} for k, a in agree.items()]
    return _write(settings, "chunk9_shocks", "Chunk 9: the panel's shocks (D6_shocks)", checks, tables)
