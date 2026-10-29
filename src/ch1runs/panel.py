"""Chunk 9: the pool x hour panel (D6): state, suppliers and outcomes, with the pool list.

Decided on 25 October 2026 (docs/decisions.md, second table): the shocks are kept in a table of their
own (D6_shocks, shocks.py) and the outcomes in another (D6_outcomes), joined only by the analysis loader,
which shifts S1 by the secret number of days until gate G2; the checks on one table never read the other.

Pools: every Aave-family reserve that had borrowing switched on and something supplied at some hour from
`state_start`, and the five Compound v3 base assets (their collateral is never lent). D6_pools (built last)
classes each by the design's frozen rules, measured before the pool enters.

D6_state (`derived/D6_state/market=<m>/month=YYYY-MM/`), one row per pool and hour t = [T, T + 1 h):

* state at the hour's start (B(T); R05, R07): supply, borrows, utilisation (borrows / supply, the moderator),
  spare cash (the virtual balance from v3.1, else the aToken's balance; Compound v3: the base token it holds),
  the buffer (spare cash / supply; docs/decisions.md, 24 October, row 1) and one minus utilisation floored at
  zero (its robustness), the supply and borrow rates (a year's simple rate), the kink and the slope above it
  (Compound v3: the supply curve's), the rate regime (who set the curve last: R18's caller type), caps, flags,
  the uncovered loss (Aave's deficit; Compound v3's reserves below zero) as a share of supply, the same asset's
  best supply rate in the two other protocols and the gap to it, Sky's savings rates and their change in the
  hour, and the net issuance of USDC and USDT over the 24 hours before (R12);
* suppliers at the hour's start (D2, D3): the balance and number (holding $1 or more) of the pure suppliers
  and of each group (below), the ten largest pure balances, the coverage shortfall (their sum over spare
  cash, H1-S), the intermediated share (vaults, other contracts, treasuries and Sky's accounts, of all supply)
  and the hours of cover (spare cash over the median hourly withdrawal of the 90 days before);
* mechanisms in the hour (D1, D1_comet_debt): amounts withdrawn, deposited, borrowed and repaid by all
  wallets, debt repaid and collateral seized in liquidations, deficits recorded, and the change in utilisation
  over the hour split into the part from borrowing and the part from supply. Withdrawals and deposits are net of
  same-transaction round trips (below), whose withdrawals are kept apart (`withdrawn_round_trips`);
* exclusions: frozen or paused at any moment of the hour (R05 and R07 at both ends, R04 and R06 events within
  it), and governance actions on the pool in the hour (R18).

Groups (each wallet at the hour's start, D3 and its R15 type): `sky` (Sky's direct deposit modules and the
Spark Liquidity Layer), `treasury`; of the rest, `pure` (no debt of $1 or more in the 24 hours before: A4),
`pure_strict` (no debt at all), `pure_direct` (pure, without vaults and other contracts: the robustness check),
`pure_no_bots` (pure, without the wallets linked to the named MEV bots, D6_bot_links, bots.py: the falsification
test of 26 October, (a); a funder leaves only in the months in which it is known as one from another month) and
`levered` (the others).

D6_outcomes (`derived/D6_outcomes/market=<m>/month=YYYY-MM/`), one row per pool, hour and group, for the wallets
in the group at the start of hour t (the decisions of 25 October):

* `outflow_<h>h`: their withdrawals in hours t + 1 to t + h, each wallet's counted up to its balance at the
  start of hour t, as a share of their balance then (token units; h = 1, 6, 12, 24, 48, 72, 168, 12 and 48 from 29
  October 2026, for the design's figure over 1 to 48 hours); `outflow_24h_uncapped` without the cap. Levered
  wallets' withdrawals are net of the repayments the same wallet makes in the same transaction in the same market
  (shared out pro rata by dollar value when it withdraws from several pools);
* `outflow_24h_kept_out` (the robustness outcome of 26 October 2026, (b)): the 24-hour outflow without what each
  wallet puts back: each withdrawal counts only net of the deposits the same wallet makes into the same pool after
  it, in its hour or the 24 hours after (matched to the wallet's earliest withdrawals still open, first in first
  out, each deposit once), each wallet's counted up to its balance at the start of hour t. Its window runs to hour
  t + 48;
* `outflow_24h_with_failed` and `outflow_24h_with_failed_strict` (A5's check, decided with the author on 29 October
  2026): the 24-hour outflow with the withdrawals that failed for want of cash added (R14's calls to an Aave-family
  Pool that failed with `Panic(0x11)`, failed.cash_failures; a router's call counts for its transaction's sender
  when the router holds nothing in the pool). Each wallet counts once in the window, at its largest attempt in hours
  t + 1 to t + 24, net of what it withdrew from the pool from that window's first attempt's hour to the window's
  end, and up to its balance at the start of hour t, as in the outflow (an attempt at "all of it" so asks for the
  whole of it). The strict one counts only the attempts whose amount was above the pool's spare cash at the start of
  their hour ("all of it" states none: left out), netted from the same first attempt, so that it is never above the
  other. Compound v3, whose failed calls never asked for more than its
  spare cash, and the months without R14 have none: both equal `outflow_24h` there;
* `exit_share_24h`: the share of the group's wallets holding $1 or more that withdraw at least half their
  balance within the 24 hours (the design's wallet exits);
* `net_flow_24h`: deposits less withdrawals in hours t + 1 to t + 24 by the wallets in the group at the start of
  each hour of a flow (new depositors count), as a share of the group's balance at the start of hour t;
* `outflow_over_spare_24h`: the capped 24-hour withdrawals over spare cash at the start of hour t;
* `exits_by_borrowing_24h` (Aave-family pools, pure suppliers using the pool's asset as collateral): what they
  borrow in the market in hours t + 1 to t + 24, at most their balance, as a share of the pure balance;
* `outflow_24h_from_bar` (the design's 5-minute timing check; decided 25 October, row 94): twelve shares, the k-th
  counting the withdrawals from the k-th 5-minute bar of hour t (0 is :00 to :04) to the end of hour t + 24,
  each wallet's up to its balance at the start of hour t; a withdrawal is placed in its bar by its block's time
  (R13), and one whose block R13 lacks in bar 0. The analysis takes the bar of the hour's largest adverse move
  (D6_shocks' `adverse_bar`).

Round trips (decided 26 October 2026): a withdrawal counts only net of what the same wallet deposits back in the
same pool in the same transaction, and a deposit net of what it withdraws again in it; flash loans run through
the pools so (most of Aave Core's DAI withdrawals in the pilot window), and a wallet that does so has not
withdrawn. Every outcome and the hours of cover use the net amounts.

A window that runs past the data's last hour is left empty. Rows are filed by month; a month reads the next
month's first week for its windows. D6_state and D6_outcomes carry digests of their own (`digests`): a change to
the outcomes' rules rebuilds D6_outcomes and leaves D6_state as it is.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict, deque
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.bots import BOT_LINKS_FILE, BotLinks, build_bot_links
from ch1runs.comet_debt import DEBT as COMET_DEBT
from ch1runs.ledger import D1
from ch1runs.positions import D2, market_months
from ch1runs.prices_usd import in_months
from ch1runs.state import TABLE as R05
from ch1runs.util import iter_months, midnight_utc, month_key, month_start, next_month_start, to_unix, unix_seconds
from ch1runs.wallet_status import D3

log = logging.getLogger("ch1runs.panel")

D6_STATE = "derived/D6_state"
D6_OUTCOMES = "derived/D6_outcomes"
POOLS_FILE = ("derived", "D6_pools.parquet")
RULES = 4  # 2: the month's first hour from the previous month's D2 (25 October 2026); 3: round trips netted,
           # the 5-minute timing (26 October 2026); 4: the group `pure_no_bots` (26 October 2026, (a))
OUTCOME_RULES = 7  # D6_outcomes only: 5: `outflow_24h_kept_out`, net of what is put back (26 October 2026, (b));
                   # 6: the horizons of 12 and 48 hours, and A5's outflows with the failed withdrawals (29 October);
                   # 7: A5's strict outflow netted, like the other, from the window's first attempt of either kind
PUT_BACK_HOURS = 24  # a deposit puts a withdrawal back when it comes after it, in its hour or the 24 after
HOUR = 3600
BAR_SECONDS = 300
BARS = HOUR // BAR_SECONDS
DAY = 86400
HORIZONS = (1, 6, 12, 24, 48, 72, 168)   # 12 and 48 from 29 October 2026 (the design's figure over 1 to 48 hours)
STATE_HORIZONS = (1, 6, 24, 72, 168)     # those D6_state's digest has carried since 0.12.0: the state reads no outcome
LOOKAHEAD = max(HORIZONS)
A5_WINDOW = 24                           # A5's failed withdrawals count in the 24-hour outflow's window
COVER_HOURS = 90 * 24
COUNT_FLOOR_USD = 1.0
EXIT_SHARE = 0.5
GROUPS = ("pure", "pure_strict", "pure_direct", "pure_no_bots", "levered", "sky", "treasury")
SKY = frozenset({"d3m", "liquidity_layer"})
TREASURY = frozenset({"treasury"})
INDIRECT = frozenset({"vault", "contract"})
INTERMEDIATED = INDIRECT | TREASURY | SKY
SECONDS_PER_YEAR = 31_536_000
RAY = 1e27
COMET_SCALE = 1e15
PROTOCOL = {"aave_core": "aave", "aave_prime": "aave", "sparklend": "spark"}
PRICE_MARKETS = ("aave_core", "sparklend", "aave_prime")  # whose oracle prices a Compound v3 base asset (as D3)
CHUNK_HOURS = 48
_TS = pa.timestamp("s", tz="UTC")

STATE_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("reserve", pa.string(), nullable=False),
    pa.field("symbol", pa.string()), pa.field("hour_utc", _TS, nullable=False),
    *[pa.field(c, pa.float64()) for c in (
        "supply", "borrows", "utilisation", "spare_cash", "buffer", "buffer_floor", "price_usd", "supply_usd",
        "borrows_usd", "supply_rate", "borrow_rate", "kink", "slope2")],
    pa.field("rate_regime", pa.string()),
    *[pa.field(c, pa.float64()) for c in ("supply_cap", "borrow_cap")],
    *[pa.field(c, pa.bool_()) for c in ("borrowing_enabled", "frozen", "paused", "frozen_any", "paused_any",
                                         "governance_action")],
    *[pa.field(c, pa.float64()) for c in (
        "uncovered_loss_share", "rival_supply_rate", "rate_gap", "ssr", "dsr", "savings_rate_change",
        "net_issuance_24h",
        "pure_balance", "pure_top10", "coverage_shortfall", "intermediated_share", "hours_of_cover",
        "pure_strict_balance", "pure_direct_balance", "pure_no_bots_balance", "levered_balance", "sky_balance",
        "treasury_balance", "all_balance")],
    *[pa.field(c, pa.int64()) for c in ("pure_count", "pure_direct_count", "all_count", "unknown_status_wallets")],
    *[pa.field(c, pa.float64()) for c in (
        "withdrawn", "withdrawn_round_trips", "deposited", "borrowed", "repaid", "liquidated_debt",
        "liquidated_collateral",
        "deficit_created", "du_borrow", "du_supply")],
    *[pa.field(c, pa.int64()) for c in ("withdrawals", "liquidations")],
])
OUTCOME_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("reserve", pa.string(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False), pa.field("group", pa.string(), nullable=False),
    pa.field("balance", pa.float64()), pa.field("count", pa.int64()),
    *[pa.field(f"outflow_{h}h", pa.float64()) for h in HORIZONS],
    *[pa.field(c, pa.float64()) for c in ("outflow_24h_uncapped", "outflow_24h_kept_out", "outflow_24h_with_failed",
                                          "outflow_24h_with_failed_strict", "exit_share_24h", "net_flow_24h",
                                          "outflow_over_spare_24h", "exits_by_borrowing_24h")],
    pa.field("outflow_24h_from_bar", pa.list_(pa.float64())),
])


# ---------------------------------------------------------------------------- reading

def _num(col) -> np.ndarray:
    """A column of integers written as text, or numbers, or booleans, as floats (null as NaN)."""
    if pa.types.is_boolean(col.type):
        return np.asarray(pc.fill_null(col, False).to_numpy(zero_copy_only=False), dtype=float)
    if pa.types.is_string(col.type) or pa.types.is_large_string(col.type) or not pa.types.is_floating(col.type):
        col = pc.cast(col, pa.float64())
    return pc.fill_null(col, np.nan).to_numpy(zero_copy_only=False).astype(float)


def _positions(times: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    idx = np.searchsorted(times, t)
    ok = idx < len(times)
    ok[ok] &= times[idx[ok]] == t[ok]
    return idx, ok


def _months_of(lo: int, hi: int) -> tuple[str, str]:
    return month_key(lo), month_key(hi)


def hourly(store, table: str, times: np.ndarray, months: tuple[str, str], key: str, cols: list[str],
           market: str | None = None, flt: tuple[str, str] | None = None) -> dict[str, dict[str, np.ndarray]]:
    """A state table's columns by `key` (lower case), as arrays over `times` (NaN where absent)."""
    base = store.root / table
    paths = sorted((base / f"market={market}").glob("month=*/part-0.parquet")) if market else store.files(table)
    out: dict[str, dict[str, np.ndarray]] = {}
    for p in in_months(paths, months):
        read = ["snapshot_utc", key, *cols] + ([flt[0]] if flt and flt[0] not in cols else [])
        t = store.read(p, columns=list(dict.fromkeys(read)))
        if flt:
            t = t.filter(pc.equal(t[flt[0]], flt[1]))
        if t.num_rows == 0:
            continue
        idx, ok = _positions(times, unix_seconds(t.column("snapshot_utc")))
        keys = np.asarray([str(k).lower() for k in t.column(key).to_pylist()], dtype=object)
        values = {c: _num(t.column(c)) for c in cols if not pa.types.is_string(t.column(c).type)
                  or c not in ("rate_interface",)}
        for k in np.unique(keys[ok]):
            sel = ok & (keys == k)
            d = out.setdefault(k, {c: np.full(len(times), np.nan) for c in cols})
            for c, v in values.items():
                d[c][idx[sel]] = v[sel]
    return out


