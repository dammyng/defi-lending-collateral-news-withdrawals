"""Chunk 7, table D1 for Compound v3: each account's base-asset supply principal, from R06's events.

A Compound v3 market stores each account's base balance as a signed principal (positive: supply, negative:
debt) and its present value as principal x index. Every change in the supply side of a principal is logged as
a Transfer of base with the zero address on one side, for the present value of the principal change at the
supply index of that moment (`presentValueSupply`, rounded down): after a Supply (`deposit`), before nothing
else after a Withdraw (`withdrawal`), as a pair for a transfer between accounts (`transfer`; a lone one when the
sender borrows or the receiver repays debt, which emits nothing), and after an AbsorbDebt when the collateral
absorbed exceeded the debt (`liquidation`). Summed over accounts, the principals equal the market's total
supply base (R07's `total_supply_base`).

No event carries the index. R07 gives, at every hour boundary, the indexes, the totals, the time of the last
accrual and the rate curve (kinks, slopes and base rates), which is everything Comet's accrual uses. So each
hour with events is replayed as the contract runs it (`_replay`): every transaction accrues first, at the
rates the curve gives at the utilisation of that moment, and then moves the totals (the principals of its
supply Transfers; its borrowing, the parts of Supply and Withdraw amounts that no Transfer shows, at the borrow
index). The replay is checked against R07's index at the next boundary: where it ends on it to the unit (about
nine hours in ten on the markets tried), every index of the hour is exact. It misses when an account was
accrued without an event (CometRewards' claims call accrueAccount), the curve changed within the hour, or the
borrowing was misread; its path is then scaled to meet R07's index (if it ends within 1% of the hour's
growth), or, failing that, the rate is made to follow utilisation between the rates R07 gives at the hour's
two ends (`_index_paths`, `_knot_rates`), which still places a spike where it happened.

The principal change is then the integer whose present value at that index is the event's amount. On the
markets launched after R07 began (USDT, wstETH and USDS, 2024 to 2026) the principals stay within 6 x 10^-9 of
R07's total supply base at every hour (4 x 10^-12 for wstETH); `qa ledger` gates them at 10^-5. A withdrawal
takes the whole principal when its amount is the present value of the ledger's balance to the unit and 10^-8
(wallets often leave the interest accrued since their interface read the balance, a few parts in 10^8). Each
account carries how far its balance may be off (the index's possible error at its events: 10^-8 where the
index is exact, the hour's growth where it is not, since the index only grows); a balance that goes below
zero by no more than that is set to zero (channel `rounding`), and beyond it is a problem.

R07 must cover each market from its launch (`extraction.comet_state_start` in config/study.yaml), since a
principal depends on every event since then.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import logging
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.comet import R06, R07
from ch1runs.ledger import D1, D1_SCHEMA, D1_STATE, D1_TOTALS, DEC, LISTED, RULES, STATE_SCHEMA, TOTALS_SCHEMA
from ch1runs.logs import month_block_range
from ch1runs.timeindex import TABLE as R01
from ch1runs.tx_meta import R13
from ch1runs.util import ZERO_ADDRESS, iso, iter_months, month_start, next_month_start, to_unix, unix_seconds

log = logging.getLogger("ch1runs.ledger")

SCALE = 10**15          # BASE_INDEX_SCALE
FACTOR = 10**18         # FACTOR_SCALE
DUST = 2                # principal units of rounding
# The index at an hour's first and last accrual is R07's to the unit, unless an account was accrued without an
# event in the hour (CometRewards' claims call accrueAccount): then it is off by up to about 5 x 10^-9 (the most
# seen on Ethereum's USDS, USDT and wstETH markets, 2024 to 2026, after quiet spells of several hours).
EXACT_SHARE = 1e-8
TOLERANCE = 1e-5        # qa ledger: principals against R07's total supply base, as a share of it
_EVENTS = ("Supply", "Withdraw", "Transfer", "AbsorbDebt")
CURVE = ("supply_kink", "supply_per_second_interest_rate_slope_low", "supply_per_second_interest_rate_slope_high",
         "supply_per_second_interest_rate_base", "borrow_kink", "borrow_per_second_interest_rate_slope_low",
         "borrow_per_second_interest_rate_slope_high", "borrow_per_second_interest_rate_base")  # R07's rate curve
_COLS = ["block_number", "hour_utc", "transaction_hash", "transaction_index", "log_index", "event", "from_address",
         "to_address", "amount", "absorber", "borrower", "base_paid_out"]


def _cols(tab: pa.Table) -> dict[str, list]:
    out = {}
    for n in tab.column_names:
        col = tab[n]
        out[n] = unix_seconds(col).tolist() if pa.types.is_timestamp(col.type) else col.to_pylist()
    return out


class Anchors:
    """R07's index, last accrual time and supply rate at each boundary, for one market."""

    def __init__(self, rows: list[dict]):
        self.by_t = {r["t"]: r for r in rows}
        self.t = sorted(self.by_t)

    def around(self, hour: int) -> tuple[dict | None, dict | None, bool]:
        """The anchor at the boundary that opens the hour (or the last one before it, when R07 could not read
        that hour), the one that closes it, and whether the first is the hour's own."""
        left = self.by_t.get(hour)
        own = left is not None
        if left is None:
            k = bisect.bisect_right(self.t, hour) - 1
            left = self.by_t[self.t[k]] if k >= 0 else None
        return left, self.by_t.get(hour + 3600), own


