"""Chunk 7, table D1: the ledger of balance changes, with the attribution rules of Experimental design v2.

One row per change in a wallet's balance of an aToken, a variable debt token or a stable debt token, in
Aave Core, Aave Prime and SparkLend (this module), or of base-asset supply in a Compound v3 market
(ledger_comet.py). Rows are built from the decoded events (R02, R03) and the transaction senders (R13).

How a change is measured. Aave's token events report amounts in token units, net of the interest the wallet
accrued since its last action, so a wallet's scaled balance (the quantity that sums to the scaled total supply)
has to be rebuilt event by event:

* Up to Aave v3.4 the scaled change follows from the event alone: a Mint of `value` with `balanceIncrease`
  `bi` adds rayDiv(value - bi, index); a Burn subtracts rayDiv(value + bi, index); a Mint with value below bi
  (a withdrawal smaller than the interest accrued) subtracts rayDiv(bi - value, index). rayDiv rounds half up.
* From v3.5 (Aave governance, 7 August 2025) the events report the difference between the wallet's balance
  before and after the action, each rounded down (aTokens) or up (debt tokens), so the new scaled balance is
  the one whose balance equals the old balance plus or minus `value`. That needs the wallet's scaled balance
  and its last index, which the ledger carries from each reserve's listing.
* BalanceTransfer gives the scaled amount moved, in every version.

Which rule a token follows at a block is decided per implementation era (from the token's `Upgraded` events in
R04) from the data: a plain transfer moves rayDiv(amount, index) half up before v3.5 and rounded up after, and
the amounts in Mint and Burn match the pool's Supply, Withdraw, Borrow and Repay amounts exactly before v3.5
and within two units after. Every event then checks the ledger: its `balanceIncrease` must equal the interest
the ledger's own balance for the wallet earned since the wallet's last action. Hourly totals per token are
written for the supply reconciliation against R05 (`qa ledger`).

Channels come from the pool event that follows the token events of the same call in the transaction:
deposit (Supply), withdrawal (Withdraw), liquidation (LiquidationCall: the borrower's collateral burnt or
moved to the liquidator), liquidation_fee (moved to the treasury), repay_with_atokens (Repay with aTokens),
treasury_mint (MintedToTreasury), deficit_cover (DeficitCovered), unbacked_mint (MintUnbacked); for debt
tokens borrow, repay, liquidation, deficit (bad debt written off), rate_swap and rebalance; transfer for an
aToken transfer outside a liquidation. A Mint or Burn that no pool event explains is `unmatched`.

Attribution within a transaction ("where the old pipeline went wrong"): aTokens that pass through an address
in the same transaction are followed from the wallet whose balance fell to where they end. A contract that
receives aTokens and withdraws them in the same transaction passes the withdrawal back to its sender
(`routed_via` names the contract), aTokens deposited by one address and passed on in the same transaction are
the deposit of the wallet that ends with them, and transfers through an intermediary are transfers between
the two ends. A liquidation is never netted: the borrower's collateral leaves the borrower, and what the
liquidator receives is the liquidator's.

GHO's variable debt token (Aave Core) burns part of its holders' accrued interest as a discount: the burn is
the difference between the interest the ledger expects and the `balanceIncrease` the event reports, and is
recorded as channel `discount`. From the token's first upgrade (AIP 308, 1 September 2023) a repayment of the
whole debt burns the whole scaled balance; before it, such a repayment could leave a unit behind.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import logging
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.decode import R02, R03, R04
from ch1runs.logs import month_block_range
from ch1runs.timeindex import TABLE as R01
from ch1runs.tx_meta import R13
from ch1runs.util import (
    ZERO_ADDRESS,
    iter_months,
    midnight_utc,
    month_start,
    next_month_start,
    to_unix,
    unix_seconds,
)

log = logging.getLogger("ch1runs.ledger")

D1 = "derived/D1_ledger"
D1_STATE = "derived/D1_state"
D1_TOTALS = "derived/D1_hourly_totals"
ERAS_FILE = ("derived", "D1_token_eras.parquet")
RULES = 1  # raise when the ledger's rules change: every month is rebuilt

RAY, HALF_RAY = 10**27, 10**27 // 2
HALF, V35 = "half_up", "v3.5"
GHO = "0x40d16fc0246ad3160ccc09b8d0d3a2cd28ae6c2f"  # aave-address-book AaveV3EthereumAssets.GHO_UNDERLYING
# Only Aave Core's GHO debt token is gho-core's GhoVariableDebtToken (the discount, and a full repayment burning
# the whole balance); Aave Prime's GHO reserve (listed December 2024) has the standard tokens of its market.
GHO_DISCOUNT_MARKET = "aave_core"
# A full repayment of GHO burns the whole scaled balance from the debt token's first upgrade (AIP 308, executed
# 1 September 2023). Before it, a repayment burnt rayDiv(amount) plus the discount even when it repaid the whole
# debt, which could leave a unit of scaled debt (the bug for which GHO was paused on 25 August 2023). Found in
# the data: only this rule leaves no balance below zero and reconciles GHO's debt with R05 at every hour.
GHO_FULL_REPAY_ERA = 1
LISTED = 20       # examples of each kind of problem named in a manifest
MIN_EXACT = 8     # exact pool-amount matches, without any other evidence, that settle an era as half up
MAX_REWINDS = 20  # months rebuilt again because a rounding verdict changed, before the build gives up
CHUNK_ROWS = 200_000  # token events read into Python at a time

ACTIONS = frozenset({"Supply", "Withdraw", "Borrow", "Repay", "LiquidationCall", "FlashLoan", "MintedToTreasury",
                     "MintUnbacked", "BackUnbacked", "DeficitCovered", "SwapBorrowRateMode",
                     "RebalanceStableBorrowRate"})
POOL_EVENTS = ACTIONS | {"DeficitCreated"}
TOKEN_EVENTS = ("Mint", "Burn", "BalanceTransfer", "Transfer")
BURNS_OWN = frozenset({"withdrawal", "repay_with_atokens", "deficit_cover", "unmatched"})

DEC = pa.decimal128(38, 0)
_TS = pa.timestamp("s", tz="UTC")
D1_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False),
    pa.field("transaction_hash", pa.string(), nullable=False),
    pa.field("transaction_index", pa.int32()),
    pa.field("log_index", pa.int32(), nullable=False),
    pa.field("part", pa.int16(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("token_type", pa.string(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("channel", pa.string(), nullable=False),
    pa.field("scaled_change", DEC, nullable=False),
    pa.field("index", DEC),
    pa.field("index_exact", pa.bool_(), nullable=False),
    pa.field("balance_after_tx", DEC, nullable=False),
    pa.field("counterparty", pa.string()),
    pa.field("routed_via", pa.string()),
    pa.field("event", pa.string(), nullable=False),
    pa.field("tx_from", pa.string()),
    pa.field("tx_to", pa.string()),
])
STATE_SCHEMA = pa.schema([
    pa.field("token", pa.string(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("scaled", DEC, nullable=False),
    pa.field("last_index", DEC),
])
TOTALS_SCHEMA = pa.schema([
    pa.field("snapshot_utc", _TS, nullable=False),
    pa.field("block_number", pa.int64(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("token_type", pa.string(), nullable=False),
    pa.field("scaled_total", DEC, nullable=False),
])
ERAS_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("token_type", pa.string(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("era", pa.int32(), nullable=False),
    pa.field("from_block", pa.int64()),
    pa.field("from_log_index", pa.int32()),
    pa.field("implementation", pa.string()),
    pa.field("rounding", pa.string(), nullable=False),
    pa.field("decided_by", pa.string(), nullable=False),
    pa.field("evidence", pa.string(), nullable=False),
])


# ---------------------------------------------------------------------------- ray arithmetic

def ray_mul_half(a: int, b: int) -> int:
    return (a * b + HALF_RAY) // RAY


def ray_div_half(a: int, b: int) -> int:
    return (a * RAY + b // 2) // b


def ray_div_ceil(a: int, b: int) -> int:
    return -((-a * RAY) // b)


def balance_of(rounding: str, token_type: str, scaled: int, index: int) -> int:
    """The token balance of `scaled` at `index`: half up before v3.5; after, rounded down for aTokens and up
    for debt tokens (TokenMath.getATokenBalance, getVTokenBalance)."""
    if rounding == HALF:
        return (scaled * index + HALF_RAY) // RAY
    if token_type == "vdebt":
        return -((-scaled * index) // RAY)
    return scaled * index // RAY


def scaled_for(token_type: str, target: int, index: int) -> int | None:
    """v3.5: the scaled balance whose balance at `index` is `target` (unique, since every index is at least one
    ray), or None if there is none."""
    if token_type == "vdebt":
        s = target * RAY // index
        return s if -((-s * index) // RAY) == target else None
    s = -((-target * RAY) // index)
    return s if s * index // RAY == target else None


# ---------------------------------------------------------------------------- tokens and their eras

@dataclass(frozen=True)
class Token:
    address: str
    token_type: str  # atoken | vdebt | sdebt
    reserve: str
    symbol: str | None
    listed_block: int
    gho: bool


@dataclass
class Era:
    token: str
    k: int
    from_key: tuple[int, int]          # (block, log index) of the Upgraded event; (0, 0) for the first era
    implementation: str | None
    evidence: Counter = field(default_factory=Counter)
    verdict: str | None = None          # rounding the evidence shows, or None while it shows nothing


def _verdict(ev: Counter) -> str | None:
    v35 = ev["pair_ceil"] + ev["window"]
    if ev["pair_half"] and v35:
        return "conflict"
    if v35:
        return V35
    if ev["pair_half"] or ev["exact"] >= MIN_EXACT:
        return HALF
    return None


class TokenBook:
    """A market's tokens, their implementation eras (from R04) and the rounding each era follows."""

    def __init__(self, market: str, tokens: dict[str, Token], upgrades: dict[str, list[tuple[int, int, str]]],
                 verdicts: dict[tuple[str, int], str] | None = None):
        self.market = market
        self.tokens = tokens
        self.eras: dict[str, list[Era]] = {}
        for address in tokens:
            ups = sorted(upgrades.get(address, []))
            eras = [Era(address, 0, (0, 0), None)]
            eras += [Era(address, i + 1, (b, li), impl) for i, (b, li, impl) in enumerate(ups)]
            self.eras[address] = eras
        self._keys = {a: [e.from_key for e in eras] for a, eras in self.eras.items()}
        self._cache: dict[tuple[str, int], str] = {}
        for (address, k), verdict in (verdicts or {}).items():
            if address in self.eras and k < len(self.eras[address]):
                self.eras[address][k].verdict = verdict

    @classmethod
    def from_store(cls, store, registry, market: str, verdicts: dict | None = None) -> TokenBook:
        tokens: dict[str, Token] = {}
        for r in registry.reserves(market):
            gho = r["reserve"] == GHO and market == GHO_DISCOUNT_MARKET
            for col, kind in (("a_token", "atoken"), ("variable_debt_token", "vdebt"), ("stable_debt_token", "sdebt")):
                address = r.get(col)
                if address and address != ZERO_ADDRESS:
                    tokens[address] = Token(address, kind, r["reserve"], r.get("symbol"), int(r["listed_block"]),
                                            gho and kind == "vdebt")
        upgrades: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
        for path in store.files(R04):
            if f"market={market}" not in path.parts:
                continue
            tab = store.read(path, columns=["contract", "event", "parameter", "new_value", "block_number",
                                            "log_index"])
            tab = tab.filter(pc.and_(pc.equal(tab["event"], "Upgraded"), pc.equal(tab["parameter"], "implementation")))
            for c, v, b, li in zip(*(tab[n].to_pylist() for n in ("contract", "new_value", "block_number",
                                                                  "log_index")), strict=True):
                if c in tokens:
                    upgrades[c].append((int(b), int(li), v))
        return cls(market, tokens, upgrades, verdicts)

    def era(self, token: str, block: int, log_index: int) -> Era:
        keys = self._keys[token]
        return self.eras[token][bisect.bisect_right(keys, (block, log_index)) - 1]

    def rounding(self, era: Era) -> str:
        """The era's verdict, or, while its events show none: the verdict of another era with the same
        implementation, else that of most tokens of its type upgraded in the same block, else the token's previous
        era's rounding, else the rounding most of the market's eras of the same token type follow at the era's
        start, else half up."""
        key = (era.token, era.k)
        if key not in self._cache:
            self._cache[key] = self._rounding(era)
        return self._cache[key]

    def _rounding(self, era: Era) -> str:
        if era.verdict in (HALF, V35):
            return era.verdict
        if era.implementation:
            for eras in self.eras.values():
                for other in eras:
                    if other.implementation == era.implementation and other.verdict in (HALF, V35):
                        return other.verdict
        if era.k > 0:
            # Upgraded in the same block as other tokens of its type (one governance payload): theirs.
            kind = self.tokens[era.token].token_type
            votes = Counter(other.verdict for address, eras in self.eras.items()
                            if address != era.token and self.tokens[address].token_type == kind
                            for other in eras
                            if other.k and other.from_key[0] == era.from_key[0] and other.verdict in (HALF, V35))
            if votes:
                return votes.most_common(1)[0][0]
            return self.rounding(self.eras[era.token][era.k - 1])
        start = (self.tokens[era.token].listed_block, 0)
        kind = self.tokens[era.token].token_type
        votes = Counter()
        for address, eras in self.eras.items():
            if address == era.token or self.tokens[address].token_type != kind:
                continue
            current = eras[bisect.bisect_right(self._keys[address], start) - 1]
            if current.verdict in (HALF, V35):
                votes[current.verdict] += 1
        return votes.most_common(1)[0][0] if votes else HALF

    def overlapping(self, lo: int, hi: int) -> list[Era]:
        """Eras in force at some block of [lo, hi] (of aTokens and variable debt tokens: stable debt involves no
        rounding)."""
        out = []
        for address, eras in self.eras.items():
            if self.tokens[address].listed_block > hi or self.tokens[address].token_type == "sdebt":
                continue
            for i, e in enumerate(eras):
                start = e.from_key[0]
                end = eras[i + 1].from_key[0] if i + 1 < len(eras) else None
                if start <= hi and (end is None or end >= lo):
                    out.append(e)
        return out

    def settle(self, evidence: dict[str, Counter]) -> list[Era]:
        """Set each era's verdict from all the evidence gathered; return the eras whose verdict changed."""
        changed = []
        for address, eras in self.eras.items():
            for e in eras:
                ev = evidence.get(f"{address}:{e.k}")
                verdict = _verdict(ev) if ev else None
                if verdict == "conflict":
                    raise SystemExit(
                        f"{self.market}: the events of token {address} ({self.tokens[address].symbol}, "
                        f"{self.tokens[address].token_type}) in its implementation era {e.k} show both rounding "
                        f"rules ({dict(ev)}): an upgrade is probably missing from R04. Rebuild R04 with "
                        "`ch1runs decode --force` for the months concerned, or report the token.")
                e.evidence = ev or Counter()
                if verdict != e.verdict:
                    e.verdict = verdict
                    changed.append(e)
        if changed:
            self._cache.clear()
        return changed

    def rows(self) -> list[dict[str, Any]]:
        out = []
        for address, eras in self.eras.items():
            t = self.tokens[address]
            if t.token_type == "sdebt":
                continue
            for e in eras:
                out.append({"market": self.market, "token": address, "token_type": t.token_type,
                            "reserve": t.reserve, "era": e.k, "from_block": e.from_key[0] or None,
                            "from_log_index": e.from_key[1] if e.k else None, "implementation": e.implementation,
                            "rounding": self.rounding(e), "decided_by": "evidence" if e.verdict else "inherited",
                            "evidence": json.dumps(dict(sorted(e.evidence.items())))})
        return out


