"""Quality checks for the rest of chunk 6: Morpho Blue borrows (R19) and USDC and USDT issuance (R12).

Both are held to the contracts' own figures, exactly: the borrow shares that R19's events give each market and
each sampled position must equal what Morpho Blue reports at every month's end, and each stablecoin's mints
less its burns must equal the change in its total supply over every month. Neither check involves withdrawals
or shocks.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs.qa import _write
from ch1runs.util import iso

log = logging.getLogger("ch1runs.qa_sources")

MILLION = 10**12  # a million tokens of 6 decimals (USDC, USDT)


# ---------------------------------------------------------------------------- Morpho Blue (R19)

def _deployment(store) -> int | None:
    """Morpho Blue's deployment block, as the log fetch recorded it."""
    from ch1runs.morpho import SOURCE

    starts = [store.manifest(p).get("params", {}).get("start_block") for p in store.files(SOURCE)]
    starts = [s for s in starts if s is not None]
    return min(starts) if starts else None


def replay_morpho(events: pa.Table, reads: list[dict[str, Any]]) -> dict[str, Any]:
    """Replay R19 in chain order against the month-end reads: each market's borrow shares and each sampled
    position must equal the contract's at the read's block, and no position may go below zero. Markets and
    borrowers are dictionary-encoded, so that millions of events are not held as rows."""
    events = events.sort_by([("block_number", "ascending"), ("log_index", "ascending")])
    blocks = events["block_number"].to_numpy()
    m_enc = pc.dictionary_encode(events["market_id"]).combine_chunks()
    b_enc = pc.dictionary_encode(events["borrower"]).combine_chunks()
    m_idx, m_names = m_enc.indices.to_numpy(), m_enc.dictionary.to_pylist()
    b_idx, b_names = b_enc.indices.to_numpy(), b_enc.dictionary.to_pylist()
    m_pos, b_pos = {m: k for k, m in enumerate(m_names)}, {b: k for k, b in enumerate(b_names)}
    changes = [int(x) for x in events["borrow_shares_change"].to_pylist()]
    by_block: dict[int, list[dict]] = defaultdict(list)
    for r in reads:
        by_block[r["block_number"]].append(r)
    by_market: Counter = Counter()
    by_pair: Counter = Counter()
    negative: list[dict] = []
    mismatches: list[dict] = []
    compared: Counter = Counter()
    failed = 0
    i, n = 0, len(changes)
    for block in sorted(by_block):
        while i < n and blocks[i] <= block:
            mk, key = int(m_idx[i]), (int(m_idx[i]), int(b_idx[i]))
            by_market[mk] += changes[i]
            by_pair[key] += changes[i]
            if by_pair[key] < 0 and len(negative) < 50:
                negative.append({"block": int(blocks[i]), "tx": events["transaction_hash"][i].as_py(),
                                 "market": m_names[key[0]], "borrower": b_names[key[1]], "shares": str(by_pair[key])})
            i += 1
        for r in by_block[block]:
            if not r["read_ok"]:
                failed += 1
                continue
            mk = m_pos.get(r["market_id"])
            if r["kind"] == "market":
                have, want = by_market[mk], int(r["total_borrow_shares"])
            else:
                have, want = by_pair[(mk, b_pos.get(r["borrower"]))], int(r["borrow_shares"])
            compared[r["kind"]] += 1
            if have != want:
                mismatches.append({"time": iso(r["snapshot_utc"]), "kind": r["kind"], "market": r["market_id"],
                                   "borrower": r["borrower"] or "", "from_events": str(have), "contract": str(want)})
    return {"compared": compared, "mismatches": mismatches, "negative": negative, "failed": failed}


