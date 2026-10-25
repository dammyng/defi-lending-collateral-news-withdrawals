"""Chunk 8: wallet status (D3), hour by hour: whether a wallet owed anything in the eight markets, and so
whether it was a pure supplier (A4).

A wallet's debt is the sum, over the eight markets, of what it owes in dollars: Aave-family variable debt (D2's
scaled amount at R05's normalised variable debt), stable debt (D2's principal) and Compound v3 base debt (D2's
principal at R07's borrow index), each at the oracle price of the market (R05) read at the start of the hour of
the transaction; Compound v3's base assets at Aave Core's oracle price (else SparkLend's, else Aave Prime's,
else a dollar for a stablecoin none of them lists). Debt is valued at the end of each transaction that changes
it in any of the markets, and a total under DUST_USD ($1) counts as none: the design's A4 counts any debt, and
the floor ignores the units that repayments leave behind (docs/decisions.md, 25 October 2026).

For each wallet and run of hours T with one status (the status at the hour's start, the end of block B(T)):

* has_debt: debt at the hour's start;
* debt_24h, debt_30d: debt at the hour's start or at the end of a transaction in the 24 hours (30 days)
  before it; pure = not debt_24h (A4: no debt in the 24 hours up to t, at transaction ends);
* pure_strict: the same without the $1 floor: no debt at all, however small, at the hour's start nor at the end
  of a transaction in the 24 hours before it (the robustness check of 25 October 2026, chunk 9);
* morpho_debt_24h: borrow shares in a Morpho Blue market (R19) at some time in the 24 hours up to the hour's
  start (A4's check: a flag, not part of `pure`);
* wallet_type: the wallet's R15 label at B(T) (null if R15 does not know it);
* first_supply_utc: the hour of its first supply in any of the eight markets (aTokens of the Aave-family
  markets, base supply of Compound v3; Compound v3 collateral is not supply), from each market's launch; null
  before it.

A wallet has rows for the hours in which it holds a position in one of the markets (any D2 row: supply, debt or
Compound v3 collateral) at the hour's start or at the end of one of the hour's transactions. Rows are filed by
month, from `extraction.state_start`, and cut at the month's ends. The months before are read too, unreported
(LEAD_IN_MONTHS, enough for the 30-day window to start full); their debt is valued at R05's first hour, since
R05 begins on `state_start`.

The table is rebuilt whole when any input changes (D2 of every market, R05, R07, R19, R15, the registries).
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

from ch1runs.comet import R07
from ch1runs.labels import R15
from ch1runs.ledger import LISTED
from ch1runs.morpho import R19
from ch1runs.positions import D2, market_months
from ch1runs.state import TABLE as R05
from ch1runs.util import iso, iter_months, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.wallet_status")

D3 = "derived/D3_wallet_status"
RULES = 2  # 2: pure_strict (chunk 9)
DUST_USD = 1.0
HOUR = 3600
WINDOW = 24 * HOUR
LONG_WINDOW = 30 * 24 * HOUR
LEAD_IN_MONTHS = 2
RAY = 10**27
COMET_INDEX_SCALE = 10**15
STABLECOINS = frozenset({"USDC", "USDT", "USDS", "DAI", "PYUSD", "USDe", "GHO"})
PRICE_SOURCES = ("aave_core", "sparklend", "aave_prime")  # whose oracle prices Compound v3's base assets
_TS = pa.timestamp("s", tz="UTC")

D3_SCHEMA = pa.schema([
    pa.field("wallet", pa.string(), nullable=False),
    pa.field("from_utc", _TS, nullable=False),
    pa.field("to_utc", _TS, nullable=False),
    pa.field("has_debt", pa.bool_(), nullable=False),
    pa.field("debt_24h", pa.bool_(), nullable=False),
    pa.field("debt_30d", pa.bool_(), nullable=False),
    pa.field("pure", pa.bool_(), nullable=False),
    pa.field("pure_strict", pa.bool_(), nullable=False),
    pa.field("morpho_debt_24h", pa.bool_(), nullable=False),
    pa.field("wallet_type", pa.string()),
    pa.field("first_supply_utc", _TS),
])
_D2_COLUMNS = ["owner", "reserve", "kind", "valid_from_block", "valid_from_tx", "valid_to_block", "valid_to_tx",
               "since_block", "supply", "variable_debt", "stable_debt"]


# ---------------------------------------------------------------------------- prices and indexes

class Valuer:
    """Dollars per unit of a debt position, by hour."""

    def __init__(self, store, aave_markets: list[str], comets: dict[str, dict], decimals: dict[tuple[str, str], int],
                 symbols: dict[tuple[str, str], str]):
        self.store, self.aave_markets, self.comets = store, aave_markets, comets
        self.decimals, self.symbols = decimals, symbols
        # (market, reserve) -> (hours, dollars per scaled variable unit, dollars per stable unit), for the month
        self.aave: dict[tuple[str, str], tuple[list[int], list[float], list[float]]] = {}
        self.index: dict[str, tuple[list[int], list[float]]] = {}  # comet market -> (hours, borrow index)
        self.first_aave: dict[tuple[str, str], tuple[float, float]] = {}
        self.first_index: dict[str, float] = {}
        self.last_aave: dict[tuple[str, str], tuple[float, float]] = {}
        self.last_index: dict[str, float] = {}
        self.stats: Counter = Counter()

    def _aave_rows(self, market: str, month: str) -> dict[str, list]:
        path = self.store.partition(R05, market=market, month=month)
        if not path.is_file():
            return {}
        t = self.store.read(path, columns=["snapshot_utc", "reserve", "normalized_variable_debt", "price",
                                           "base_currency_unit"])
        return {"t": [int(x.timestamp()) for x in t.column("snapshot_utc").to_pylist()],
                **{c: t.column(c).to_pylist() for c in ("reserve", "normalized_variable_debt", "price",
                                                        "base_currency_unit")}}

    def _factors(self, market: str, reserve: str, nvd, price, unit) -> tuple[float, float] | None:
        dec = self.decimals.get((market, reserve))
        if price is None or unit is None or dec is None or not int(unit):
            return None
        usd = int(price) / int(unit) / 10**dec
        return (usd * int(nvd) / RAY if nvd is not None else usd), usd

    def load_first(self, months: list[str]) -> None:
        """The first values R05 and R07 hold, for hours before they begin."""
        for market in self.aave_markets:
            for m in months:
                rows = self._aave_rows(market, m)
                for k, r in enumerate(rows.get("reserve", [])):
                    f = self._factors(market, r, rows["normalized_variable_debt"][k], rows["price"][k],
                                      rows["base_currency_unit"][k])
                    if f is not None:
                        self.first_aave.setdefault((market, r), f)
                if rows:
                    break
        for m in months:
            path = self.store.partition(R07, month=m)
            if path.is_file():
                t = self.store.read(path, columns=["market", "base_borrow_index"]).to_pydict()
                for market, bi in zip(t["market"], t["base_borrow_index"], strict=True):
                    if bi is not None and market in self.comets:
                        self.first_index.setdefault(market, int(bi) / COMET_INDEX_SCALE)
                if len(self.first_index) == len(self.comets):
                    break

    def load_month(self, month: str) -> None:
        for key, (_h, v, s) in self.aave.items():
            self.last_aave[key] = (v[-1], s[-1])
        for market, (_h, bi) in self.index.items():
            self.last_index[market] = bi[-1]
        self.aave, self.index = {}, {}
        grouped: dict[tuple[str, str], tuple[list, list, list]] = defaultdict(lambda: ([], [], []))
        for market in self.aave_markets:
            rows = self._aave_rows(market, month)
            for k, r in enumerate(rows.get("reserve", [])):
                f = self._factors(market, r, rows["normalized_variable_debt"][k], rows["price"][k],
                                  rows["base_currency_unit"][k])
                if f is None:
                    self.stats["r05_rows_without_price"] += 1
                    continue
                g = grouped[(market, r)]
                g[0].append(rows["t"][k])
                g[1].append(f[0])
                g[2].append(f[1])
        for key, (h, v, s) in grouped.items():
            order = sorted(range(len(h)), key=h.__getitem__)
            self.aave[key] = ([h[i] for i in order], [v[i] for i in order], [s[i] for i in order])
        path = self.store.partition(R07, month=month)
        if path.is_file():
            t = self.store.read(path, columns=["market", "snapshot_utc", "base_borrow_index"]).to_pydict()
            by: dict[str, list[tuple[int, float]]] = defaultdict(list)
            for market, ts, bi in zip(t["market"], t["snapshot_utc"], t["base_borrow_index"], strict=True):
                if bi is not None and market in self.comets:
                    by[market].append((int(ts.timestamp()), int(bi) / COMET_INDEX_SCALE))
            for market, pairs in by.items():
                pairs.sort()
                self.index[market] = ([p[0] for p in pairs], [p[1] for p in pairs])

    def aave_factors(self, market: str, reserve: str, hour: int) -> tuple[float, float] | None:
        """(dollars per scaled unit of variable debt, per unit of stable debt) at the start of `hour`."""
        got = self.aave.get((market, reserve))
        if got is not None:
            k = bisect.bisect_right(got[0], hour) - 1
            if k >= 0:
                return got[1][k], got[2][k]
        last = self.last_aave.get((market, reserve))
        if last is not None:
            return last
        first = self.first_aave.get((market, reserve))
        if first is not None:
            self.stats["valued_at_r05s_first_hour"] += 1
            return first
        if got is not None:  # listed in this hour: R05 reads it from the next
            self.stats["valued_at_the_reserves_first_read"] += 1
            return got[1][0], got[2][0]
        return None

    def base_price(self, market: str, hour: int) -> float | None:
        """Dollars per unit (the smallest) of a Compound v3 market's base asset at the start of `hour`."""
        c = self.comets[market]
        for source in PRICE_SOURCES:
            f = self.aave_factors(source, c["base_token"], hour)
            if f is not None:
                return f[1] * 10 ** self.decimals[(source, c["base_token"])] / 10 ** int(c["base_decimals"])
        if c.get("base_symbol") in STABLECOINS:
            self.stats["base_valued_at_a_dollar"] += 1
            return 1.0 / 10 ** int(c["base_decimals"])
        return None

    def comet_factor(self, market: str, hour: int) -> float | None:
        """Dollars per unit of Compound v3 base principal at the start of `hour`."""
        got = self.index.get(market)
        bi = None
        if got is not None:
            k = bisect.bisect_right(got[0], hour) - 1
            if k >= 0:
                bi = got[1][k]
        if bi is None:
            bi = self.last_index.get(market, self.first_index.get(market))
        price = self.base_price(market, hour)
        if bi is None or price is None:
            return None
        return bi * price