def load_verdicts(store) -> dict[str, dict[tuple[str, int], str]]:
    """market -> (token, era) -> verdict, from the eras file of the last build."""
    path = store.file(*ERAS_FILE)
    out: dict[str, dict[tuple[str, int], str]] = defaultdict(dict)
    if path.is_file():
        for r in store.read(path).to_pylist():
            if r["decided_by"] == "evidence":
                out[r["market"]][(r["token"], int(r["era"]))] = r["rounding"]
    return out


# ---------------------------------------------------------------------------- reading a month

_R02_COLS = ["block_number", "transaction_hash", "transaction_index", "log_index", "event", "reserve", "user",
             "on_behalf_of", "to_address", "repayer", "amount", "use_a_tokens", "collateral_asset", "debt_asset",
             "liquidator", "receive_a_token", "amount_minted", "caller"]
_R03_COLS = ["block_number", "hour_utc", "transaction_hash", "transaction_index", "log_index", "contract", "event",
             "from_address", "to_address", "caller", "on_behalf_of", "target", "value", "balance_increase", "index",
             "amount"]


def _columns(tab: pa.Table, names: list[str]) -> dict[str, list]:
    out = {}
    for n in names:
        col = tab[n]
        out[n] = unix_seconds(col).tolist() if pa.types.is_timestamp(col.type) else col.to_pylist()
    return out