def qa_morpho(settings, store, hour_index) -> bool:
    from ch1runs.morpho import R19, R19_MARKETS, R19_READS, R19_SCHEMA, SOURCE, morpho_months

    deploy = _deployment(store)
    if deploy is None:
        raise SystemExit("R19 missing: run `ch1runs morpho-borrows` (chunk 6).")
    months = morpho_months(settings, hour_index, deploy)
    missing, stale, unknown, errors = [], [], 0, 0
    month_rows = []
    for m in months:
        src, r19, mk, rd = (store.partition(t, month=m) for t in (SOURCE, R19, R19_MARKETS, R19_READS))
        if not all(store.is_complete(p) for p in (src, r19, mk, rd)):
            missing.append(m)
            continue
        sha = store.manifest(src).get("sha256")
        params = store.manifest(r19).get("params", {})
        read_params = store.manifest(rd).get("params", {})
        if (params.get("source_sha256") != sha or store.manifest(mk).get("params", {}).get("source_sha256") != sha
                or read_params.get("r19_sha256") != store.manifest(r19).get("sha256")):
            stale.append(m)
        unknown += params.get("unknown_logs", 0)
        errors += params.get("decode_errors", 0)
        ev = params.get("events", {})
        month_rows.append({"month": m, "borrows": ev.get("Borrow", 0), "repays": ev.get("Repay", 0),
                           "liquidations": ev.get("Liquidate", 0), "markets_created": params.get("markets_created", 0),
                           "markets_read": read_params.get("markets", 0)})
    columns = ["block_number", "log_index", "transaction_hash", "market_id", "borrower", "borrow_shares_change"]
    events = store.read_all(R19, columns=columns)
    if events is None:
        events = pa.table({c: pa.array([], R19_SCHEMA.field(c).type) for c in columns})
    reads_tab = store.read_all(R19_READS)
    reads = reads_tab.to_pylist() if reads_tab is not None else []
    for r in reads:
        r["snapshot_utc"] = int(r["snapshot_utc"].timestamp())
    result = replay_morpho(events, reads)
    differ = Counter(x["kind"] for x in result["mismatches"])
    quiet = [r["month"] for r in month_rows[1:] if not (r["borrows"] and r["repays"])]
    checks = [
        {"check": "every month from Morpho Blue's deployment to the window's end has its logs, R19 and month-end "
                  "reads, each built from the current inputs",
         "pass": not missing and not stale,
         "detail": f"{len(months)} months from block {deploy}; {len(missing)} missing, {len(stale)} built from older "
                   "inputs" + (f" (first {(missing or stale)[0]}; run `ch1runs morpho-borrows`)"
                               if missing or stale else "")},
        {"check": "every log decoded", "pass": unknown == 0 and errors == 0,
         "detail": f"{unknown} unknown, {errors} that did not decode"},
        {"check": "every month-end read succeeded", "pass": result["failed"] == 0,
         "detail": f"{result['failed']} of {len(reads)} reads failed"},
        {"check": "at every month's end, each market's borrow shares from the events equal Morpho Blue's "
                  "totalBorrowShares, exactly",
         "pass": result["compared"]["market"] > 0 and not differ["market"],
         "detail": f"{result['compared']['market']} market-months compared, {differ['market']} differ"},
        {"check": "at every month's end, each sampled borrower's shares from the events equal its position in "
                  "Morpho Blue, exactly",
         "pass": result["compared"]["position"] > 0 and not differ["position"],
         "detail": f"{result['compared']['position']} positions compared, {differ['position']} differ"},
        {"check": "no position goes below zero", "pass": not result["negative"],
         "detail": f"{len(result['negative'])} events"},
        {"check": "every month after the first has borrows and repayments (the topic filter finds them)",
         "pass": not quiet, "detail": f"{len(quiet)} months without" + (f" (first {quiet[0]})" if quiet else "")},
    ]
    markets_tab = store.read_all(R19_MARKETS, columns=["market_id", "loan_token", "collateral_token", "lltv"])
    info = {r["market_id"]: r for r in (markets_tab.to_pylist() if markets_tab is not None else [])}
    pairs = events.group_by(["market_id", "borrower"]).aggregate([]).group_by("market_id").aggregate(
        [("borrower", "count")]) if events.num_rows else None
    borrowers = dict(zip(pairs["market_id"].to_pylist(), pairs["borrower_count"].to_pylist(), strict=True)) \
        if pairs is not None else {}
    top = sorted(borrowers, key=lambda m: (-borrowers[m], m))[:15]
    tables = {
        "Months": month_rows,
        "Markets with the most borrowers": [
            {"market": m, "loan_token": info.get(m, {}).get("loan_token", ""),
             "collateral_token": info.get(m, {}).get("collateral_token", ""),
             "lltv": info.get(m, {}).get("lltv", ""), "borrowers": borrowers[m]} for m in top],
        "Differences from the contract (first 50)": result["mismatches"][:50],
        "Positions below zero (first 50)": result["negative"],
    }
    return _write(settings, "chunk6_morpho", "Chunk 6: Morpho Blue borrows (R19)", checks, tables)


# ---------------------------------------------------------------------------- USDC and USDT (R12)