# ---------------------------------------------------------------------------- labels

class Types:
    """R15's label of each wallet by hour: the label at B(T) changes at T = hour of its first block + 1 hour."""

    def __init__(self, store, hour_index):
        self.starts: dict[str, list[int]] = {}
        self.types: dict[str, list[str]] = {}
        self.changes: list[tuple[int, str]] = []
        path = store.partition(R15)
        self.path = path if path.is_file() else None
        if self.path is None:
            return
        t = store.read(path, columns=["address", "interval", "valid_from_block", "type"]).to_pydict()
        order = sorted(range(len(t["address"])), key=lambda i: (t["address"][i], t["interval"][i]))
        lo, hi = int(hour_index.blocks[0]), int(hour_index.blocks[-1])
        inside = [t["valid_from_block"][i] for i in order
                  if t["valid_from_block"][i] is not None and lo < t["valid_from_block"][i] <= hi]
        hours = iter(hour_index.hour_of(np.array(inside, dtype=np.int64)).tolist()) if inside else iter(())
        for i in order:
            a, b = t["address"][i], t["valid_from_block"][i]
            if b is None or b <= lo:
                start = -(1 << 62)  # held from before the hour index begins
            elif b > hi:
                start = 1 << 62     # after it ends
            else:
                start = int(next(hours)) + HOUR
                self.changes.append((start, a))
            self.starts.setdefault(a, []).append(start)
            self.types.setdefault(a, []).append(t["type"][i])

    def at(self, wallet: str, hour: int) -> str | None:
        s = self.starts.get(wallet)
        if s is None:
            return None
        k = bisect.bisect_right(s, hour) - 1
        return self.types[wallet][max(k, 0)]