def _d1(store, market: str, months: list[str], cols: list[str], table: str = D1) -> pa.Table | None:
    tabs = []
    for m in months:
        p = store.partition(table, market=market, month=m)
        if p.is_file():
            tabs.append(store.read(p, columns=list(cols)))
    return pa.concat_tables(tabs) if tabs else None


# ---------------------------------------------------------------------------- the pools

def borrowable(settings, store, market: str) -> dict[str, str]:
    """Reserves of an Aave-family market with borrowing on and something supplied at some hour from
    `state_start` (reserve -> symbol)."""
    first = settings.state_start.strftime("%Y-%m")
    out: dict[str, str] = {}
    for p in sorted((store.root / R05 / f"market={market}").glob("month=*/part-0.parquet")):
        if p.parent.name.split("=")[1] < first:
            continue
        t = store.read(p, columns=["reserve", "symbol", "borrowing_enabled", "scaled_a_token_supply"])
        on = np.asarray(pc.fill_null(t.column("borrowing_enabled"), False).to_numpy(zero_copy_only=False), dtype=bool)
        sup = _num(t.column("scaled_a_token_supply")) > 0
        for r, s in set(zip(np.asarray(t.column("reserve").to_pylist())[on & sup].tolist(),
                            np.asarray(t.column("symbol").to_pylist())[on & sup].tolist(), strict=True)):
            out[r.lower()] = s
    return out


def present(store, market: str, frame, pools, comet: bool) -> list[str]:
    """The pools with state (R05; Compound v3: R07) at some hour of the frame or its look-ahead: those D6 has rows
    for that month."""
    times = frame.times
    span = _months_of(int(times[0]), int(times[-1]))
    if comet:
        from ch1runs.comet import R07

        return sorted(pools) if hourly(store, R07, times, span, "market", ["total_supply"],
                                       flt=("market", market)).get(market) else []
    have = hourly(store, R05, times, span, "reserve", ["decimals"], market=market)
    return [r for r in sorted(pools) if r in have]


# ---------------------------------------------------------------------------- one month's frame

class Frame:
    """The hours of one month (their starts T), their blocks B(T), and the look-ahead the windows need."""

    def __init__(self, settings, hour_index, month: str):
        self.month = month
        lo = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.state_start)), hour_index.first_unix)
        hi = min(to_unix(next_month_start(month)), to_unix(midnight_utc(settings.extraction_end)) + DAY)
        self.hours = np.asarray(hour_index.boundaries(lo, hi), dtype=np.int64)
        self.T0, self.H = lo, len(self.hours)
        self.last = int(hour_index.last_unix)            # the last boundary: windows end at or before it
        end = min(hi + (LOOKAHEAD + 1) * HOUR, self.last)
        self.times = np.asarray(hour_index.boundaries(lo, end + 1), dtype=np.int64)  # hours and look-ahead
        self.blocks = np.array([hour_index.block_before(int(t)) for t in self.times], dtype=np.int64)
        self.next_month = month_key(to_unix(next_month_start(month)))

    def index(self, seconds: np.ndarray) -> np.ndarray:
        return (np.asarray(seconds, dtype=np.int64) - self.T0) // HOUR

    def window_ok(self, h: int) -> np.ndarray:
        """Hours whose window t + 1 .. t + h ends at or before the data's last boundary."""
        return self.hours + (h + 1) * HOUR <= self.last


# ---------------------------------------------------------------------------- wallets' groups

TYPE_CODES = {t: i for i, t in enumerate(["", "plain", "safe", "erc4337_account", "eip7702_delegated", "proxy_wallet",
                                          "vault", "treasury", "exchange", "d3m", "liquidity_layer", "contract"])}


class Status:
    """D3's runs for the months read, looked up by wallet and hour."""

    def __init__(self, store, months: list[str], ids: dict[str, int], T0: int):
        links = BotLinks(store)
        self.links_present = links.present
        parts, linked = [], []
        for m in months:                               # D3's runs are cut at the month's ends
            if store.partition(D3, month=m).is_file():
                parts.append(store.read(store.partition(D3, month=m), columns=[
                    "wallet", "from_utc", "to_utc", "pure", "pure_strict", "debt_24h", "wallet_type"]))
                linked.append(links.linked(parts[-1].column("wallet"), m))
        t = pa.concat_tables(parts) if parts else None
        if t is None or t.num_rows == 0:
            self.key = self.wid = self.start = self.end = self.type = np.zeros(0, dtype=np.int64)
            self.pure = self.strict = self.debt = self.unlinked = np.zeros(0, dtype=bool)
            return
        w = np.array([ids.setdefault(x, len(ids)) for x in t.column("wallet").to_pylist()], dtype=np.int64)
        f = (unix_seconds(t.column("from_utc")) - T0) // HOUR
        e = (unix_seconds(t.column("to_utc")) - T0) // HOUR
        order = np.lexsort((f, w))
        self.wid, self.start, self.end = w[order], f[order], e[order]
        self.key = self.wid * (1 << 24) + (self.start + (1 << 20))
        self.pure = np.asarray(t.column("pure").to_numpy(zero_copy_only=False), dtype=bool)[order]
        self.strict = np.asarray(t.column("pure_strict").to_numpy(zero_copy_only=False), dtype=bool)[order] \
            if "pure_strict" in t.column_names else self.pure
        self.debt = np.asarray(t.column("debt_24h").to_numpy(zero_copy_only=False), dtype=bool)[order]
        self.type = np.array([TYPE_CODES.get(x or "", 0) for x in t.column("wallet_type").to_pylist()],
                             dtype=np.int64)[order]
        self.unlinked = ~np.concatenate(linked)[order]     # not linked to a named bot in the run's month

    def at(self, wid: np.ndarray, hour: np.ndarray) -> np.ndarray:
        """Index of the run holding (wallet, hour), -1 where none does."""
        wid, hour = np.asarray(wid, dtype=np.int64), np.asarray(hour, dtype=np.int64)
        if not len(self.key):
            return np.full(len(wid), -1)
        q = np.asarray(wid, dtype=np.int64) * (1 << 24) + (np.asarray(hour, dtype=np.int64) + (1 << 20))
        k = np.searchsorted(self.key, q, side="right") - 1
        ok = k >= 0
        ok[ok] &= (self.wid[k[ok]] == wid[ok]) & (self.end[k[ok]] > hour[ok])
        return np.where(ok, k, -1)

    def groups(self, k: np.ndarray) -> dict[str, np.ndarray]:
        """Group membership of run indexes `k` (-1: none)."""
        k = np.asarray(k, dtype=np.int64)
        has = k >= 0
        if not len(self.key):
            none = np.zeros(len(k), dtype=bool)
            return {g: none for g in (*GROUPS, "intermediated")}
        if not self.links_present:
            raise SystemExit("D6_bot_links is missing: run `ch1runs bot-links` (after `ch1runs transfers`)")
        kk = np.maximum(k, 0)
        typ = np.where(has, self.type[kk], 0)
        sky = has & np.isin(typ, [TYPE_CODES[x] for x in SKY])
        tre = has & (typ == TYPE_CODES["treasury"])
        rest = has & ~sky & ~tre
        pure = rest & self.pure[kk]
        return {"pure": pure, "pure_strict": rest & self.strict[kk],
                "pure_direct": pure & ~np.isin(typ, [TYPE_CODES[x] for x in INDIRECT]),
                "pure_no_bots": pure & self.unlinked[kk],
                "levered": rest & ~self.pure[kk], "sky": sky, "treasury": tre,
                "intermediated": has & np.isin(typ, [TYPE_CODES[x] for x in INTERMEDIATED])}


def pieces(store, market: str, month: str, frame: Frame, pools: list[str], ids: dict[str, int], status: Status,
           stats: Counter) -> dict[str, np.ndarray]:
    """Supply positions as pieces of hours with one balance and one status: pool, wallet, first hour, hour after
    the last, scaled balance (Aave; Compound v3: principal), collateral flag, status run.

    A month's D2 opens the positions it carries in at the block after B(month start); the state at the month's
    first hour, at B(month start) itself, is the end of the month before, so that hour is read from the previous
    month's file."""
    empty = {k: np.zeros(0, dtype=np.int64) for k in ("pool", "wid", "a", "b", "run")}
    empty.update(scaled=np.zeros(0), coll=np.zeros(0, dtype=bool))
    blocks = frame.blocks[: frame.H]
    # the hours whose state lies before this month's file: the first, when the frame starts with the month
    lo = to_unix(month_start(month))
    tail = 1 if frame.H and lo == frame.T0 else 0
    pool_of = {r: i for i, r in enumerate(pools)}
    cols = {k: [] for k in ("pool", "wid", "a", "b", "scaled", "coll")}
    for m, last in ((month_key(lo - 1), tail), (month, None)):
        p = store.partition(D2, market=market, month=m)
        if (last is not None and not last) or not p.is_file():
            continue
        t = store.read(p, columns=["owner", "reserve", "kind", "valid_from_block", "valid_to_block", "supply",
                                   "collateral_on"])
        t = t.filter(pc.and_(pc.is_in(t["kind"], pa.array(["reserve", "base"])), pc.greater(t["supply"], 0)))
        reserve = np.asarray([r.lower() for r in t.column("reserve").to_pylist()], dtype=object)
        pool = np.array([pool_of.get(r, -1) for r in reserve], dtype=np.int64)
        keep = pool >= 0
        t, pool = t.filter(pa.array(keep)), pool[keep]
        vf = t.column("valid_from_block").to_numpy(zero_copy_only=False)
        vt = pc.fill_null(t.column("valid_to_block"), np.iinfo(np.int64).max).to_numpy(zero_copy_only=False)
        a = np.searchsorted(blocks, vf, side="left")
        b = np.searchsorted(blocks, vt, side="left")
        if last is not None:
            b = np.minimum(b, last)
        else:
            a = np.maximum(a, tail)
        live = a < b
        cols["pool"].append(pool[live])
        cols["wid"].append(np.array([ids.setdefault(o, len(ids)) for o in
                                     np.asarray(t.column("owner").to_pylist(), dtype=object)[live].tolist()],
                                    dtype=np.int64))
        cols["a"].append(a[live])
        cols["b"].append(b[live])
        cols["scaled"].append(_num(t.column("supply"))[live])
        cols["coll"].append(np.asarray(pc.fill_null(t.column("collateral_on"), False)
                                       .to_numpy(zero_copy_only=False), dtype=bool)[live])
    if not cols["pool"]:
        return empty
    pool, wid, a, b, scaled, coll = (np.concatenate(cols[k]) for k in ("pool", "wid", "a", "b", "scaled", "coll"))
    # split each piece at the wallet's status changes (and where it has none: hours it holds no position at the
    # hour's start nor ends a transaction in it cannot carry a balance, so this is a guard)
    parts = []
    start = a.copy()
    todo = np.arange(len(a))
    while len(todo):
        h = start[todo]
        k = status.at(wid[todo], h)
        has = k >= 0
        stop = b[todo].copy()
        if has.any():
            stop[has] = np.minimum(stop[has], status.end[k[has]])
        if (~has).any():
            stats["pieces_without_status"] += int((~has).sum())
            q = wid[todo][~has] * (1 << 24) + (h[~has] + (1 << 20))
            nxt = np.searchsorted(status.key, q, side="right")
            ok = nxt < len(status.key)
            ok[ok] &= status.wid[nxt[ok]] == wid[todo][~has][ok]
            st = stop[~has]
            st[ok] = np.minimum(st[ok], status.start[nxt[ok]])
            stop[~has] = st
        parts.append((todo, h, stop, k))
        start[todo] = stop
        todo = todo[stop < b[todo]]
    if not parts:
        return empty
    idx = np.concatenate([x[0] for x in parts])
    return {"pool": pool[idx], "wid": wid[idx], "a": np.concatenate([x[1] for x in parts]),
            "b": np.concatenate([x[2] for x in parts]), "scaled": scaled[idx], "coll": coll[idx],
            "run": np.concatenate([x[3] for x in parts])}