def _month_tables(store, market: str, month: str) -> tuple[pa.Table, pa.Table]:
    """The month's pool actions (R02) and token events (R03), each in block and log order."""
    p2, p3 = (store.partition(t, market=market, month=month) for t in (R02, R03))
    order = [("block_number", "ascending"), ("log_index", "ascending")]
    t2 = store.read(p2, columns=_R02_COLS)
    t2 = t2.filter(pc.is_in(t2["event"], pa.array(sorted(POOL_EVENTS)))).sort_by(order)
    t3 = store.read(p3, columns=_R03_COLS)
    t3 = t3.filter(pc.is_in(t3["event"], pa.array(TOKEN_EVENTS))).sort_by(order)
    return t2, t3


def _chunks(t2: pa.Table, t3: pa.Table, rows: int):
    """The two tables cut into the same block ranges, about `rows` token events each (a transaction never spans
    blocks, so no transaction is cut), each with the merged order of its logs."""
    b2 = np.asarray(t2["block_number"].to_numpy(zero_copy_only=False), np.int64)
    b3 = np.asarray(t3["block_number"].to_numpy(zero_copy_only=False), np.int64)
    if not len(b2) and not len(b3):
        return
    edges = sorted({int(b3[i]) for i in range(rows, len(b3), rows)})
    lo = None
    for hi in [*edges, None]:
        s2 = slice(0 if lo is None else int(np.searchsorted(b2, lo)), len(b2) if hi is None else
                   int(np.searchsorted(b2, hi)))
        s3 = slice(0 if lo is None else int(np.searchsorted(b3, lo)), len(b3) if hi is None else
                   int(np.searchsorted(b3, hi)))
        a, b = t2.slice(s2.start, s2.stop - s2.start), t3.slice(s3.start, s3.stop - s3.start)
        c2, c3 = _columns(a, _R02_COLS), _columns(b, _R03_COLS)
        blocks = np.concatenate([np.asarray(c2["block_number"], np.int64), np.asarray(c3["block_number"], np.int64)])
        logs = np.concatenate([np.asarray(c2["log_index"], np.int64), np.asarray(c3["log_index"], np.int64)])
        n2 = a.num_rows
        merged = [(0, int(i)) if i < n2 else (1, int(i) - n2) for i in np.lexsort((logs, blocks))]
        yield merged, c2, c3
        lo = hi