# ---------------------------------------------------------------------------- the status

class Status:
    """Every wallet's positions, debt and windows, run forward one transaction at a time."""

    def __init__(self, valuer: Valuer, types: Types):
        self.valuer, self.types = valuer, types
        self.held: dict[str, dict[tuple[str, str, str], tuple[int, int, int]]] = defaultdict(dict)  # market ->
        self.n_held: Counter = Counter()                                          # (owner, reserve, kind) -> amounts
        self.debts: dict[str, dict[tuple[str, str, str], tuple[int, int]]] = {}  # owner -> (market, reserve, kind)
        self.debt_on: set[str] = set()
        self.until24: dict[str, int] = {}
        self.until30: dict[str, int] = {}
        self.owing: set[str] = set()                 # any debt at all, however small (pure_strict)
        self.owing_until: dict[str, int] = {}
        self.shares: dict[tuple[str, str], int] = {}  # (borrower, Morpho market id) -> borrow shares
        self.morpho_n: Counter = Counter()            # borrower -> Morpho markets with shares
        self.morpho_until: dict[str, int] = {}
        self.first: dict[str, int] = {}
        self.runs: dict[str, list] = {}
        self.closed: list[tuple] = []
        self.pending: dict[int, set[str]] = defaultdict(set)
        self.seen: dict[str, tuple[int, tuple]] = {}
        self.stats: Counter = Counter()
        self.problems: dict[str, list] = defaultdict(list)
        for hour, wallet in types.changes:
            self.pending[hour].add(wallet)

    def problem(self, kind: str, **detail) -> None:
        self.stats[kind] += 1
        if len(self.problems[kind]) < LISTED:
            self.problems[kind].append(detail)

    # ------------------------------------------------------------ what a wallet looks like at an hour's start
    def status(self, w: str, t: int) -> tuple:
        on = w in self.debt_on
        d24 = on or self.until24.get(w, 0) > t
        d30 = on or self.until30.get(w, 0) > t
        m24 = self.morpho_n[w] > 0 or self.morpho_until.get(w, 0) > t
        first = self.first.get(w)
        owed24 = w in self.owing or self.owing_until.get(w, 0) > t
        return (on, d24, d30, m24, self.types.at(w, t), first if first is not None and first < t else None,
                owed24)

    def _close(self, w: str, t: int) -> None:
        run = self.runs.pop(w)
        if run[0] < t:
            self.closed.append((w, run[0], t, run[1]))

    def evaluate(self, t: int) -> None:
        for w in self.pending.pop(t, ()):
            if self.n_held[w] > 0:
                s = self.status(w, t)
                run = self.runs.get(w)
                if run is None:
                    self.runs[w] = [t, s]
                elif run[1] != s:
                    self._close(w, t)
                    self.runs[w] = [t, s]
            elif w in self.runs:
                self._close(w, t)

    # ------------------------------------------------------------ debt
    def value(self, w: str, hour: int) -> float:
        total = 0.0
        for (market, reserve, kind), (vd, sd) in self.debts.get(w, {}).items():
            if kind == "base":
                f = self.valuer.comet_factor(market, hour)
                if f is None:
                    self.problem("debt_without_price", wallet=w, market=market, hour=iso(hour))
                    return float("inf")
                total += vd * f
            else:
                g = self.valuer.aave_factors(market, reserve, hour)
                if g is None:
                    self.problem("debt_without_price", wallet=w, market=market, reserve=reserve, hour=iso(hour))
                    return float("inf")
                total += vd * g[0] + sd * g[1]
        return total

    def revalue(self, w: str, hour: int) -> None:
        if w in self.debts:
            self.owing.add(w)
        elif w in self.owing:
            self.owing.discard(w)
            self.owing_until[w] = hour + HOUR + WINDOW
            self.pending[self.owing_until[w]].add(w)
        on = self.value(w, hour) >= DUST_USD
        self.stats["valuations"] += 1
        if on and w not in self.debt_on:
            self.debt_on.add(w)
            self.stats["debt_episodes"] += 1
        elif not on and w in self.debt_on:
            self.debt_on.discard(w)
            self.until24[w] = hour + HOUR + WINDOW
            self.until30[w] = hour + HOUR + LONG_WINDOW
            self.pending[self.until24[w]].add(w)
            self.pending[self.until30[w]].add(w)

    # ------------------------------------------------------------ positions
    def set_position(self, market: str, key: tuple[str, str, str], values: tuple[int, int, int] | None,
                     hour: int) -> bool:
        """Open, change or close a position (owner, reserve, kind); True if the owner's debt changed."""
        owner, reserve, kind = key
        held = self.held[market]
        old = held.get(key)
        if values is None:
            if old is None:
                return False
            del held[key]
            self.n_held[owner] -= 1
            if not self.n_held[owner]:
                del self.n_held[owner]
        else:
            if old is None:
                self.n_held[owner] += 1
            held[key] = values
            if values[0] and kind != "collateral" and owner not in self.first:
                self.first[owner] = hour
        if kind == "collateral":
            return False
        was = (old[1], old[2]) if old else (0, 0)
        now = (values[1], values[2]) if values else (0, 0)
        if was == now:
            return False
        mine = self.debts.setdefault(owner, {})
        if now == (0, 0):
            mine.pop((market, reserve, kind), None)
            if not mine:
                del self.debts[owner]
        else:
            mine[(market, reserve, kind)] = now
        return True

    def transaction(self, events: list[tuple], hour: int) -> None:
        """One transaction's changes in every market (D2 rows that end, then rows that start) and in Morpho Blue."""
        for e in events:  # the status at the hour's start, before the wallet's first change in the hour
            w = e[4]
            if self.seen.get(w, (None,))[0] != hour:
                self.seen[w] = (hour, self.status(w, hour))
        final: dict[tuple[str, tuple[str, str, str]], tuple[int, int, int] | None] = {}
        ended: set = set()
        morpho = set()
        for e in events:
            if e[2] == 2:  # Morpho Blue: (block, tx, 2, market id, borrower, change)
                _b, _t, _o, mid, w, change = e
                before = self.shares.get((w, mid), 0)
                after = before + change
                if after < 0:
                    self.problem("morpho_shares_below_zero", borrower=w, market_id=mid)
                    after = 0
                if after:
                    self.shares[(w, mid)] = after
                else:
                    self.shares.pop((w, mid), None)
                if (before > 0) != (after > 0):
                    self.morpho_n[w] += 1 if after > 0 else -1
                    morpho.add(w)
                continue
            _b, _t, order, market, w, reserve, kind, values = e
            k = (market, (w, reserve, kind))
            if order == 0:
                if k[1] not in self.held[market]:
                    self.problem("closed_but_not_open", market=market, owner=w, reserve=reserve, kind=kind)
                ended.add(k)
                final[k] = None
            else:
                if k[1] in self.held[market] and k not in ended:
                    self.problem("opened_while_open", market=market, owner=w, reserve=reserve, kind=kind)
                final[k] = values
        debt = {key[0] for (market, key), values in final.items() if self.set_position(market, key, values, hour)}
        for w in debt:
            self.revalue(w, hour)
        for w in morpho:
            if self.morpho_n[w] <= 0:
                del self.morpho_n[w]
                self.morpho_until[w] = hour + HOUR + WINDOW
                self.pending[self.morpho_until[w]].add(w)
        for e in events:
            w = e[4]
            self.pending[hour + HOUR].add(w)
            if w not in self.runs and self.n_held[w] > 0:
                self.runs[w] = [hour, self.seen[w][1]]

    # ------------------------------------------------------------ months
    def begin_month(self, market: str, rows: dict[str, list], first_hour: int, hour_index) -> None:
        """A month's carried rows: the positions at its start, which must be those the previous month left."""
        carried, since = {}, {}
        for k in range(len(rows["owner"])):
            if rows["valid_from_tx"][k] == -1:
                key = (rows["owner"][k], rows["reserve"][k], rows["kind"][k])
                carried[key] = (int(rows["supply"][k]), int(rows["variable_debt"][k] or 0),
                                int(rows["stable_debt"][k] or 0))
                since[key] = rows["since_block"][k]
        late = [k for k, v in carried.items() if v[0] and k[2] != "collateral" and k[0] not in self.first]
        if late:  # supplying since before the months read, and not found in them (a first month read)
            hours = hour_index.hour_of(np.array([since[k] for k in late], dtype=np.int64)).tolist()
            for k, h in zip(late, hours, strict=True):
                self.first[k[0]] = min(self.first.get(k[0], int(h)), int(h))
        ours = self.held[market]
        if ours != carried:
            differ = [k for k in set(ours) | set(carried) if ours.get(k) != carried.get(k)]
            if ours:  # nothing is carried into the first month read
                self.problem("carried_rows_differ", market=market, positions=len(differ), first=list(differ[0]))
            changed = {k[0] for k in differ if self.set_position(market, k, carried.get(k), first_hour)}
            for w in changed:
                self.revalue(w, first_hour)
        for key in ours:
            self.pending[first_hour].add(key[0])

    def end_month(self, t: int) -> list[tuple]:
        for w in list(self.runs):
            self._close(w, t)
        self.seen = {}
        out, self.closed = self.closed, []
        return out


