"""Quality checks for R12's transfers (chunk 6): every month built from the current answers and inputs, every
withdrawal timed by its block, and a sample of windows read again from the endpoint, which must give the same
transfers as BigQuery did.

The sample, a few windows a month of each kind (chosen by hash, the same on every run, among windows not cut
short), is read with `eth_getLogs` (Transfer, from the window's wallet, for its token) up to the last hour
boundary inside the window, so that no block's time needs reading; every transfer the endpoint gives there
must be BigQuery's, with the same recipient and amount, and the reverse.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from ch1runs.qa import _write
from ch1runs.transfers import (
    HOUR,
    TABLES,
    Context,
    Window,
    _cut,
    _expected,
    transfer_months,
)

log = logging.getLogger("ch1runs.qa_transfers")

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
SAMPLE = {"owner": (2, 1), "receiver": (1, 1), "forward": (1, 1)}  # windows a month: with transfers, without
MAX_BLOCKS = 7_200  # a sampled window spans at most a day of blocks
LISTED = 20


def _topic(address: str) -> str:
    return "0x" + "0" * 24 + address[2:].lower()


def _pick(month: str, hop: int, items: list[int], k: int) -> list[int]:
    return sorted(items, key=lambda i: hashlib.sha256(f"{month}:{hop}:{i}".encode()).hexdigest())[:k]


def _hi_block(ctx: Context, win: Window, bounds) -> int | None:
    """The last block the endpoint is asked for: the window's own block for one transaction, else the block before
    the last hour boundary inside both the window and the month."""
    if win.tx >= 0:
        return win.start_block
    t = min(win.stop + 1, bounds.hi) // HOUR * HOUR
    if t <= bounds.lo:
        return None
    return ctx.hour_index.block_before(t)


def endpoint_transfers(client, win: Window, lo_block: int, hi_block: int) -> set[tuple[int, int, str, int]]:
    """(block, log index, recipient, amount) of the window's transfers in [lo_block, hi_block], per the endpoint."""
    out = set()
    for item in client.get_logs([win.token], lo_block, hi_block, [TRANSFER, _topic(win.wallet)]):
        topics = item.get("topics") or []
        if len(topics) != 3:
            continue  # not an ERC-20 Transfer
        block, index = int(item["blockNumber"], 16), int(item["logIndex"], 16)
        if (block, index) <= (win.start_block, win.start_log):
            continue
        if win.tx >= 0 and int(item["transactionIndex"], 16) != win.tx:
            continue
        out.add((block, index, "0x" + topics[2][-40:].lower(), int(item.get("data") or "0x0", 16)))
    return out


def compare_month(ctx: Context, client, month: str) -> list[dict[str, Any]]:
    """The month's sampled windows, each compared with the endpoint."""
    out = []
    for hop in (1, 2):
        plan, rows = ctx.plan(hop, month), ctx.rows(hop, month)
        b = plan.bounds
        for kind, (with_rows, without) in SAMPLE.items():
            pool = [i for i, w in enumerate(plan.windows) if w.kind == kind and len(rows.get(i, [])) <= w.cap
                    and (w.tx >= 0 or (_hi_block(ctx, w, b) or 0) - max(w.start_block, b.first_block) <= MAX_BLOCKS)]
            chosen = (_pick(month, hop, [i for i in pool if rows.get(i)], with_rows)
                      + _pick(month, hop, [i for i in pool if not rows.get(i)], without))
            for i in chosen:
                win = plan.windows[i]
                hi = _hi_block(ctx, win, b)
                lo = max(win.start_block, b.first_block)
                if hi is None or hi < lo:
                    continue
                kept, _beyond = _cut(win, rows.get(i, []))
                ours = {(r["block_number"], r["log_index"], r["to_address"], int(r["quantity"])) for r in kept
                        if r["block_number"] <= hi}
                theirs = endpoint_transfers(client, win, lo, hi)
                out.append({"month": month, "hop": hop, "kind": kind, "wallet": win.wallet, "token": win.token,
                            "blocks": f"{lo}-{hi}", "bigquery": len(ours), "endpoint": len(theirs),
                            "agree": ours == theirs,
                            "only_bigquery": sorted(ours - theirs)[:3], "only_endpoint": sorted(theirs - ours)[:3]})
    return out