def reconcile_issuance(month: str, events: list[dict[str, Any]], totals: list[dict[str, Any]]) -> list[dict]:
    """For one month, per token: the events' net change in supply against the change between the two reads."""
    from ch1runs.stablecoins import SIGN

    net: Counter = Counter()
    minted: Counter = Counter()
    counts: Counter = Counter()
    for e in events:
        amount = int(e["amount"])
        net[e["token"]] += SIGN[e["kind"]] * amount
        minted[e["token"]] += amount if e["kind"] == "mint" else 0
        counts[(e["token"], e["kind"])] += 1
    reads: dict[str, list[dict]] = defaultdict(list)
    for t in totals:
        reads[t["token"]].append(t)
    out = []
    for token in sorted(reads):
        rows = sorted(reads[token], key=lambda r: r["block_number"])
        ok = len(rows) == 2 and all(r["read_ok"] for r in rows)
        change = int(rows[1]["total_supply"]) - int(rows[0]["total_supply"]) if ok else None
        out.append({"token": token, "month": month, "mints": counts[(token, "mint")],
                    "burns": counts[(token, "burn")], "destroyed": counts[(token, "destroyed")],
                    "minted_m": round(minted[token] / MILLION, 2), "net_m": round(net[token] / MILLION, 2),
                    "supply_change_m": round(change / MILLION, 2) if change is not None else "",
                    "reads_ok": ok, "agrees": ok and change == net[token]})
    return out


def qa_issuance(settings, store, hour_index) -> bool:
    from ch1runs.stablecoins import R12_SUPPLY, R12_TOTAL, SOURCE, issuance_months

    months = issuance_months(settings)
    missing, stale, unknown, errors = [], [], 0, 0
    rows: list[dict] = []
    for m in months:
        src, sup, tot = (store.partition(t, month=m) for t in (SOURCE, R12_SUPPLY, R12_TOTAL))
        if not all(store.is_complete(p) for p in (src, sup, tot)):
            missing.append(m)
            continue
        params = store.manifest(sup).get("params", {})
        if params.get("source_sha256") != store.manifest(src).get("sha256"):
            stale.append(m)
        unknown += params.get("unknown_logs", 0)
        errors += params.get("decode_errors", 0)
        rows += reconcile_issuance(m, store.read(sup, columns=["token", "kind", "amount"]).to_pylist(),
                                   store.read(tot).to_pylist())
    if len(missing) == len(months):
        raise SystemExit("R12 (stablecoin issuance) missing: run `ch1runs stablecoin-supply` (chunk 6).")
    bad = [r for r in rows if r["reads_ok"] and not r["agrees"]]
    failed = [r for r in rows if not r["reads_ok"]]
    checks = [
        {"check": "every month from the start of the event history to the window's end has its logs, R12 rows and "
                  "total-supply reads, each built from the current inputs",
         "pass": not missing and not stale,
         "detail": f"{len(months)} months; {len(missing)} missing, {len(stale)} built from older inputs"
                   + (f" (first {(missing or stale)[0]}; run `ch1runs stablecoin-supply`)" if missing or stale
                      else "")},
        {"check": "every log decoded", "pass": unknown == 0 and errors == 0,
         "detail": f"{unknown} unknown, {errors} that did not decode"},
        {"check": "every total-supply read succeeded", "pass": not failed,
         "detail": f"{len(failed)} token-months with a failed read"},
        {"check": "each month, each token's mints less its burns (and, for USDT, destroyed funds) equal the change in "
                  "its total supply, exactly",
         "pass": bool(rows) and not bad,
         "detail": f"{len(rows)} token-months compared, {len(bad)} differ"
                   + (f" (first {bad[0]['token']} {bad[0]['month']})" if bad else "")},
    ]
    return _write(settings, "chunk6_issuance", "Chunk 6: USDC and USDT issuance (R12)", checks,
                  {"Token-months (amounts in millions)": rows})


# ---------------------------------------------------------------------------- governance (R18)