def _merge(runs: list[tuple]) -> list[tuple]:
    """Adjacent runs of one wallet with one status, joined."""
    runs.sort(key=lambda r: (r[0], r[1]))
    out: list[list] = []
    for w, a, b, s in runs:
        if out and out[-1][0] == w and out[-1][2] == a and out[-1][3] == s:
            out[-1][2] = b
        else:
            out.append([w, a, b, s])
    return [tuple(r) for r in out]


def _table(runs: list[tuple]) -> pa.Table:
    return pa.table({
        "wallet": [r[0] for r in runs],
        "from_utc": pa.array([r[1] for r in runs], pa.int64()).cast(_TS),
        "to_utc": pa.array([r[2] for r in runs], pa.int64()).cast(_TS),
        "has_debt": [r[3][0] for r in runs], "debt_24h": [r[3][1] for r in runs],
        "debt_30d": [r[3][2] for r in runs], "pure": [not r[3][1] for r in runs],
        "pure_strict": [not r[3][6] for r in runs],
        "morpho_debt_24h": [r[3][3] for r in runs], "wallet_type": pa.array([r[3][4] for r in runs], pa.string()),
        "first_supply_utc": pa.array([r[3][5] for r in runs], pa.int64()).cast(_TS),
    }, schema=D3_SCHEMA)