def qa_transfers(settings, store, hour_index, client=None, registry=None, comets=None) -> bool:
    ctx = Context(settings, store, hour_index, registry, comets)
    months = transfer_months(settings)
    missing, stale, rows = [], [], []
    for m in months:
        paths = [store.partition(t, month=m) for t in TABLES]
        if not all(store.is_complete(p) for p in paths):
            missing.append(m)
            continue
        try:
            current = ctx.current(1, m) and ctx.current(2, m) and all(store.is_complete(p, _expected(ctx, m))
                                                                      for p in paths)
        except SystemExit:
            current = False
        if not current:
            stale.append(m)
        p = store.manifest(paths[0]).get("params", {})
        n = p.get("withdrawals", 0)
        rows.append({"month": m, "withdrawals": n,
                     "with a transfer out within the hour": f"{p.get('with_owner_transfer', 0) / max(n, 1):.1%}",
                     "owner windows cut short": p.get("owner_capped", 0),
                     "paid elsewhere, with a transfer on": p.get("with_receiver_transfer", 0),
                     "transfers": p.get("transfers", 0), "forward windows": p.get("forward_windows", 0),
                     "hubs": p.get("hubs", 0), "forwards": p.get("forwards", 0),
                     "not timed by R13": p.get("time_not_exact", 0), "amounts too large": p.get("amounts_too_large", 0),
                     "_skipped": p.get("receiver_windows_skipped", 0)})
        ctx.trim(m)
    if len(missing) == len(months):
        raise SystemExit("R12 (transfers) missing: run `ch1runs transfers` (chunk 6).")
    built = [m for m in months if m not in missing and m not in stale]
    compared: list[dict[str, Any]] = []
    if client is not None:
        for m in built:
            compared += compare_month(ctx, client, m)
            ctx.trim(m)
    bad = [c for c in compared if not c["agree"]]
    untimed = sum(r["not timed by R13"] for r in rows)
    large = sum(r["amounts too large"] for r in rows)
    skipped = sum(r.pop("_skipped") for r in rows)
    checks = [
        {"check": "every month from state_start to the extraction's end has R12's four tables, built from the current "
                  "BigQuery answers and inputs (D1, R13)",
         "pass": not missing and not stale,
         "detail": f"{len(months)} months; {len(missing)} missing, {len(stale)} built from older answers or inputs"
                   + (f" (first {(missing or stale)[0]}; run `ch1runs transfers`)" if missing or stale else "")},
        {"check": "every withdrawal timed by its block (R13), every receiver window searched, every amount stored",
         "pass": untimed == 0 and large == 0 and skipped == 0,
         "detail": f"{untimed} withdrawals timed from their hour, {skipped} receiver windows without a transaction "
                   f"index, {large} amounts too large for the column"},
        {"check": "a sample of windows read again from the endpoint (eth_getLogs) gives the same transfers, recipients "
                  "and amounts as BigQuery",
         "pass": client is not None and bool(compared) and not bad,
         "detail": ("no endpoint (set ETH_RPC_URL)" if client is None else
                    f"{len(compared)} windows over {len(built)} months, {sum(c['endpoint'] for c in compared)} "
                    f"transfers; {len(bad)} differ" + (f" (first: {bad[0]['month']} hop {bad[0]['hop']} "
                                                       f"{bad[0]['kind']} {bad[0]['wallet']})" if bad else ""))},
    ]
    return _write(settings, "chunk6_transfers", "Chunk 6: transfers out of withdrawers' wallets (R12)", checks,
                  {"Months": rows, "Windows that differ": bad[:LISTED],
                   "Windows compared (first 40)": [{k: v for k, v in c.items() if not k.startswith("only")}
                                                   for c in compared[:40]]})
