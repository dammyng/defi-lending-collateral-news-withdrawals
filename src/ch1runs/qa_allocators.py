"""Checks for chunk 12's R20, the allocators' own flows and idle cash (allocators.py; for the paper's cash-hoarding
analysis, decided on 27 October 2026, docs/decisions.md).

`ch1runs qa allocators` writes reports/qa/chunk12_allocators.md (and .json). It reads R20 and its manifests:

* the vault list is built, every vault with its asset and the asset's decimals;
* every month of the hourly state has its logs, its decoded flows (from the logs as they are now) and its daily cash
  reads (for the vault list as it is now);
* every log is decoded: no unknown topic and no decoding error;
* the vaults' balances of their assets and their totalAssets() were read on 99% of their vault-days or more, from
  each vault's first study-pool event on; the days read before it, from up to 31 days earlier, are counted apart, as
  a vault may not exist yet then and its totalAssets() cannot answer (0.34.1);
* each event moves assets and shares (a deposit or redemption of nothing is counted, not failed).

Tables: the vaults by asset (vaults, events, the pools they touch) and month by month (deposits, redemptions, vault-days
read, failed reads).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from ch1runs import allocators as A
from ch1runs.qa import _write
from ch1runs.util import unix_seconds

NAME = "chunk12_allocators"
READ_SHARE = 0.99


def qa_allocators(settings, store) -> bool:
    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    path = store.file(*A.VAULTS)
    if not path.is_file():
        raise SystemExit("R20 missing: run `ch1runs vault-flows`.")
    vaults = A.read_vaults(store)
    no_dec = [v["address"] for v in vaults if v["asset_decimals"] is None]
    checks.append({"check": "the vault list is built, every vault with its asset and the asset's decimals",
                   "pass": bool(vaults) and not no_dec,
                   "detail": f"{len(vaults)} vaults" + (f"; no decimals: {', '.join(no_dec[:4])}" if no_dec else "")})
    missing, stale = [], []
    unknown = errors = 0
    events: Counter = Counter()
    zero = 0
    by_month = []
    reads = fails = lead = lead_fails = 0
    per_vault = Counter()
    addresses = sorted(v["address"] for v in vaults)
    first_day = {v["address"]: (v["first_event_utc"] // A.DAY) * A.DAY for v in vaults}
    for month in A.vault_months(settings):
        src, flows, cash = (store.partition(t, month=month) for t in (A.SOURCE, A.FLOWS, A.CASH))
        if not (src.is_file() and flows.is_file() and cash.is_file()):
            missing.append(month)
            continue
        sman, fman, cman = (store.manifest(p).get("params", {}) for p in (src, flows, cash))
        if (sman.get("addresses") != addresses or fman.get("source_sha256") != store.manifest(src).get("sha256")
                or fman.get("rules") != A.RULES or cman.get("rules") != A.RULES):
            stale.append(month)
        unknown += int(fman.get("unknown_logs", 0))
        errors += int(fman.get("decode_errors", 0))
        f = store.read(flows, columns=["vault", "kind", "assets", "shares"]).to_pylist()
        k = Counter(r["kind"] for r in f)
        events.update(k)
        for r in f:
            per_vault[r["vault"]] += 1
            if int(r["assets"]) == 0 or int(r["shares"]) == 0:
                zero += 1
        t = store.read(cash, columns=["vault", "day_utc", "cash_ok", "total_ok"])
        c = t.to_pydict()
        days = unix_seconds(t.column("day_utc")).tolist()
        n = bad = n_lead = bad_lead = 0
        for vault, day, a, b in zip(c["vault"], days, c["cash_ok"], c["total_ok"], strict=True):
            before = day < first_day.get(vault, 0)
            n_lead += before
            bad_lead += before and not (a and b)
            n += not before
            bad += (not before) and not (a and b)
        reads += n
        fails += bad
        lead += n_lead
        lead_fails += bad_lead
        by_month.append({"month": month, "deposits": k.get("deposit", 0), "redemptions": k.get("redemption", 0),
                         "vault-days read": n, "failed": bad, "days before the first event": n_lead,
                         "of them failed": bad_lead})
    checks.append({"check": "every month of the hourly state has its logs, decoded flows and daily cash reads, for "
                            "the vault list and the logs as they are now", "pass": not missing and not stale,
                   "detail": "; ".join(x for x in (f"missing: {', '.join(missing[:6])}" if missing else "",
                                                   f"stale: {', '.join(stale[:6])}" if stale else "") if x)
                             or f"{len(by_month)} months"})
    checks.append({"check": "every log is decoded: no unknown topic and no decoding error",
                   "pass": unknown == 0 and errors == 0, "detail": f"{unknown} unknown, {errors} errors; "
                                                                   f"{sum(events.values())} events"})
    share = 1 - fails / reads if reads else 0.0
    checks.append({"check": f"the vaults' cash and totalAssets() were read on {READ_SHARE:.0%} of their vault-days or "
                            "more, from each vault's first study-pool event on (the days before it counted apart)",
                   "pass": bool(reads) and share >= READ_SHARE,
                   "detail": f"{share:.2%} of {reads} vault-days; before the first event, {lead_fails} of {lead} "
                             "failed (a vault not yet deployed has no totalAssets())"})
    checks.append({"check": "each event moves assets and shares (those of nothing are counted)", "pass": True,
                   "detail": f"{zero} of {sum(events.values())} move nothing"})
    by_asset: dict[str, dict] = defaultdict(lambda: {"vaults": 0, "events": 0, "pools": 0})
    for v in vaults:
        a = by_asset[v["asset"]]
        a["vaults"] += 1
        a["events"] += per_vault.get(v["address"], 0)
        a["pools"] = max(a["pools"], v["pools"] or 0)
    tables["vaults by asset"] = [{"asset": k, **v} for k, v in sorted(by_asset.items(), key=lambda x: -x[1]["vaults"])]
    tables["month by month"] = by_month
    return _write(settings, NAME, "Chunk 12: R20, the allocators' flows and idle cash", checks, tables)