# ---------------------------------------------------------------------------- inputs

def _months(settings, store, markets: list[str]) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """(months read, months reported, each market's D2 months)."""
    have = {m: market_months(settings, store, m) for m in markets}
    have = {m: v for m, v in have.items() if v}
    if not have:
        raise SystemExit("D2 (position spells) missing: run `ch1runs positions` first")
    for market, months in have.items():
        missing = [m for m in months if not store.partition(D2, market=market, month=m).is_file()]
        if missing:
            raise SystemExit(f"D2 for {market} is missing {missing[0]}: run `ch1runs positions`")
    all_months = sorted({m for v in have.values() for m in v})
    report = [m for m in all_months if m >= settings.state_start.strftime("%Y-%m")]
    if not report:
        raise SystemExit("D2 ends before `extraction.state_start`: nothing to report in D3")
    first = report[0]
    lead = [m for m in all_months if m < first][-LEAD_IN_MONTHS:]
    return lead + report, report, have


def _d2_events(store, have: dict[str, list[str]], month: str) -> tuple[list[tuple], dict[str, dict]]:
    events: list[tuple] = []
    rows_by_market: dict[str, dict] = {}
    for market, months in have.items():
        if month not in months:
            continue
        r = store.read(store.partition(D2, market=market, month=month), columns=_D2_COLUMNS).to_pydict()
        rows_by_market[market] = r
        for k in range(len(r["owner"])):
            key = (market, r["owner"][k], r["reserve"][k], r["kind"][k])
            if r["valid_from_tx"][k] != -1:
                values = (int(r["supply"][k]), int(r["variable_debt"][k] or 0), int(r["stable_debt"][k] or 0))
                events.append((r["valid_from_block"][k], r["valid_from_tx"][k], 1, *key, values))
            if r["valid_to_block"][k] is not None:
                events.append((r["valid_to_block"][k], r["valid_to_tx"][k], 0, *key, None))
    return events, rows_by_market


