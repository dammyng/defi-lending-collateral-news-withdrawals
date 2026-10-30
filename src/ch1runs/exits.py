"""Chunk 12: the wallets' exit histories (D7), the risk-set sample H3 is estimated on (Experimental design v2,
"Wallet histories" and equation (4); its open details decided with the author on 30 October 2026, docs/decisions.md).

D7 (`derived/D7_exit_histories/market=<m>/month=YYYY-MM/`) covers Aave v3's lending pools (D6_pools' class
"lending" in aave_core and aave_prime). One row per wallet sampled at a decision hour t = [T, T + 1 h), the hour
whose shock S1 equation (4) reads:

* the risk set at t: the wallets of D6's pure group at the start of hour t (A4) holding $1 or more in the pool, as
  D6 counts them (`pure_count`), less those sitting out an exit (`at_risk`), with their total balance
  (`risk_balance`);
* exits: a wallet of the risk set whose withdrawals start in hour t + 1 and, over hours t + 1 to t + 24, reach half
  its feasible exit, the smaller of its balance and the pool's spare cash at the start of hour t (withdrawals net of
  same-transaction round trips, as D6's). The wallet then sits out hours t + 1 to t + 24, in no risk set, so that one
  sequence of withdrawals makes one exit. Every exit is kept;
* controls: for each exit, 20 wallets of the same risk set that do not exit at t, drawn without replacement from
  them in address order by a generator seeded with the SHA-256 of (market, pool, hour, the exit's wallet), or all of
  them where fewer remain. An exit and its controls form a stratum. Each control weighs the hour's non-exits at risk
  over the controls drawn at that pool-hour, so that the weighted rows of each pool-hour with an exit add up to its
  risk set;
* each row: the wallet's balance (tokens and dollars) and the pool's spare cash at the start of hour t, the feasible
  exit, its withdrawals in hour t + 1 and in hours t + 1 to t + 24 (uncapped, and capped at its balance as D6's
  outflow is), the shares of the feasible exit (e, at most 1) and of the balance withdrawn, its claim over spare cash,
  its type (D3), its tenure (hours from its first supply, D3), its exits from the pool in the 90 days before t
  (D7's own, counted from the data's start), and the gas cost before the decision: the median effective gas price
  of R13's transactions in hour t - 1 times 200,000 gas, in dollars at WETH's oracle price at the start of hour t
  (R05), so that the shock hour's own congestion does not enter it (equation (4) reads W at t - 1).

A window that runs past the data's last hour has no exit. Months are built in order: a month reads the four months
before it in D7 for the sit-outs that cross into it and the 90-day exits, so a month built again rebuilds those after
it (their digests name it).
"""

from __future__ import annotations

import bisect
import hashlib
import logging
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs import panel as P
from ch1runs.positions import D2, market_months
from ch1runs.state import TABLE as R05
from ch1runs.util import iter_months, month_key, month_start, next_month_start, to_unix, unix_seconds
from ch1runs.wallet_status import D3

log = logging.getLogger("ch1runs.exits")