def _anchor_rows(store, market: str, months: list[str]) -> list[dict]:
    out = []
    for m in months:
        path = store.partition(R07, month=m)
        if not path.is_file():
            continue
        tab = store.read(path, columns=["market", "snapshot_utc", "block_number", "base_supply_index",
                                        "base_borrow_index", "last_accrual_time", "supply_rate", "total_supply_base",
                                        "total_borrow_base", *CURVE, "failed_reads"])
        tab = tab.filter(pc.equal(tab["market"], market))
        c = _cols(tab)
        for i in range(tab.num_rows):
            failed = c["failed_reads"][i] or ""
            if c["base_supply_index"][i] is None or "tb" in failed.split(","):
                continue
            curve = tuple(_num(c[p][i]) for p in CURVE)
            out.append({"t": c["snapshot_utc"][i], "block": c["block_number"][i],
                        "index": int(c["base_supply_index"][i]), "accrued": int(c["last_accrual_time"][i]),
                        "rate": _num(c["supply_rate"][i]), "supply_base": _num(c["total_supply_base"][i]),
                        "borrow_base": _num(c["total_borrow_base"][i]),
                        "borrow_index": _num(c["base_borrow_index"][i]),
                        "curve": None if None in curve else curve})
    return out


def _num(v: str | None) -> int | None:
    return int(v) if v not in (None, "") else None


def _next_transfer(idx: list[int], ev: list[str], pos: int, c: dict, frm: str | None = None,
                   to: str | None = None) -> int | None:
    """The row of the Transfer right after position `pos` of the transaction, if it is from `frm` and to `to`."""
    if pos + 1 >= len(idx) or ev[pos + 1] != "Transfer":
        return None
    j = idx[pos + 1]
    if (frm is not None and c["from_address"][j] != frm) or (to is not None and c["to_address"][j] != to):
        return None
    return j


def _tx_flows(idx: list[int], c: dict) -> tuple[int, int, list[int]]:
    """Changes in total supply and total borrowing (present values, base units) that one transaction's events
    imply, and the supply Transfers' amounts (signed): Transfers with the zero address are supply; the part of a
    Supply that no Transfer shows repaid debt, the part of a Withdraw that none shows was borrowed, AbsorbDebt
    wiped the borrower's debt, and a base transfer whose two sides differ moved debt (a sender who borrows, a
    receiver who repays)."""
    ev = [c["event"][j] for j in idx]
    ds = db = 0
    values: list[int] = []
    used: set[int] = set()
    for pos, j in enumerate(idx):
        e = ev[pos]
        if e == "Supply":
            nxt = _next_transfer(idx, ev, pos, c, ZERO_ADDRESS, c["to_address"][j])
            part = int(c["amount"][nxt]) if nxt is not None else 0
            db -= int(c["amount"][j]) - part
        elif e == "Withdraw":
            nxt = _next_transfer(idx, ev, pos, c, c["from_address"][j], ZERO_ADDRESS)
            part = int(c["amount"][nxt]) if nxt is not None else 0
            db += int(c["amount"][j]) - part
        elif e == "AbsorbDebt":
            nxt = _next_transfer(idx, ev, pos, c, ZERO_ADDRESS, c["borrower"][j])
            part = int(c["amount"][nxt]) if nxt is not None else 0
            if c["base_paid_out"][j] is not None:
                db -= int(c["base_paid_out"][j]) - part
        else:
            continue
        if nxt is not None:
            used.add(nxt)
    for pos, j in enumerate(idx):
        if ev[pos] != "Transfer":
            continue
        frm, to, v = c["from_address"][j], c["to_address"][j], int(c["amount"][j])
        if (frm == ZERO_ADDRESS) == (to == ZERO_ADDRESS):
            continue
        ds += v if frm == ZERO_ADDRESS else -v
        values.append(v if frm == ZERO_ADDRESS else -v)
        if j in used:
            continue
        if to == ZERO_ADDRESS:  # a base transfer out of supply
            nxt = idx[pos + 1] if pos + 1 < len(idx) else None
            if nxt is not None and ev[pos + 1] == "Transfer" and c["from_address"][nxt] == ZERO_ADDRESS:
                db += int(c["amount"][nxt]) - v  # paired: the sender borrowed, or the receiver repaid, the difference
                used.add(nxt)
            else:
                db -= v  # the receiver repaid debt with it
        else:
            db += v  # the sender borrowed it
    return ds, db, values