def _tx_meta(store, month: str) -> dict[str, tuple[str, str | None]]:
    path = store.partition(R13, month=month)
    if not path.is_file():
        raise SystemExit(f"R13 (transaction metadata) is missing for {month}: run `ch1runs tx-meta` (chunk 6) first.")
    tab = store.read(path, columns=["transaction_hash", "from_address", "to_address"])
    return {h: (f, t) for h, f, t in zip(*(tab[n].to_pylist() for n in tab.column_names), strict=True)}


# ---------------------------------------------------------------------------- the ledger of one market

@dataclass
class _Change:
    """A balance change read from one token event, before attribution."""
    i: int                 # position in the transaction's merged logs
    log_index: int
    token: Token
    era_k: int
    kind: str              # inc | dec | acc (accrual only) | bt (BalanceTransfer)
    event: str
    owner: str             # the wallet (bt: the sender)
    to: str | None         # bt: the receiver
    s: int                 # scaled amount of the action, positive (sdebt: signed change of the principal)
    disc: int              # GHO: scaled discount burnt, positive
    index: int | None
    amount: int | None     # inc and dec: the token amount the event implies (for the rounding tests)
    channel: str | None = None
    counterparty: str | None = None


@dataclass
class _Piece:
    """Scaled aTokens moving within one transaction, followed from where they came from."""
    origin: str            # balance | mint
    owner: str             # whose balance they left (balance), or who they were minted to (mint)
    first: _Change         # the change at which they left the owner, or the mint
    last: _Change          # the change that brought them where they are now
    channel: str           # mint: deposit, treasury_mint, unbacked_mint
    counterparty: str | None
    via: tuple[str, ...]   # addresses they passed through, other than the owner
    s: int


_WINDOWS = {"supply": (-2, 0), "withdraw": (0, 2), "borrow": (0, 2), "repay": (-2, 0), "treasury": (0, 1)}