D7 = "derived/D7_exit_histories"
MARKETS = ("aave_core", "aave_prime")       # Aave v3: H3's sample is H1's primary sample, every lending pool beside
CONTROLS = 20                               # non-exits drawn for each exit (the design)
EXIT_SHARE = P.EXIT_SHARE                   # half the feasible exit, D6's wallet exit
WINDOW = 24                                 # hours t + 1 to t + 24
SIT_OUT = 24                                # after an exit at t, out of the risk sets of hours t + 1 to t + 24
HISTORY_HOURS = 90 * 24                     # the 90-day exits
BACK_MONTHS = 4                             # D7's months read before a month: sit-outs and 90-day exits
GAS_UNITS = 200_000                         # a withdrawal's gas, for the gas cost
FLOOR_USD = P.COUNT_FLOOR_USD               # $1: D6's count
RULES = 1
CHECKSUMS = "CHECKSUMS_D7.sha256"           # D7's own checksums, beside data v2.2's (which they leave as they are)
TAGS = "exits-v*"                           # D7's freezes' git tags
TYPE_NAMES = {i: t for t, i in P.TYPE_CODES.items()}
_TS = pa.timestamp("s", tz="UTC")
SCHEMA = pa.schema([
    ("market", pa.string()), ("reserve", pa.string()), ("symbol", pa.string()), ("hour_utc", _TS),
    ("stratum", pa.string()), ("exit", pa.bool_()), ("wallet", pa.string()), ("weight", pa.float64()),
    ("pure_count", pa.int64()), ("at_risk", pa.int64()), ("exits_at_hour", pa.int64()),
    ("risk_balance", pa.float64()), ("balance", pa.float64()), ("balance_usd", pa.float64()),
    ("spare_cash", pa.float64()), ("feasible", pa.float64()), ("withdrawn_first_hour", pa.float64()),
    ("withdrawn_24h_uncapped", pa.float64()), ("withdrawn_24h", pa.float64()), ("share_feasible", pa.float64()),
    ("share_balance", pa.float64()), ("claim_over_spare", pa.float64()), ("wallet_type", pa.string()),
    ("tenure_hours", pa.float64()), ("exits_90d", pa.int64()), ("gas_usd", pa.float64())])


def lending_pools(store, market: str) -> dict[str, str]:
    """The market's lending pools (D6_pools' class "lending"): reserve -> symbol."""
    path = store.file(*P.POOLS_FILE)
    if not path.is_file():
        return {}
    t = store.read(path, columns=["market", "reserve", "symbol", "class"]).to_pylist()
    return {r["reserve"].lower(): r["symbol"] for r in t if r["market"] == market and r["class"] == "lending"}


def _months_before(month: str, n: int) -> list[str]:
    out = []
    m = month
    for _ in range(n):
        m = month_key(to_unix(month_start(m)) - 1)
        out.insert(0, m)
    return out


def inputs(settings, store, market: str, month: str) -> list:
    """The files a market-month of D7 reads: D1 to D3, R05, R13, D6_pools, D6_bot_links and D7's months before."""
    from ch1runs.ledger import D1
    from ch1runs.tx_meta import R13

    nxt = month_key(to_unix(next_month_start(month)))
    prev = month_key(to_unix(month_start(month)) - 1)
    paths = [store.partition(D2, market=market, month=m) for m in (prev, month)]
    paths += [store.partition(D3, month=m) for m in (month, nxt)]
    paths += [store.partition(D1, market=market, month=m) for m in (month, nxt)]
    paths += [store.partition(R05, market=market, month=m) for m in (month, nxt)]
    paths += [store.partition(R13, month=m) for m in (prev, month, nxt)]
    paths += [store.file(*P.POOLS_FILE), store.file(*P.BOT_LINKS_FILE), store.file("registry", "reserves.parquet")]
    paths += [store.partition(D7, market=market, month=m) for m in _months_before(month, BACK_MONTHS)]
    return [p for p in dict.fromkeys(paths) if p.is_file()]


def gas_per_hour(store, frame: P.Frame) -> np.ndarray:
    """The median effective gas price (wei) of R13's transactions that went through in each hour from the one before
    the frame's first (index 0) to the end of its look-ahead; NaN in an hour without one."""
    from ch1runs.tx_meta import R13

    out = np.full(len(frame.times) + 1, np.nan)
    start = frame.T0 - P.HOUR
    months = sorted({month_key(int(t)) for t in (start, *frame.times)})
    hours, prices = [], []
    for m in months:
        p = store.partition(R13, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["block_timestamp", "effective_gas_price", "status"])
        ok = np.asarray(pc.fill_null(pc.equal(t["status"], 1), False).to_numpy(zero_copy_only=False), dtype=bool)
        price = P._num(t.column("effective_gas_price"))
        ok &= np.isfinite(price)
        h = (unix_seconds(t.column("block_timestamp")) - start) // P.HOUR
        ok &= (h >= 0) & (h < len(out))
        hours.append(h[ok])
        prices.append(price[ok])
    if not hours:
        return out
    h, v = np.concatenate(hours), np.concatenate(prices)
    order = np.lexsort((v, h))
    h, v = h[order], v[order]
    cut = np.flatnonzero(np.diff(h)) + 1
    for lo, hi in zip(np.r_[0, cut], np.r_[cut, len(h)], strict=True):
        if hi > lo:
            out[h[lo]] = float(np.median(v[lo:hi]))
    return out