def _spans_sum(a: np.ndarray, b: np.ndarray, v: np.ndarray, H: int) -> np.ndarray:
    """Sum over hours 0 .. H - 1 of values held over [a, b)."""
    d = np.zeros(H + 1)
    np.add.at(d, np.clip(a, 0, H), v)
    np.add.at(d, np.clip(b, 0, H), -v)
    return np.cumsum(d)[:H]


def _count_and_top(a, b, s, thr: np.ndarray, H: int, top: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """For each hour: how many pieces held there are at or above the hour's threshold, and (if top) the sum of
    the `top` largest."""
    count = np.zeros(H, dtype=np.int64)
    tops = np.zeros(H)
    for lo in range(0, H, CHUNK_HOURS):
        hi = min(H, lo + CHUNK_HOURS)
        sel = (a < hi) & (b > lo)
        if not sel.any():
            continue
        aa, bb, ss = a[sel], b[sel], s[sel]
        h = np.arange(lo, hi)[:, None]
        active = (aa[None, :] <= h) & (bb[None, :] > h)
        count[lo:hi] = (active & (ss[None, :] >= thr[lo:hi, None])).sum(axis=1)
        if top:
            vals = np.where(active, ss[None, :], 0.0)
            k = min(top, vals.shape[1])
            tops[lo:hi] = np.partition(vals, vals.shape[1] - k, axis=1)[:, -k:].sum(axis=1)
    return count, tops


# ---------------------------------------------------------------------------- events

def _amounts(t: pa.Table, decimals: dict[str, int], scale: float) -> np.ndarray:
    """Token amounts of ledger rows: |scaled change| x index / scale (stable debt: the change itself)."""
    ch = np.abs(_num(t.column("scaled_change")))
    ix = _num(t.column("index"))
    dec = np.array([10.0 ** decimals.get(r.lower(), 18) for r in t.column("reserve").to_pylist()])
    return np.where(np.isnan(ix), ch, ch * ix / scale) / dec


class Events:
    """The market's ledger rows for the months read: withdrawals, deposits, borrowing, repayments, liquidations
    and deficits, as arrays (hour index from the frame's first hour, wallet id, pool, tokens, dollars)."""

    COLS = ("block_number", "hour_utc", "transaction_hash", "log_index", "part", "reserve", "token_type", "owner",
            "channel", "scaled_change", "index")
    CHANNELS = ("withdrawal", "deposit", "borrow", "repay", "liquidation", "deficit")

    def __init__(self, store, market: str, months: list[str], frame: Frame, ids: dict[str, int], pools: list[str],
                 decimals: dict[str, int], usd: dict[str, np.ndarray], comet: bool):
        scale = COMET_SCALE if comet else RAY
        tabs = [t for t in (_d1(store, market, months, self.COLS),
                            _d1(store, market, months, self.COLS, COMET_DEBT) if comet else None) if t is not None]
        tabs = [x.filter(pc.is_in(x["channel"], pa.array(self.CHANNELS))) for x in tabs]
        t = pa.concat_tables(tabs) if tabs else None
        self.n = 0 if t is None else t.num_rows
        if not self.n:
            for k in ("hour", "wid", "pool", "tokens", "usd", "block", "txid", "log_index", "part"):
                setattr(self, k, np.zeros(0, dtype=float if k in ("tokens", "usd") else np.int64))
            self.channel = self.ttype = self.tx = self.owner = self.reserve = np.zeros(0, dtype=object)
            self.supply = self.debt = np.zeros(0, dtype=bool)
            return
        self.block = np.asarray(t.column("block_number").to_numpy(zero_copy_only=False), dtype=np.int64)
        self.log_index = np.asarray(t.column("log_index").to_numpy(zero_copy_only=False), dtype=np.int64)
        self.part = np.asarray(t.column("part").to_numpy(zero_copy_only=False), dtype=np.int64)
        self.owner = np.asarray([o.lower() for o in t.column("owner").to_pylist()], dtype=object)
        self.txid = np.asarray(pc.dictionary_encode(t.column("transaction_hash").combine_chunks()).indices
                               .to_numpy(zero_copy_only=False), dtype=np.int64)  # one code per transaction
        self.hour = frame.index(unix_seconds(t.column("hour_utc")))
        self.wid = np.array([ids.setdefault(o, len(ids)) for o in t.column("owner").to_pylist()], dtype=np.int64)
        reserve = [r.lower() for r in t.column("reserve").to_pylist()]
        pool_of = {r: i for i, r in enumerate(pools)}
        self.pool = np.array([pool_of.get(r, -1) for r in reserve], dtype=np.int64)
        self.channel = np.asarray(t.column("channel").to_pylist(), dtype=object)
        self.ttype = np.asarray(t.column("token_type").to_pylist(), dtype=object)
        self.tx = np.asarray(t.column("transaction_hash").to_pylist(), dtype=object)
        self.tokens = _amounts(t, decimals, scale)
        price = np.full(self.n, np.nan)
        hh = np.clip(self.hour, 0, len(frame.times) - 1)
        names, inv = np.unique(np.asarray(reserve, dtype=object), return_inverse=True)
        for i, r in enumerate(names):
            series = usd.get(r)
            if series is not None:
                sel = inv == i
                price[sel] = series[hh[sel]]
        self.usd = self.tokens * price
        self.supply = np.isin(self.ttype, ["atoken", "base"])
        self.debt = np.isin(self.ttype, ["vdebt", "sdebt", "base_debt"])

    def mask(self, channel: str, supply: bool) -> np.ndarray:
        return (self.channel == channel) & (self.supply if supply else self.debt)

    def round_trips(self) -> tuple[np.ndarray, np.ndarray]:
        """Same-transaction round trips (decided 26 October 2026). For each withdrawal row, the share of it that
        the same wallet does not deposit back in the same pool in the same transaction; for each deposit row, the
        share of it not withdrawn again in it; 1 for every other row. Shared out pro rata over the rows of one
        wallet, pool and transaction."""
        keep_w, keep_d = np.ones(self.n), np.ones(self.n)
        wd, dp = self.mask("withdrawal", True), self.mask("deposit", True)
        if not wd.any() or not dp.any():
            return keep_w, keep_d
        _k, kid = np.unique(np.stack([self.wid, self.pool, self.txid], axis=1), axis=0, return_inverse=True)
        kid = kid.ravel()
        tok = np.nan_to_num(self.tokens)
        drawn = np.bincount(kid[wd], weights=tok[wd], minlength=len(_k))
        put = np.bincount(kid[dp], weights=tok[dp], minlength=len(_k))
        both = (drawn > 0) & (put > 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            fw = np.where(both, np.clip(1.0 - put / drawn, 0.0, 1.0), 1.0)
            fd = np.where(both, np.clip(1.0 - drawn / put, 0.0, 1.0), 1.0)
        keep_w[wd], keep_d[dp] = fw[kid[wd]], fd[kid[dp]]
        return keep_w, keep_d

    def put_back(self, wd_tok: np.ndarray, dep_tok: np.ndarray, hours: int = PUT_BACK_HOURS) -> np.ndarray:
        """What is put back (decided 26 October 2026, (b)). For each withdrawal row, the share of it (`wd_tok`, net
        of same-transaction round trips) that the same wallet does not deposit back into the same pool after it, in
        its hour or the `hours` hours after (by block and log order within the hour); 1 for every other row. Each
        deposit (`dep_tok`, net of round trips) goes to the wallet's earliest withdrawals from the pool still open,
        first in first out, once: a withdrawal more than `hours` hours before it is closed, and what is left of the
        deposit is new money."""
        kept = np.ones(self.n)
        wd, dp = self.mask("withdrawal", True), self.mask("deposit", True)
        out = wd & (np.nan_to_num(wd_tok) > 0) & (self.pool >= 0)
        back = dp & (np.nan_to_num(dep_tok) > 0) & (self.pool >= 0)
        if not out.any() or not back.any():
            return kept
        key = self.wid * (int(self.pool.max()) + 1) + self.pool
        both = np.intersect1d(np.unique(key[out]), np.unique(key[back]))     # wallet-pools with both
        idx = np.flatnonzero((out | back) & np.isin(key, both))
        idx = idx[np.lexsort((self.part[idx], self.log_index[idx], self.block[idx], key[idx]))]
        k, is_w = key[idx], out[idx]
        amount = np.where(is_w, wd_tok[idx], dep_tok[idx]).astype(float)
        hour = self.hour[idx]
        left = np.where(is_w, amount, 0.0)                  # what is still out, for each withdrawal
        edges = np.flatnonzero(np.diff(k)) + 1
        for a, b in zip(np.r_[0, edges], np.r_[edges, len(idx)], strict=True):
            open_: deque[int] = deque()
            for j in range(a, b):
                if is_w[j]:
                    open_.append(j)
                    continue
                d = amount[j]
                while open_ and d > 0:
                    i = open_[0]
                    if hour[j] - hour[i] > hours:           # too long ago: it stays out
                        open_.popleft()
                        continue
                    take = min(d, left[i])
                    left[i] -= take
                    d -= take
                    if left[i] <= 1e-12 * amount[i]:
                        left[i] = 0.0
                        open_.popleft()
        w = idx[is_w]
        kept[w] = left[is_w] / amount[is_w]
        return kept

    def bars(self, blocks: np.ndarray, times: np.ndarray, T0: int) -> tuple[np.ndarray, np.ndarray]:
        """Each row's 5-minute bar within its hour (0 is :00 to :04, 11 is :55 to :59) by its block's time, from
        (blocks, times) sorted by block (R13); and whether the block was found. Rows of other blocks take bar 0."""
        bar = np.zeros(self.n, dtype=np.int64)
        if not self.n or not len(blocks):
            return bar, np.zeros(self.n, dtype=bool)
        k = np.clip(np.searchsorted(blocks, self.block), 0, len(blocks) - 1)
        found = blocks[k] == self.block
        b = (times[k] - (T0 + self.hour * HOUR)) // BAR_SECONDS
        return np.where(found, np.clip(b, 0, BARS - 1), 0).astype(np.int64), found

    def net_factor(self, keep: np.ndarray | None = None) -> np.ndarray:
        """For each withdrawal row: 1 less the share of the same wallet's withdrawals in the transaction (net of
        round trips: `keep`, from `round_trips`) that its repayments in it cover (in dollars, shared out pro rata
        over the pools it withdraws from); 1 elsewhere."""
        out = np.ones(self.n)
        wd = self.mask("withdrawal", True)
        rp = self.mask("repay", False)
        if not wd.any() or not rp.any():
            return out
        drawn_usd = np.nan_to_num(self.usd) * (keep if keep is not None else 1.0)
        key = np.array([f"{w}|{x}" for w, x in zip(self.wid, self.tx, strict=True)], dtype=object)
        repaid = defaultdict(float)
        for k, v in zip(key[rp], np.nan_to_num(self.usd[rp]), strict=True):
            repaid[k] += v
        drawn = defaultdict(float)
        for k, v in zip(key[wd], drawn_usd[wd], strict=True):
            drawn[k] += v
        for i in np.flatnonzero(wd):
            r = repaid.get(key[i], 0.0)
            if r > 0:
                d = drawn[key[i]]
                out[i] = max(0.0, 1.0 - r / d) if d > 0 else 0.0
        return out


# ---------------------------------------------------------------------------- outcomes of one pool

def _dense(rows: np.ndarray, cols: np.ndarray, values: np.ndarray, n: int, width: int) -> np.ndarray:
    m = np.zeros((n, width))
    ok = (cols >= 0) & (cols < width)
    np.add.at(m, (rows[ok], cols[ok]), values[ok])
    return m


def _held(rows: np.ndarray, a: np.ndarray, b: np.ndarray, values: np.ndarray, n: int, H: int) -> np.ndarray:
    """n x H: each row's value over the hours [a, b) it holds it (pieces of one row do not overlap)."""
    d = np.zeros((n, H + 1))
    np.add.at(d, (rows, np.clip(a, 0, H)), values)
    np.add.at(d, (rows, np.clip(b, 0, H)), -values)
    return np.cumsum(d, axis=1)[:, :H]


def pool_outcomes(frame: Frame, pc_: dict[str, np.ndarray], grp: dict[str, np.ndarray], conv: np.ndarray,
                  price: np.ndarray, spare: np.ndarray, balance: dict[str, np.ndarray], count: dict[str, np.ndarray],
                  wd: tuple[np.ndarray, ...], flows: tuple, borrows: tuple | None,
                  status: Status, chunk: int = 4000, failed: tuple | None = None) -> dict[str, dict[str, np.ndarray]]:
    """The outcomes of one pool, by group: arrays over the month's hours (NaN where a window runs past the data
    or the group holds nothing).

    pc_, grp: the pool's pieces and their groups; conv: tokens per scaled unit at each hour; price: dollars per
    token; wd: withdrawals net of round trips (wallet, hour, tokens, tokens also net of same-transaction
    repayments, 5-minute bar, and the two amounts without what the wallet puts back within 24 hours); flows:
    (wallet, hour, signed tokens) of deposits and withdrawals; borrows: (wallet, hour, dollars) in the market, or
    None; failed: A5's withdrawals that failed for want of cash (wallet, hour, tokens asked for, inf for "all of
    it", and whether above the hour's spare cash), or None."""
    H = frame.H
    width = H + LOOKAHEAD + 2
    out = {g: {} for g in GROUPS}
    num = {g: {h: np.zeros(H) for h in HORIZONS} for g in GROUPS}
    unc = {g: np.zeros(H) for g in GROUPS}
    kept_out = {g: np.zeros(H) for g in GROUPS}
    exits = {g: np.zeros(H) for g in GROUPS}
    from_bar = {g: np.zeros((H, BARS)) for g in GROUPS}   # what hour t's withdrawals from each bar on add
    w_wid, w_hour, w_tok, w_net, w_bar, k_tok, k_net = wd
    holders = np.unique(pc_["wid"])
    movers = np.intersect1d(np.unique(w_wid[(w_hour >= 0) & (w_hour < width)]), holders)  # hour 0: the timing
    floor = COUNT_FLOOR_USD / np.where(price[:H] > 0, price[:H], np.nan)  # tokens worth $1
    for lo in range(0, len(movers), chunk):
        sub = movers[lo: lo + chunk]
        n = len(sub)
        row_of = {w: i for i, w in enumerate(sub)}
        sel = np.isin(w_wid, sub)
        rows = np.array([row_of[w] for w in w_wid[sel]], dtype=np.int64)
        cs = np.zeros((n, width + 1))
        cs[:, 1:] = np.cumsum(_dense(rows, w_hour[sel], w_tok[sel], n, width), axis=1)
        csn = np.zeros((n, width + 1))
        csn[:, 1:] = np.cumsum(_dense(rows, w_hour[sel], w_net[sel], n, width), axis=1)
        csk = np.zeros((n, width + 1))                  # without what the wallet puts back within 24 hours
        csk[:, 1:] = np.cumsum(_dense(rows, w_hour[sel], k_tok[sel], n, width), axis=1)
        cskn = np.zeros((n, width + 1))
        cskn[:, 1:] = np.cumsum(_dense(rows, w_hour[sel], k_net[sel], n, width), axis=1)
        ps = np.isin(pc_["wid"], sub)
        prow = np.array([row_of[w] for w in pc_["wid"][ps]], dtype=np.int64)
        bal = _held(prow, pc_["a"][ps], pc_["b"][ps], pc_["scaled"][ps], n, H) * conv[None, :H]
        start = np.arange(H) + 1
        # the 5-minute timing: this chunk's withdrawals within the month's hours, by wallet-hour and bar
        idx = np.flatnonzero(sel)
        inh = (w_hour[idx] >= 0) & (w_hour[idx] < H)
        if inh.any():
            r_in, t_in, b_in = rows[inh], w_hour[idx[inh]], w_bar[idx[inh]]
            pairs, pid = np.unique(r_in * H + t_in, return_inverse=True)
            pid = pid.ravel()
            pr, pt = pairs // H, pairs % H
        for g in GROUPS:
            gm = _held(prow, pc_["a"][ps], pc_["b"][ps], grp[g][ps].astype(float), n, H) > 0.5
            if not gm.any():
                continue
            c = csn if g == "levered" else cs
            for h in HORIZONS:
                W = c[:, start + h] - c[:, start]
                num[g][h] += np.where(gm, np.minimum(W, bal), 0.0).sum(axis=0)
                if h == 24:
                    unc[g] += np.where(gm, W, 0.0).sum(axis=0)
                    ck = cskn if g == "levered" else csk
                    kept_out[g] += np.where(gm, np.minimum(ck[:, start + 24] - ck[:, start], bal), 0.0).sum(axis=0)
                    exits[g] += (gm & (bal > 0) & (bal >= floor[None, :]) & (EXIT_SHARE * bal <= W)).sum(axis=0)
                    if inh.any():
                        vals = (w_net if g == "levered" else w_tok)[idx[inh]]
                        m = np.zeros((len(pairs), BARS))
                        np.add.at(m, (pid, b_in), vals)
                        tail = np.cumsum(m[:, ::-1], axis=1)[:, ::-1]        # from bar k to the hour's end
                        w24, b_ = W[pr, pt], bal[pr, pt]
                        add = np.minimum(w24[:, None] + tail, b_[:, None]) - np.minimum(w24, b_)[:, None]
                        add[~(gm[pr, pt] & (b_ > 0))] = 0.0
                        np.add.at(from_bar[g], pt, add)
    add, add_strict = _a5_added(frame, pc_, grp, conv, wd, failed, holders, width)
    # net flow: deposits less withdrawals by the wallets in the group at each flow's hour
    f_wid, f_hour, f_tok = flows
    inside = (f_hour >= 1) & (f_hour < H + 25)
    k = status.at(f_wid[inside], f_hour[inside])
    fg = status.groups(k)
    for g in GROUPS:
        series = np.zeros(H + 26)
        np.add.at(series, f_hour[inside][fg[g]], f_tok[inside][fg[g]])
        cf = np.concatenate([[0.0], np.cumsum(series)])
        net = cf[np.arange(H) + 25] - cf[np.arange(H) + 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            out[g]["net_flow_24h"] = np.where((balance[g] > 0) & frame.window_ok(24), net / balance[g], np.nan)
    for g in GROUPS:
        b = balance[g]
        with np.errstate(divide="ignore", invalid="ignore"):
            for h in HORIZONS:
                out[g][f"outflow_{h}h"] = np.where((b > 0) & frame.window_ok(h), num[g][h] / b, np.nan)
            ok24 = frame.window_ok(24)
            out[g]["outflow_24h_uncapped"] = np.where((b > 0) & ok24, unc[g] / b, np.nan)
            out[g]["outflow_24h_kept_out"] = np.where((b > 0) & frame.window_ok(24 + PUT_BACK_HOURS),
                                                      kept_out[g] / b, np.nan)
            out[g]["outflow_24h_with_failed"] = np.where((b > 0) & ok24, (num[g][24] + add[g]) / b, np.nan)
            out[g]["outflow_24h_with_failed_strict"] = np.where((b > 0) & ok24, (num[g][24] + add_strict[g]) / b,
                                                                np.nan)
            out[g]["exit_share_24h"] = np.where((count[g] > 0) & ok24, exits[g] / np.maximum(count[g], 1), np.nan)
            out[g]["outflow_over_spare_24h"] = np.where((spare > 0) & ok24, num[g][24] / spare, np.nan)
            out[g]["outflow_24h_from_bar"] = np.where(((b > 0) & ok24)[:, None],
                                                      (num[g][24][:, None] + from_bar[g]) / b[:, None], np.nan)
        out[g]["exits_by_borrowing_24h"] = np.full(H, np.nan)
    # exits by borrowing: pure suppliers using the pool's asset as collateral, borrowing in the market
    if borrows is not None:
        b_wid, b_hour, b_usd = borrows
        pure_coll = grp["pure"] & pc_["coll"]
        holders = np.unique(pc_["wid"][pure_coll])
        takers = np.intersect1d(np.unique(b_wid[(b_hour >= 1) & (b_hour < H + 26)]), holders)
        total = np.zeros(H)
        for lo in range(0, len(takers), chunk):
            sub = takers[lo: lo + chunk]
            n = len(sub)
            row_of = {w: i for i, w in enumerate(sub)}
            sel = np.isin(b_wid, sub)
            rows = np.array([row_of[w] for w in b_wid[sel]], dtype=np.int64)
            cs = np.zeros((n, H + 27))
            cs[:, 1:] = np.cumsum(_dense(rows, b_hour[sel], np.nan_to_num(b_usd[sel]), n, H + 26), axis=1)
            ps = np.isin(pc_["wid"], sub) & pure_coll
            prow = np.array([row_of[w] for w in pc_["wid"][ps]], dtype=np.int64)
            bal = _held(prow, pc_["a"][ps], pc_["b"][ps], pc_["scaled"][ps], n, H) * conv[None, :H]
            start = np.arange(H) + 1
            with np.errstate(divide="ignore", invalid="ignore"):
                taken = (cs[:, start + 24] - cs[:, start]) / np.where(price[:H] > 0, price[:H], np.nan)[None, :]
            total += np.where(bal > 0, np.minimum(np.nan_to_num(taken), bal), 0.0).sum(axis=0)
        with np.errstate(divide="ignore", invalid="ignore"):
            out["pure"]["exits_by_borrowing_24h"] = np.where((balance["pure"] > 0) & frame.window_ok(24),
                                                             total / balance["pure"], np.nan)
    return out


def _a5_added(frame: Frame, pc_: dict[str, np.ndarray], grp: dict[str, np.ndarray], conv: np.ndarray,
              wd: tuple[np.ndarray, ...], failed: tuple | None, holders: np.ndarray,
              width: int) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """What A5's failed withdrawals add to each group's capped 24-hour withdrawals at each hour t (the module's head):
    for each wallet of the group at t that tried in hours t + 1 to t + 24, its largest attempt there, less what it
    withdrew from the pool from the window's first attempt's hour to t + 24, added to its withdrawals and capped at
    its balance at t, less the capped withdrawals alone. All the attempts, and those above the hour's spare cash; both
    are netted from the window's first attempt of either kind, so the second is never above the first."""
    H = frame.H
    add = {g: np.zeros(H) for g in GROUPS}
    add_strict = {g: np.zeros(H) for g in GROUPS}
    if failed is None or not len(failed[0]):
        return add, add_strict
    f_wid, f_hour, f_tok, f_strict = failed
    live = np.isin(f_wid, holders) & (f_hour >= 1) & (f_hour <= H - 1 + A5_WINDOW)   # in some hour's window
    failers = np.unique(f_wid[live])
    if not len(failers):
        return add, add_strict
    w_wid, w_hour, w_tok, w_net = wd[:4]
    n = len(failers)
    row_of = {w: i for i, w in enumerate(failers)}
    sel = np.isin(w_wid, failers)
    rows = np.array([row_of[w] for w in w_wid[sel]], dtype=np.int64)
    cum = {}
    for name, vals in (("tok", w_tok), ("net", w_net)):
        c = np.zeros((n, width + 1))
        c[:, 1:] = np.cumsum(_dense(rows, w_hour[sel], vals[sel], n, width), axis=1)
        cum[name] = c
    ps = np.isin(pc_["wid"], failers)
    prow = np.array([row_of[w] for w in pc_["wid"][ps]], dtype=np.int64)
    bal = _held(prow, pc_["a"][ps], pc_["b"][ps], pc_["scaled"][ps], n, H) * conv[None, :H]
    member = {g: _held(prow, pc_["a"][ps], pc_["b"][ps], grp[g][ps].astype(float), n, H) > 0.5 for g in GROUPS}
    start = np.arange(H) + 1
    fr = np.array([row_of[w] for w in f_wid[live]], dtype=np.int64)
    fh, ft, fs = f_hour[live], f_tok[live], f_strict[live]
    first = np.full((n, H), width, dtype=np.int64)              # the hour of the window's first attempt, any kind
    for r, h in zip(fr, fh, strict=True):
        lo, hi = max(0, int(h) - A5_WINDOW), min(H, int(h))      # the hours t with t + 1 <= h <= t + 24
        if lo < hi:
            first[r, lo:hi] = np.minimum(first[r, lo:hi], h)
    for pick, acc in ((np.ones(len(fr), dtype=bool), add), (fs, add_strict)):
        top = np.zeros((n, H))                                   # the largest attempt in the window of each hour
        for r, h, a in zip(fr[pick], fh[pick], ft[pick], strict=True):
            lo, hi = max(0, int(h) - A5_WINDOW), min(H, int(h))
            if lo < hi:
                top[r, lo:hi] = np.maximum(top[r, lo:hi], a)
        tried = top > 0
        if not tried.any():
            continue
        for g in GROUPS:
            c = cum["net"] if g == "levered" else cum["tok"]
            W = c[:, start + A5_WINDOW] - c[:, start]
            after = c[:, start + A5_WINDOW] - np.take_along_axis(c, np.minimum(first, width), axis=1)
            with np.errstate(invalid="ignore"):
                unmet = np.where(tried, np.maximum(0.0, top - after), 0.0)
                extra = np.minimum(W + unmet, bal) - np.minimum(W, bal)
            acc[g] += np.where(member[g] & tried, extra, 0.0).sum(axis=0)
    return add, add_strict


# ---------------------------------------------------------------------------- the month's context

AAVE_COLS = ["scaled_a_token_supply", "normalized_income", "scaled_variable_debt_supply", "normalized_variable_debt",
             "stable_debt_supply", "virtual_underlying_balance", "underlying_balance_of_a_token",
             "virtual_accounting_enabled", "price", "base_currency_unit", "decimals", "current_liquidity_rate",
             "current_variable_borrow_rate", "optimal_usage_ratio_ray", "variable_rate_slope2_ray",
             "supply_cap_tokens", "borrow_cap_tokens", "borrowing_enabled", "is_frozen", "is_paused", "deficit"]
COMET_COLS = ["total_supply", "total_borrow", "base_balance", "reserves", "supply_rate", "borrow_rate", "supply_kink",
              "supply_per_second_interest_rate_slope_high", "base_supply_index", "total_supply_base", "base_price",
              "withdraw_paused"]


def _r18(store) -> list[dict]:
    from ch1runs.governance import R18_ACTIONS

    path = store.partition(R18_ACTIONS)
    if not path.is_file():
        return []
    t = store.read(path, columns=["block_number", "markets", "reserves", "rate_change", "caller_type"])
    return sorted(t.to_pylist(), key=lambda r: r["block_number"])


def _regime(actions: list[dict], market: str, reserve: str, comet: bool, blocks: np.ndarray) -> np.ndarray:
    """Who set the pool's rate curve last, at the end of each block: R18's caller type of the latest action that
    changed it (vote, steward, risk_oracle, ...); None before any."""
    tag = f"{market}:{reserve}"
    mine = [r for r in actions if r["rate_change"] and (market in (r["markets"] or []) if comet
                                                       else tag in (r["reserves"] or []))]
    out = np.full(len(blocks), None, dtype=object)
    if not mine:
        return out
    b = np.array([r["block_number"] for r in mine], dtype=np.int64)
    k = np.searchsorted(b, blocks, side="right") - 1
    who = np.array([r["caller_type"] for r in mine], dtype=object)
    out[k >= 0] = who[k[k >= 0]]
    return out


def _touched(actions: list[dict], market: str, reserve: str, comet: bool, frame: Frame) -> np.ndarray:
    """Hours in which a governance action (R18) changed the pool's configuration."""
    tag = f"{market}:{reserve}"
    b = np.array([r["block_number"] for r in actions
                  if (market in (r["markets"] or []) if comet else tag in (r["reserves"] or []))], dtype=np.int64)
    lo, hi = frame.blocks[: frame.H], frame.blocks[1: frame.H + 1]
    if not len(b) or len(hi) < frame.H:
        return np.zeros(frame.H, dtype=bool)
    return np.searchsorted(b, hi, side="right") > np.searchsorted(b, lo, side="right")


def _events_in_hours(blocks_of_events: np.ndarray, frame: Frame) -> np.ndarray:
    """For each event block, the frame hour that holds it (B(T) < block <= B(T + 1 h)); -1 outside."""
    k = np.searchsorted(frame.blocks, blocks_of_events, side="left") - 1
    return np.where((k >= 0) & (k < frame.H), k, -1)


def _pauses(store, market: str, frame: Frame, comet: bool) -> dict[str, dict[str, np.ndarray]]:
    """Hours in which an event froze or paused a reserve (Aave: R04 `frozen`, `paused` set true) or paused
    withdrawals (Compound v3: R06 PauseAction with withdrawPaused): {reserve or market: {"frozen", "paused"}}."""
    out: dict[str, dict[str, np.ndarray]] = defaultdict(lambda: {"frozen": np.zeros(frame.H, dtype=bool),
                                                                  "paused": np.zeros(frame.H, dtype=bool)})
    months = (frame.month, frame.month)
    if comet:
        from ch1runs.comet import R06

        for p in in_months(sorted((store.root / R06 / f"market={market}").glob("month=*/part-0.parquet")), months):
            t = store.read(p, columns=["block_number", "event", "withdraw_paused"])
            t = t.filter(pc.and_(pc.equal(t["event"], "PauseAction"), pc.fill_null(t["withdraw_paused"], False)))
            k = _events_in_hours(t.column("block_number").to_numpy(zero_copy_only=False), frame)
            out[market]["paused"][k[k >= 0]] = True
        return out
    from ch1runs.emode import R04

    for p in in_months(sorted((store.root / R04 / f"market={market}").glob("month=*/part-0.parquet")), months):
        t = store.read(p, columns=["block_number", "asset", "parameter", "new_value"])
        t = t.filter(pc.and_(pc.is_in(t["parameter"], pa.array(["frozen", "paused"])),
                             pc.equal(t["new_value"], "true")))
        k = _events_in_hours(t.column("block_number").to_numpy(zero_copy_only=False), frame)
        for kk, a, what in zip(k, t.column("asset").to_pylist(), t.column("parameter").to_pylist(), strict=True):
            if kk >= 0 and a:
                out[a.lower()][what][kk] = True
    return out


def _issuance(store, settings, frame: Frame) -> dict[str, np.ndarray]:
    """USDC's and USDT's net issuance over the 24 hours before each hour's start, as a share of their supply
    then (R12): {token contract: array}."""
    from ch1runs.stablecoins import R12_SUPPLY, R12_TOTAL

    prev = month_key(frame.T0 - 1)
    lo = to_unix(month_start(prev))
    span = (frame.T0 - lo) // HOUR + frame.H + 1
    net: dict[str, np.ndarray] = {}
    for m in (prev, frame.month):
        p = store.partition(R12_SUPPLY, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=["contract", "hour_utc", "kind", "amount"])
        h = (unix_seconds(t.column("hour_utc")) - lo) // HOUR
        sign = np.array([1.0 if k == "mint" else -1.0 for k in t.column("kind").to_pylist()])
        amount = _num(t.column("amount")) * sign
        for c in set(t.column("contract").to_pylist()):
            sel = np.array([x == c for x in t.column("contract").to_pylist()]) & (h >= 0) & (h < span)
            arr = net.setdefault(c.lower(), np.zeros(span))
            np.add.at(arr, h[sel], amount[sel])
    base: dict[str, float] = {}
    p = store.partition(R12_TOTAL, month=prev)
    if p.is_file():
        for r in store.read(p).to_pylist():
            if r["read_ok"] and r["total_supply"] and to_unix(r["snapshot_utc"]) == lo:
                base[r["contract"].lower()] = float(r["total_supply"])
    out = {}
    for c, arr in net.items():
        if c not in base:
            continue
        cum = np.concatenate([[0.0], np.cumsum(arr)])          # net issued from `lo` to each boundary
        total = base[c] + cum                                   # supply at each boundary from `lo`
        idx = (frame.hours - lo) // HOUR                        # boundary T, counted from `lo`
        before = idx - 24
        ok = before >= 0
        v = np.full(frame.H, np.nan)
        v[ok] = (cum[idx[ok]] - cum[before[ok]]) / total[before[ok]]
        out[c] = v
    return out


def _savings(store, frame: Frame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Sky's savings rates at each hour's start (R09: DSR, SSR, yearly) and their change in the hour (R08: the
    SSR's where it exists, else the DSR's)."""
    from ch1runs.sky import R08, R09_SKY

    dsr, ssr, change = np.full(frame.H, np.nan), np.full(frame.H, np.nan), np.zeros(frame.H)
    p = store.partition(R09_SKY, month=frame.month)
    if p.is_file():
        t = store.read(p, columns=["snapshot_utc", "dsr_annual", "ssr_annual"])
        idx, ok = _positions(frame.hours, unix_seconds(t.column("snapshot_utc")))
        dsr[idx[ok]] = _num(t.column("dsr_annual"))[ok]
        ssr[idx[ok]] = _num(t.column("ssr_annual"))[ok]
    p = store.partition(R08)
    if p.is_file():
        t = store.read(p, columns=["rate", "hour_utc", "old_annual_rate", "new_annual_rate"])
        idx, ok = _positions(frame.hours, unix_seconds(t.column("hour_utc")))
        d = _num(t.column("new_annual_rate")) - _num(t.column("old_annual_rate"))
        rate = np.asarray(t.column("rate").to_pylist(), dtype=object)
        for i in np.flatnonzero(ok):
            h = idx[i]
            if rate[i] == "ssr" or np.isnan(ssr[h]):
                change[h] += 0.0 if np.isnan(d[i]) else d[i]
    return dsr, ssr, change


def _rival_rates(settings, store, frame: Frame, comets: dict) -> dict[tuple[str, str], np.ndarray]:
    """Supply rates (a year's simple rate) of every pool at each hour's start, by (protocol, asset)."""
    from ch1runs.comet import R07

    months = (frame.month, frame.month)
    out: dict[tuple[str, str], list[np.ndarray]] = defaultdict(list)
    for market in settings.markets:
        rates = hourly(store, R05, frame.hours, months, "reserve", ["current_liquidity_rate"], market=market)
        for r, d in rates.items():
            out[(PROTOCOL.get(market, market), r)].append(d["current_liquidity_rate"] / RAY)
    for market, row in comets.items():
        d = hourly(store, R07, frame.hours, months, "market", ["supply_rate"], flt=("market", market)).get(market)
        if d is not None:
            out[("compound", row["base_token"].lower())].append(d["supply_rate"] * SECONDS_PER_YEAR / 1e18)
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return {k: np.nanmax(np.vstack(v), axis=0) for k, v in out.items()}


def _cover(events: Events, pool: int, frame: Frame, tokens: np.ndarray) -> np.ndarray:
    """The median hourly withdrawal (all wallets, tokens net of round trips) of the 90 days before each hour's
    start."""
    sel = (events.pool == pool) & events.mask("withdrawal", True)
    h = events.hour[sel] + COVER_HOURS
    series = np.zeros(COVER_HOURS + frame.H)
    ok = (h >= 0) & (h < len(series))
    np.add.at(series, h[ok], tokens[sel][ok])
    win = np.lib.stride_tricks.sliding_window_view(series, COVER_HOURS)[: frame.H]
    return np.median(win, axis=1)


# ---------------------------------------------------------------------------- one market-month

def _months_back(month: str, n: int) -> list[str]:
    out = [month]
    for _ in range(n):
        out.insert(0, month_key(to_unix(month_start(out[0])) - 1))
    return out


def month_inputs(settings, store, market: str, month: str, comet: dict | None) -> list:
    from ch1runs.comet import MARKETS_FILE, R06, R07
    from ch1runs.emode import R04
    from ch1runs.governance import R18_ACTIONS
    from ch1runs.sky import R08, R09_SKY
    from ch1runs.stablecoins import R12_SUPPLY, R12_TOTAL
    from ch1runs.tx_meta import R13

    nxt = month_key(to_unix(next_month_start(month)))
    prev = month_key(to_unix(month_start(month)) - 1)
    back = [*_months_back(month, 3), nxt]
    paths = [store.partition(D2, market=market, month=m) for m in (prev, month)]
    paths += [store.partition(D3, month=m) for m in (month, nxt)]
    paths += [store.partition(D1, market=market, month=m) for m in back]
    if comet:
        paths += [store.partition(COMET_DEBT, market=market, month=m) for m in back]
        paths += [store.partition(R07, month=m) for m in (month, nxt)]
        paths += [store.partition(R06, market=market, month=month), store.file(*MARKETS_FILE)]
    else:
        paths += [store.partition(R04, market=market, month=month)]
    paths += [store.partition(R05, market=m, month=mo) for m in settings.markets for mo in (month, nxt)]
    if settings.comets and not comet:
        paths += [store.partition(R07, month=month)]
    paths += [store.partition(R18_ACTIONS), store.partition(R08), store.partition(R09_SKY, month=month)]
    paths += [store.partition(R12_SUPPLY, month=m) for m in (prev, month)] + [store.partition(R12_TOTAL, month=prev)]
    paths.append(store.partition(R13, month=month))            # the blocks' times, for the 5-minute timing
    paths.append(store.file("registry", "reserves.parquet"))
    paths.append(store.file(*BOT_LINKS_FILE))                   # the group `pure_no_bots`
    return [p for p in dict.fromkeys(paths) if p.is_file()]


def _block_times(store, month: str) -> tuple[np.ndarray, np.ndarray]:
    """The month's blocks with a lending log, sorted, and their times (R13)."""
    from ch1runs.tx_meta import R13

    p = store.partition(R13, month=month)
    if not p.is_file():
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    t = store.read(p, columns=["block_number", "block_timestamp"])
    b = np.asarray(t.column("block_number").to_numpy(zero_copy_only=False), dtype=np.int64)
    blocks, first = np.unique(b, return_index=True)
    return blocks, unix_seconds(t.column("block_timestamp"))[first]


def _digest(store, paths: list, extra: dict) -> str:
    items = sorted({store.relative(p): store.manifest(p).get("sha256") for p in paths}.items())
    return hashlib.sha256(json.dumps({"inputs": items, **extra}, sort_keys=True, default=str).encode()).hexdigest()


def _rules() -> dict:
    return {"rules": RULES, "horizons": list(STATE_HORIZONS), "cover_hours": COVER_HOURS,
            "count_floor_usd": COUNT_FLOOR_USD,
            "exit_share": EXIT_SHARE, "groups": list(GROUPS)}


def _outcome_rules() -> dict:
    return {"outcome_rules": OUTCOME_RULES, "put_back_hours": PUT_BACK_HOURS, "outcome_horizons": list(HORIZONS),
            "a5": "R14's Panic(0x11) on the Aave-family Pools; once a window at the largest attempt, net of the "
                  "withdrawals from its first hour, capped; strict: above the hour's spare cash"}


def digests(store, paths: list, market: str, month: str, pools, outcome_paths: list = ()) -> tuple[str, str]:
    """The digests of a market-month's D6_state and D6_outcomes. The state's is the one it has had since 0.12.0,
    so that a change to the outcomes' rules alone (`OUTCOME_RULES`) or to their own inputs (`outcome_paths`: R14,
    for A5) rebuilds D6_outcomes and leaves D6_state as it is; the outcomes' adds their own rules."""
    base = {**_rules(), "market": market, "month": month, "pools": sorted(pools)}
    return _digest(store, paths, base), _digest(store, [*paths, *outcome_paths], {**base, **_outcome_rules()})


def a5_inputs(store, month: str, next_month: str) -> list:
    """R14's partitions for a month's outcomes and their look-ahead (A5)."""
    from ch1runs.failed import R14

    return [p for p in (store.partition(R14, month=m) for m in (month, next_month)) if p.is_file()]


def _failed_calls(store, market: str, frame, ids: dict[str, int], pools: list[str],
                  decimals: dict[str, int]) -> dict[str, np.ndarray] | None:
    """A5's withdrawals that failed for want of cash in the month and its look-ahead (failed.cash_failures), as
    arrays: pool, owner and sender (wallet ids), hour index and the tokens asked for (inf for "all of it")."""
    from ch1runs.failed import cash_failures

    t = cash_failures(store, market, [frame.month, frame.next_month])
    if t is None or t.num_rows == 0:
        return None
    pool_of = {r: i for i, r in enumerate(pools)}
    asset = [(a or "").lower() for a in t.column("asset").to_pylist()]
    every = np.asarray(pc.fill_null(t.column("withdraw_all"), False).to_numpy(zero_copy_only=False), dtype=bool)
    tokens = np.array([np.inf if e else (int(a) / 10.0 ** decimals.get(r, 18) if a is not None else np.nan)
                       for a, e, r in zip(t.column("amount").to_pylist(), every, asset, strict=True)], dtype=float)
    pool = np.array([pool_of.get(r, -1) for r in asset], dtype=np.int64)
    ok = (pool >= 0) & ~np.isnan(tokens)
    return {"pool": pool[ok],
            "owner": np.array([ids.setdefault((o or "").lower(), len(ids)) for o in t.column("owner").to_pylist()],
                              dtype=np.int64)[ok],
            "sender": np.array([ids.setdefault((s or "").lower(), len(ids)) for s in t.column("sender").to_pylist()],
                               dtype=np.int64)[ok],
            "hour": frame.index(unix_seconds(t.column("block_timestamp")))[ok], "tokens": tokens[ok]}


def _table(cols: dict[str, list], schema: pa.Schema) -> pa.Table:
    data = {}
    for f in schema:
        parts = cols.get(f.name, [])
        if f.name == "hour_utc":
            data[f.name] = pa.array(np.concatenate(parts) if parts else np.zeros(0, dtype=np.int64),
                                    pa.int64()).cast(_TS)
        elif pa.types.is_string(f.type):
            data[f.name] = pa.array([x for p in parts for x in p], pa.string())
        elif pa.types.is_boolean(f.type):
            data[f.name] = pa.array(np.concatenate(parts) if parts else np.zeros(0, dtype=bool), pa.bool_())
        elif pa.types.is_integer(f.type):
            data[f.name] = pa.array(np.concatenate(parts).astype(np.int64) if parts else np.zeros(0, dtype=np.int64),
                                    pa.int64())
        elif pa.types.is_list(f.type):
            x = np.concatenate(parts).astype(float) if parts else np.zeros((0, BARS))
            ok = np.isfinite(x).all(axis=1)
            data[f.name] = pa.array([r.tolist() if o else None for r, o in zip(x, ok, strict=True)], f.type)
        else:
            x = np.concatenate(parts).astype(float) if parts else np.zeros(0)
            data[f.name] = pa.array(x, pa.float64(), mask=~np.isfinite(x))
    return pa.table(data, schema=schema)


def build_month(settings, store, hour_index, market: str, month: str, pools: dict[str, str], *,
                comet: dict | None = None, comets: dict | None = None, actions: list | None = None,
                force: bool = False) -> dict[str, Any]:
    from ch1runs.comet import R07

    frame = Frame(settings, hour_index, month)
    if not frame.H:
        return {"market": market, "month": month, "status": "no hours"}
    paths = month_inputs(settings, store, market, month, comet)
    a5_paths = a5_inputs(store, month, frame.next_month) if comet is None else []   # R14, for A5's outcomes
    digest, o_digest = digests(store, paths, market, month, pools, a5_paths)
    out_state = store.partition(D6_STATE, market=market, month=month)
    out_outcomes = store.partition(D6_OUTCOMES, market=market, month=month)
    state_done = not force and store.is_complete(out_state, {"digest": digest})
    if state_done and store.is_complete(out_outcomes, {"digest": o_digest}):
        return {"market": market, "month": month, "status": "skipped (complete)"}
    names = sorted(pools)
    H, times = frame.H, frame.times
    span = _months_of(int(times[0]), int(times[-1]))
    stats: Counter = Counter()
    # state at each boundary of the month and its look-ahead
    if comet is None:
        st = hourly(store, R05, times, span, "reserve", AAVE_COLS, market=market)
        decimals = {r: int(np.nanmax(st[r]["decimals"])) if r in st and np.isfinite(st[r]["decimals"]).any()
                    else 18 for r in names}
        usd = {r: st[r]["price"] / st[r]["base_currency_unit"] for r in names if r in st}  # dollars per token
    else:
        base = comet["base_token"].lower()
        st7 = hourly(store, R07, times, span, "market", COMET_COLS, flt=("market", market)).get(market, {})
        decimals = {base: int(comet["base_decimals"])}
        price = np.full(len(times), np.nan)
        for pm in PRICE_MARKETS:
            d = hourly(store, R05, times, span, "reserve", ["price", "base_currency_unit", "decimals"], market=pm)
            if base in d:
                v = d[base]["price"] / d[base]["base_currency_unit"]
                take = np.isnan(price) & np.isfinite(v)
                price[take] = v[take]
        usd = {base: price}
    # wallets, their status and their pieces
    ids: dict[str, int] = {}
    status = Status(store, [month, frame.next_month], ids, frame.T0)
    pcs = pieces(store, market, month, frame, names, ids, status, stats)
    grp = status.groups(pcs["run"])
    events = Events(store, market, [*_months_back(month, 3), frame.next_month], frame, ids, names, decimals, usd,
                    comet is not None)
    keep_w, keep_d = events.round_trips()                     # same-transaction round trips (26 October 2026)
    net = events.net_factor(keep_w)
    wd_tok, dep_tok = events.tokens * keep_w, events.tokens * keep_d
    kept = events.put_back(wd_tok, dep_tok)                   # what is not put back within 24 hours ((b))
    put_back: dict[str, list[float]] = {}
    bar, timed = events.bars(*_block_times(store, month), frame.T0)
    failed = _failed_calls(store, market, frame, ids, names, decimals) if comet is None else None   # A5
    pauses = _pauses(store, market, frame, comet is not None)
    rivals = _rival_rates(settings, store, frame, comets or {})
    issuance = _issuance(store, settings, frame)
    dsr, ssr, ssr_change = _savings(store, frame)
    actions = actions if actions is not None else _r18(store)
    own = PROTOCOL.get(market, "compound")
    S: dict[str, list] = defaultdict(list)
    OC: dict[str, list] = defaultdict(list)
    wd_all = events.mask("withdrawal", True)
    dep_all = events.mask("deposit", True)
    borrow_all = events.mask("borrow", False)
    in_month = (events.hour >= 0) & (events.hour < H)
    stats["withdrawals_in_month"] = int((wd_all & in_month).sum())
    stats["withdrawals_untimed"] = int((wd_all & in_month & ~timed).sum())
    stats["withdrawals_in_round_trips"] = int((wd_all & in_month & (keep_w < 1)).sum())
    for p, r in enumerate(names):
        if comet is None:
            d = st.get(r)
            if d is None:
                stats["pools_without_state"] += 1
                continue
            dec = 10.0 ** decimals[r]
            supply = d["scaled_a_token_supply"] * d["normalized_income"] / RAY / dec
            borrows = (d["scaled_variable_debt_supply"] * d["normalized_variable_debt"] / RAY
                       + np.nan_to_num(d["stable_debt_supply"])) / dec
            virt = (d["virtual_accounting_enabled"] > 0) & np.isfinite(d["virtual_underlying_balance"])
            spare = np.where(virt, d["virtual_underlying_balance"], d["underlying_balance_of_a_token"]) / dec
            conv = d["normalized_income"] / RAY / dec                   # tokens per scaled unit
            supply_rate, borrow_rate = d["current_liquidity_rate"] / RAY, d["current_variable_borrow_rate"] / RAY
            kink, slope2 = d["optimal_usage_ratio_ray"] / RAY, d["variable_rate_slope2_ray"] / RAY
            caps = (np.where(d["supply_cap_tokens"] > 0, d["supply_cap_tokens"], np.nan),
                    np.where(d["borrow_cap_tokens"] > 0, d["borrow_cap_tokens"], np.nan))
            on, frozen, paused = (d["borrowing_enabled"] > 0), (d["is_frozen"] > 0), (d["is_paused"] > 0)
            uncovered = np.nan_to_num(d["deficit"]) / dec
            ev = pauses.get(r)
        else:
            d = st7
            if not d:
                stats["pools_without_state"] += 1
                continue
            dec = 10.0 ** decimals[r]
            supply, borrows, spare = d["total_supply"] / dec, d["total_borrow"] / dec, d["base_balance"] / dec
            # tokens per unit of principal at B(T): the index accrued to the block (totalSupply over its base),
            # as `supply` has it; the stored index lags it by the interest since the last accrual
            with np.errstate(divide="ignore", invalid="ignore"):
                conv = np.where(d["total_supply_base"] > 0, d["total_supply"] / d["total_supply_base"],
                                d["base_supply_index"] / COMET_SCALE) / dec
            supply_rate = d["supply_rate"] * SECONDS_PER_YEAR / 1e18
            borrow_rate = d["borrow_rate"] * SECONDS_PER_YEAR / 1e18
            kink = d["supply_kink"] / 1e18
            slope2 = d["supply_per_second_interest_rate_slope_high"] * SECONDS_PER_YEAR / 1e18
            caps = (np.full(len(times), np.nan), np.full(len(times), np.nan))
            on, frozen = np.ones(len(times), dtype=bool), np.zeros(len(times), dtype=bool)
            paused = d["withdraw_paused"] > 0
            uncovered = np.maximum(0.0, -np.nan_to_num(d["reserves"])) / dec
            ev = pauses.get(market)
        price = usd[r]
        with np.errstate(divide="ignore", invalid="ignore"):
            util = borrows / supply
        nxt = np.r_[np.arange(1, H + 1)]
        s0, s1, b0, b1 = supply[:H], supply[nxt], borrows[:H], borrows[nxt]
        with np.errstate(divide="ignore", invalid="ignore"):
            du_borrow = (b1 - b0) / s1
            du_supply = b0 * (1 / s1 - 1 / s0)
        frozen_any = frozen[:H] | frozen[nxt] | (ev["frozen"] if ev else False)
        paused_any = paused[:H] | paused[nxt] | (ev["paused"] if ev else False)
        # suppliers at each hour's start
        mine = pcs["pool"] == p
        pc_ = {k: v[mine] for k, v in pcs.items()}
        g_ = {k: v[mine] for k, v in grp.items()}
        balance, count = {}, {}
        # $1 in the pool's scaled units (Compound v3: principal), at each hour's start
        thr = COUNT_FLOOR_USD / np.where((price[:H] > 0) & (conv[:H] > 0), price[:H] * conv[:H], np.nan)
        for g in GROUPS:
            m = g_[g]
            balance[g] = _spans_sum(pc_["a"][m], pc_["b"][m], pc_["scaled"][m], H) * conv[:H]
            count[g], _ = _count_and_top(pc_["a"][m], pc_["b"][m], pc_["scaled"][m], np.nan_to_num(thr, nan=np.inf), H)
        all_bal = _spans_sum(pc_["a"], pc_["b"], pc_["scaled"], H) * conv[:H]
        all_count, _ = _count_and_top(pc_["a"], pc_["b"], pc_["scaled"], np.nan_to_num(thr, nan=np.inf), H)
        mp = g_["pure"]
        _c, top = _count_and_top(pc_["a"][mp], pc_["b"][mp], pc_["scaled"][mp], np.zeros(H), H, top=10)
        top = top * conv[:H]
        inter = _spans_sum(pc_["a"][g_["intermediated"]], pc_["b"][g_["intermediated"]],
                           pc_["scaled"][g_["intermediated"]], H) * conv[:H]
        unknown, _ = _count_and_top(pc_["a"][pc_["run"] < 0], pc_["b"][pc_["run"] < 0],
                                    pc_["scaled"][pc_["run"] < 0], np.zeros(H), H)
        # flows in the hour (all wallets)
        here = events.pool == p
        hour_ok = here & (events.hour >= 0) & (events.hour < H)

        def per_hour(mask, values=events.tokens, hour_ok=hour_ok):
            v = np.zeros(H)
            sel = hour_ok & mask
            np.add.at(v, events.hour[sel], values[sel])
            return v

        cover = _cover(events, p, frame, wd_tok)
        withdrawn = per_hour(wd_all, wd_tok)
        put_back[r] = [float(withdrawn.sum()), float(per_hour(wd_all, wd_tok * (1 - kept)).sum())]  # unrounded
        out_w = here & wd_all
        moves = here & (wd_all | dep_all)
        # A5: the pool's withdrawals that failed for want of cash; a router's call counts for its transaction's
        # sender when the router holds nothing in the pool and the sender does
        a5 = None
        if failed is not None and (failed["pool"] == p).any():
            mine_f = failed["pool"] == p
            holders_p = np.unique(pc_["wid"])
            f_owner, f_sender, fh, ftok = (failed[k][mine_f] for k in ("owner", "sender", "hour", "tokens"))
            to_sender = ~np.isin(f_owner, holders_p) & np.isin(f_sender, holders_p)
            fw = np.where(to_sender, f_sender, f_owner)
            cash = np.where((fh >= 0) & (fh < len(spare)), spare[np.clip(fh, 0, len(spare) - 1)], np.nan)
            with np.errstate(invalid="ignore"):
                strict = np.isfinite(ftok) & (ftok > cash)
            a5 = (fw, fh, ftok, strict)
            inm = (fh >= 0) & (fh < H)
            stats["a5_failed_calls"] += int(inm.sum())
            stats["a5_failed_calls_strict"] += int((inm & strict).sum())
            stats["a5_counted_for_the_sender"] += int((inm & to_sender).sum())
            stats["a5_no_balance_in_the_pool"] += int((inm & ~np.isin(fw, holders_p)).sum())
        # outcomes
        oc = pool_outcomes(
            frame, pc_, g_, conv, price, spare[:H], balance, count,
            (events.wid[out_w], events.hour[out_w], wd_tok[out_w], wd_tok[out_w] * net[out_w], bar[out_w],
             (wd_tok * kept)[out_w], (wd_tok * net * kept)[out_w]),
            (events.wid[moves], events.hour[moves], np.where(dep_all, dep_tok, -wd_tok)[moves]),
            (events.wid[borrow_all], events.hour[borrow_all], events.usd[borrow_all]) if comet is None else None,
            status, failed=a5)
        rival = np.full(H, np.nan)
        with np.errstate(all="ignore"):
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                others = [v for (proto, a), v in rivals.items() if a == r and proto != own]
                if others:
                    rival = np.nanmax(np.vstack(others), axis=0)
        n = H
        S["market"].append([market] * n)
        S["reserve"].append([r] * n)
        S["symbol"].append([pools[r]] * n)
        S["hour_utc"].append(frame.hours)
        for c, v in (("supply", supply[:H]), ("borrows", borrows[:H]), ("utilisation", util[:H]),
                     ("spare_cash", spare[:H]), ("price_usd", price[:H]),
                     ("supply_usd", supply[:H] * price[:H]), ("borrows_usd", borrows[:H] * price[:H]),
                     ("supply_rate", supply_rate[:H]), ("borrow_rate", borrow_rate[:H]), ("kink", kink[:H]),
                     ("slope2", slope2[:H]), ("supply_cap", caps[0][:H]), ("borrow_cap", caps[1][:H]),
                     ("rival_supply_rate", rival), ("rate_gap", rival - supply_rate[:H]), ("ssr", ssr), ("dsr", dsr),
                     ("savings_rate_change", ssr_change), ("net_issuance_24h", issuance.get(r, np.full(H, np.nan))),
                     ("pure_balance", balance["pure"]), ("pure_top10", top),
                     ("pure_strict_balance", balance["pure_strict"]), ("pure_direct_balance", balance["pure_direct"]),
                     ("pure_no_bots_balance", balance["pure_no_bots"]),
                     ("levered_balance", balance["levered"]), ("sky_balance", balance["sky"]),
                     ("treasury_balance", balance["treasury"]), ("all_balance", all_bal),
                     ("withdrawn", withdrawn), ("withdrawn_round_trips", per_hour(wd_all, events.tokens - wd_tok)),
                     ("deposited", per_hour(dep_all, dep_tok)), ("borrowed", per_hour(borrow_all)),
                     ("repaid", per_hour(events.mask("repay", False))),
                     ("liquidated_debt", per_hour(events.mask("liquidation", False))),
                     ("liquidated_collateral", per_hour(events.mask("liquidation", True)) if comet is None
                      else np.zeros(H)),
                     ("deficit_created", per_hour(events.mask("deficit", False))),
                     ("du_borrow", du_borrow), ("du_supply", du_supply)):
            S[c].append(np.asarray(v, dtype=float))
        with np.errstate(divide="ignore", invalid="ignore"):
            S["buffer"].append(spare[:H] / supply[:H])
            S["buffer_floor"].append(np.maximum(0.0, 1 - util[:H]))
            S["uncovered_loss_share"].append(uncovered[:H] / supply[:H])
            S["coverage_shortfall"].append(np.where(spare[:H] > 0, top / spare[:H], np.nan))
            S["intermediated_share"].append(np.where(all_bal > 0, inter / all_bal, np.nan))
            S["hours_of_cover"].append(np.where(cover > 0, spare[:H] / cover, np.nan))
        S["rate_regime"].append(list(_regime(actions, market, r, comet is not None, frame.blocks[:H])))
        for c, v in (("borrowing_enabled", on[:H]), ("frozen", frozen[:H]), ("paused", paused[:H]),
                     ("frozen_any", np.asarray(frozen_any, dtype=bool)),
                     ("paused_any", np.asarray(paused_any, dtype=bool)),
                     ("governance_action", _touched(actions, market, r, comet is not None, frame))):
            S[c].append(np.asarray(v, dtype=bool))
        for c, v in (("pure_count", count["pure"]), ("pure_direct_count", count["pure_direct"]),
                     ("all_count", all_count), ("unknown_status_wallets", unknown),
                     ("withdrawals", per_hour(wd_all & (keep_w > 0), np.ones(events.n))),
                     ("liquidations", per_hour(events.mask("liquidation", False), np.ones(events.n)))):
            S[c].append(np.asarray(v, dtype=np.int64))
        for g in GROUPS:
            OC["market"].append([market] * n)
            OC["reserve"].append([r] * n)
            OC["hour_utc"].append(frame.hours)
            OC["group"].append([g] * n)
            OC["balance"].append(balance[g])
            OC["count"].append(count[g])
            for c, v in oc[g].items():
                OC[c].append(v)
        stats["pool_hours"] += H
    state = _table(S, STATE_SCHEMA)
    outcomes = _table(OC, OUTCOME_SCHEMA)
    params = {"market": market, "month": month, "digest": digest, **_rules(), "pools": len(names),
              "rows": state.num_rows, "outcome_rows": outcomes.num_rows, "stats": dict(sorted(stats.items()))}
    if not state_done:
        store.write(state, out_state, name="D6_state", params=params, inputs=paths)
    # the outcomes' own digest and rules, and by pool the month's withdrawals and what of them was put back within
    # 24 hours (tokens, net of round trips), for `qa panel`
    store.write(outcomes, out_outcomes, name="D6_outcomes", inputs=[*paths, *a5_paths],
                params={**params, "digest": o_digest, **_outcome_rules(), "put_back": put_back})
    log.info("D6 %s %s: %d pools x %d hours%s", market, month, len(names), H, "" if not state_done
             else " (outcomes only)")
    return {"market": market, "month": month, "status": "built (outcomes only)" if state_done else "built",
            "rows": state.num_rows}


# ---------------------------------------------------------------------------- the pool list

# The design's sample table (Sample and window), for comparison with the frozen rules: what it names each pool.
DESIGN_NAMES = {
    **{("aave_core", s): "lending" for s in ("WETH", "USDC", "USDT", "DAI", "USDe")},
    **{("aave_core", s): "lending, if it qualifies" for s in ("USDS", "RLUSD")},
    **{("aave_core", s): "low utilisation" for s in ("wstETH", "WBTC", "weETH", "cbBTC", "LINK", "rETH", "tBTC",
                                                     "osETH")},
    **{("sparklend", s): "lending" for s in ("WETH", "USDT", "USDC")},
    **{("sparklend", s): "low utilisation" for s in ("wstETH", "cbBTC", "WBTC", "rETH")},
    **{("sparklend", s): "design placebo" for s in ("DAI", "USDS")},
    ("comet_usdc", "USDC"): "lending", ("comet_weth", "WETH"): "lending", ("comet_usdt", "USDT"): "lending",
    ("comet_usds", "USDS"): "lending, if it qualifies", ("comet_wsteth", "wstETH"): "lending, if it qualifies",
}
PLACEBO = {("sparklend", "DAI"), ("sparklend", "USDS")}
PLACEBO_MIN_SUPPLIERS = 200   # the design: Sky's pools "used only with at least 200 non-intermediated suppliers"
ROBUST_MIN_SUPPLIERS = 100    # the robustness check without pools with fewer (decided 25 October, 5a)
MIN_BORROW_CAP_USD = 1e6      # borrowing counts as on where the cap allows this much (decided 25 October, 2a)
MIN_SUPPLY_USD = 50e6
LENDING_MEDIAN_U = 0.5
LOW_P90_U = 0.3
MEASURE_DAYS = 90
POOL_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("reserve", pa.string(), nullable=False),
    pa.field("symbol", pa.string()), pa.field("role", pa.string()), pa.field("listed_utc", _TS),
    pa.field("measure_from_utc", _TS), pa.field("measure_to_utc", _TS), pa.field("enters_utc", _TS),
    pa.field("hours_measured", pa.int64()), pa.field("borrowing_on_share", pa.float64()),
    pa.field("mean_supply_usd", pa.float64()), pa.field("median_utilisation", pa.float64()),
    pa.field("p90_utilisation", pa.float64()), pa.field("class", pa.string(), nullable=False),
    pa.field("design_names", pa.string()), pa.field("non_intermediated_suppliers_median", pa.float64()),
    pa.field("fewer_than_100_suppliers", pa.bool_()),
])


def classify(row: dict[str, Any]) -> str:
    """The design's frozen rules, measured before the pool enters."""
    if (row["market"], row["symbol"]) in PLACEBO:
        n = row["non_intermediated_suppliers_median"]
        return "design placebo" if n == n and n >= PLACEBO_MIN_SUPPLIERS else "design placebo (too thin)"
    if not row["hours_measured"]:
        return "not measured"
    if row["borrowing_on_share"] < 0.5 or not row["mean_supply_usd"] >= MIN_SUPPLY_USD:
        return "neither"
    if row["median_utilisation"] >= LENDING_MEDIAN_U:
        return "lending"
    if row["p90_utilisation"] < LOW_P90_U:
        return "low utilisation"
    return "neither"


def build_pools(settings, store, hour_index) -> dict[str, Any]:
    """D6_pools from D6_state: each pool's measurement window (the pilot for pools listed before it began, else
    the first 90 days after listing), what it shows, and the class the design's rules give. Everything is measured
    in that window, before the pool enters, the median number of non-intermediated suppliers (pure, not vaults or
    other contracts, holding $1 or more) included: the list is frozen at registration. Borrowing counts as on in
    an hour where the flag is on and the borrow cap, if any, allows $1m or more of borrowing at the hour's price
    (Aave leaves the flag on, with a cap of one token, for assets it treats as collateral only)."""
    from ch1runs.comet import MARKETS_FILE

    paths = store.files(D6_STATE)
    if not paths:
        raise SystemExit("D6_state is missing: run `ch1runs panel` first")
    listed: dict[tuple[str, str], int] = {}
    path = store.file("registry", "reserves.parquet")
    if path.is_file():
        for r in store.read(path).to_pylist():
            if r["listed_block"] is not None:
                listed[(r["market"], r["reserve"].lower())] = int(r["listed_block"])
    if store.file(*MARKETS_FILE).is_file():
        for r in store.read(store.file(*MARKETS_FILE)).to_pylist():
            listed[(r["market"], r["base_token"].lower())] = int(r["deploy_block"])
    pilot = settings.windows.get("pilot")
    p_lo = to_unix(midnight_utc(pilot.start)) if pilot else to_unix(midnight_utc(settings.state_start))
    p_hi = to_unix(midnight_utc(pilot.end)) + DAY if pilot else p_lo + MEASURE_DAYS * DAY
    conf = settings.windows.get("confirmatory")
    c_lo = to_unix(midnight_utc(conf.start)) if conf else p_hi
    cols = ["market", "reserve", "symbol", "hour_utc", "supply_usd", "utilisation", "borrowing_enabled",
            "borrow_cap", "price_usd", "pure_direct_count"]
    t = pa.concat_tables([store.read(p, columns=cols) for p in paths])
    market = np.asarray(t.column("market").to_pylist(), dtype=object)
    reserve = np.asarray(t.column("reserve").to_pylist(), dtype=object)
    symbol = np.asarray(t.column("symbol").to_pylist(), dtype=object)
    hours = unix_seconds(t.column("hour_utc"))
    supply = _num(t.column("supply_usd"))
    util = _num(t.column("utilisation"))
    cap_usd = _num(t.column("borrow_cap")) * _num(t.column("price_usd"))
    on = (_num(t.column("borrowing_enabled")) > 0) & (np.isnan(_num(t.column("borrow_cap")))
                                                      | (cap_usd >= MIN_BORROW_CAP_USD))
    direct = _num(t.column("pure_direct_count"))
    rows = []
    keys = sorted(set(zip(market.tolist(), reserve.tolist(), strict=True)))
    for mk, r in keys:
        sel = (market == mk) & (reserve == r)
        block = listed.get((mk, r))
        when = int(hour_index.hour_of(np.array([block]))[0]) if block is not None and block > hour_index.blocks[0] \
            else None
        if when is None or when < p_lo:
            lo, hi = p_lo, p_hi
        else:
            lo, hi = when, when + MEASURE_DAYS * DAY
        m = sel & (hours >= lo) & (hours < hi)
        u = util[m & np.isfinite(util)]
        row = {"market": mk, "reserve": r, "symbol": str(symbol[sel][0]),
               "role": "primary" if mk in ("aave_core", "aave_prime") else "replication",
               "listed_utc": when, "measure_from_utc": lo, "measure_to_utc": hi, "enters_utc": max(hi, c_lo),
               "hours_measured": int(m.sum()), "borrowing_on_share": float(on[m].mean()) if m.any() else 0.0,
               "mean_supply_usd": float(np.nanmean(supply[m])) if m.any() else float("nan"),
               "median_utilisation": float(np.median(u)) if len(u) else float("nan"),
               "p90_utilisation": float(np.quantile(u, 0.9)) if len(u) else float("nan"),
               "design_names": DESIGN_NAMES.get((mk, str(symbol[sel][0]))),
               "non_intermediated_suppliers_median": float(np.nanmedian(direct[m])) if m.any() else float("nan")}
        n = row["non_intermediated_suppliers_median"]
        row["fewer_than_100_suppliers"] = not (n == n and n >= ROBUST_MIN_SUPPLIERS)
        row["class"] = classify(row)
        rows.append(row)
    table = pa.Table.from_pylist([{**r, **{k: r[k] for k in ("listed_utc", "measure_from_utc", "measure_to_utc",
                                                               "enters_utc")}} for r in rows],
                                 schema=pa.schema([f if f.type != _TS else pa.field(f.name, pa.int64())
                                                   for f in POOL_SCHEMA]))
    table = pa.table({f.name: (table.column(f.name).cast(_TS) if f.type == _TS else table.column(f.name))
                      for f in POOL_SCHEMA}, schema=POOL_SCHEMA)
    params = {"rules": RULES, "min_supply_usd": MIN_SUPPLY_USD, "lending_median_utilisation": LENDING_MEDIAN_U,
              "low_p90_utilisation": LOW_P90_U, "measure_days": MEASURE_DAYS,
              "placebo_min_suppliers": PLACEBO_MIN_SUPPLIERS, "robust_min_suppliers": ROBUST_MIN_SUPPLIERS,
              "min_borrow_cap_usd": MIN_BORROW_CAP_USD, "pools": len(rows),
              "classes": dict(Counter(r["class"] for r in rows))}
    store.write(table, store.file(*POOLS_FILE), name="D6_pools", params=params, inputs=paths)
    return {"table": "D6_pools", "status": "built", "pools": len(rows), "classes": params["classes"]}


# ---------------------------------------------------------------------------- the build

def _pools_current(store) -> bool:
    """D6_pools was built, by the current rules, from D6_state as it is now (every file, by its SHA-256)."""
    f = store.file(*POOLS_FILE)
    if not f.is_file():
        return False
    m = store.manifest(f)
    had = {x["path"]: x["sha256"] for x in m.get("inputs", [])}
    now = {store.relative(p): store.manifest(p).get("sha256") for p in store.files(D6_STATE)}
    return bool(now) and m.get("params", {}).get("rules") == RULES and had == now


def build_panel(settings, store, hour_index, *, markets: list[str] | None = None, months: list[str] | None = None,
                force: bool = False) -> list[dict[str, Any]]:
    out = [build_bot_links(settings, store)]             # the group `pure_no_bots` reads it
    names = list(settings.markets) + list(settings.comets)
    chosen = markets or names
    comets: dict[str, dict] = {}
    if settings.comets:
        from ch1runs.comet import MARKETS_FILE, CometRegistry

        if store.file(*MARKETS_FILE).is_file():
            reg = CometRegistry.from_store(store)
            comets = {m: reg.market(m) for m in settings.comets if reg.market(m) is not None}
    actions = _r18(store)
    every = iter_months(settings.state_start, settings.extraction_end)
    for market in chosen:
        if market in settings.markets:
            pools = borrowable(settings, store, market)
        elif market in comets:
            row = comets[market]
            pools = {row["base_token"].lower(): row["base_symbol"]}
        else:
            out.append({"market": market, "status": "not in the Compound v3 registry"})
            continue
        have = set(market_months(settings, store, market))
        for month in months or every:
            if month in have:
                out.append(build_month(settings, store, hour_index, market, month, pools, comet=comets.get(market),
                                       comets=comets, actions=actions, force=force))
    if markets is None and months is None:
        rebuilt = any(o.get("status") == "built" for o in out if "month" in o)
        out.append(build_pools(settings, store, hour_index) if rebuilt or not _pools_current(store)
                   else {"table": "D6_pools", "status": "skipped (D6_state unchanged)"})
    return out
