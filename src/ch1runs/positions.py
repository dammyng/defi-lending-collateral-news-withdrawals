"""Chunk 8: position spells (D2), every wallet's position in every reserve over time.

The design's D2 is "wallet x reserve x interval: valid from and to block, scaled supply, scaled debt, collateral
on, e-mode", from the ledger. A row is a stretch over which nothing in a wallet's position in one reserve
changes; a new row starts at the end of each transaction that changes it:

* Aave Core, Aave Prime and SparkLend (kind `reserve`): the wallet's aToken balance (scaled), its variable debt
  (scaled) and its stable debt (principal), from the ledger (D1's balance after each transaction); whether it
  uses the reserve as collateral (ReserveUsedAsCollateralEnabled and Disabled, R02) and its e-mode category in
  the market (UserEModeSet, R02), which the design lists and the ledger does not hold;
* Compound v3: the base supply principal (D1) and the base debt principal (D1_comet_debt), kind `base`; and
  each collateral asset's balance, in token units, from SupplyCollateral, WithdrawCollateral,
  TransferCollateral and AbsorbCollateral (R06), kind `collateral`.

A position with nothing in it has no row (an Aave reserve still flagged as collateral at a zero balance is kept
in the state, not in the rows). Rows are filed by month: a month's file holds every stretch that lies in it,
cut at the month's ends, so that each month is read on its own. A stretch carried in from an earlier month
starts at the month's first block with transaction index -1 (before any of the month's transactions) and keeps
in `since_block` and `since_tx` where it began; a stretch that runs on past the month's end has no end (null
`valid_to_block`). The position at the end of block b is the row with (valid_from_block, valid_from_tx) at or
before the block's end and (valid_to_block, valid_to_tx) after it (`state_at`).

Months are built in order from each market's first, each from the previous month's end state
(derived/D2_state), and rebuilt when an input changes (chained as the ledger is).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.comet import R06
from ch1runs.comet_debt import DEBT as COMET_DEBT
from ch1runs.ledger import D1, DEC, LISTED
from ch1runs.util import iter_months, month_start, to_unix

log = logging.getLogger("ch1runs.positions")

D2 = "derived/D2_position_spells"
D2_STATE = "derived/D2_state"
R02 = "raw/R02_lending_pool_logs"
RULES = 1
_AAVE_EVENTS = ("ReserveUsedAsCollateralEnabled", "ReserveUsedAsCollateralDisabled", "UserEModeSet")
_COLLATERAL_EVENTS = ("SupplyCollateral", "WithdrawCollateral", "TransferCollateral", "AbsorbCollateral")
_FIELD = {"atoken": "supply", "vdebt": "variable_debt", "sdebt": "stable_debt"}
END = 1 << 30  # a transaction index after every transaction of a block

D2_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False),
    pa.field("owner", pa.string(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),
    pa.field("kind", pa.string(), nullable=False),
    pa.field("valid_from_block", pa.int64(), nullable=False),
    pa.field("valid_from_tx", pa.int32(), nullable=False),
    pa.field("valid_to_block", pa.int64()),
    pa.field("valid_to_tx", pa.int32()),
    pa.field("since_block", pa.int64(), nullable=False),
    pa.field("since_tx", pa.int32(), nullable=False),
    pa.field("supply", DEC, nullable=False),
    pa.field("variable_debt", DEC),
    pa.field("stable_debt", DEC),
    pa.field("collateral_on", pa.bool_(), nullable=False),
    pa.field("emode", pa.int16()),
])
STATE_SCHEMA = pa.schema([
    pa.field("owner", pa.string(), nullable=False),
    pa.field("reserve", pa.string(), nullable=False),  # empty for an owner's e-mode row
    pa.field("kind", pa.string(), nullable=False),     # reserve, base, collateral, emode
    pa.field("since_block", pa.int64(), nullable=False),
    pa.field("since_tx", pa.int32(), nullable=False),
    pa.field("supply", DEC, nullable=False),
    pa.field("variable_debt", DEC),
    pa.field("stable_debt", DEC),
    pa.field("collateral_on", pa.bool_(), nullable=False),
    pa.field("emode", pa.int16()),
])


class Spells:
    """The open positions of one market and the rows of the month being built."""

    def __init__(self, market: str, aave: bool):
        self.market, self.aave = market, aave
        self.state: dict[tuple[str, str], dict[str, Any]] = {}   # (owner, reserve) -> position
        self.since: dict[tuple[str, str], tuple[int, int]] = {}  # where the open row's state began
        self.emode: dict[str, int] = {}                          # owner -> e-mode category (Aave), when not 0
        self.reserves_of: dict[str, set[str]] = defaultdict(set)
        self.rows: list[dict[str, Any]] = []
        self.open: dict[tuple[str, str], dict[str, Any]] = {}    # the month's open row of each position
        self.sig: dict[tuple[str, str], tuple] = {}              # and its values
        self.stats: Counter = Counter()
        self.problems: dict[str, list] = defaultdict(list)

    def problem(self, kind: str, **detail) -> None:
        self.stats[kind] += 1
        if len(self.problems[kind]) < LISTED:
            self.problems[kind].append(detail)

    # ------------------------------------------------------------ positions
    def position(self, owner: str, reserve: str, kind: str) -> dict[str, Any]:
        key = (owner, reserve)
        p = self.state.get(key)
        if p is None:
            p = {"kind": kind, "supply": 0, "variable_debt": 0, "stable_debt": 0, "collateral_on": kind == "collateral"}
            self.state[key] = p
            self.reserves_of[owner].add(reserve)
        return p

    def _drop(self, key: tuple[str, str]) -> None:
        del self.state[key]
        self.since.pop(key, None)
        held = self.reserves_of[key[0]]
        held.discard(key[1])
        if not held:
            del self.reserves_of[key[0]]

    def set_emode(self, owner: str, category: int) -> set[tuple[str, str]]:
        """A new e-mode category: every position of the owner in the market changes."""
        if category:
            self.emode[owner] = category
        else:
            self.emode.pop(owner, None)
        return {(owner, r) for r in self.reserves_of.get(owner, ())}

    @staticmethod
    def _held(p: dict[str, Any]) -> bool:
        return bool(p["supply"] or p["variable_debt"] or p["stable_debt"])

    def _sig(self, key: tuple[str, str], p: dict[str, Any]) -> tuple:
        return (p["supply"], p["variable_debt"], p["stable_debt"], bool(p["collateral_on"]),
                self.emode.get(key[0], 0) if self.aave else None)

    # ------------------------------------------------------------ rows
    def begin_month(self, first_block: int) -> None:
        self.rows, self.open, self.sig = [], {}, {}
        self.stats, self.problems = Counter(), defaultdict(list)
        for key in sorted(self.state):
            p = self.state[key]
            if self._held(p):
                self._open(key, first_block, -1, self._sig(key, p))

    def _open(self, key: tuple[str, str], block: int, tx: int, sig: tuple) -> None:
        p = self.state[key]
        sb, st = self.since.setdefault(key, (block, tx))
        row = {"market": self.market, "owner": key[0], "reserve": key[1], "kind": p["kind"],
               "valid_from_block": block, "valid_from_tx": tx, "valid_to_block": None, "valid_to_tx": None,
               "since_block": sb, "since_tx": st, "supply": p["supply"],
               "variable_debt": None if p["kind"] == "collateral" else p["variable_debt"],
               "stable_debt": p["stable_debt"] if self.aave else None, "collateral_on": sig[3], "emode": sig[4]}
        self.rows.append(row)
        self.open[key] = row
        self.sig[key] = sig

    def settle(self, touched: set[tuple[str, str]], block: int, tx: int) -> None:
        """The end of a transaction: each position whose state changed closes its row and opens another."""
        for key in sorted(touched):
            p = self.state.get(key)
            if p is None:
                continue
            sig = self._sig(key, p) if self._held(p) else None
            if sig is not None and sig == self.sig.get(key):
                continue
            row = self.open.pop(key, None)
            if row is not None:
                row["valid_to_block"], row["valid_to_tx"] = block, tx
                del self.sig[key]
                self.stats["rows_closed"] += 1
            if sig is None:
                self.since.pop(key, None)
                if not (self.aave and p["collateral_on"]):
                    self._drop(key)
            else:
                self.since[key] = (block, tx)
                self._open(key, block, tx, sig)

    # ------------------------------------------------------------ tables
    def state_table(self) -> pa.Table:
        rows = []
        for (owner, reserve), p in sorted(self.state.items()):
            sb, st = self.since.get((owner, reserve), (0, -1))
            rows.append({"owner": owner, "reserve": reserve, "kind": p["kind"], "since_block": sb, "since_tx": st,
                         "supply": p["supply"], "variable_debt": p["variable_debt"],
                         "stable_debt": p["stable_debt"], "collateral_on": bool(p["collateral_on"]), "emode": None})
        for owner, cat in sorted(self.emode.items()):
            rows.append({"owner": owner, "reserve": "", "kind": "emode", "since_block": 0, "since_tx": -1,
                         "supply": 0, "variable_debt": None, "stable_debt": None, "collateral_on": False,
                         "emode": cat})
        return pa.Table.from_pylist(rows, schema=STATE_SCHEMA)

    def load_state(self, rows: list[dict[str, Any]]) -> None:
        self.state, self.since, self.emode, self.reserves_of = {}, {}, {}, defaultdict(set)
        for r in rows:
            if r["kind"] == "emode":
                self.emode[r["owner"]] = int(r["emode"])
                continue
            p = self.position(r["owner"], r["reserve"], r["kind"])
            p.update({"supply": int(r["supply"]), "variable_debt": int(r["variable_debt"] or 0),
                      "stable_debt": int(r["stable_debt"] or 0), "collateral_on": bool(r["collateral_on"])})
            if self._held(p):
                self.since[(r["owner"], r["reserve"])] = (int(r["since_block"]), int(r["since_tx"]))

    def table(self) -> pa.Table:
        return pa.Table.from_pylist(self.rows, schema=D2_SCHEMA)


def _groups(items: list[tuple]) -> list[tuple[int, int, list[tuple]]]:
    """Items (block, transaction index, log index, ...) grouped by transaction, in the chain's order."""
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    out: list[tuple[int, int, list[tuple]]] = []
    for it in items:
        if out and out[-1][0] == it[0] and out[-1][1] == it[1]:
            out[-1][2].append(it)
        else:
            out.append((it[0], it[1], [it]))
    return out