def _order_problems(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Proposals, payloads and spells whose times are out of order: created after queued, queued after executed,
    or executed before its earliest time (eta) or after its deadline."""
    out = []
    for r in rows:
        c, q, e = r.get("created_utc"), r.get("queued_utc"), r.get("executed_utc")
        why = []
        if c and q and q < c:
            why.append("queued before created")
        if q and e and e < q:
            why.append("executed before queued")
        if e and r.get("eta_utc") and e < r["eta_utc"]:
            why.append("executed before its earliest time")
        if e and r.get("deadline_utc") and e > r["deadline_utc"]:
            why.append("executed after its deadline")
        if why:
            out.append({"governor": r["governor"], "kind": r["kind"], "id": r["id"], "problem": "; ".join(why)})
    return out


def qa_governance(settings, store, hour_index) -> bool:
    from ch1runs.governance import R18_ACTIONS, R18_EVENTS, R18_INCIDENTS, R18_PROPOSALS, SOURCE, TITLES, topics_for
    from ch1runs.logs import normalise_topics

    cfg = settings.governance
    if cfg is None:
        raise SystemExit("config/governance.yaml is missing")
    events_path = store.partition(R18_EVENTS)
    if not store.is_complete(events_path):
        raise SystemExit("R18 missing: run `ch1runs governance` (chunk 6).")
    lo, hi = hour_index.block_range(hour_index.first_unix, hour_index.last_unix)
    stale = []
    for key, address in sorted(cfg.contracts.items()):
        if not store.is_complete(store.partition(SOURCE, contract=key),
                                 {"from_block": lo, "to_block": hi, "address": address,
                                  "topics": normalise_topics(topics_for(key))}):
            stale.append(key)
    ev_params = store.manifest(events_path).get("params", {})
    sources_now = {k: store.manifest(store.partition(SOURCE, contract=k)).get("sha256") for k in sorted(cfg.contracts)}
    if ev_params.get("sources") != sources_now:
        stale.append("R18_governance_events")
    for path, name in ((store.partition(R18_ACTIONS), "R18_config_actions"),
                       (store.partition(R18_PROPOSALS), "R18_proposals")):
        if not store.is_complete(path):
            stale.append(name)
    counts: Counter = Counter()
    for k, n in ev_params.get("events", {}).items():
        counts[k.split(" ")[0]] += n
    silent = [k for k in sorted(cfg.contracts) if not counts.get(k)]
    proposals = store.read(store.partition(R18_PROPOSALS)).to_pylist() if store.partition(R18_PROPOSALS).is_file() \
        else []
    actions = store.read(store.partition(R18_ACTIONS)).to_pylist() if store.partition(R18_ACTIONS).is_file() else []
    order = _order_problems(proposals)
    unsent = [p for p in proposals if p["governor"] == "aave_v3_payloads_controller" and p.get("executed_utc")
              and not any(x.startswith(("proposal ", "v2 proposal ")) for x in p["linked"])]
    not_in_r13 = store.manifest(store.partition(R18_ACTIONS)).get("params", {}).get("not_in_r13", 0) \
        if actions else 0
    unknown_rates = [a for a in actions if a["rate_change"] and a["caller_type"] == "unknown"]
    incidents = store.read(store.partition(R18_INCIDENTS)).to_pylist() if store.partition(R18_INCIDENTS).is_file() \
        else []
    bad_incidents = []
    for i in incidents:
        why = []
        if len(i["sources"]) < 2:
            why.append("fewer than two sources")
        if i["first_tx"] and i["first_tx_time_utc"] is None:
            why.append("its first transaction was not found on chain")
        elif i["first_tx"] and abs((i["first_tx_time_utc"] - i["start_utc"]).total_seconds()) >= 3600:
            why.append(f"starts {i['start_utc']:%Y-%m-%d %H:%M}, its first transaction at "
                       f"{i['first_tx_time_utc']:%Y-%m-%d %H:%M}")
        if why:
            bad_incidents.append({"incident": i["key"], "problem": "; ".join(why)})
    checks = [
        {"check": "every governance contract's logs were read over the whole hour index, and R18 built from them",
         "pass": not stale, "detail": f"{len(cfg.contracts)} contracts" + (
             f"; {', '.join(stale)} to build again (run `ch1runs governance`)" if stale else "")},
        {"check": "every log decoded", "pass": ev_params.get("unknown_logs", 0) == 0 and ev_params.get(
            "decode_errors", 0) == 0,
         "detail": f"{ev_params.get('unknown_logs', 0)} unknown, {ev_params.get('decode_errors', 0)} that did not "
                   "decode"},
        {"check": "every governance contract has events (its address and topics are right)", "pass": not silent,
         "detail": f"{len(silent)} without" + (f": {', '.join(silent)}" if silent else "")},
        {"check": "each proposal's, payload's and spell's times are in order (created, queued, earliest time, "
                  "executed, deadline)", "pass": not order,
         "detail": f"{len(order)} of {len(proposals)} out of order"},
        {"check": "every transaction that changed a market's configuration is in R13", "pass": not_in_r13 == 0,
         "detail": f"{not_in_r13} of {len(actions)} missing"},
        {"check": "every change of interest-rate parameters has a known caller (vote, steward, risk oracle, "
                  "guardian, automation or deployer)", "pass": bool(actions) and not unknown_rates,
         "detail": f"{len(unknown_rates)} of {sum(a['rate_change'] for a in actions)} rate changes unidentified"
                   + ("; add their targets to config/governance.yaml with a source" if unknown_rates else "")},
        {"check": "every incident has a start and at least two sources, and its first transaction (if named) is on "
                  "chain within the hour of its start", "pass": bool(incidents) and not bad_incidents,
         "detail": f"{len(incidents)} incidents, {len(bad_incidents)} with a problem" if incidents
                   else "no incidents listed (config/incidents.yaml)"},
    ]
    by_market: dict[str, Counter] = defaultdict(Counter)
    for a in actions:
        for m in a["markets"]:
            by_market[m][a["caller_type"]] += 1
    types = ["vote", "steward", "risk_oracle", "guardian", "automation", "deployer", "unknown"]
    unknown: dict[tuple, dict] = {}
    for a in actions:
        if a["caller_type"] != "unknown":
            continue
        u = unknown.setdefault((a["tx_to"], a["selector"]), {
            "target": a["tx_to"] or "", "selector": a["selector"] or "", "transactions": 0, "rate_changes": 0,
            "first": None, "last": None, "markets": set(), "events": Counter(), "calls_to": set()})
        u["calls_to"].update(a.get("inner_targets") or ())
        u["transactions"] += 1
        u["rate_changes"] += a["rate_change"]
        u["first"] = min(u["first"] or a["hour_utc"], a["hour_utc"])
        u["last"] = max(u["last"] or a["hour_utc"], a["hour_utc"])
        u["markets"].update(a["markets"])
        u["events"].update(a["events"])
    oracle: dict[str, dict] = {}
    for a in actions:
        if a["caller_type"] == "risk_oracle" and a["rate_change"]:
            for r in a["reserves"]:
                o = oracle.setdefault(r, {"reserve": r, "first": a["hour_utc"], "last": a["hour_utc"], "changes": 0})
                o["first"], o["last"] = min(o["first"], a["hour_utc"]), max(o["last"], a["hour_utc"])
                o["changes"] += 1
    items: dict[str, Counter] = defaultdict(Counter)
    for p in proposals:
        g = items[f"{p['governor']} {p['kind']}"]
        g["items"] += 1
        g["executed"] += bool(p.get("executed_utc"))
        g["cancelled"] += bool(p.get("cancelled_utc"))
        g["with_config_changes"] += p["config_changes"] > 0
        g["without_title"] += not p.get("title")
    titles_path = store.file(*TITLES)
    tables = {
        "Governance items": [{"governor_kind": k, **dict(v)} for k, v in sorted(items.items())],
        "Configuration changes by caller type (transactions)": [
            {"market": m, **{t: c[t] for t in types}} for m, c in sorted(by_market.items())],
        "Unidentified callers": [
            {**{k: v for k, v in u.items() if k not in ("markets", "events", "first", "last", "calls_to")},
             "first": f"{u['first']:%Y-%m-%d}", "last": f"{u['last']:%Y-%m-%d}",
             "markets": ", ".join(sorted(u["markets"])),
             "events": ", ".join(e for e, _ in u["events"].most_common(4)),
             "calls_to (batched)": ", ".join(sorted(u["calls_to"])[:6])}
            for u in sorted(unknown.values(), key=lambda u: -u["transactions"])[:30]],
        "Rate changes by the risk oracle, by reserve": [
            {**o, "first": f"{o['first']:%Y-%m-%d %H:%M}", "last": f"{o['last']:%Y-%m-%d %H:%M}"}
            for o in sorted(oracle.values(), key=lambda o: o["first"])],
        "Times out of order (first 50)": order[:50],
        "Executed Aave payloads that no proposal sent (Ethereum)": [
            {"payload": p["id"], "executed": f"{p['executed_utc']:%Y-%m-%d %H:%M}", "title": p.get("title") or ""}
            for p in unsent[:50]],
        "Incidents": [{"incident": i["key"], "start": f"{i['start_utc']:%Y-%m-%d %H:%M}", "title": i["title"],
                       "first_tx": i["first_tx"] or "", "sources": len(i["sources"])} for i in incidents],
        "Incidents with a problem": bad_incidents,
    }
    if titles_path.is_file():
        rows = store.read(titles_path).to_pylist()
        status = Counter(r["status"].split(":")[0] for r in rows)
        tables["Titles fetched"] = [{"status": k, "count": v} for k, v in sorted(status.items())]
        failures = Counter(r["status"] for r in rows if r["status"].startswith("failed"))
        tables["Titles that failed, by what each gateway answered (most common 10)"] = [
            {"answer": k, "count": v} for k, v in failures.most_common(10)]
    return _write(settings, "chunk6_governance", "Chunk 6: governance actions and incidents (R18)", checks, tables)