def _previous_exits(store, market: str, month: str, frame: P.Frame) -> dict[tuple[str, str], list[int]]:
    """D7's exits in the months before the month: (reserve, wallet) -> their hours (from the frame's first hour)."""
    out: dict[tuple[str, str], list[int]] = defaultdict(list)
    for m in _months_before(month, BACK_MONTHS):
        p = store.partition(D7, market=market, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["reserve", "wallet", "hour_utc", "exit"])
        t = t.filter(t["exit"])
        hrs = (unix_seconds(t.column("hour_utc")) - frame.T0) // P.HOUR
        for r, w, h in zip(t.column("reserve").to_pylist(), t.column("wallet").to_pylist(), hrs.tolist(),
                           strict=True):
            out[(r.lower(), w.lower())].append(int(h))
    return out


def _first_supply(store, months: list[str]) -> dict[str, int]:
    """Each wallet's first supply (unix seconds), from D3."""
    out: dict[str, int] = {}
    for m in months:
        p = store.partition(D3, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["wallet", "first_supply_utc"])
        t = t.filter(pc.is_valid(t["first_supply_utc"]))
        for w, s in zip(t.column("wallet").to_pylist(), unix_seconds(t.column("first_supply_utc")).tolist(),
                        strict=True):
            w = w.lower()
            out[w] = min(out.get(w, s), s)
    return out


def draw(market: str, reserve: str, hour: int, exiter: str, n: int) -> np.ndarray:
    """The positions, among `n` non-exits in address order, of an exit's controls: `CONTROLS` of them (all where
    fewer), without replacement, by a generator seeded with the SHA-256 of (market, pool, hour, the exit's wallet)."""
    k = min(CONTROLS, n)
    if not k:
        return np.zeros(0, dtype=np.int64)
    seed = int.from_bytes(hashlib.sha256(f"{market}|{reserve}|{hour}|{exiter}".encode()).digest()[:8], "big")
    return np.sort(np.random.default_rng(seed).choice(n, size=k, replace=False))