def _read(store, path, columns: list[str], events: tuple[str, ...] | None = None) -> dict[str, list]:
    if not path.is_file():
        return {c: [] for c in columns}
    t = store.read(path, columns=columns)
    if events is not None:  # the few events wanted, before anything is turned into Python objects
        t = t.filter(pc.is_in(t["event"], pa.array(events)))
    return t.to_pydict()


def _tx(spells: Spells, t, block: int, table: str) -> int:
    if t is None:  # every log the endpoint gives has its transaction's index; a row without one is a problem
        spells.problem("no_transaction_index", table=table, block=block)
        return END - 1
    return int(t)


def aave_month(store, spells: Spells, market: str, month: str) -> None:
    d1 = _read(store, store.partition(D1, market=market, month=month),
               ["block_number", "transaction_index", "log_index", "reserve", "token_type", "owner", "balance_after_tx"])
    ev = _read(store, store.partition(R02, market=market, month=month),
               ["block_number", "transaction_index", "log_index", "event", "reserve", "user", "category_id"],
               _AAVE_EVENTS)
    items = [(b, _tx(spells, t, b, "D1"), i, "d1", o, r, _FIELD[k], int(v))
             for b, t, i, r, k, o, v in zip(d1["block_number"], d1["transaction_index"], d1["log_index"],
                                            d1["reserve"], d1["token_type"], d1["owner"], d1["balance_after_tx"],
                                            strict=True) if k in _FIELD]
    items += [(b, _tx(spells, t, b, "R02"), i, e, u, r, None, cat)
              for b, t, i, e, r, u, cat in zip(ev["block_number"], ev["transaction_index"], ev["log_index"],
                                               ev["event"], ev["reserve"], ev["user"], ev["category_id"], strict=True)
              if e in _AAVE_EVENTS]
    for block, tx, group in _groups(items):
        touched: set[tuple[str, str]] = set()
        for _b, _t, _i, what, owner, reserve, field, value in group:
            if what == "d1":  # the balance after the whole transaction: any of its rows gives it
                spells.position(owner, reserve, "reserve")[field] = value
                touched.add((owner, reserve))
            elif what == "UserEModeSet":
                touched |= spells.set_emode(owner, int(value or 0))
                spells.stats["emode_changes"] += 1
            else:
                spells.position(owner, reserve, "reserve")["collateral_on"] = what == "ReserveUsedAsCollateralEnabled"
                touched.add((owner, reserve))
                spells.stats["collateral_flags"] += 1
        spells.settle(touched, block, tx)


