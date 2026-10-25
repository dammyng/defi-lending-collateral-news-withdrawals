"""Chunk 8 (0.7.0): Compound v3 debt account by account, the debt part of the ledger for the five Comets.

A Comet stores each account's base balance as a signed principal; D1 holds its supply side, which the supply
Transfers show. Its debt side shows in no event of its own, but each transaction's borrowing and repayment
can be read from its events, as the supply ledger already reads them for the market's totals (`_tx_flows`):

* a Withdraw borrowed the part of its amount that no Transfer of supply from the same account shows;
* a Supply repaid the part of its amount that no Transfer of supply to the same account shows, and if such a
  Transfer follows, the account's debt was repaid in full first;
* an AbsorbDebt wiped the borrower's debt;
* a transfer of base between accounts (a burn of the sender's supply and a mint of the receiver's) whose two
  sides differ moved debt: the sender borrowed the difference, or the receiver repaid it. A burn or a mint with
  no other side names no one for that side: a receiver who repaid, or a sender who borrowed, that no event
  names (127 such transfers on the five markets, August 2022 to September 2026). Their amounts are kept apart,
  per market, as `unattributed`, so that the totals still add up.

Each change becomes principal at the borrow index of its moment, with Comet's own rounding (a debt's principal
is rounded up): the index the hour's replay of Comet's accrual gives (ledger_comet.py) when the replay ends on
R07's next indexes, or within NEAR (10^-9) of them, else interpolated between R07's two reads of the hour (then
off by at most the hour's growth); at the hour's last accrual, R07's own index. A repayment that comes within
that error of the whole debt clears it (as `supply(max)` does); a debt left smaller than its possible error is
set to zero (`rounding`). The principals, with the unattributed
amounts, add up to R07's total borrow base at every hour; `qa positions` checks it.

Tables (the D1 schema; token type `base_debt`, the change in the debt's principal positive for more debt):
derived/D1_comet_debt/market=…/month=…/, its month-end state derived/D1_comet_debt_state/…, and its totals at
every hour boundary derived/D1_comet_debt_totals/….
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.comet import R06
from ch1runs.ledger import D1_SCHEMA, DEC, LISTED
from ch1runs.ledger_comet import (
    _COLS,
    _EVENTS,
    DUST,
    EXACT_SHARE,
    SCALE,
    Anchors,
    _anchor_rows,
    _cols,
    _meta,
    _next_transfer,
    _opening,
    _replay,
    _tx_flows,
    _upgrades,
    month_paths,
)
from ch1runs.logs import month_block_range
from ch1runs.util import ZERO_ADDRESS, iso, iter_months, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.comet_debt")

DEBT = "derived/D1_comet_debt"
DEBT_STATE = "derived/D1_comet_debt_state"
DEBT_TOTALS = "derived/D1_comet_debt_totals"
RULES = 1
TOKEN_TYPE = "base_debt"
TOLERANCE = 1e-5     # qa positions: the summed principals against R07's total borrow base, as a share of it
DEFAULT_SHARE = 1e-4  # an index's possible error when the hour has no closing read
NEAR = 1e-9           # a replay of the hour's accruals ending this close to R07's indexes gives the hour's index

STATE_SCHEMA = pa.schema([
    pa.field("token", pa.string(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("scaled", DEC, nullable=False),
    pa.field("uncertainty", DEC, nullable=False),
])
TOTALS_SCHEMA = pa.schema([
    pa.field("snapshot_utc", pa.timestamp("s", tz="UTC"), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("token_type", pa.string(), nullable=False),
    pa.field("scaled_total", DEC, nullable=False),
    pa.field("unattributed", DEC, nullable=False),
])


def _tx_debts(idx: list[int], c: dict) -> list[tuple[int, str | None, int, str, bool]]:
    """One transaction's borrowing (+) and repayment (-), in base units, part by part: (row, account or None
    where no event names it, amount, channel, whether the account's whole debt went, in which case the amount is
    the whole debt as the contract held it). They follow `_tx_flows` rule for rule, less Comet's rounding (a
    supply Transfer is the present value of a principal, rounded down, so it can fall a unit or two short of
    the amount supplied or withdrawn without any debt moving)."""
    ev = [c["event"][j] for j in idx]
    out: list[tuple[int, str | None, int, str, bool]] = []
    used: set[int] = set()
    for pos, j in enumerate(idx):
        e = ev[pos]
        if e == "Supply":
            nxt = _next_transfer(idx, ev, pos, c, ZERO_ADDRESS, c["to_address"][j])
            part = int(c["amount"][nxt]) if nxt is not None else 0
            d = int(c["amount"][j]) - part
            if nxt is None and d:
                out.append((j, c["to_address"][j], -d, "repay", False))
            elif nxt is not None:  # supply follows: any debt was repaid first, in full
                out.append((j, c["to_address"][j], -(d if d > DUST else 0), "repay", True))
        elif e == "Withdraw":
            nxt = _next_transfer(idx, ev, pos, c, c["from_address"][j], ZERO_ADDRESS)
            part = int(c["amount"][nxt]) if nxt is not None else 0
            d = int(c["amount"][j]) - part
            if d > (DUST if nxt is not None else 0):
                out.append((j, c["from_address"][j], d, "borrow", False))
        elif e == "AbsorbDebt":
            nxt = _next_transfer(idx, ev, pos, c, ZERO_ADDRESS, c["borrower"][j])
            part = int(c["amount"][nxt]) if nxt is not None else 0
            paid = c["base_paid_out"][j]
            out.append((j, c["borrower"][j], -(int(paid) - part) if paid is not None else 0, "liquidation", True))
        else:
            continue
        if nxt is not None:
            used.add(nxt)
    for pos, j in enumerate(idx):
        if ev[pos] != "Transfer" or j in used:
            continue
        frm, to, v = c["from_address"][j], c["to_address"][j], int(c["amount"][j])
        if (frm == ZERO_ADDRESS) == (to == ZERO_ADDRESS):
            continue
        if to == ZERO_ADDRESS:
            nxt = idx[pos + 1] if pos + 1 < len(idx) else None
            if nxt is not None and ev[pos + 1] == "Transfer" and c["from_address"][nxt] == ZERO_ADDRESS:
                d = int(c["amount"][nxt]) - v
                if d > DUST:
                    out.append((j, frm, d, "transfer", False))  # the sender borrowed what its supply did not cover
                elif d < -DUST:  # the receiver repaid its whole debt first, then received supply
                    out.append((nxt, c["to_address"][nxt], d, "transfer", True))
                used.add(nxt)
            else:
                out.append((j, None, -v, "transfer", False))  # a receiver no event names repaid with it
        else:
            out.append((j, None, v, "transfer", False))  # a sender no event names borrowed it
    return out


def _borrow_paths(hours: dict[int, list[tuple]], anchors: Anchors,
                  upgrades: dict[int, list[tuple]] | None = None) -> dict[int, tuple[dict[int, int], float]]:
    """The borrow index at each accrual time of the hours whose replay of Comet's accrual ends on R07's next
    indexes: exactly (then every index of the hour is the contract's, and the share it may be off is 0), or within
    NEAR of them (a few units of 10^15, where an accrual no event shows or a unit of rounding was missed), which
    is still far closer than a line between two reads, above all after days without an accrual (a launch)."""
    out: dict[int, tuple[dict[int, int], float]] = {}
    for hour, flows in hours.items():
        left, right, own = anchors.around(hour)
        if left is None or right is None or not own or left["rate"] is None:
            continue
        times = sorted({f[0] for f in flows})
        if times[0] < left["accrued"] or right["accrued"] < times[-1]:
            continue
        switch, _start_ok = _opening(flows, left, right, (upgrades or {}).get(hour, []))
        replay = _replay(flows, left, right["accrued"], switch, right["curve"])
        if replay is None or replay[2].get(right["accrued"]) is None or not right["index"] or not right["borrow_index"]:
            continue
        apart = max(abs(replay[1] - right["index"]) / right["index"],
                    abs(replay[2][right["accrued"]] - right["borrow_index"]) / right["borrow_index"])
        if apart <= NEAR:
            out[hour] = (replay[2], apart)
    return out


class CometDebt:
    def __init__(self, market: str, comet: str, base: str):
        self.market, self.comet, self.base = market, comet, base
        self.debt: dict[str, list[int]] = {}  # account -> [debt principal, how many units it may be off by]
        self.unattributed = 0                 # principal of borrowing and repayment no event attributes
        self.reset_month()

    def reset_month(self) -> None:
        self.rows: dict[str, list] = {f.name: [] for f in D1_SCHEMA}
        self.totals: dict[str, list] = {f.name: [] for f in TOTALS_SCHEMA}
        self.stats: Counter = Counter()
        self.problems: dict[str, list] = defaultdict(list)

    def problem(self, kind: str, **detail) -> None:
        self.stats[kind] += 1
        if len(self.problems[kind]) < LISTED:
            self.problems[kind].append(detail)

    def load_state(self, rows: list[dict], unattributed: int = 0) -> None:
        self.debt = {r["owner"]: [int(r["scaled"]), int(r["uncertainty"] or 0)] for r in rows}
        self.unattributed = int(unattributed or 0)

    def state_table(self) -> pa.Table:
        owners = sorted(o for o, (p, _u) in self.debt.items() if p)
        return pa.table({"token": [self.comet] * len(owners), "owner": owners,
                         "scaled": pa.array([self.debt[o][0] for o in owners], DEC),
                         "uncertainty": pa.array([self.debt[o][1] for o in owners], DEC)}, schema=STATE_SCHEMA)

    def total(self) -> int:
        return sum(p for p, _u in self.debt.values())

    def snapshot(self, t: int, block: int) -> None:
        r = self.totals
        for name, value in (("snapshot_utc", t), ("block_number", block), ("reserve", self.base),
                            ("token", self.comet), ("token_type", TOKEN_TYPE),
                            ("scaled_total", self.total() + self.unattributed), ("unattributed", self.unattributed)):
            r[name].append(value)

    @staticmethod
    def borrow_index(t: int, hour: int, anchors: Anchors, paths: dict) -> tuple[int, bool, float]:
        """(borrow index, exact, how far it may be off as a share) at time t of an hour."""
        left, right, _own = anchors.around(hour)
        if right is not None and right["borrow_index"] is not None and t == right["accrued"]:
            return right["borrow_index"], True, 0.0  # the hour's last accrual: the index R07 read
        hp = paths.get(hour)
        if hp is not None and t in hp[0]:
            return hp[0][t], hp[1] == 0, hp[1]
        if left is None or left["borrow_index"] is None:
            if right is not None and right["borrow_index"] is not None:
                return right["borrow_index"], False, DEFAULT_SHARE
            return SCALE, left is None, 0.0  # before the market's first read the index starts at one
        lb, la = left["borrow_index"], left["accrued"]
        if right is not None and right["borrow_index"] is not None and right["accrued"] > la:
            rb, ra = right["borrow_index"], right["accrued"]
            share = max(rb - lb, 0) / lb
            if t >= ra:
                return rb, t == ra, share
            return lb + (rb - lb) * max(t - la, 0) // (ra - la), False, share
        return lb, False, DEFAULT_SHARE

    def transaction(self, tx: str, idx: list[int], c: dict, times: dict, meta, anchors: Anchors,
                    paths: dict) -> None:
        tx_from, tx_to = meta if meta else (None, None)
        first_row = len(self.rows["market"])
        for j, owner, amount, channel, whole in _tx_debts(idx, c):
            block = c["block_number"][j]
            t = times.get(block)
            if t is None:
                self.problem("no_time", tx=tx, block=block, log_index=c["log_index"][j])
                continue
            index, exact, share = self.borrow_index(t, c["hour_utc"][j], anchors, paths)
            if owner is None:
                p = -((-abs(amount) * SCALE) // index)
                self.unattributed += p if amount > 0 else -p
                self.stats["unattributed_borrow" if amount > 0 else "unattributed_repay"] += 1
                self.problem("unattributed", tx=tx, block=block, log_index=c["log_index"][j], amount=str(amount))
                continue
            slot = self.debt.setdefault(owner, [0, 0])
            p0, unc = slot
            pv0 = p0 * index // SCALE
            if amount > 0:
                p1 = -((-(pv0 + amount) * SCALE) // index)  # Comet rounds a debt's principal up
            else:
                repay = -amount
                tol = DUST + int(pv0 * max(share, EXACT_SHARE)) + unc * index // SCALE
                if whole:
                    # The contract's whole debt is known here: where the account's differs by more than its
                    # possible error, a transfer that named no one moved it, and the difference returns from the
                    # unattributed amounts.
                    gap = pv0 - repay
                    if abs(gap) > tol:
                        fix = -((-abs(gap) * SCALE) // index)
                        self.unattributed += fix if gap > 0 else -fix
                        self.stats["unattributed_resolved"] += 1
                    p1 = 0
                elif repay > pv0 + tol:  # Comet held more debt than these events gave the account
                    self.problem("repaid_without_debt" if p0 == 0 else "repaid_beyond_debt", tx=tx, block=block,
                                 owner=owner, channel=channel, amount=str(repay), debt=str(pv0))
                    self.unattributed -= -((-(repay - pv0) * SCALE) // index)
                    p1 = 0
                else:
                    p1 = 0 if repay + tol >= pv0 else -((-(pv0 - repay) * SCALE) // index)
            change = p1 - p0
            if change == 0:
                continue
            slot[0] = p1
            slot[1] = 0 if p1 == 0 else unc + (0 if exact else int(abs(change) * share) + 1)
            self._row(c, j, tx, owner, change, channel, index, exact, tx_from, tx_to)
            if 0 < slot[0] <= DUST + slot[1] and amount < 0:
                self._row(c, j, tx, owner, -slot[0], "rounding", index, exact, tx_from, tx_to, part=1)
                self.stats["rounding_corrections"] += 1
                slot[0], slot[1] = 0, 0
            self.stats["changes_exact_index" if exact else "changes_interpolated_index"] += 1
        r = self.rows
        for k in range(first_row, len(r["market"])):
            r["balance_after_tx"][k] = self.debt[r["owner"][k]][0]

    def _row(self, c, j, tx, owner, change, channel, index, exact, tx_from, tx_to, part=0) -> None:
        r = self.rows
        cp = (c["to_address"][j] if channel == "borrow" else c["from_address"][j] if channel == "repay"
              else c["absorber"][j] if channel == "liquidation" else None)
        for name, value in (("market", self.market), ("block_number", c["block_number"][j]),
                            ("hour_utc", c["hour_utc"][j]), ("transaction_hash", tx),
                            ("transaction_index", c["transaction_index"][j]), ("log_index", c["log_index"][j]),
                            ("part", part), ("reserve", self.base), ("token_type", TOKEN_TYPE), ("owner", owner),
                            ("channel", channel), ("scaled_change", change), ("index", index),
                            ("index_exact", exact), ("balance_after_tx", 0), ("counterparty", cp),
                            ("routed_via", None), ("event", c["event"][j]), ("tx_from", tx_from), ("tx_to", tx_to)):
            r[name].append(value)
        self.stats[f"{channel}_rows"] += 1

    def tables(self) -> tuple[pa.Table, pa.Table]:
        r = self.rows
        order = sorted(range(len(r["market"])), key=lambda k: (r["block_number"][k], r["log_index"][k], r["part"][k]))
        rows = pa.table({f.name: pa.array([r[f.name][k] for k in order], f.type) for f in D1_SCHEMA}, schema=D1_SCHEMA)
        totals = pa.table({f.name: pa.array(self.totals[f.name], f.type) for f in TOTALS_SCHEMA}, schema=TOTALS_SCHEMA)
        return rows, totals


def _chain(previous: str, market: str, month: str, inputs: dict) -> str:
    text = json.dumps({"previous": previous, "market": market, "month": month, "inputs": inputs, "rules": RULES,
                       "table": DEBT}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _build_month(store, hour_index, ledger: CometDebt, month: str, nxt: str, chain: str, inputs: list) -> None:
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
    flows: dict[int, list[tuple]] = defaultdict(list)
    spans: list[tuple[int, int]] = []
    i, n = 0, tab.num_rows
    while i < n:
        e = i + 1
        while e < n and c["transaction_hash"][e] == c["transaction_hash"][i]:
            e += 1
        spans.append((i, e))
        t = times.get(c["block_number"][i])
        if t is not None:
            flows[c["hour_utc"][i]].append((t, int(c["block_number"][i]), int(c["transaction_index"][i] or 0),
                                            *_tx_flows(list(range(i, e)), c)))
        i = e
    paths = _borrow_paths(flows, anchors, _upgrades(store, market, month, times))
    ledger.stats["hours_with_exact_borrow_index"] = sum(1 for _p, apart in paths.values() if apart == 0)
    ledger.stats["hours_with_replayed_borrow_index"] = sum(1 for _p, apart in paths.values() if apart)
    ledger.stats["hours_with_events"] = len(flows)
    start_t = to_unix(month_start(month))
    snaps = [(t, hour_index.block_before(t)) for t in
             hour_index.boundaries(start_t, min(to_unix(next_month_start(month)), hour_index.last_unix + 1))]
    k = 0
    for i, e in spans:
        block = c["block_number"][i]
        while k < len(snaps) and snaps[k][1] < block:
            ledger.snapshot(*snaps[k])
            k += 1
        tx = c["transaction_hash"][i]
        ledger.transaction(tx, list(range(i, e)), c, times, meta.get(tx), anchors, paths)
    while k < len(snaps):
        ledger.snapshot(*snaps[k])
        k += 1
    rows, totals = ledger.tables()
    rng = month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)
    params = {"market": market, "month": month, "chain": chain, "rules": RULES,
              "first_block": rng[0] if rng else None, "last_block": rng[1] if rng else None, "rows": rows.num_rows,
              "debtors_at_end": sum(1 for p, _u in ledger.debt.values() if p), "unattributed": str(ledger.unattributed),
              "stats": dict(sorted(ledger.stats.items())),
              "problems": {k2: v for k2, v in sorted(ledger.problems.items())}}
    store.write(rows, store.partition(DEBT, market=market, month=month), name="D1_comet_debt", params=params,
                inputs=inputs)
    store.write(ledger.state_table(), store.partition(DEBT_STATE, market=market, month=month),
                name="D1_comet_debt_state", params={"market": market, "month": month, "chain": chain, "rules": RULES,
                                                    "unattributed": str(ledger.unattributed)}, inputs=inputs)
    store.write(totals, store.partition(DEBT_TOTALS, market=market, month=month), name="D1_comet_debt_totals",
                params={"market": market, "month": month, "chain": chain, "rules": RULES}, inputs=inputs)
    log.info("Compound v3 debt %s %s: %d rows, %d debtors at the month's end, borrow index replayed in %d of %d hours "
             "with events (%d exactly)", market, month, rows.num_rows, params["debtors_at_end"], len(paths), len(flows),
             ledger.stats["hours_with_exact_borrow_index"])


def build_comet_debt_market(settings, store, hour_index, comet_registry, market: str, *,
                            force: bool = False) -> dict[str, Any]:
    row = comet_registry.market(market)
    if row is None:
        return {"market": market, "status": "not in the Compound v3 registry"}
    months = iter_months(settings.comet_history_start or settings.index_start, settings.extraction_end)
    present = [m for m in months if store.is_complete(store.partition(R06, market=market, month=m))]
    if not present:
        return {"market": market, "status": "no decoded logs (run `ch1runs comet-decode`)"}
    months = months[months.index(present[0]):]
    ledger = CometDebt(market, row["comet"], row["base_token"])
    chain, state_month, built, skipped = "", None, 0, 0
    for i, month in enumerate(months):
        nxt = next_month_start(month).strftime("%Y-%m")
        paths = month_paths(store, market, month)
        missing = [k for k in ("R06", "R07", "R13") if not paths[k].is_file()]
        if missing:
            raise SystemExit(f"{market} {month}: {', '.join(missing)} missing; run chunks 4 and 6 first")
        inputs = {k: store.manifest(p).get("sha256") for k, p in paths.items()}
        chain = _chain(chain, market, month, inputs)
        out = [store.partition(t, market=market, month=month) for t in (DEBT, DEBT_STATE, DEBT_TOTALS)]
        if not force and all(store.is_complete(p, {"chain": chain}) for p in out):
            skipped += 1
            continue
        want = months[i - 1] if i else ""
        if state_month != want:
            state = store.partition(DEBT_STATE, market=market, month=want) if want else None
            ledger.load_state(store.read(state).to_pylist() if state else [],
                              int(store.manifest(state).get("params", {}).get("unattributed", 0)) if state else 0)
        _build_month(store, hour_index, ledger, month, nxt, chain, [p for p in paths.values() if p.is_file()])
        state_month = month
        built += 1
    return {"market": market, "table": "D1_comet_debt", "status": "built" if built else "skipped (complete)",
            "months_built": built, "months_skipped": skipped}


def build_comet_debt(settings, store, hour_index, markets: list[str], *, force: bool = False) -> list[dict]:
    from ch1runs.comet import CometRegistry

    registry = CometRegistry.from_store(store)
    return [build_comet_debt_market(settings, store, hour_index, registry, m, force=force) for m in markets]


def reconcile_debt(store, market: str) -> dict[str, Any]:
    """The summed debt principals (with the unattributed amounts) against R07's total borrow base at every hour
    boundary: the largest gap as a share of the total (or of a thousandth of the supply base, if more) and its
    hour, and the hours beyond TOLERANCE."""
    series: list[tuple[int, int, int]] = []
    for path in store.files(DEBT_TOTALS):
        if f"market={market}" not in path.parts:
            continue
        c = _cols(store.read(path, columns=["snapshot_utc", "scaled_total", "unattributed"]))
        series += [(t, int(v), int(u)) for t, v, u in zip(c["snapshot_utc"], c["scaled_total"], c["unattributed"],
                                                          strict=True)]
    series.sort()
    months = sorted({iso(t)[:7] for t, _v, _u in series})
    anchors = [a for a in _anchor_rows(store, market, months) if a["borrow_base"] is not None]
    borrow = {a["t"]: a["borrow_base"] for a in anchors}
    # The gap as a share of the total borrow base, or of a thousandth of the supply base when hardly anything is
    # borrowed (a few units apart are then no measure of anything).
    floor = {a["t"]: (a["supply_base"] or 0) // 1000 for a in anchors}
    hours = beyond = 0
    worst, worst_at, unattributed = 0.0, None, 0
    for t, total, u in series:
        unattributed = u
        if t not in borrow:
            continue
        hours += 1
        share = abs(total - borrow[t]) / max(borrow[t], floor[t], 1)
        beyond += share > TOLERANCE
        if share > worst:
            worst, worst_at = share, t
    return {"market": market, "hours": hours, "max_share_apart": worst,
            "worst_hour": iso(worst_at) if worst_at else "", "hours_beyond_tolerance": beyond,
            "unattributed_at_end": unattributed}