def _sums(w_wid: np.ndarray, w_hour: np.ndarray, w_tok: np.ndarray):
    """A function giving each (wallet, first hour, hour after the last) its withdrawals, summed row by row (a running
    sum over the pool would lose a small wallet's withdrawals to rounding)."""
    big = np.int64(1 << 22)
    key = w_wid.astype(np.int64) * big + (w_hour.astype(np.int64) + (1 << 20))
    order = np.argsort(key, kind="stable")
    key, tok = key[order], w_tok[order]

    def between(wid: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
        a = np.searchsorted(key, wid.astype(np.int64) * big + (lo.astype(np.int64) + (1 << 20)), side="left")
        b = np.searchsorted(key, wid.astype(np.int64) * big + (hi.astype(np.int64) + (1 << 20)), side="left")
        return np.array([float(tok[i:j].sum()) for i, j in zip(a.tolist(), b.tolist(), strict=True)])

    return between


def _candidates(pc_: dict[str, np.ndarray], pure: np.ndarray, conv: np.ndarray, thr: np.ndarray, spare: np.ndarray,
                ok: np.ndarray, w_wid: np.ndarray, w_hour: np.ndarray, w_tok: np.ndarray, H: int,
                chunk: int = 4000) -> tuple[np.ndarray, np.ndarray]:
    """(wallet, hour) of every hour at which a wallet of the risk set (before sit-outs) would start an exit: in the
    pure group, its scaled balance at or above $1's (`thr`, as D6 counts), as the risk set is drawn."""
    width = H + WINDOW + 2
    holders = np.unique(pc_["wid"][pure])
    live = (w_hour >= 1) & (w_hour < H + WINDOW + 1)
    movers = np.intersect1d(np.unique(w_wid[live]), holders)
    cw, ct = [], []
    t = np.arange(H)
    for lo in range(0, len(movers), chunk):
        sub = movers[lo: lo + chunk]
        n = len(sub)
        row_of = {w: i for i, w in enumerate(sub)}
        sel = np.isin(w_wid, sub) & (w_hour >= 0) & (w_hour < width)
        rows = np.array([row_of[w] for w in w_wid[sel]], dtype=np.int64)
        dense = P._dense(rows, w_hour[sel], w_tok[sel], n, width)
        cs = np.zeros((n, width + 1))
        cs[:, 1:] = np.cumsum(dense, axis=1)
        ps = np.isin(pc_["wid"], sub) & pure
        prow = np.array([row_of[w] for w in pc_["wid"][ps]], dtype=np.int64)
        held = P._held(prow, pc_["a"][ps], pc_["b"][ps], pc_["scaled"][ps], n, H)
        bal = held * conv[None, :H]
        W = cs[:, t + 1 + WINDOW] - cs[:, t + 1]
        first = dense[:, t + 1]                                 # the hour itself: no rounding from a running sum
        feas = np.minimum(bal, spare[None, :H])
        with np.errstate(invalid="ignore"):
            c = (held > 0) & (held >= thr[None, :]) & (first > 0) & (feas > 0) & (EXIT_SHARE * feas <= W) & ok[None, :]
        rr, tt = np.nonzero(c)
        cw.append(sub[rr])
        ct.append(tt)
    if not cw:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    return np.concatenate(cw).astype(np.int64), np.concatenate(ct).astype(np.int64)


def accept(cw: np.ndarray, ct: np.ndarray, last: dict[int, int]) -> list[tuple[int, int]]:
    """The exits among the candidates (wallet, hour): in each wallet's order, one whose hour is more than 24 hours
    after its last exit (`last`, from the months before; updated)."""
    out = []
    for i in np.lexsort((ct, cw)):
        w, t = int(cw[i]), int(ct[i])
        if w in last and t - last[w] <= SIT_OUT:
            continue
        out.append((w, t))
        last[w] = t
    return out


def sitting_out(history: dict[int, list[int]]):
    """A function giving, for an hour, the wallets sitting out an exit there: those that started one in the 24 hours
    before (`history`: wallet -> its exits' hours)."""
    pairs = sorted((h, w) for w, hs in history.items() for h in hs)
    eh = np.array([h for h, _ in pairs], dtype=np.int64)
    ew = np.array([w for _, w in pairs], dtype=np.int64)

    def at(t: int) -> set[int]:
        return set(ew[np.searchsorted(eh, t - SIT_OUT, "left"): np.searchsorted(eh, t, "left")].tolist())

    return at


def build_month(settings, store, hour_index, market: str, month: str, pools: dict[str, str], *,
                force: bool = False) -> dict[str, Any]:
    frame = P.Frame(settings, hour_index, month)
    if not frame.H:
        return {"market": market, "month": month, "status": "no hours"}
    names = sorted(pools)
    paths = inputs(settings, store, market, month)
    digest = P._digest(store, paths, {"rules": RULES, "market": market, "month": month, "pools": names,
                                      "controls": CONTROLS, "exit_share": EXIT_SHARE, "window": WINDOW,
                                      "sit_out": SIT_OUT, "history_hours": HISTORY_HOURS, "gas_units": GAS_UNITS})
    out_path = store.partition(D7, market=market, month=month)
    if not force and store.is_complete(out_path, {"digest": digest}):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    H, times = frame.H, frame.times
    span = P._months_of(int(times[0]), int(times[-1]))
    stats: Counter = Counter()
    st = P.hourly(store, R05, times, span, "reserve", P.AAVE_COLS, market=market)
    decimals = {r: int(np.nanmax(st[r]["decimals"])) if r in st and np.isfinite(st[r]["decimals"]).any() else 18
                for r in names}
    usd = {r: st[r]["price"] / st[r]["base_currency_unit"] for r in names if r in st}
    weth = P.hourly(store, R05, times, span, "symbol", ["price", "base_currency_unit"], market=market).get("weth")
    eth_usd = weth["price"] / weth["base_currency_unit"] if weth else np.full(len(times), np.nan)
    gas_usd = gas_per_hour(store, frame)[: len(times)] * GAS_UNITS * eth_usd / 1e18     # hour t - 1, at t's price
    ids: dict[str, int] = {}
    status = P.Status(store, [month, frame.next_month], ids, frame.T0)
    pcs = P.pieces(store, market, month, frame, names, ids, status, stats)
    grp = status.groups(pcs["run"])
    events = P.Events(store, market, [month, frame.next_month], frame, ids, names, decimals, usd, False)
    keep_w, _keep_d = events.round_trips()
    wd_tok = events.tokens * keep_w
    wd_all = events.mask("withdrawal", True)
    wallet_of = np.empty(len(ids), dtype=object)
    for w, i in ids.items():
        wallet_of[i] = w.lower()
    id_of = {w.lower(): i for w, i in ids.items()}
    previous = _previous_exits(store, market, month, frame)
    first_supply = _first_supply(store, [month_key(to_unix(month_start(month)) - 1), month, frame.next_month])
    window_ok = frame.window_ok(WINDOW)
    rows: dict[str, list] = defaultdict(list)
    for p, r in enumerate(names):
        d = st.get(r)
        if d is None:
            stats["pools_without_state"] += 1
            continue
        dec = 10.0 ** decimals[r]
        conv = d["normalized_income"] / P.RAY / dec
        virt = (d["virtual_accounting_enabled"] > 0) & np.isfinite(d["virtual_underlying_balance"])
        spare = np.where(virt, d["virtual_underlying_balance"], d["underlying_balance_of_a_token"]) / dec
        price = usd[r]
        with np.errstate(divide="ignore", invalid="ignore"):
            thr = FLOOR_USD / np.where((price[:H] > 0) & (conv[:H] > 0), price[:H] * conv[:H], np.nan)  # $1, scaled
        thr_inf = np.nan_to_num(thr, nan=np.inf)
        mine = pcs["pool"] == p
        pc_ = {k: v[mine] for k, v in pcs.items()}
        pure = grp["pure"][mine]
        count, _ = P._count_and_top(pc_["a"][pure], pc_["b"][pure], pc_["scaled"][pure], thr_inf, H)
        wsel = (events.pool == p) & wd_all & (np.nan_to_num(wd_tok) > 0)
        w_wid, w_hour, w_tok = events.wid[wsel], events.hour[wsel], wd_tok[wsel]
        between = _sums(w_wid, w_hour, w_tok)
        cw, ct = _candidates(pc_, pure, conv, thr_inf, spare, window_ok, w_wid, w_hour, w_tok, H)
        stats["exit_candidates"] += len(cw)
        # sit-outs: one exit per sequence, in order, the months before included
        last: dict[int, int] = {}
        history: dict[int, list[int]] = defaultdict(list)
        for (res, w), hrs in previous.items():
            if res == r and w in id_of:
                history[id_of[w]] = sorted(hrs)
                last[id_of[w]] = max(hrs)
        accepted = accept(cw, ct, last)
        for w, t in accepted:
            history[w].append(t)
        stats["exits"] += len(accepted)
        by_hour: dict[int, list[int]] = defaultdict(list)
        for w, t in accepted:
            by_hour[t].append(w)
        sitting_at = sitting_out(history)
        p_wid, p_a, p_b, p_sc = pc_["wid"][pure], pc_["a"][pure], pc_["b"][pure], pc_["scaled"][pure]
        for t in sorted(by_hour):
            act = (p_a <= t) & (p_b > t) & (p_sc >= thr_inf[t])
            w_act, inv = np.unique(p_wid[act], return_inverse=True)
            sc_act = np.bincount(inv.ravel(), weights=p_sc[act], minlength=len(w_act))
            keep = ~np.isin(w_act, np.fromiter(sitting_at(t), dtype=np.int64))
            risk_w, risk_sc = w_act[keep], sc_act[keep]
            held = dict(zip(risk_w.tolist(), risk_sc.tolist(), strict=True))
            exits = sorted(by_hour[t])
            n_risk, n_exit = len(risk_w), len(exits)
            non = risk_w[~np.isin(risk_w, exits)]
            non = non[np.argsort(wallet_of[non].astype(str), kind="stable")]       # address order
            T = int(frame.hours[t])
            drawn = {e: non[draw(market, r, T, wallet_of[e], len(non))].tolist() for e in exits}
            n_drawn = sum(len(v) for v in drawn.values())
            weight_c = (n_risk - n_exit) / n_drawn if n_drawn else np.nan
            risk_balance = float(risk_sc.sum()) * conv[t]
            for e in exits:
                stratum = hashlib.sha256(f"{market}|{r}|{T}|{wallet_of[e]}".encode()).hexdigest()[:16]
                members = [(e, True, 1.0)] + [(c, False, weight_c) for c in drawn[e]]
                wids = np.array([m[0] for m in members], dtype=np.int64)
                first = between(wids, np.full(len(wids), t + 1), np.full(len(wids), t + 2))
                w24 = between(wids, np.full(len(wids), t + 1), np.full(len(wids), t + 1 + WINDOW))
                k = status.at(wids, np.full(len(wids), t))
                for j, (w, is_exit, wt) in enumerate(members):
                    bal = held[w] * conv[t]
                    feas = min(bal, spare[t]) if np.isfinite(spare[t]) else bal
                    capped = min(w24[j], bal)
                    fs = first_supply.get(wallet_of[w])
                    hs = history.get(w, [])
                    rows["market"].append(market)
                    rows["reserve"].append(r)
                    rows["symbol"].append(pools[r])
                    rows["hour_utc"].append(T)
                    rows["stratum"].append(stratum)
                    rows["exit"].append(is_exit)
                    rows["wallet"].append(wallet_of[w])
                    rows["weight"].append(float(wt))
                    rows["pure_count"].append(int(count[t]))
                    rows["at_risk"].append(n_risk)
                    rows["exits_at_hour"].append(n_exit)
                    rows["risk_balance"].append(float(risk_balance))
                    rows["balance"].append(float(bal))
                    rows["balance_usd"].append(float(bal * price[t]))
                    rows["spare_cash"].append(float(spare[t]))
                    rows["feasible"].append(float(feas))
                    rows["withdrawn_first_hour"].append(float(first[j]))
                    rows["withdrawn_24h_uncapped"].append(float(w24[j]))
                    rows["withdrawn_24h"].append(float(capped))
                    rows["share_feasible"].append(float(min(capped / feas, 1.0)) if feas > 0 else np.nan)
                    rows["share_balance"].append(float(capped / bal) if bal > 0 else np.nan)
                    rows["claim_over_spare"].append(float(bal / spare[t]) if spare[t] > 0 else np.nan)
                    rows["wallet_type"].append(TYPE_NAMES.get(int(status.type[k[j]]), "") if k[j] >= 0 else "")
                    rows["tenure_hours"].append(float((T - fs) / P.HOUR) if fs is not None else np.nan)
                    rows["exits_90d"].append(bisect.bisect_left(hs, t) - bisect.bisect_left(hs, t - HISTORY_HOURS))
                    rows["gas_usd"].append(float(gas_usd[t]))
            stats["rows"] += sum(1 + len(drawn[e]) for e in exits)
    table = pa.table({f.name: pa.array(rows.get(f.name, []), type=f.type) for f in SCHEMA}, schema=SCHEMA)
    params = {"market": market, "month": month, "digest": digest, "rules": RULES, "pools": len(names),
              "rows": table.num_rows, "stats": dict(sorted(stats.items()))}
    store.write(table, out_path, name="D7_exit_histories", params=params, inputs=paths)
    log.info("D7 %s %s: %d exits, %d rows", market, month, stats["exits"], table.num_rows)
    return {"market": market, "month": month, "status": "built", "exits": int(stats["exits"]), "rows": table.num_rows}


def build_exit_histories(settings, store, hour_index, *, markets: list[str] | None = None,
                         months: list[str] | None = None, pools: dict[str, dict[str, str]] | None = None,
                         force: bool = False) -> list[dict[str, Any]]:
    """D7 for Aave v3's lending pools, month by month in order (`pools`: market -> reserve -> symbol, for tests)."""
    out = []
    every = iter_months(settings.state_start, settings.extraction_end)
    for market in markets or MARKETS:
        if market not in settings.markets:
            out.append({"market": market, "status": "not a market of the study"})
            continue
        chosen = (pools or {}).get(market) or lending_pools(store, market)
        if not chosen:
            out.append({"market": market, "status": "no lending pool in D6_pools: run `ch1runs panel` first"})
            continue
        have = set(market_months(settings, store, market))
        for month in sorted(months or every):
            if month in have:
                out.append(build_month(settings, store, hour_index, market, month, chosen, force=force))
    return out


def frozen_checksums(settings) -> list[str]:
    """The SHA-256s of CHECKSUMS_D7.sha256 that D7's tags (`exits-v*`) record."""
    import re

    from ch1runs.util import git

    out = []
    for name in (git(settings.root, "tag", "--list", TAGS) or "").split():
        message = git(settings.root, "tag", "--list", "--format=%(contents)", name) or ""
        hit = re.search(re.escape(CHECKSUMS) + r"\s+([0-9a-f]{64})", message)
        if hit:
            out.append(hit.group(1))
    return out


def write_checksums(settings, store, force: bool = False) -> dict[str, Any]:
    """CHECKSUMS_D7.sha256 in the data folder: every D7 file's SHA-256 (checked against its manifest), for D7's
    freeze, beside data v2.2's CHECKSUMS.sha256, which stays as its tag records it. Refused over a file a tag
    records, unless `force`."""
    from ch1runs.storage import sha256_file

    path = store.root / CHECKSUMS
    if path.is_file() and not force and sha256_file(path) in frozen_checksums(settings):
        raise SystemExit(f"{CHECKSUMS} is the file an {TAGS} tag records: leave it, or pass --force and freeze D7 "
                         "again under a new tag")
    lines, bad = [], []
    for f in store.files(D7):
        digest = sha256_file(f)
        if digest != store.manifest(f).get("sha256"):
            bad.append(store.relative(f))
        lines.append(f"{digest}  {store.relative(f)}")
    if bad:
        raise SystemExit(f"D7 files that do not match their manifests: {', '.join(bad[:5])}")
    if not lines:
        raise SystemExit("D7 missing: run `ch1runs exit-histories` first")
    path.write_text("\n".join(lines) + "\n")
    return {"written": str(path), "files": len(lines), "sha256": sha256_file(path)}