def comet_month(store, spells: Spells, market: str, base: str, month: str, comet: str | None = None) -> None:
    """A Compound v3 month. Collateral events of the market's own address are left out: the first implementation
    (2022) emitted WithdrawCollateral from the market itself when it sold absorbed collateral (buyCollateral),
    which is the protocol's, not an account's."""
    supply = _read(store, store.partition(D1, market=market, month=month),
                   ["block_number", "transaction_index", "log_index", "owner", "balance_after_tx"])
    debt = _read(store, store.partition(COMET_DEBT, market=market, month=month),
                 ["block_number", "transaction_index", "log_index", "owner", "balance_after_tx"])
    ev = _read(store, store.partition(R06, market=market, month=month),
               ["block_number", "transaction_index", "log_index", "event", "from_address", "to_address", "asset",
                "amount", "borrower", "collateral_absorbed"], _COLLATERAL_EVENTS)
    items = [(b, _tx(spells, t, b, "D1"), i, "supply", o, base, int(v))
             for b, t, i, o, v in zip(supply["block_number"], supply["transaction_index"], supply["log_index"],
                                      supply["owner"], supply["balance_after_tx"], strict=True)]
    items += [(b, _tx(spells, t, b, "D1_comet_debt"), i, "variable_debt", o, base, int(v))
              for b, t, i, o, v in zip(debt["block_number"], debt["transaction_index"], debt["log_index"],
                                       debt["owner"], debt["balance_after_tx"], strict=True)]
    for b, t, i, e, frm, to, asset, amount, borrower, absorbed in zip(
            ev["block_number"], ev["transaction_index"], ev["log_index"], ev["event"], ev["from_address"],
            ev["to_address"], ev["asset"], ev["amount"], ev["borrower"], ev["collateral_absorbed"], strict=True):
        if e not in _COLLATERAL_EVENTS:
            continue
        t = _tx(spells, t, b, "R06")
        if e == "SupplyCollateral":
            legs = [("collateral", to, int(amount))]
        elif e == "WithdrawCollateral":
            legs = [("collateral", frm, -int(amount))]
        elif e == "TransferCollateral":
            legs = [("collateral", frm, -int(amount)), ("collateral", to, int(amount))]
        else:  # the whole balance of the asset is seized
            legs = [("absorb", borrower, None if absorbed is None else int(absorbed))]
        for what, owner, value in legs:
            if owner == comet:
                spells.stats["collateral_events_of_the_market_itself"] += 1
                continue
            items.append((b, t, i, what, owner, asset, value))
    for block, tx, group in _groups(items):
        touched: set[tuple[str, str]] = set()
        for _b, _t, i, what, owner, reserve, value in group:
            if what == "absorb":
                p = spells.position(owner, reserve, "collateral")
                if value is not None and value != p["supply"]:
                    spells.problem("absorbed_not_the_balance", block=block, log_index=i, owner=owner, asset=reserve,
                                   balance=str(p["supply"]), absorbed=str(value))
                p["supply"] = 0
            elif what == "collateral":
                p = spells.position(owner, reserve, "collateral")
                p["supply"] += value
                if p["supply"] < 0:
                    spells.problem("collateral_below_zero", block=block, log_index=i, owner=owner, asset=reserve,
                                   balance=str(p["supply"]))
                    p["supply"] = 0
            else:
                spells.position(owner, reserve, "base")[what] = value
            touched.add((owner, reserve))
        spells.settle(touched, block, tx)