def _curve_rate(u: int, kink: int, low: int, high: int, base: int) -> int:
    """Comet's getSupplyRate and getBorrowRate."""
    if u <= kink:
        return base + low * u // FACTOR
    return base + low * kink // FACTOR + high * (u - kink) // FACTOR


def _replay(flows: list[tuple[int, int, int, list[int]]], left: dict,
            end: int | None) -> tuple[dict[int, int], int] | None:
    """Comet's accrual replayed through an hour: from R07's opening state (indexes, totals, last accrual and rate
    curve), each accrual takes the rates the curve gives at the utilisation of the moment, and each transaction
    then moves the totals (its supply Transfers' principals, its borrowing at the borrow index). Returns the
    supply index at each accrual time and the index at `end` (R07's next last accrual), or None without the
    opening state."""
    curve = left.get("curve")
    if curve is None or None in (left["borrow_index"], left["supply_base"], left["borrow_base"]):
        return None
    s_kink, s_low, s_high, s_base, b_kink, b_low, b_high, b_base = curve
    isi, ibi, tsb, tbb, last = left["index"], left["borrow_index"], left["supply_base"], left["borrow_base"], \
        left["accrued"]
    path: dict[int, int] = {}

    def accrue(t: int) -> None:
        nonlocal isi, ibi, last
        if t > last:
            ts, tb = tsb * isi // SCALE, tbb * ibi // SCALE
            u = tb * FACTOR // ts if ts else 0
            isi += isi * (_curve_rate(u, s_kink, s_low, s_high, s_base) * (t - last)) // FACTOR
            ibi += ibi * (_curve_rate(u, b_kink, b_low, b_high, b_base) * (t - last)) // FACTOR
            last = t

    for t, _ds, db, values in flows:
        if t < last:
            return None
        accrue(t)
        path[t] = isi
        for v in values:
            dp = -((-abs(v) * SCALE) // isi)
            tsb += dp if v > 0 else -dp
        tbb = max(tbb + db * SCALE // ibi, 0)
    if end is not None:
        accrue(end)
    return path, isi


def _index_paths(hours: dict[int, list[tuple[int, int, int, list[int]]]], anchors: Anchors) -> tuple[dict, Counter]:
    """The supply index at each accrual time of each hour.

    First Comet's own accrual is replayed through the hour (`_replay`): R07 gives the opening state and the rate
    curve, the events the totals, so the rate at every accrual is the contract's. Where the replay ends on R07's
    next index to the unit (most hours), every index of the hour is exact. It misses where an account was
    accrued without an event (CometRewards' claims), the curve changed within the hour, or the events'
    borrowing was misread; then, if it ends within 1% of the hour's growth, its path is kept and scaled to meet
    R07's index.

    Otherwise the rate follows utilisation without the curve (`_knot_rates`): between the utilisations of the
    hour's two ends linearly from R07's opening and closing rates, beyond them with the slope that makes the
    index meet R07's at the end; failing that, with one slope from the opening rate, and failing that the rate
    is constant over the hour. `hours`: hour -> [(time, supply change, borrow change, supply Transfers)] in time
    order. Returns hour -> {"at": {time: (index, exact)}, "growth": how far an index of the hour not marked
    exact can be off, as a share}, and counts of the methods used."""
    out: dict[int, dict] = {}
    stats: Counter = Counter()
    for hour, flows in hours.items():
        left, right, own = anchors.around(hour)
        if left is None or not own or left["rate"] is None:
            continue
        times = sorted({f[0] for f in flows})
        t1 = times[0]
        if t1 < left["accrued"] or (right is not None and right["accrued"] < times[-1]):
            continue
        i1 = left["index"] + left["index"] * (left["rate"] * (t1 - left["accrued"])) // FACTOR
        replay = _replay(flows, left, right["accrued"] if right is not None else None)
        if replay is not None and right is not None and replay[1] == right["index"]:
            out[hour] = {"at": {t: (x, True) for t, x in replay[0].items()}, "growth": 0.0}
            stats["hours_replayed_exactly"] += 1
            continue
        if right is None:
            if replay is not None:  # nothing to check it against: kept, not marked exact
                out[hour] = {"at": {t: (x, t == t1) for t, x in replay[0].items()},
                             "growth": _growth(left, None)}
                stats["hours_replayed_unchecked"] += 1
            continue
        t_end = right["accrued"]
        want = right["index"] - i1
        length = t_end - t1
        if replay is not None and abs(replay[1] - right["index"]) <= max(want, 1) // 100:
            span = replay[1] - i1
            fitted = {t: (i1 + ((x - i1) * want // span if span else want * (t - t1) // max(length, 1)),
                          t in (t1, t_end)) for t, x in replay[0].items()}
            out[hour] = {"at": fitted, "growth": want / i1 if i1 else 0.0}
            stats["hours_replayed_scaled"] += 1
            continue
        if left["supply_base"] is None or left["borrow_base"] is None or left["borrow_index"] is None:
            continue
        supply = left["supply_base"] * left["index"] / SCALE
        borrow = left["borrow_base"] * left["borrow_index"] / SCALE
        if supply <= 0:
            continue
        u0 = borrow / supply
        step: dict[int, list[int]] = defaultdict(lambda: [0, 0])
        for t, ds, db, _values in flows:
            step[t][0] += ds
            step[t][1] += db
        u, seg = [], []  # utilisation after each accrual, and the time it holds
        for k, t in enumerate(times):
            supply += step[t][0]
            borrow += step[t][1]
            u.append(borrow / supply if supply > 0 else u0)
            seg.append((times[k + 1] if k + 1 < len(times) else t_end) - t)
        length = t_end - t1
        growth = (right["index"] - i1) * FACTOR / i1 if length else 0.0  # the integral of the rate, rate x seconds
        rates = _knot_rates(u, seg, u0, left["rate"], right["rate"], growth) if length else None
        method = "hours_utilisation_rate"
        if rates is None and length:
            area = sum((x - u0) * s for x, s in zip(u, seg, strict=True))
            if abs(area) > 1e-9 * length:
                slope = (growth - left["rate"] * length) / area
                rates = [left["rate"] + slope * (x - u0) for x in u]
                if min(rates) < 0:
                    rates = None
            method = "hours_utilisation_slope"
        if rates is None:
            rates = [growth / length if length else 0.0] * len(times)
            method = "hours_constant_rate"
        stats[method] += 1
        path, index = [], i1
        for r, s in zip(rates, seg, strict=True):
            path.append(index)
            index += index * round(r * s) // FACTOR
        # Meet R07's index at the end exactly: scale the growth after the first accrual.
        span = index - i1
        want = right["index"] - i1
        fitted = {}
        for t, x in zip(times, path, strict=True):
            fitted[t] = (i1 + ((x - i1) * want // span if span else want * (t - t1) // max(length, 1)),
                         (t == t1 and own) or t == t_end)
        # The index only grows, so between the hour's exact ends it is off by at most the hour's growth.
        out[hour] = {"at": fitted, "growth": want / i1 if i1 else 0.0}
    return out, stats


def _knot_rates(u: list[float], seg: list[int], u0: float, r_open: int, r_close: int | None,
                growth: float) -> list[float] | None:
    """Rates at each accrual from the two the hour's ends give exactly: r_open at the opening utilisation and
    r_close (R07's next rate) at the utilisation after the last event. Between those utilisations the rate is
    taken as linear in utilisation; beyond them (a spike: a large borrowing repaid within the hour) it rises
    with a slope chosen so that the rates add up to the index's growth over the hour. None if that cannot be
    done with rates that rise with utilisation and stay above zero."""
    if r_close is None:
        return None
    (ul, rl), (uh, rh) = sorted([(u0, r_open), (u[-1], r_close)])
    width = uh - ul

    def inner(x: float) -> float:
        if width <= 1e-12:
            return (rl + rh) / 2
        x = min(max(x, ul), uh)
        return rl + (rh - rl) * (x - ul) / width

    base = [inner(x) for x in u]
    dev = [x - uh if x > uh else x - ul if x < ul else 0.0 for x in u]
    outer = sum(d * s for d, s in zip(dev, seg, strict=True))
    rest = growth - sum(b * s for b, s in zip(base, seg, strict=True))
    if abs(outer) > 1e-12:
        slope = rest / outer
        if slope < 0:
            return None
        rates = [b + slope * d for b, d in zip(base, dev, strict=True)]
    else:
        rates = base
    return rates if min(rates) >= 0 else None


def _growth(left: dict | None, right: dict | None) -> float:
    """How far an index interpolated between two anchors can be off, as a share: the growth between them (the
    index only grows), or, without a closing anchor, two hours at the opening rate."""
    if left is not None and right is not None:
        return max(right["index"] - left["index"], 0) / left["index"]
    if left is not None:
        return 2 * 3600 * (left["rate"] or 0) / FACTOR
    if right is not None:
        return max(right["index"] - SCALE, 0) / SCALE
    return 0.0


COMET_STATE_SCHEMA = pa.schema([*STATE_SCHEMA, pa.field("uncertainty", DEC)])


class CometLedger:
    def __init__(self, market: str, comet: str, base: str):
        self.market, self.comet, self.base = market, comet, base
        # account -> [supply principal, how many principal units it may be off by, from indexes not known exactly]
        self.principal: dict[str, list[int]] = {}
        self.total = 0
        self.reset_month()

    def reset_month(self) -> None:
        self.rows: dict[str, list] = {f.name: [] for f in D1_SCHEMA}
        self.total_rows: dict[str, list] = {f.name: [] for f in TOTALS_SCHEMA}
        self.stats: Counter = Counter()
        self.channels: Counter = Counter()
        self.problems: dict[str, list] = defaultdict(list)

    def problem(self, kind: str, **detail) -> None:
        self.stats[kind] += 1
        if len(self.problems[kind]) < LISTED:
            self.problems[kind].append(detail)

    def load_state(self, rows: list[dict]) -> None:
        self.principal = {r["owner"]: [int(r["scaled"]), int(r.get("uncertainty") or 0)] for r in rows
                          if r["token"] == self.comet}
        self.total = sum(p for p, _u in self.principal.values())

    def state_table(self) -> pa.Table:
        owners = sorted(o for o, (p, _u) in self.principal.items() if p)
        return pa.table({"token": [self.comet] * len(owners), "owner": owners,
                         "scaled": pa.array([self.principal[o][0] for o in owners], DEC),
                         "last_index": pa.array([None] * len(owners), DEC),
                         "uncertainty": pa.array([self.principal[o][1] for o in owners], DEC)},
                        schema=COMET_STATE_SCHEMA)

    def snapshot(self, t: int, block: int) -> None:
        r = self.total_rows
        r["snapshot_utc"].append(t)
        r["block_number"].append(block)
        r["reserve"].append(self.base)
        r["token"].append(self.comet)
        r["token_type"].append("base")
        r["scaled_total"].append(self.total)

    # ------------------------------------------------------------ the index at an event
    @staticmethod
    def index_at(t: int, first: int, left: dict | None, right: dict | None, own: bool) -> tuple[int | None, bool]:
        """(index, exact) at time t, for an event in an hour whose first accrual is at `first`. Before the market's
        first boundary the index starts at one (10^15), as a new market's does."""
        start, start_exact = None, False
        if left is None:
            start, start_exact = SCALE, True
        elif left["rate"] is not None and first >= left["accrued"]:
            start = left["index"] + left["index"] * (left["rate"] * (first - left["accrued"])) // FACTOR
            start_exact = own
        if right is not None and t == right["accrued"]:
            return right["index"], True
        if start is not None and t == first:
            return start, start_exact
        if start is not None and right is not None and first < t < right["accrued"]:
            return start + (right["index"] - start) * (t - first) // (right["accrued"] - first), False
        if left is not None and left["rate"] is not None:  # no closing anchor: carry the opening rate
            return left["index"] + left["index"] * (left["rate"] * (t - left["accrued"])) // FACTOR, False
        if right is not None:
            return right["index"], False
        return None, False

    # ------------------------------------------------------------ one transaction
    def transaction(self, tx: str, idx: list[int], c: dict, times: dict, meta, anchors: Anchors,
                    first_accrual: dict[int, int], paths: dict | None = None) -> None:
        ev = [c["event"][j] for j in idx]
        tx_from, tx_to = meta if meta else (None, None)
        first_row = len(self.rows["market"])
        for pos, j in enumerate(idx):
            if ev[pos] != "Transfer":
                continue
            frm, to = c["from_address"][j], c["to_address"][j]
            if (frm == ZERO_ADDRESS) == (to == ZERO_ADDRESS):
                continue  # not a change in supply (both or neither side zero)
            v = int(c["amount"][j])
            block, log_index = c["block_number"][j], c["log_index"][j]
            t = times.get(block)
            hour = c["hour_utc"][j]
            hp = (paths or {}).get(hour)
            fitted = hp["at"].get(t) if hp else None
            if fitted is not None:
                (index, exact), growth = fitted, hp["growth"]
            elif t is not None:
                left, right, own = anchors.around(hour)
                index, exact = self.index_at(t, first_accrual.get(hour, t), left, right, own)
                growth = _growth(left, right)
            else:
                index, exact, growth = None, False, 0.0
            if index is None:
                self.problem("no_index", tx=tx, block=block, log_index=log_index)
                continue
            share = max(EXACT_SHARE, 0.0 if exact else growth)  # how far the index may be off, as a share of it
            prev = idx[pos - 1] if pos else None
            prev_ev = ev[pos - 1] if pos else None
            nxt = idx[pos + 1] if pos + 1 < len(idx) else None
            nxt_ev = ev[pos + 1] if pos + 1 < len(ev) else None
            left_all = False
            if to == ZERO_ADDRESS:  # supply leaves `frm`
                owner = frm
                p0 = self.principal.get(owner, [0, 0])[0]
                paired = nxt_ev == "Transfer" and c["from_address"][nxt] == ZERO_ADDRESS
                if prev_ev == "Withdraw" and c["from_address"][prev] == frm:
                    channel, cp = "withdrawal", c["to_address"][prev]
                    # A withdrawal larger than the supply's present value took all of it and borrowed the rest.
                    whole = int(c["amount"][prev]) > v
                else:
                    channel = "transfer"
                    cp = c["to_address"][nxt] if paired else None
                    # Likewise a transfer of more than the sender's supply gave (the receiver got more).
                    whole = paired and int(c["amount"][nxt]) > v + DUST
                worth = p0 * index // SCALE
                # The whole balance only if the amount is its present value to Comet's rounding and the index's
                # 10^-8: wallets often leave the interest accrued since their interface read the balance (a block's
                # is about 2 x 10^-8 at 5% a year), which a looser test would take away.
                if p0 > 0 and (whole or abs(worth - v) <= DUST + int(worth * EXACT_SHARE)):
                    dp, left_all = p0, True
                    self.stats["whole_balance_left"] += 1
                else:
                    dp = self._principal(v, index, exact)
                change = -dp
            else:  # supply arrives at `to`
                owner = to
                if prev_ev == "Supply" and c["to_address"][prev] == to:
                    channel, cp = "deposit", c["from_address"][prev]
                elif prev_ev == "AbsorbDebt" and c["borrower"][prev] == to:
                    channel, cp = "liquidation", c["absorber"][prev]
                else:
                    channel = "transfer"
                    cp = (c["from_address"][prev] if prev_ev == "Transfer" and c["to_address"][prev] == ZERO_ADDRESS
                          else None)
                change = self._principal(v, index, exact)
            slot = self.principal.setdefault(owner, [0, 0])
            slot[0] += change
            # After a whole exit the account may still hold what the test above allowed for, which a later
            # withdrawal can take.
            slot[1] = (DUST + int(-change * EXACT_SHARE) if left_all
                       else slot[1] + int(abs(change) * share) + 1)
            self.total += change
            self._row(c, j, tx, owner, change, channel, cp, index, exact, tx_from, tx_to, max(slot[0], 0))
            self.stats["events_exact_index" if exact else "events_interpolated_index"] += 1
            if slot[0] < 0:
                # A balance below zero by no more than it may be off by (the index not known exactly at some of
                # the account's events, or Comet's rounding) is set to zero; beyond that it is a problem.
                if -slot[0] <= DUST + slot[1]:
                    self._row(c, j, tx, owner, -slot[0], "rounding", None, index, exact, tx_from, tx_to, 0, part=1)
                    self.stats["rounding_corrections"] += 1
                    self.stats["rounding_correction_units"] += -slot[0]
                    self.total -= slot[0]
                    slot[0], slot[1] = 0, 0
                else:
                    self.problem("negative_balance", tx=tx, block=block, log_index=log_index, owner=owner,
                                 principal=str(slot[0]), uncertainty=str(slot[1]))
        r = self.rows
        for k in range(first_row, len(r["market"])):  # the balance after the whole transaction, as for Aave
            r["balance_after_tx"][k] = max(self.principal[r["owner"][k]][0], 0)

    def _principal(self, v: int, index: int, exact: bool) -> int:
        dp = -((-v * SCALE) // index)  # the least principal whose present value reaches v
        if dp * index // SCALE != v:
            dp = (v * SCALE + index // 2) // index
            self.stats["principal_not_exact_at_index" + ("_exact" if exact else "")] += 1
        return dp

    def _row(self, c, j, tx, owner, change, channel, cp, index, exact, tx_from, tx_to, balance, part=0) -> None:
        r = self.rows
        r["market"].append(self.market)
        r["block_number"].append(c["block_number"][j])
        r["hour_utc"].append(c["hour_utc"][j])
        r["transaction_hash"].append(tx)
        r["transaction_index"].append(c["transaction_index"][j])
        r["log_index"].append(c["log_index"][j])
        r["part"].append(part)
        r["reserve"].append(self.base)
        r["token_type"].append("base")
        r["owner"].append(owner)
        r["channel"].append(channel)
        r["scaled_change"].append(change)
        r["index"].append(index)
        r["index_exact"].append(exact)
        r["balance_after_tx"].append(balance)
        r["counterparty"].append(cp)
        r["routed_via"].append(None)
        r["event"].append("Transfer")
        r["tx_from"].append(tx_from)
        r["tx_to"].append(tx_to)
        self.channels[f"base:{channel}"] += 1

    def tables(self) -> tuple[pa.Table, pa.Table]:
        rows = pa.table({f.name: pa.array(self.rows[f.name], f.type) for f in D1_SCHEMA}, schema=D1_SCHEMA)
        totals = pa.table({f.name: pa.array(self.total_rows[f.name], f.type) for f in TOTALS_SCHEMA},
                          schema=TOTALS_SCHEMA)
        return rows, totals


def _meta(store, month: str) -> tuple[dict, dict]:
    path = store.partition(R13, month=month)
    if not path.is_file():
        raise SystemExit(f"R13 (transaction metadata) is missing for {month}: run `ch1runs tx-meta` (chunk 6) first.")
    tab = store.read(path, columns=["transaction_hash", "from_address", "to_address", "block_number",
                                    "block_timestamp"])
    c = _cols(tab)
    meta = {h: (f, t) for h, f, t in zip(c["transaction_hash"], c["from_address"], c["to_address"], strict=True)}
    times = dict(zip(c["block_number"], c["block_timestamp"], strict=True))
    return meta, times


def _chain(previous: str, market: str, month: str, inputs: dict) -> str:
    text = json.dumps({"previous": previous, "market": market, "month": month, "inputs": inputs, "rules": RULES},
                      sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def build_comet_market(settings, store, hour_index, comet_registry, market: str, *, force: bool = False):
    row = comet_registry.market(market)
    if row is None:
        return {"market": market, "status": "not in the Compound v3 registry"}
    comet, base = row["comet"], row["base_token"]
    months = iter_months(settings.comet_history_start or settings.index_start, settings.extraction_end)
    present = [m for m in months if store.is_complete(store.partition(R06, market=market, month=m))]
    if not present:
        return {"market": market, "status": "no decoded logs (run `ch1runs comet-decode`)"}
    months = months[months.index(present[0]):]
    missing = [m for m in months if m not in present]
    if missing:
        raise SystemExit(f"{market}: R06 is missing for {', '.join(missing[:6])}: run `ch1runs comet-logs` and "
                         "`ch1runs comet-decode` first.")
    first_r07 = next((m for m in months if store.partition(R07, month=m).is_file()), None)
    if first_r07 != months[0]:
        start = settings.comet_state_from if hasattr(settings, "comet_state_from") else settings.state_start
        raise SystemExit(
            f"{market}: R07 (Compound v3 hourly state) starts {first_r07 or 'nowhere'}, after the market's first "
            f"events ({months[0]}), and every principal depends on the index since launch. Set "
            f"extraction.comet_state_start in config/study.yaml to {months[0]}-01 (now {start}) and run "
            "`ch1runs comet-state`, then `ch1runs ledger` again.")
    ledger = CometLedger(market, comet, base)
    chain, state_month, built, skipped = "", None, 0, 0
    for i, month in enumerate(months):
        nxt = next_month_start(month).strftime("%Y-%m")
        paths = {"R06": store.partition(R06, market=market, month=month), "R07": store.partition(R07, month=month),
                 "R07_next": store.partition(R07, month=nxt), "R13": store.partition(R13, month=month),
                 "R01": store.partition(R01, month=month)}
        inputs = {k: store.manifest(p).get("sha256") for k, p in paths.items()}
        chain = _chain(chain, market, month, inputs)
        out = {t: store.partition(t, market=market, month=month) for t in (D1, D1_STATE, D1_TOTALS)}
        if not force and all(store.is_complete(p, {"chain": chain}) for p in out.values()):
            skipped += 1
            continue
        want = months[i - 1] if i else ""
        if state_month != want:
            ledger.load_state(store.read(store.partition(D1_STATE, market=market, month=want)).to_pylist()
                              if want else [])
        _build_comet_month(settings, store, hour_index, ledger, month, nxt, chain, [p for p in paths.values()
                                                                                    if p.is_file()])
        state_month = month
        built += 1
    return {"market": market, "status": "built" if built else "skipped (complete)", "months_built": built,
            "months_skipped": skipped}


def _build_comet_month(settings, store, hour_index, ledger: CometLedger, month: str, nxt: str, chain: str,
                       inputs: list) -> None:
    ledger.reset_month()
    market = ledger.market
    tab = store.read(store.partition(R06, market=market, month=month), columns=_COLS)
    tab = tab.filter(pc.is_in(tab["event"], pa.array(_EVENTS)))
    order = np.lexsort((np.asarray(tab["log_index"].to_numpy(zero_copy_only=False)),
                        np.asarray(tab["block_number"].to_numpy(zero_copy_only=False))))
    tab = tab.take(pa.array(order))
    c = _cols(tab)
    meta, times = _meta(store, month)
    anchors = Anchors(_anchor_rows(store, market, [month, nxt]))
    first_accrual: dict[int, int] = {}
    for j in range(tab.num_rows):
        t = times.get(c["block_number"][j])
        if t is not None:
            h = c["hour_utc"][j]
            first_accrual[h] = min(first_accrual.get(h, t), t)
    flows: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    i, n = 0, tab.num_rows
    while i < n:
        e = i + 1
        while e < n and c["transaction_hash"][e] == c["transaction_hash"][i]:
            e += 1
        t = times.get(c["block_number"][i])
        if t is not None:
            flows[c["hour_utc"][i]].append((t, *_tx_flows(list(range(i, e)), c)))
        i = e
    paths, path_stats = _index_paths(flows, anchors)
    ledger.stats.update(path_stats)
    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
    start_t = to_unix(month_start(month))
    snaps = [(t, hour_index.block_before(t)) for t in
             hour_index.boundaries(start_t, min(to_unix(next_month_start(month)), hour_index.last_unix + 1))]
    k, i, n = 0, 0, tab.num_rows
    txs = 0
    while i < n:
        tx, block = c["transaction_hash"][i], c["block_number"][i]
        while k < len(snaps) and snaps[k][1] < block:
            ledger.snapshot(*snaps[k])
            k += 1
        e = i + 1
        while e < n and c["transaction_hash"][e] == tx:
            e += 1
        ledger.transaction(tx, list(range(i, e)), c, times, meta.get(tx), anchors, first_accrual, paths)
        txs += 1
        i = e
    while k < len(snaps):
        ledger.snapshot(*snaps[k])
        k += 1
    rows, totals = ledger.tables()
    params = {"market": market, "month": month, "chain": chain, "rules": RULES,
              "first_block": rng[0] if rng else None, "last_block": rng[1] if rng else None, "transactions": txs,
              "rows": rows.num_rows, "channels": dict(sorted(ledger.channels.items())),
              "stats": dict(sorted(ledger.stats.items())),
              "problems": {k2: v for k2, v in sorted(ledger.problems.items())}}
    store.write(rows, store.partition(D1, market=market, month=month), name="D1_ledger", params=params, inputs=inputs)
    small = {"market": market, "month": month, "chain": chain, "rules": RULES}
    store.write(ledger.state_table(), store.partition(D1_STATE, market=market, month=month), name="D1_state",
                params=small, inputs=inputs)
    store.write(totals, store.partition(D1_TOTALS, market=market, month=month), name="D1_hourly_totals",
                params=small, inputs=inputs)
    log.info("ledger %s %s: %d transactions, %d rows; index exact for %d events, interpolated for %d", market, month,
             txs, rows.num_rows, ledger.stats["events_exact_index"], ledger.stats["events_interpolated_index"])


def build_comet_ledger(settings, store, hour_index, markets: list[str], *, force: bool = False) -> list[dict]:
    from ch1runs.comet import CometRegistry

    registry = CometRegistry.from_store(store)
    return [build_comet_market(settings, store, hour_index, registry, m, force=force) for m in markets]


def reconcile_comet(store, market: str) -> dict[str, Any]:
    """Principals against R07's total supply base, hour by hour: hours, the largest share apart, the worst hour."""
    hours, worst, worst_at, beyond = 0, 0.0, None, 0
    for path in store.files(D1_TOTALS):
        if f"market={market}" not in path.parts:
            continue
        month = next(p.split("=", 1)[1] for p in path.parts if p.startswith("month="))
        tot = store.read(path, columns=["snapshot_utc", "scaled_total"])
        mine = {t: int(v) for t, v in zip(unix_seconds(tot["snapshot_utc"]).tolist(), tot["scaled_total"].to_pylist(),
                                          strict=True)}
        for a in _anchor_rows(store, market, [month]):
            if a["t"] not in mine or a["supply_base"] is None:
                continue
            hours += 1
            gap = abs(mine[a["t"]] - a["supply_base"]) / max(a["supply_base"], 1)
            beyond += gap > TOLERANCE
            if gap > worst:
                worst, worst_at = gap, a["t"]
    return {"market": market, "hours": hours, "max_share_apart": worst, "worst_hour": iso(worst_at) if worst_at else "",
            "hours_beyond_tolerance": beyond}