def _morpho_events(store, month: str) -> list[tuple]:
    path = store.partition(R19, month=month)
    if not path.is_file():
        return []
    r = store.read(path, columns=["block_number", "transaction_index", "log_index", "market_id", "borrower",
                                  "borrow_shares_change"]).to_pydict()
    order = sorted(range(len(r["borrower"])), key=lambda k: (r["block_number"][k], r["log_index"][k]))
    return [(r["block_number"][k], r["transaction_index"][k] if r["transaction_index"][k] is not None else -2, 2,
             r["market_id"][k], r["borrower"][k], int(r["borrow_shares_change"][k])) for k in order]


def _first_supplies(store, have: dict[str, list[str]], before: str, hour_index) -> dict[str, int]:
    """Each wallet's first supply in the months before `before`: the hour of its first D2 row with supply."""
    best: dict[str, int] = {}
    for market, months in have.items():
        for m in months:
            if m >= before:
                break
            t = store.read(store.partition(D2, market=market, month=m),
                           columns=["owner", "kind", "supply", "valid_from_block", "valid_from_tx"])
            keep = pc.and_(pc.and_(pc.not_equal(t["kind"], "collateral"), pc.greater(t["supply"], 0)),
                           pc.greater_equal(t["valid_from_tx"], 0))
            g = t.filter(keep).group_by("owner").aggregate([("valid_from_block", "min")])
            for o, b in zip(g.column("owner").to_pylist(), g.column("valid_from_block_min").to_pylist(), strict=True):
                if o not in best or b < best[o]:
                    best[o] = b
    if not best:
        return {}
    owners = list(best)
    hours = hour_index.hour_of(np.array([best[o] for o in owners], dtype=np.int64)).tolist()
    return {o: int(h) for o, h in zip(owners, hours, strict=True)}