class MarketLedger:
    """Balances, hourly totals and the month's rows for one Aave-family market."""

    def __init__(self, market: str, book: TokenBook):
        self.market = market
        self.book = book
        self.state: dict[str, dict[str, list[int]]] = defaultdict(dict)  # token -> owner -> [scaled, last index]
        self.totals: Counter = Counter()  # token -> sum of the scaled balances
        self.reset_month()

    # ------------------------------------------------------------ state
    def load_state(self, rows: list[dict]) -> None:
        self.state = defaultdict(dict)
        self.totals = Counter()
        for r in rows:
            s = int(r["scaled"])
            self.state[r["token"]][r["owner"]] = [s, int(r["last_index"]) if r["last_index"] is not None else 0]
            self.totals[r["token"]] += s

    def state_table(self) -> pa.Table:
        tokens, owners, scaled, last = [], [], [], []
        for token in sorted(self.state):
            for owner, (s, j) in sorted(self.state[token].items()):
                if s:
                    tokens.append(token)
                    owners.append(owner)
                    scaled.append(s)
                    last.append(j)
        return pa.table({"token": tokens, "owner": owners, "scaled": pa.array(scaled, DEC),
                         "last_index": pa.array(last, DEC)}, schema=STATE_SCHEMA)

    # ------------------------------------------------------------ month buffers
    def reset_month(self) -> None:
        self.rows: dict[str, list] = {f.name: [] for f in D1_SCHEMA}
        self.batches: list[pa.RecordBatch] = []
        self.total_rows: dict[str, list] = {f.name: [] for f in TOTALS_SCHEMA}
        self.stats: Counter = Counter()
        self.channels: Counter = Counter()
        self.routers: Counter = Counter()
        self.evidence: dict[str, Counter] = defaultdict(Counter)
        self.problems: dict[str, list] = defaultdict(list)

    def flush(self) -> None:
        """Turn the rows gathered so far into an Arrow batch, so that a busy month's rows do not sit in memory as
        Python objects."""
        if self.rows["market"]:
            self.batches.append(pa.RecordBatch.from_arrays([pa.array(self.rows[f.name], f.type) for f in D1_SCHEMA],
                                                           schema=D1_SCHEMA))
            self.rows = {f.name: [] for f in D1_SCHEMA}

    def problem(self, kind: str, **detail) -> None:
        self.stats[kind] += 1
        if len(self.problems[kind]) < LISTED:
            self.problems[kind].append(detail)

    def snapshot(self, t: int, block: int) -> None:
        """Scaled totals at boundary T, after block B(T) (state at the start of hour T)."""
        r = self.total_rows
        for address, tok in self.book.tokens.items():
            if tok.listed_block > block or tok.token_type == "sdebt":
                continue
            r["snapshot_utc"].append(t)
            r["block_number"].append(block)
            r["reserve"].append(tok.reserve)
            r["token"].append(address)
            r["token_type"].append(tok.token_type)
            r["scaled_total"].append(self.totals[address])

    # ------------------------------------------------------------ one token event
    def _mint_burn(self, tok: Token, event: str, owner: str, value: int, bi: int, index: int, rounding: str,
                   where: dict, full_repay: bool = False) -> tuple[str, int, int, int]:
        """Apply a Mint or Burn to the owner's scaled balance. Returns (kind, scaled amount of the action
        (positive), GHO discount burnt (positive), token amount the event implies). `full_repay`: the GHO debt
        token burns the whole balance when the whole debt is repaid (from AIP 308)."""
        slot = self.state[tok.address].get(owner)
        s0, j0 = slot if slot else (0, 0)
        tt = tok.token_type
        expected = balance_of(rounding, tt, s0, index) - balance_of(rounding, tt, s0, j0) if s0 else 0
        discount = 0
        if expected != bi:
            if tok.gho and rounding == HALF and 0 <= bi < expected:
                discount = expected - bi
            else:
                self.problem("balance_increase_mismatch", **where, owner=owner, token=tok.address,
                             expected=str(expected), reported=str(bi))
        if event == "Mint":
            kind = "inc" if value > bi else "dec" if value < bi else "acc"
            amount = value - bi if kind == "inc" else bi - value
        else:
            kind, amount = "dec", value + bi
        disc = 0
        if rounding == HALF:
            disc = ray_div_half(discount, index) if discount else 0
            if kind == "inc":
                s = ray_div_half(amount, index)
                total = s - disc
            elif kind == "acc":
                s, total = 0, -disc
            elif full_repay and amount == ray_mul_half(s0, index) - discount:
                s, total = s0 - disc, -s0  # the whole balance, when the whole debt is repaid
            else:
                s = ray_div_half(amount, index)
                total = -(s + disc)
        elif kind == "acc":  # interest accrued on a transfer: no change in the scaled balance
            s, total = 0, 0
        else:
            previous = balance_of(rounding, tt, s0, j0) if s0 else 0
            new = scaled_for(tt, previous + value if event == "Mint" else previous - value, index)
            if new is None:
                self.problem("no_scaled_balance_fits", **where, owner=owner, token=tok.address, value=str(value),
                             previous_balance=str(previous))
                step = ray_div_half(amount, index)
                new = s0 + (step if kind == "inc" else -step if kind == "dec" else 0)
            total = new - s0
            s = abs(total)
        s1 = s0 + total
        if s1 < 0:
            self.problem("negative_balance", **where, owner=owner, token=tok.address, scaled=str(s1))
        self.state[tok.address][owner] = [s1, index]
        self.totals[tok.address] += total
        return kind, s, disc, amount

    def _transfer(self, tok: Token, frm: str, to: str, s: int, index: int, where: dict) -> None:
        st = self.state[tok.address]
        a = st.get(frm) or [0, 0]
        st[frm] = [a[0] - s, index]
        b = st.get(to) or [0, 0]
        st[to] = [b[0] + s, index]
        if a[0] - s < 0 and frm != to:
            self.problem("negative_balance", **where, owner=frm, token=tok.address, scaled=str(a[0] - s))

    def _stable(self, tok: Token, event: str, owner: str, value: int, bi: int) -> tuple[str, int]:
        """Stable debt: the stored principal grows by a Mint's value and falls by a Burn's."""
        slot = self.state[tok.address].get(owner) or [0, 0]
        change = value if event == "Mint" else -value
        self.state[tok.address][owner] = [slot[0] + change, 0]
        self.totals[tok.address] += change
        return ("inc" if value > bi else "dec") if event == "Mint" else "dec", change

    # ------------------------------------------------------------ one transaction
    def transaction(self, tx: str, entries: list, c2: dict, c3: dict, meta: tuple[str, str | None] | None) -> None:
        changes: list[_Change] = []
        pool: list[tuple[int, int]] = []  # (position, row of c2) of the transaction's pool events
        last_transfer: dict[tuple[str, str, str], int] = {}
        for pos, (src, j) in enumerate(entries):
            if src == 0:
                pool.append((pos, j))
                continue
            address = c3["contract"][j]
            tok = self.book.tokens.get(address)
            if tok is None:
                continue
            event, frm, to = c3["event"][j], c3["from_address"][j], c3["to_address"][j]
            if event == "Transfer":
                last_transfer[(address, frm, to)] = int(c3["value"][j])
                continue
            block, log_index = c3["block_number"][j], c3["log_index"][j]
            where = {"tx": tx, "block": block, "log_index": log_index}
            # Stable debt tokens name the amount `amount` (StableDebtToken's Mint and Burn); the others `value`.
            value = int(c3["amount"][j] if tok.token_type == "sdebt" else c3["value"][j])
            index = int(c3["index"][j]) if c3["index"][j] is not None else None
            era = self.book.era(address, block, log_index)
            if event == "BalanceTransfer":
                amount = last_transfer.get((address, frm, to))
                if amount is not None and index:
                    h, c = ray_div_half(amount, index), ray_div_ceil(amount, index)
                    if h != c:
                        key = "pair_half" if value == h else "pair_ceil" if value == c else "pair_neither"
                        self.evidence[f"{address}:{era.k}"][key] += 1
                        if key == "pair_neither":
                            self.problem("transfer_fits_neither_rounding", **where, token=address,
                                         amount=str(amount), scaled=str(value))
                self._transfer(tok, frm, to, value, index, where)  # a transfer of nothing still sets both indexes
                if value:
                    changes.append(_Change(pos, log_index, tok, era.k, "bt", event, frm, to, value, 0, index, None))
                continue
            bi = int(c3["balance_increase"][j] or 0)
            owner = c3["on_behalf_of"][j] if event == "Mint" else frm
            if tok.token_type == "sdebt":
                kind, change = self._stable(tok, event, owner, value, bi)
                changes.append(_Change(pos, log_index, tok, era.k, kind, event, owner, None, change, 0, None, None))
                continue
            kind, s, disc, amount = self._mint_burn(tok, event, owner, value, bi, index, self.book.rounding(era),
                                                    where, full_repay=tok.gho and era.k >= GHO_FULL_REPAY_ERA)
            if kind == "acc" and not disc:
                continue
            changes.append(_Change(pos, log_index, tok, era.k, kind, event, owner, None, s, disc, index, amount))
        if changes:
            self._channels(tx, changes, pool, c2)
            self._emit(tx, changes, entries, c3, meta)

    def _channels(self, tx: str, changes: list[_Change], pool: list[tuple[int, int]], c2: dict) -> None:
        """Name each change after the pool action that follows it in the transaction (the token events of a
        pool call precede its event), and test the era's rounding on the amounts."""
        actions = [(pos, j) for pos, j in pool if c2["event"][j] in ACTIONS]
        positions = [pos for pos, _j in actions]
        deficits = [(pos, c2["user"][j], c2["reserve"][j]) for pos, j in pool if c2["event"][j] == "DeficitCreated"]
        for ch in changes:
            k = bisect.bisect_right(positions, ch.i)
            nxt, j = actions[k] if k < len(actions) else (None, None)
            ev = c2["event"][j] if j is not None else None
            tok, x, r = ch.token, ch.owner, ch.token.reserve

            def a(col, j=j):
                return c2[col][j]

            channel, cp, test = None, None, None
            if tok.token_type == "atoken":
                if ch.kind == "bt":
                    if ev == "LiquidationCall" and a("collateral_asset") == r and a("user") == x:
                        if ch.to == a("liquidator") and a("receive_a_token"):
                            channel, cp = "liquidation", a("liquidator")
                        else:
                            channel, cp = "liquidation_fee", ch.to
                    else:
                        channel, cp = "transfer", ch.to
                elif ch.kind == "inc":
                    if ev == "Supply" and a("reserve") == r and a("on_behalf_of") == x:
                        channel, cp, test = "deposit", a("user"), ("supply", a("amount"))
                    elif ev == "MintedToTreasury" and a("reserve") == r:
                        channel, test = "treasury_mint", ("treasury", a("amount_minted"))
                    elif ev == "MintUnbacked" and a("reserve") == r and a("on_behalf_of") == x:
                        channel, cp = "unbacked_mint", a("user")
                elif ch.kind == "dec":
                    if ev == "Withdraw" and a("reserve") == r and a("user") == x:
                        channel, cp, test = "withdrawal", a("to_address"), ("withdraw", a("amount"))
                    elif ev == "LiquidationCall" and a("collateral_asset") == r and a("user") == x \
                            and not a("receive_a_token"):
                        channel, cp = "liquidation", a("liquidator")
                    elif ev == "Repay" and a("reserve") == r and a("repayer") == x and a("use_a_tokens"):
                        channel, test = "repay_with_atokens", ("withdraw", a("amount"))
                    elif ev == "DeficitCovered" and a("reserve") == r and a("caller") == x:
                        channel = "deficit_cover"
            elif ch.kind == "acc":
                channel = "discount"
            elif ch.kind == "inc":
                if ev == "Borrow" and a("reserve") == r and a("on_behalf_of") == x:
                    channel, cp = "borrow", a("user")
                    test = ("borrow", a("amount")) if tok.token_type == "vdebt" else None
                elif ev == "SwapBorrowRateMode" and a("reserve") == r and a("user") == x:
                    channel = "rate_swap"
                elif ev == "RebalanceStableBorrowRate" and a("reserve") == r and a("user") == x:
                    channel = "rebalance"
            elif ch.kind == "dec":
                if ev == "Repay" and a("reserve") == r and a("user") == x:
                    channel, cp = "repay", a("repayer")
                    test = ("repay", a("amount")) if tok.token_type == "vdebt" else None
                elif ev == "LiquidationCall" and a("user") == x:
                    if a("debt_asset") == r:
                        channel, cp = "liquidation", a("liquidator")
                    elif any(ch.i < p < nxt and u == x and d == r for p, u, d in deficits):
                        channel = "deficit"  # bad debt written off in another reserve (v3.3 on)
                elif ev == "SwapBorrowRateMode" and a("reserve") == r and a("user") == x:
                    channel = "rate_swap"
                elif ev == "RebalanceStableBorrowRate" and a("reserve") == r and a("user") == x:
                    channel = "rebalance"
            if channel is None:
                channel = "unmatched"
                self.problem("unmatched", tx=tx, log_index=ch.log_index, token=tok.address, event=ch.event,
                             change=ch.kind, owner=x, next_pool_event=ev)
            ch.channel, ch.counterparty = channel, cp
            if test and ch.amount is not None and test[1] is not None:
                self._test(ch, test[0], int(test[1]))

    def _test(self, ch: _Change, what: str, pool_amount: int) -> None:
        """The amount a Mint or Burn implies against the pool event's: equal up to v3.4; from v3.5 within the
        window its rounding allows (TokenMath rounds the scaled amount, then the balances). At an index of exactly
        one ray (a reserve nobody has borrowed from) the two rules imply the same amounts, so the test says
        nothing; otherwise v3.5 leaves a difference about half the time, so a run of exact matches is evidence of
        half up (MIN_EXACT)."""
        if ch.index == RAY:
            return
        d = ch.amount - pool_amount
        lo, hi = _WINDOWS[what]
        ev = self.evidence[f"{ch.token.address}:{ch.era_k}"]
        if d == 0:
            ev["exact"] += 1
        elif lo <= d <= hi:
            ev["window"] += 1
        else:
            ev["outside"] += 1
            self.problem("amount_outside_rounding", log_index=ch.log_index, token=ch.token.address, action=what,
                         implied=str(ch.amount), pool=str(pool_amount))

    # ------------------------------------------------------------ attribution and rows
    def _emit(self, tx: str, changes: list[_Change], entries: list, c3: dict, meta) -> None:
        rows: list[tuple] = []  # (anchor change, owner, signed scaled change, channel, counterparty, routed_via)
        lots: dict[tuple[str, str], deque] = defaultdict(deque)  # (token, holder) -> pieces received in this tx

        def take(token: str, holder: str, s: int) -> tuple[list[_Piece], int]:
            q, got = lots.get((token, holder)), []
            while q and s:
                p = q[0]
                if p.s <= s:
                    q.popleft()
                    got.append(p)
                    s -= p.s
                else:
                    got.append(_Piece(p.origin, p.owner, p.first, p.last, p.channel, p.counterparty, p.via, s))
                    p.s -= s
                    s = 0
            return got, s

        for ch in changes:
            t = ch.token
            if t.token_type == "sdebt":
                rows.append((ch, ch.owner, ch.s, ch.channel, ch.counterparty, None))
                continue
            if t.token_type == "vdebt":
                if ch.kind != "acc":
                    rows.append((ch, ch.owner, ch.s if ch.kind == "inc" else -ch.s, ch.channel, ch.counterparty, None))
                if ch.disc:
                    rows.append((ch, ch.owner, -ch.disc, "discount", None, None))
                continue
            if ch.kind == "inc":
                if ch.channel == "unmatched":
                    rows.append((ch, ch.owner, ch.s, "unmatched", None, None))
                else:
                    lots[(t.address, ch.owner)].append(
                        _Piece("mint", ch.owner, ch, ch, ch.channel, ch.counterparty, (), ch.s))
            elif ch.kind == "bt":
                if ch.channel != "transfer":  # liquidation: never netted
                    rows.append((ch, ch.owner, -ch.s, ch.channel, ch.counterparty, None))
                    rows.append((ch, ch.to, ch.s, ch.channel, ch.owner, None))
                    continue
                got, rest = take(t.address, ch.owner, ch.s)
                for p in got:
                    via = p.via if p.owner == ch.owner else (*p.via, ch.owner)
                    lots[(t.address, ch.to)].append(_Piece(p.origin, p.owner, p.first, ch, p.channel, p.counterparty,
                                                           via, p.s))
                if rest:
                    lots[(t.address, ch.to)].append(_Piece("balance", ch.owner, ch, ch, "transfer", None, (), rest))
            elif ch.kind == "dec":
                if ch.channel not in BURNS_OWN:  # liquidation: the borrower's own collateral, never netted
                    rows.append((ch, ch.owner, -ch.s, ch.channel, ch.counterparty, None))
                    continue
                got, rest = take(t.address, ch.owner, ch.s)
                for p in got:
                    router = p.via[0] if p.via else ch.owner
                    if p.origin == "balance":
                        rows.append((p.first, p.owner, -p.s, ch.channel, ch.counterparty,
                                     router if router != p.owner else None))
                        self.routers[(ch.channel, router)] += 1
                    else:
                        rows.append((p.first, p.owner, p.s, p.channel, p.counterparty, None))
                        rows.append((ch, p.owner, -p.s, ch.channel, ch.counterparty,
                                     router if router != p.owner else None))
                if rest:
                    rows.append((ch, ch.owner, -rest, ch.channel, ch.counterparty, None))
        for (_token, holder), q in lots.items():
            for p in q:
                if p.origin == "mint":
                    if p.owner == holder:
                        rows.append((p.first, holder, p.s, p.channel, p.counterparty, None))
                    else:  # deposited by one address and passed on: the deposit of the wallet that ends with it
                        rows.append((p.last, holder, p.s, p.channel, p.counterparty, p.owner))
                        self.routers[(p.channel, p.owner)] += 1
                elif p.owner != holder:
                    via = p.via[0] if p.via else None
                    rows.append((p.first, p.owner, -p.s, "transfer", holder, via))
                    rows.append((p.last, holder, p.s, "transfer", p.owner, via))
        self._write_rows(tx, rows, c3, entries, meta)

    def _write_rows(self, tx: str, rows: list[tuple], c3: dict, entries: list, meta) -> None:
        merged: dict[tuple, int] = {}
        order: list[tuple] = []
        for ch, owner, s, channel, cp, via in rows:
            key = (ch.i, owner, channel, cp, via)
            if key not in merged:
                merged[key] = 0
                order.append((ch, key))
            merged[key] += s
        order.sort(key=lambda o: o[0].i)
        parts: Counter = Counter()
        tx_from, tx_to = meta if meta else (None, None)
        r = self.rows
        for ch, key in order:
            s = merged[key]
            if not s:
                continue
            _i, owner, channel, cp, via = key
            j = entries[ch.i][1]
            part = parts[ch.log_index]
            parts[ch.log_index] += 1
            slot = self.state[ch.token.address].get(owner)
            r["market"].append(self.market)
            r["block_number"].append(c3["block_number"][j])
            r["hour_utc"].append(c3["hour_utc"][j])
            r["transaction_hash"].append(tx)
            r["transaction_index"].append(c3["transaction_index"][j])
            r["log_index"].append(ch.log_index)
            r["part"].append(part)
            r["reserve"].append(ch.token.reserve)
            r["token_type"].append(ch.token.token_type)
            r["owner"].append(owner)
            r["channel"].append(channel)
            r["scaled_change"].append(s)
            r["index"].append(ch.index)
            r["index_exact"].append(True)
            r["balance_after_tx"].append(slot[0] if slot else 0)
            r["counterparty"].append(cp)
            r["routed_via"].append(via)
            r["event"].append(ch.event)
            r["tx_from"].append(tx_from)
            r["tx_to"].append(tx_to)
            self.channels[f"{ch.token.token_type}:{channel}"] += 1
            if via:
                self.stats[f"routed_{channel}"] += 1

    def tables(self) -> tuple[pa.Table, pa.Table]:
        self.flush()
        rows = pa.Table.from_batches(self.batches, schema=D1_SCHEMA) if self.batches else D1_SCHEMA.empty_table()
        totals = pa.table({f.name: pa.array(self.total_rows[f.name], f.type) for f in TOTALS_SCHEMA},
                          schema=TOTALS_SCHEMA)
        return rows, totals


