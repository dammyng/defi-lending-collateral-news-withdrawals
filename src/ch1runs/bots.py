"""Chunk 10, decided on 26 October 2026 (the MEV bots, (a); docs/decisions.md, second table): the wallets linked to
the MEV bots that config/destinations.yaml names, for the falsification test that leaves them out of the pure
suppliers (D6's group `pure_no_bots`, panel.py). The confirmatory sample is unchanged.

A wallet is linked when it is one of the named bots, the account that sent the transaction that created one (the
entry's `creator`), or a funder: one of its withdrawals was paid to a named bot, or it sent the withdrawn token
(or, for WETH paid out as ether, ether) to one in the block of the withdrawal (R12's windows, transfers and ether
payments). A payment in a later block does not count. That is how the makers of 1inch Fusion orders pay the bot
that fills them: in the run of 26 October, 1,448 of the 1,641 wallets that sent withdrawn funds to the named bots
paid one such resolver (0xa8c1…), most of them once or twice, while the bots' own capital moved in the block of
the withdrawal (103 wallets, 98.8% of the dollars sent to the named bots).

D6_bot_links (`derived/D6_bot_links.parquet`), one row per wallet, link and bot, and for a funder per month:
`wallet`, `link` (`bot`, `creator`, `funder`), `bot`, `month` (a funder's: the month of the withdrawals; empty
for the others), `payments` (the withdrawals paid to the bot and the payments to it in the withdrawal's block,
that month) and `first_block`. Built from all of R12's months at once (`ch1runs bot-links`; `ch1runs panel` and
`ch1runs destinations` build it first when it is not current).

The group leaves out the bots and their creators in every month, and a funder in every month in which it is
known as one from another month: one that paid a bot in a single month stays in the group in that month. No
wallet leaves the group because of what it did in the month itself, so the group's composition in a month does
not depend on where that month's withdrawals went.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import yaml

from ch1runs.ether import R12_ETHER_PAYMENTS
from ch1runs.transfers import R12_TRANSFERS, R12_WINDOWS

log = logging.getLogger("ch1runs.bots")

BOT_LINKS_FILE = ("derived", "D6_bot_links.parquet")
RULES = 1
LISTS = "destinations.yaml"           # in the config folder: `named.bots`, each with its `creator`
LINKS = ("bot", "creator", "funder")
ADDRESS = re.compile(r"0x[0-9a-f]{40}")
LINKS_SCHEMA = pa.schema([
    pa.field("wallet", pa.string(), nullable=False),
    pa.field("link", pa.string(), nullable=False),
    pa.field("bot", pa.string(), nullable=False),
    pa.field("month", pa.string()),
    pa.field("payments", pa.int64(), nullable=False),
    pa.field("first_block", pa.int64()),
])


def named_bots(settings) -> dict[str, str | None]:
    """{bot: the account that sent its creation, or None} from config/destinations.yaml's `named.bots`; a creator
    needs its own source (`creator_source`)."""
    path = Path(settings.config_dir) / LISTS
    if not path.is_file():
        raise SystemExit(f"{path} is missing")
    raw = yaml.safe_load(path.read_text()) or {}
    out: dict[str, str | None] = {}
    for i, e in enumerate((raw.get("named") or {}).get("bots") or []):
        a = str(e.get("address", "")).lower()
        if not ADDRESS.fullmatch(a):
            raise SystemExit(f"{path}: named.bots[{i}] needs an address")
        c = str(e["creator"]).lower() if e.get("creator") else None
        if c is not None and (not ADDRESS.fullmatch(c) or not e.get("creator_source")):
            raise SystemExit(f"{path}: named.bots[{i}]: a creator needs an address and a creator_source")
        out[a] = c
    return out


def _month(path: Path) -> str:
    return next(p.split("=", 1)[1] for p in path.parts if p.startswith("month="))


def inputs(store) -> list[Path]:
    return [*store.files(R12_WINDOWS), *store.files(R12_TRANSFERS), *store.files(R12_ETHER_PAYMENTS)]


def links_digest(store, bots: dict[str, str | None], paths: list[Path]) -> str:
    items = sorted((store.relative(p), store.manifest(p).get("sha256")) for p in paths)
    return hashlib.sha256(json.dumps({"inputs": items, "bots": sorted(bots.items(), key=lambda kv: kv[0]),
                                      "rules": RULES}, sort_keys=True, default=str).encode()).hexdigest()


def build_bot_links(settings, store, *, force: bool = False) -> dict[str, Any]:
    """D6_bot_links from the config's bots and all of R12's months (the module's head)."""
    bots = named_bots(settings)
    paths = inputs(store)
    digest = links_digest(store, bots, paths)
    out_path = store.file(*BOT_LINKS_FILE)
    if not force and store.is_complete(out_path, {"digest": digest, "rules": RULES}):
        return {"step": "bot links", "status": "skipped (complete)"}
    if not store.files(R12_WINDOWS):
        log.warning("bot links: R12 is not built, so no funder can be found (`ch1runs transfers` first)")
    found: dict[tuple[str, str, str], list[int]] = {}      # (wallet, bot, month) -> [payments, first block]

    def add(wallet: str, bot: str, month: str, block: int) -> None:
        row = found.setdefault((wallet.lower(), bot.lower(), month), [0, block])
        row[0] += 1
        row[1] = min(row[1], block)

    vs = pa.array(sorted(bots), pa.string())
    months: set[str] = set()
    for p in store.files(R12_WINDOWS):                    # withdrawals paid to a bot
        m = _month(p)
        months.add(m)
        t = store.read(p, columns=["owner", "receiver", "block_number"])
        t = t.filter(pc.and_(pc.is_valid(t["receiver"]), pc.is_in(pc.utf8_lower(t["receiver"]), value_set=vs)))
        for o, r, b in zip(*(t.column(c).to_pylist() for c in ("owner", "receiver", "block_number")), strict=True):
            add(o, r, m, int(b))
    for table, kind in ((R12_TRANSFERS, True), (R12_ETHER_PAYMENTS, False)):
        for p in store.files(table):                       # payments to a bot in the withdrawal's block
            m = _month(p)
            months.add(m)
            cols = ["owner", "to_address", "block_number", "withdrawal_block"] + (["kind"] if kind else [])
            t = store.read(p, columns=cols)
            keep = pc.and_(pc.is_valid(t["to_address"]), pc.is_in(pc.utf8_lower(t["to_address"]), value_set=vs))
            keep = pc.and_(keep, pc.equal(t["block_number"], t["withdrawal_block"]))
            if kind:                                       # the owner's own transfers, not a router's in the call
                keep = pc.and_(keep, pc.equal(t["kind"], "owner"))
            t = t.filter(keep)
            for o, to, b in zip(*(t.column(c).to_pylist() for c in ("owner", "to_address", "block_number")),
                                strict=True):
                add(o, to, m, int(b))
    rows = [{"wallet": b, "link": "bot", "bot": b, "month": None, "payments": 0, "first_block": None} for b in bots]
    rows += [{"wallet": c, "link": "creator", "bot": b, "month": None, "payments": 0, "first_block": None}
             for b, c in bots.items() if c]
    rows += [{"wallet": w, "link": "funder", "bot": b, "month": m, "payments": n, "first_block": first}
             for (w, b, m), (n, first) in found.items()]
    rows.sort(key=lambda r: (r["wallet"], LINKS.index(r["link"]), r["bot"], r["month"] or ""))
    funders = {r["wallet"] for r in rows if r["link"] == "funder"}
    by_month: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r["link"] == "funder":
            by_month[r["wallet"]].add(r["month"])
    params = {"digest": digest, "rules": RULES, "bots": len(bots), "creators": len({c for c in bots.values() if c}),
              "funders": len(funders), "funders_in_one_month": sum(1 for w in funders if len(by_month[w]) == 1),
              "r12_months": f"{min(months)} to {max(months)}" if months else None, "r12_month_count": len(months),
              "payments_by_bot": {b: sum(r["payments"] for r in rows if r["bot"] == b and r["link"] == "funder")
                                  for b in sorted(bots)}}
    store.write(pa.Table.from_pylist(rows, schema=LINKS_SCHEMA), out_path, name="D6_bot_links", params=params,
                inputs=paths)
    log.info("bot links: %d bots, %d creators, %d funders (%d in one month only)", params["bots"],
             params["creators"], params["funders"], params["funders_in_one_month"])
    return {"step": "bot links", "status": "built", "funders": len(funders)}


class BotLinks:
    """D6_bot_links, read for the panel's group `pure_no_bots`: who is linked in a month."""

    def __init__(self, store):
        p = store.file(*BOT_LINKS_FILE)
        self.present = p.is_file()
        self.always: set[str] = set()
        self.months: dict[str, set[str]] = defaultdict(set)
        if not self.present:
            return
        t = store.read(p, columns=["wallet", "link", "month"])
        for w, link, m in zip(*(t.column(c).to_pylist() for c in ("wallet", "link", "month")), strict=True):
            if link == "funder":
                self.months[w].add(m)
            else:
                self.always.add(w)
        self.wallets = pa.array(sorted(self.always | set(self.months)), pa.string())

    def linked(self, wallets: pa.Array | pa.ChunkedArray, month: str) -> np.ndarray:
        """For each wallet: linked in `month` (a bot, a creator, or a funder in another month)."""
        n = len(wallets)
        if not self.present or not len(self.wallets) or not n:
            return np.zeros(n, dtype=bool)
        lower = pc.utf8_lower(wallets)
        hit = np.asarray(pc.is_in(lower, value_set=self.wallets).to_numpy(zero_copy_only=False), dtype=bool)
        out = np.zeros(n, dtype=bool)
        idx = np.flatnonzero(hit)
        if len(idx):
            names = pc.take(lower, pa.array(idx)).to_pylist()
            out[idx] = [w in self.always or bool(self.months.get(w, set()) - {month}) for w in names]
        return out