def _chain(previous: str, market: str, month: str, inputs: dict) -> str:
    text = json.dumps({"previous": previous, "market": market, "month": month, "inputs": inputs, "rules": RULES},
                      sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def month_inputs(store, market: str, month: str, aave: bool) -> dict:
    paths = {"D1": store.partition(D1, market=market, month=month)}
    if aave:
        paths["R02"] = store.partition(R02, market=market, month=month)
    else:
        paths["D1_comet_debt"] = store.partition(COMET_DEBT, market=market, month=month)
        paths["R06"] = store.partition(R06, market=market, month=month)
    return paths


def market_months(settings, store, market: str) -> list[str]:
    return [m for m in iter_months(settings.index_start, settings.extraction_end)
            if store.partition(D1, market=market, month=m).is_file()]


def chains(settings, store, market: str) -> dict[str, str]:
    """month -> the chain hash a month's D2 must carry (its inputs and every earlier month's)."""
    aave = market in settings.markets
    chain, out = "", {}
    for month in market_months(settings, store, market):
        paths = month_inputs(store, market, month, aave)
        chain = _chain(chain, market, month, {k: store.manifest(p).get("sha256") for k, p in paths.items()})
        out[month] = chain
    return out


def build_market(settings, store, hour_index, market: str, *, base: str | None = None, comet: str | None = None,
                 force: bool = False) -> dict[str, Any]:
    aave = market in settings.markets
    months = market_months(settings, store, market)
    if not months:
        return {"market": market, "status": "no ledger (run `ch1runs ledger`)"}
    if not aave:
        lacking = [m for m in months if not store.partition(COMET_DEBT, market=market, month=m).is_file()]
        if lacking:
            raise SystemExit(f"{market}: the Compound v3 debt is missing for {lacking[0]}: run `ch1runs ledger` "
                             "(0.7.0 adds it) first")
    expected = chains(settings, store, market)
    spells = Spells(market, aave)
    built, skipped, loaded = 0, 0, None
    problems: Counter = Counter()
    for i, month in enumerate(months):
        chain = expected[month]
        out = [store.partition(D2, market=market, month=month), store.partition(D2_STATE, market=market, month=month)]
        if not force and all(store.is_complete(p, {"chain": chain}) for p in out):
            skipped += 1
            continue
        want = months[i - 1] if i else None
        if loaded != want:
            spells.load_state(store.read(store.partition(D2_STATE, market=market, month=want)).to_pylist()
                              if want else [])
        lo = max(to_unix(month_start(month)), hour_index.first_unix)
        spells.begin_month(hour_index.block_before(lo) + 1)
        if aave:
            aave_month(store, spells, market, month)
        else:
            comet_month(store, spells, market, base, month, comet)
        table = spells.table()
        kinds = Counter(r["kind"] for r in spells.rows)
        params = {"market": market, "month": month, "chain": chain, "rules": RULES, "rows": table.num_rows,
                  "rows_by_kind": dict(sorted(kinds.items())),
                  "open_at_end": sum(1 for r in spells.rows if r["valid_to_block"] is None),
                  "carried_in": sum(1 for r in spells.rows if r["valid_from_tx"] == -1),
                  "stats": dict(sorted(spells.stats.items())), "problems": dict(spells.problems)}
        files = [p for p in month_inputs(store, market, month, aave).values() if p.is_file()]
        store.write(table, out[0], name="D2_position_spells", params=params, inputs=files)
        store.write(spells.state_table(), out[1], name="D2_state",
                    params={"market": market, "month": month, "chain": chain, "rules": RULES}, inputs=files)
        loaded = month
        built += 1
        problems.update({k: v for k, v in spells.stats.items() if k in spells.problems})
        log.info("D2 %s %s: %d rows (%s), %d open at the month's end", market, month, table.num_rows,
                 ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())), params["open_at_end"])
    return {"market": market, "status": "built" if built else "skipped (complete)", "months_built": built,
            "months_skipped": skipped, "problems": dict(problems)}


def build_positions(settings, store, hour_index, markets: list[str], *, force: bool = False) -> list[dict]:
    out = []
    comets = None
    for market in markets:
        base = comet = None
        if market in settings.comets:
            if comets is None:
                from ch1runs.comet import CometRegistry

                comets = CometRegistry.from_store(store)
            row = comets.market(market)
            if row is None:
                out.append({"market": market, "status": "not in the Compound v3 registry"})
                continue
            base, comet = row["base_token"], row["comet"]
        out.append(build_market(settings, store, hour_index, market, base=base, comet=comet, force=force))
    return out


def state_at(rows: list[dict[str, Any]], block: int) -> dict[tuple[str, str, str], dict[str, Any]]:
    """The positions at the end of `block`, from a month's rows: (owner, reserve, kind) -> row."""
    out = {}
    for r in rows:
        if (r["valid_from_block"], r["valid_from_tx"]) <= (block, END) and (
                r["valid_to_block"] is None or (block, END) < (r["valid_to_block"], r["valid_to_tx"])):
            out[(r["owner"], r["reserve"], r["kind"])] = r
    return out