# ---------------------------------------------------------------------------- building months

def _month_paths(store, market: str, month: str) -> dict[str, Any]:
    return {"R02": store.partition(R02, market=market, month=month),
            "R03": store.partition(R03, market=market, month=month),
            "R13": store.partition(R13, month=month), "R01": store.partition(R01, month=month)}


def _chain(previous: str, market: str, month: str, inputs: dict[str, str | None], rounding: list[str]) -> str:
    text = json.dumps({"previous": previous, "market": market, "month": month, "inputs": inputs,
                       "rounding": rounding, "rules": RULES}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _month_blocks(hour_index, month: str) -> tuple[int, int] | None:
    return month_block_range(hour_index, month, hour_index.first_unix, hour_index.last_unix)


def _rounding_in(book: TokenBook, blocks: tuple[int, int]) -> list[str]:
    return sorted(f"{e.token}:{e.k}:{book.rounding(e)}" for e in book.overlapping(*blocks))


def _build_month(settings, store, hour_index, ledger: MarketLedger, month: str, chain: str,
                 blocks: tuple[int, int], paths: dict) -> dict[str, Any]:
    market = ledger.market
    ledger.reset_month()
    t2, t3 = _month_tables(store, market, month)
    meta = _tx_meta(store, month)
    lo_t = max(to_unix(month_start(month)), to_unix(midnight_utc(settings.state_start)))
    snaps = [(t, hour_index.block_before(t)) for t in
             hour_index.boundaries(lo_t, min(to_unix(next_month_start(month)), hour_index.last_unix + 1))]
    k = txs = 0
    for merged, c2, c3 in _chunks(t2, t3, CHUNK_ROWS):
        i, n = 0, len(merged)
        while i < n:
            src, j = merged[i]
            cols = c2 if src == 0 else c3
            tx, block = cols["transaction_hash"][j], cols["block_number"][j]
            while k < len(snaps) and snaps[k][1] < block:
                ledger.snapshot(*snaps[k])
                k += 1
            e = i + 1
            while e < n:
                s2, j2 = merged[e]
                if (c2 if s2 == 0 else c3)["transaction_hash"][j2] != tx:
                    break
                e += 1
            ledger.transaction(tx, merged[i:e], c2, c3, meta.get(tx))
            txs += 1
            i = e
        ledger.flush()
    while k < len(snaps):
        ledger.snapshot(*snaps[k])
        k += 1
    rows, totals = ledger.tables()
    evidence = {key: dict(c) for key, c in sorted(ledger.evidence.items())}
    params = {"market": market, "month": month, "chain": chain, "rules": RULES, "first_block": blocks[0],
              "last_block": blocks[1], "transactions": txs, "rows": rows.num_rows,
              "channels": dict(sorted(ledger.channels.items())), "stats": dict(sorted(ledger.stats.items())),
              "problems": {k2: v for k2, v in sorted(ledger.problems.items())},
              "routers": [{"channel": c, "router": a, "rows": n2} for (c, a), n2 in ledger.routers.most_common(25)],
              "evidence": evidence}
    inputs = list(paths.values())
    store.write(rows, store.partition(D1, market=market, month=month), name="D1_ledger", params=params,
                inputs=inputs)
    small = {"market": market, "month": month, "chain": chain, "rules": RULES}
    store.write(ledger.state_table(), store.partition(D1_STATE, market=market, month=month), name="D1_state",
                params=small, inputs=inputs)
    store.write(totals, store.partition(D1_TOTALS, market=market, month=month), name="D1_hourly_totals",
                params=small, inputs=inputs)
    problems = {k2: v for k2, v in ledger.stats.items() if not k2.startswith("routed_")}
    log.info("ledger %s %s: %d transactions, %d rows%s", market, month, txs, rows.num_rows,
             "; " + ", ".join(f"{k2} {v}" for k2, v in sorted(problems.items())) if problems else "")
    return {"rows": rows.num_rows, "evidence": evidence, "stats": dict(ledger.stats)}


def _evidence(by_month: dict[str, dict]) -> dict[str, Counter]:
    total: dict[str, Counter] = defaultdict(Counter)
    for ev in by_month.values():
        for key, counts in ev.items():
            total[key].update(counts)
    return total


def build_market(settings, store, hour_index, registry, market: str, verdicts: dict | None = None,
                 *, force: bool = False) -> tuple[dict[str, Any], TokenBook]:
    """Build D1 for one Aave-family market, month by month from its first logs, rebuilding every month whose
    inputs (or an earlier month's) changed. A month's rounding verdicts can only be settled by the evidence its
    events give, so when a verdict changes, the months it applies to are built again."""
    book = TokenBook.from_store(store, registry, market, verdicts)
    months = iter_months(settings.history_start, settings.extraction_end)
    present = [m for m in months if store.is_complete(store.partition(R03, market=market, month=m))]
    if not present:
        return {"market": market, "status": "no decoded logs (run `ch1runs decode`)"}, book
    months = months[months.index(present[0]):]
    missing = [m for m in months if m not in present]
    if missing:
        raise SystemExit(f"{market}: decoded logs (R02, R03) are missing for {', '.join(missing[:6])}: run "
                         "`ch1runs logs` and `ch1runs decode` first, since every balance depends on every month.")
    ledger = MarketLedger(market, book)
    chains: dict[str, str] = {}
    used: dict[str, list[str]] = {}  # month -> the rounding of the eras in force, as its chain records it
    by_month: dict[str, dict] = {}
    state_month: str | None = None  # the month whose end state the ledger holds ("" before the first month)
    built = skipped = rewinds = 0
    i = 0
    while i < len(months):
        month = months[i]
        blocks = _month_blocks(hour_index, month)
        if blocks is None:
            raise SystemExit(f"{market} {month}: outside the hour index; run `ch1runs hours` first.")
        paths = _month_paths(store, market, month)
        inputs = {k: store.manifest(p).get("sha256") for k, p in paths.items()}
        if not inputs["R13"]:
            raise SystemExit(f"R13 (transaction metadata) is missing for {month}: run `ch1runs tx-meta` first.")
        used[month] = _rounding_in(book, blocks)
        chain = _chain(chains.get(months[i - 1], "") if i else "", market, month, inputs, used[month])
        out = {t: store.partition(t, market=market, month=month) for t in (D1, D1_STATE, D1_TOTALS)}
        if not force and all(store.is_complete(p, {"chain": chain}) for p in out.values()):
            by_month[month] = store.manifest(out[D1])["params"].get("evidence", {})
            chains[month] = chain
            skipped += 1
            i += 1
            continue
        want = months[i - 1] if i else ""
        if state_month != want:
            ledger.load_state(store.read(store.partition(D1_STATE, market=market, month=want)).to_pylist()
                              if want else [])
        result = _build_month(settings, store, hour_index, ledger, month, chain, blocks, paths)
        state_month = month
        by_month[month] = result["evidence"]
        chains[month] = chain
        built += 1
        changed = book.settle(_evidence(by_month))
        redo = next((m for m in months[: i + 1] if _rounding_in(book, _month_blocks(hour_index, m)) != used[m]),
                    None) if changed else None
        if redo is not None:
            rewinds += 1
            if rewinds > MAX_REWINDS:
                raise SystemExit(f"{market}: the rounding verdicts did not settle after {MAX_REWINDS} rebuilds")
            log.info("ledger %s: rounding settled for %s; building again from %s", market,
                     ", ".join(f"{e.token[:10]}:{e.k}={book.rounding(e)}" for e in changed[:4]), redo)
            i = months.index(redo)
            continue
        i += 1
    return {"market": market, "status": "built" if built else "skipped (complete)", "months_built": built,
            "months_skipped": skipped, "rebuilds_for_rounding": rewinds}, book


def build_ledger(settings, store, hour_index, markets: list[str], *, force: bool = False) -> list[dict[str, Any]]:
    from ch1runs.registry import Registry

    registry = Registry.from_store(store)
    verdicts = load_verdicts(store)
    out, rows = [], []
    path = store.file(*ERAS_FILE)
    kept = [r for r in (store.read(path).to_pylist() if path.is_file() else []) if r["market"] not in markets]
    for market in markets:
        summary, book = build_market(settings, store, hour_index, registry, market, verdicts.get(market),
                                     force=force)
        out.append(summary)
        rows += book.rows()
    table = pa.Table.from_pylist(kept + rows, schema=ERAS_SCHEMA)
    store.write(table, path, name="D1_token_eras", params={"markets": sorted({r["market"] for r in kept + rows}),
                                                           "rules": RULES})
    return out