def _morpho_before(store, before: str) -> dict[tuple[str, str], int]:
    shares: dict[tuple[str, str], int] = defaultdict(int)
    for path in store.files(R19):
        m = path.parent.name.split("=")[1]
        if m >= before:
            continue
        r = store.read(path, columns=["market_id", "borrower", "borrow_shares_change"]).to_pydict()
        for mid, w, c in zip(r["market_id"], r["borrower"], r["borrow_shares_change"], strict=True):
            shares[(w, mid)] += int(c)
    return {k: v for k, v in shares.items() if v > 0}


def _registries(settings, store) -> tuple[dict, dict, dict]:
    decimals, symbols, comets = {}, {}, {}
    if settings.markets:
        from ch1runs.registry import Registry

        reg = Registry.from_store(store)
        for market in settings.markets:
            for r in reg.reserves(market):
                decimals[(market, r["reserve"])] = int(r["decimals"]) if r["decimals"] is not None else None
                symbols[(market, r["reserve"])] = r["symbol"]
    if settings.comets:
        from ch1runs.comet import MARKETS_FILE, CometRegistry

        if store.file(*MARKETS_FILE).is_file():
            reg = CometRegistry.from_store(store)
            for key in settings.comets:
                row = reg.market(key)
                if row is not None:
                    comets[key] = row
    return decimals, symbols, comets


def _digest(store, paths: list, extra: dict) -> str:
    items = sorted({store.relative(p): store.manifest(p).get("sha256") for p in paths}.items())
    text = json.dumps({"inputs": items, **extra}, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def input_paths(settings, store, read: list[str], have: dict[str, list[str]], comets: dict) -> list:
    paths = [store.partition(D2, market=mk, month=m) for mk, months in have.items() for m in months if m in read]
    paths += [store.partition(R05, market=mk, month=m) for mk in settings.markets for m in read]
    paths += [store.partition(R07, month=m) for m in read] if comets else []
    paths += [store.partition(R19, month=m) for m in iter_months(settings.index_start, settings.extraction_end)]
    paths += [store.partition(R15), store.file("registry", "reserves.parquet")]
    if comets:
        from ch1runs.comet import MARKETS_FILE

        paths.append(store.file(*MARKETS_FILE))
    return [p for p in paths if p.is_file()]


def _rules() -> dict:
    return {"rules": RULES, "dust_usd": DUST_USD, "window_hours": WINDOW // HOUR, "long_window_days":
            LONG_WINDOW // (24 * HOUR), "lead_in_months": LEAD_IN_MONTHS, "price_sources": list(PRICE_SOURCES),
            "stablecoins": sorted(STABLECOINS)}


# ---------------------------------------------------------------------------- the build

def build_wallet_status(settings, store, hour_index, *, force: bool = False) -> dict[str, Any]:
    markets = list(settings.markets) + list(settings.comets)
    read, report, have = _months(settings, store, markets)
    decimals, symbols, comets = _registries(settings, store)
    digest = _digest(store, input_paths(settings, store, read, have, comets), _rules())
    outs = {m: store.partition(D3, month=m) for m in report}
    if not force and all(store.is_complete(p, {"digest": digest}) for p in outs.values()):
        return {"table": "D3", "status": "skipped (complete)", "months": len(report)}
    valuer = Valuer(store, [m for m in settings.markets if m in have], comets, decimals, symbols)
    valuer.load_first(iter_months(settings.state_start, settings.extraction_end))
    types = Types(store, hour_index)
    status = Status(valuer, types)
    status.first = _first_supplies(store, have, read[0], hour_index)
    status.shares = _morpho_before(store, read[0])
    for w, _mid in status.shares:
        status.morpho_n[w] += 1
    totals: Counter = Counter()
    for month in read:
        lo = max(to_unix(month_start(month)), hour_index.first_unix)
        hi = to_unix(next_month_start(month))
        hours = hour_index.boundaries(lo, hi)
        if not hours:
            continue
        status.stats, status.problems, valuer.stats = Counter(), defaultdict(list), Counter()
        valuer.load_month(month)
        events, rows = _d2_events(store, have, month)
        for market, r in rows.items():
            status.begin_month(market, r, hours[0], hour_index)
        events += _morpho_events(store, month)
        events.sort(key=lambda e: (e[0], e[1], e[2]))
        at = hour_index.hour_of(np.array([e[0] for e in events], dtype=np.int64)).tolist() if events else []
        i, n = 0, len(events)
        for t in hours:
            status.evaluate(t)
            if i < n and at[i] < t:
                raise SystemExit(f"D3 {month}: a change at block {events[i][0]} lies before the hour it was read in")
            while i < n and at[i] == t:
                j = i + 1
                while j < n and events[j][0] == events[i][0] and events[j][1] == events[i][1]:
                    j += 1
                status.transaction(events[i:j], t)
                i = j
        if i < n:
            raise SystemExit(f"D3 {month}: changes after the month's last hour (block {events[i][0]}); "
                             "extend the hour index (`ch1runs hours`)")
        runs = _merge(status.end_month(min(hi, hours[-1] + HOUR)))
        if month not in outs:
            continue
        table = _table(runs)
        hours_held = sum(r[2] - r[1] for r in runs) // HOUR
        pure_hours = sum(r[2] - r[1] for r in runs if not r[3][1]) // HOUR
        strict_hours = sum(r[2] - r[1] for r in runs if not r[3][6]) // HOUR
        stats = dict(sorted((status.stats + valuer.stats).items()))
        params = {"month": month, "digest": digest, **_rules(), "rows": table.num_rows,
                  "wallets": len({r[0] for r in runs}), "wallet_hours": hours_held, "pure_wallet_hours": pure_hours,
                  "pure_strict_wallet_hours": strict_hours,
                  "debt_wallet_hours": sum(r[2] - r[1] for r in runs if r[3][0]) // HOUR,
                  "morpho_wallet_hours": sum(r[2] - r[1] for r in runs if r[3][3]) // HOUR,
                  "unlabelled_wallets": len({r[0] for r in runs if r[3][4] is None}),
                  "stats": stats, "problems": dict(status.problems)}
        store.write(table, outs[month], name="D3_wallet_status", params=params,
                    inputs=[store.partition(D2, market=mk, month=month) for mk in have if month in have[mk]])
        totals.update({k: v for k, v in status.stats.items() if k in status.problems})
        log.info("D3 %s: %d runs, %d wallets, %d wallet-hours, %.1f%% of them pure", month, table.num_rows,
                 params["wallets"], hours_held, 100 * pure_hours / max(hours_held, 1))
    return {"table": "D3", "status": "built", "months": len(report), "months_read_before": len(read) - len(report),
            "markets_without_ledger": [m for m in markets if m not in have], "problems": dict(totals)}


def status_at(table: pa.Table, wallet: str, hour: int) -> dict[str, Any] | None:
    """The status of `wallet` at the start of `hour` (unix seconds) from a month's D3 rows, if it has one."""
    for r in table.filter(pc.equal(table["wallet"], wallet)).to_pylist():
        if int(r["from_utc"].timestamp()) <= hour < int(r["to_utc"].timestamp()):
            return r
    return None
