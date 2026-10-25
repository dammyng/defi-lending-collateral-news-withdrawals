"""Checks for chunk 8: the position spells (D2) and the wallet status (D3).

`ch1runs qa positions` writes reports/qa/chunk8_positions.md (and .json):

* every month of every market's D2 built from its current inputs, without problems, each month starting where
  the last ended; and D3 built from its current inputs, its runs in order and its flags consistent;
* D2 against the ledger: the positions open at each month's end are D1's balances then (D1_state; for Compound
  v3, the supply principals and D1_comet_debt_state), exactly, wallet by wallet;
* Compound v3 collateral: the balances in D2 add up to R07's total of each asset (totalsCollateral) at every
  hour, exactly; and the debt principals to R07's total borrow base (D1_comet_debt, within 10^-5);
* read from the endpoint at month ends, for a sample of wallets: Aave-family scaled balances, collateral and
  borrowing flags (getUserConfiguration) and e-mode (getUserEMode), exactly; Compound v3 principals (userBasic),
  within a millionth, and collateral (userCollateral), exactly;
* the design's check of the pure-supplier status, both ways (A4): wallet-hours D3 calls pure owe under
  PURE_LIMIT_USD at the hour's start and 12 and 24 hours before (getUserAccountData in the three Aave-family
  markets, borrowBalanceOf in the five Compound v3 markets, valued as D3 values them), among them wallets that
  owed in the past 30 days and wallets holding dust debt; and wallet-hours with debt owe at least
  DEBT_FLOOR_USD. The margins allow for interest and prices moving since D3 last valued the debt.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
from collections import Counter, defaultdict
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ch1runs import positions as P
from ch1runs import wallet_status as S
from ch1runs.abi import decode_return, encode_call
from ch1runs.comet import R06, R07_COLLATERAL
from ch1runs.comet_debt import DEBT_STATE, reconcile_debt
from ch1runs.comet_debt import TOLERANCE as DEBT_TOLERANCE
from ch1runs.ledger import D1_STATE, ERAS_FILE
from ch1runs.multicall import Call, run_multicalls
from ch1runs.qa import _write
from ch1runs.state import TABLE as R05
from ch1runs.util import iso, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.qa_positions")

LISTED = 20
SEED = "ch1runs chunk 8 checks"
AAVE_SAMPLE = (10, 3)    # (market-months, wallets in each) read from the endpoint
COMET_SAMPLE = (10, 2)
STATUS_SAMPLE = {"pure": 15, "pure, owed in the past 30 days": 15, "pure, holding dust debt": 20, "debtor": 50}
PURE_LIMIT_USD = 1.5
DEBT_FLOOR_USD = 0.5
LOOK_BACK = (0, 12 * 3600, 24 * 3600)  # pure wallet-hours are read at T, T - 12 h and T - 24 h
_D2_PROBLEMS = ("no_transaction_index", "collateral_below_zero", "absorbed_not_the_balance")
_D3_PROBLEMS = ("carried_rows_differ", "closed_but_not_open", "opened_while_open", "debt_without_price",
                "morpho_shares_below_zero")


def _multicalls(client, settings, jobs):
    return run_multicalls(client, settings.rpc.multicall.address, jobs, settings.rpc.multicall.max_calls_per_multicall)


def _h(*parts) -> int:
    return int(hashlib.sha256("|".join([SEED, *map(str, parts)]).encode()).hexdigest(), 16)


def _pick(items: list, k: int, *salt) -> list:
    return sorted(items, key=lambda x: _h(*salt, x))[:k]


# ---------------------------------------------------------------------------- D2 against the ledger

def _open_at_end(store, market: str, month: str) -> dict[tuple[str, str, str], tuple[int, int, int]]:
    t = store.read(store.partition(P.D2, market=market, month=month),
                   columns=["owner", "reserve", "kind", "valid_to_block", "supply", "variable_debt", "stable_debt"])
    t = t.filter(pc.is_null(t["valid_to_block"]))
    c = t.to_pydict()
    return {(o, r, k): (int(s), int(v or 0), int(sd or 0))
            for o, r, k, s, v, sd in zip(c["owner"], c["reserve"], c["kind"], c["supply"], c["variable_debt"],
                                         c["stable_debt"], strict=True) if k != "collateral"}


def ledger_differences(settings, store, market: str, month: str, eras: dict[str, tuple[str, str]],
                       comet: dict | None = None) -> list[dict[str, Any]]:
    """D2's positions open at the month's end against the ledger's balances then."""
    ours = _open_at_end(store, market, month)
    theirs: dict[tuple[str, str, str], list[int]] = {}
    state = store.partition(D1_STATE, market=market, month=month)
    rows = store.read(state, columns=["token", "owner", "scaled"]).to_pydict() if state.is_file() else None
    if rows is None:
        return [{"market": market, "month": month, "what": "no D1_state"}]
    if market in settings.markets:
        slot = {"atoken": 0, "vdebt": 1, "sdebt": 2}
        for token, owner, scaled in zip(rows["token"], rows["owner"], rows["scaled"], strict=True):
            if int(scaled) and token in eras:
                reserve, kind = eras[token]
                theirs.setdefault((owner, reserve, "reserve"), [0, 0, 0])[slot[kind]] = int(scaled)
    else:
        for token, owner, scaled in zip(rows["token"], rows["owner"], rows["scaled"], strict=True):
            if token == comet["comet"] and int(scaled) > 0:
                theirs.setdefault(owner, [0, 0, 0])[0] = int(scaled)
        debt = store.partition(DEBT_STATE, market=market, month=month)
        if debt.is_file():
            d = store.read(debt, columns=["owner", "scaled"]).to_pydict()
            for owner, scaled in zip(d["owner"], d["scaled"], strict=True):
                if int(scaled):
                    theirs.setdefault(owner, [0, 0, 0])[1] = int(scaled)
        theirs = {(o, comet["base_token"], "base"): v for o, v in theirs.items()}
    out = []
    for key in sorted(set(ours) | set(theirs)):
        a, b = ours.get(key), tuple(theirs[key]) if key in theirs else None
        if a != b:
            out.append({"market": market, "month": month, "owner": key[0], "reserve": key[1], "D2": str(a),
                        "ledger": str(b)})
    return out


# ---------------------------------------------------------------------------- Compound v3 collateral

def collateral_gaps(store, market: str, month: str, comet: str | None = None,
                    previous: dict[str, tuple[int, int]] | None = None) -> tuple[int, list[dict[str, Any]]]:
    """D2's collateral balances summed at each R07 read of the month against R07's total of each asset.

    The total includes what the market itself holds when its first implementation (2022) kept absorbed
    collateral as its own until sold (buyCollateral then emitted WithdrawCollateral from the market); D2 holds
    accounts only. So R07's total less D2's must never be below zero, and may change only across an absorption
    or such a sale. `previous` carries each asset's (block, gap) from month to month."""
    import bisect

    previous = previous if previous is not None else {}
    path = store.partition(R07_COLLATERAL, month=month)
    if not path.is_file():
        return 0, []
    r7 = store.read(path, columns=["market", "snapshot_utc", "block_number", "asset", "total_supply_asset"])
    r7 = r7.filter(pc.equal(r7["market"], market)).to_pydict()
    d2 = store.read(store.partition(P.D2, market=market, month=month),
                    columns=["reserve", "kind", "valid_from_block", "valid_from_tx", "valid_to_block", "supply"])
    d2 = d2.filter(pc.equal(d2["kind"], "collateral")).to_pydict()
    deltas: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for asset, b, tx, end, s in zip(d2["reserve"], d2["valid_from_block"], d2["valid_from_tx"], d2["valid_to_block"],
                                    d2["supply"], strict=True):
        deltas[asset].append((-1 if tx == -1 else b, int(s)))  # carried rows held at the month's start too
        if end is not None:
            deltas[asset].append((end, -int(s)))
    sums: dict[str, tuple[list[int], list[int]]] = {}
    for asset, ds in deltas.items():
        ds.sort()
        blocks, running, total = [], [], 0
        for b, v in ds:
            total += v
            blocks.append(b)
            running.append(total)
        sums[asset] = (blocks, running)
    own: dict[str, list[int]] = defaultdict(list)  # blocks where the market's own holdings may change
    r6 = store.partition(R06, market=market, month=month)
    if r6.is_file():
        ev = store.read(r6, columns=["block_number", "event", "from_address", "asset"])
        ev = ev.filter(pc.is_in(ev["event"], pa.array(["AbsorbCollateral", "WithdrawCollateral"]))).to_pydict()
        for b, e, frm, asset in zip(ev["block_number"], ev["event"], ev["from_address"], ev["asset"], strict=True):
            if e == "AbsorbCollateral" or frm == comet:
                own[asset].append(b)
        for v in own.values():
            v.sort()
    compared, gaps = 0, []
    order = sorted(range(len(r7["asset"])), key=lambda k: r7["block_number"][k])
    for k in order:
        t, block, asset = r7["snapshot_utc"][k], r7["block_number"][k], r7["asset"][k]
        want = r7["total_supply_asset"][k]
        if want is None:
            continue
        blocks, running = sums.get(asset, ([], []))
        j = bisect.bisect_right(blocks, block) - 1
        got = running[j] if j >= 0 else 0
        gap = int(want) - got
        compared += 1
        before = previous.get(asset)
        moved = before is not None and gap != before[1] and not (
            bisect.bisect_right(own.get(asset, []), block) > bisect.bisect_right(own.get(asset, []), before[0]))
        if gap < 0 or moved:
            gaps.append({"market": market, "hour": iso(int(t.timestamp())), "asset": asset, "D2": str(got),
                         "R07": str(want), "the market's own before": str(before[1]) if before else ""})
        previous[asset] = (block, gap)
    return compared, gaps


# ---------------------------------------------------------------------------- D3's own consistency

def status_consistency(table, month: str) -> list[str]:
    lo, hi = to_unix(month_start(month)), to_unix(next_month_start(month))
    c = table.to_pydict()
    bad = []
    last: dict[str, int] = {}
    for k in range(table.num_rows):
        w, a, b = c["wallet"][k], int(c["from_utc"][k].timestamp()), int(c["to_utc"][k].timestamp())
        if not lo <= a < b <= hi:
            bad.append(f"{w} {iso(a)}..{iso(b)} outside the month")
        if a < last.get(w, lo):
            bad.append(f"{w} {iso(a)} overlaps or is out of order")
        last[w] = b
        has, d24, d30, pure = c["has_debt"][k], c["debt_24h"][k], c["debt_30d"][k], c["pure"][k]
        strict = c["pure_strict"][k] if "pure_strict" in c else pure  # D3 before chunk 9 has no pure_strict
        if (has and not d24) or (d24 and not d30) or pure == d24 or (strict and not pure):
            bad.append(f"{w} {iso(a)} flags inconsistent")
    return bad


# ---------------------------------------------------------------------------- the endpoint

def _aave_jobs(settings, store, registry, hour_index, months_by_market: dict[str, list[str]]) -> list[dict]:
    """Sampled Aave-family wallets at month ends, with what D2's state says of them."""
    pairs = [(m, mo) for m, ms in months_by_market.items() if m in settings.markets for mo in ms]
    out = []
    for market, month in _pick(pairs, AAVE_SAMPLE[0], "aave"):
        end = to_unix(next_month_start(month))
        if end > hour_index.last_unix:
            continue
        block = hour_index.block_before(end)
        state = store.read(store.partition(P.D2_STATE, market=market, month=month)).to_pylist()
        owners = sorted({r["owner"] for r in state})
        ids = {}
        r05 = store.partition(R05, market=market, month=month)
        if r05.is_file():
            t = store.read(r05, columns=["reserve", "reserve_id"]).to_pydict()
            ids = {r: i for r, i in zip(t["reserve"], t["reserve_id"], strict=True) if i is not None}
        pool = next((a for a, info in registry.roles(market).items() if info.role == "pool"), None)
        for owner in _pick(owners, AAVE_SAMPLE[1], market, month):
            mine = {r["reserve"]: r for r in state if r["owner"] == owner and r["kind"] == "reserve"}
            emode = next((int(r["emode"]) for r in state if r["owner"] == owner and r["kind"] == "emode"), 0)
            out.append({"market": market, "month": month, "block": block, "owner": owner, "pool": pool,
                        "reserves": registry.active_reserves(market, block), "ids": ids, "d2": mine, "emode": emode})
    return out


def check_aave_state(client, settings, jobs: list[dict]) -> list[dict[str, Any]]:
    calls = []
    for n, j in enumerate(jobs):
        w = j["owner"]
        mine = [Call(j["pool"], encode_call("getUserConfiguration(address)", w), key=(n, "config", None)),
                Call(j["pool"], encode_call("getUserEMode(address)", w), key=(n, "emode", None))]
        for r in j["reserves"]:
            mine.append(Call(r["a_token"], encode_call("scaledBalanceOf(address)", w), key=(n, "supply", r["reserve"])))
            if r["variable_debt_token"]:
                mine.append(Call(r["variable_debt_token"], encode_call("scaledBalanceOf(address)", w),
                                 key=(n, "variable_debt", r["reserve"])))
            p = j["d2"].get(r["reserve"])
            if p is not None and int(p["stable_debt"] or 0) and r["stable_debt_token"]:
                mine.append(Call(r["stable_debt_token"], encode_call("principalBalanceOf(address)", w),
                                 key=(n, "stable_debt", r["reserve"])))
        calls.append((j["block"], mine))
    results = _multicalls(client, settings, calls)
    out = []
    for j, res in zip(jobs, results, strict=True):
        got = {}
        failed = []
        for x in res:
            _n, what, reserve = x.key
            if not x.success:
                failed.append(f"{what} {reserve or ''}".strip())
                continue
            got[(what, reserve)] = int(decode_return(["uint256"], x.data)[0])
        differ = []
        if got.get(("emode", None), 0) != j["emode"]:
            differ.append(f"e-mode {got.get(('emode', None))} on chain, {j['emode']} in D2")
        bits = got.get(("config", None), 0)
        for r in j["reserves"]:
            p = j["d2"].get(r["reserve"])
            ours = {"supply": int(p["supply"]) if p else 0, "variable_debt": int(p["variable_debt"] or 0) if p else 0,
                    "stable_debt": int(p["stable_debt"] or 0) if p else 0}
            for what in ("supply", "variable_debt", "stable_debt"):
                if (what, r["reserve"]) in got and got[(what, r["reserve"])] != ours[what]:
                    differ.append(f"{what} {r['symbol']}: {got[(what, r['reserve'])]} on chain, {ours[what]} in D2")
            rid = j["ids"].get(r["reserve"])
            if rid is not None:
                if bool(bits >> (2 * rid + 1) & 1) != bool(p and p["collateral_on"]):
                    differ.append(f"collateral flag {r['symbol']}")
                if bool(bits >> (2 * rid) & 1) != bool(ours["variable_debt"] or ours["stable_debt"]):
                    differ.append(f"borrowing flag {r['symbol']}")
        out.append({"market": j["market"], "month": j["month"], "owner": j["owner"],
                    "reserves read": len(j["reserves"]), "positions in D2": len(j["d2"]),
                    "agree": not differ and not failed,
                    "differences": "; ".join(differ[:5]), "failed reads": ", ".join(failed[:5])})
    return out


def _comet_jobs(settings, store, comets, hour_index, months_by_market: dict[str, list[str]]) -> list[dict]:
    pairs = [(m, mo) for m, ms in months_by_market.items() if m in settings.comets for mo in ms]
    out = []
    for market, month in _pick(pairs, COMET_SAMPLE[0], "comet"):
        end = to_unix(next_month_start(month))
        row = comets.market(market)
        if end > hour_index.last_unix or row is None:
            continue
        block = hour_index.block_before(end)
        state = store.read(store.partition(P.D2_STATE, market=market, month=month)).to_pylist()
        owners = sorted({r["owner"] for r in state})
        assets = [a["asset"] for a in comets.assets(market)]
        for owner in _pick(owners, COMET_SAMPLE[1], market, month):
            mine = [r for r in state if r["owner"] == owner]
            base = next((r for r in mine if r["kind"] == "base"), None)
            principal = (int(base["supply"]) - int(base["variable_debt"] or 0)) if base else 0
            coll = {r["reserve"]: int(r["supply"]) for r in mine if r["kind"] == "collateral"}
            out.append({"market": market, "month": month, "block": block, "owner": owner, "comet": row["comet"],
                        "assets": sorted(set(assets) | set(coll)), "principal": principal, "collateral": coll})
    return out


def check_comet_state(client, settings, jobs: list[dict]) -> list[dict[str, Any]]:
    calls = []
    for n, j in enumerate(jobs):
        mine = [Call(j["comet"], encode_call("userBasic(address)", j["owner"]), key=(n, "basic", None))]
        mine += [Call(j["comet"], encode_call("userCollateral(address,address)", j["owner"], a), key=(n, "coll", a))
                 for a in j["assets"]]
        calls.append((j["block"], mine))
    results = _multicalls(client, settings, calls)
    out = []
    for j, res in zip(jobs, results, strict=True):
        differ, failed, principal = [], [], None
        for x in res:
            _n, what, asset = x.key
            if not x.success:
                failed.append(f"{what} {asset or ''}".strip())
                continue
            if what == "basic":
                principal = int(decode_return(["int104", "uint64", "uint64", "uint16", "uint8"], x.data)[0])
            else:
                bal = int(decode_return(["uint128", "uint128"], x.data)[0])
                if bal != j["collateral"].get(asset, 0):
                    differ.append(f"collateral {asset[:10]}: {bal} on chain, {j['collateral'].get(asset, 0)} in D2")
        apart = None if principal is None else abs(principal - j["principal"])
        if apart is not None and apart > max(100, abs(principal) // 10**6):
            differ.append(f"principal {principal} on chain, {j['principal']} in D2")
        out.append({"market": j["market"], "month": j["month"], "owner": j["owner"], "principal": principal,
                    "units apart": apart, "agree": not differ and not failed and principal is not None,
                    "differences": "; ".join(differ[:5]), "failed reads": ", ".join(failed[:5])})
    return out


def _status_samples(store, settings, months: list[str]) -> list[dict]:
    """Wallet-hours of each category in STATUS_SAMPLE: the runs with the smallest hashes, an hour in each by hash.
    Read a month at a time, keeping only the candidates so far."""
    import heapq

    best: dict[str, list[tuple[int, tuple]]] = defaultdict(list)  # category -> heap of (-hash, run)

    def offer(category: str, item: tuple) -> None:
        h = -_h(category, item)
        heap = best[category]
        if len(heap) < STATUS_SAMPLE[category]:
            heapq.heappush(heap, (h, item))
        elif h > heap[0][0]:
            heapq.heapreplace(heap, (h, item))

    markets = list(settings.markets) + list(settings.comets)
    owing: set[str] = set()
    for k, m in enumerate(months):
        t = store.read(store.partition(S.D3, month=m), columns=["wallet", "from_utc", "to_utc", "has_debt",
                                                                 "debt_30d", "pure"])
        start = to_unix(month_start(m))
        kinds = ((t["pure"], "pure"), (pc.and_(t["pure"], t["debt_30d"]), "pure, owed in the past 30 days"),
                 (t["has_debt"], "debtor"))
        for mask, category in kinds:
            c = t.filter(mask).select(["wallet", "from_utc", "to_utc"]).to_pydict()
            for w, a, b in zip(c["wallet"], c["from_utc"], c["to_utc"], strict=True):
                a, b = int(a.timestamp()), int(b.timestamp())
                offer(category, (w, a, b))
                if category == "pure" and k and a == start and w in owing:
                    # pure at the month's start while holding debt at the last month's end: debt under $1
                    offer("pure, holding dust debt", (w, start, start + 3600))
        owing = set()
        for market in markets:
            path = store.partition(P.D2_STATE, market=market, month=m)
            if path.is_file():
                d = store.read(path, columns=["owner", "variable_debt", "stable_debt"]).to_pydict()
                owing |= {o for o, v, sd in zip(d["owner"], d["variable_debt"], d["stable_debt"], strict=True)
                          if int(v or 0) or int(sd or 0)}
    out = []
    for category in STATUS_SAMPLE:
        for _neg, (w, a, b) in sorted(best.get(category, []), reverse=True):
            span = (b - a) // 3600
            out.append({"category": category, "wallet": w, "hour": a + 3600 * (_h(category, w, a) % span)})
    return out


def check_status(client, settings, store, hour_index, registry, comets, samples: list[dict],
                 first_blocks: dict[str, int]) -> list[dict[str, Any]]:
    """Each sampled wallet's debt in the eight markets at the hours that decide its status, from the endpoint."""
    rows = {k: comets.market(k) for k in settings.comets if comets is not None and comets.market(k)}
    valuer = S.Valuer(store, list(settings.markets), rows, *S._registries(settings, store)[:2])
    valuer.load_first(S.iter_months(settings.state_start, settings.extraction_end))
    pools = {m: next((a for a, info in registry.roles(m).items() if info.role == "pool"), None)
             for m in settings.markets} if registry else {}
    units: dict[tuple[str, str], int] = {}
    reads = []
    for n, s in enumerate(samples):
        backs = LOOK_BACK if s["category"] != "debtor" else (0,)
        for back in backs:
            t = s["hour"] - back
            if t < hour_index.first_unix:
                continue
            reads.append((n, t, hour_index.block_before(t)))
    jobs = []
    for n, _t, block in reads:
        w = samples[n]["wallet"]
        calls = [Call(p, encode_call("getUserAccountData(address)", w), key=("aave", m))
                 for m, p in pools.items() if p and first_blocks.get(m, 1 << 62) <= block]
        calls += [Call(row["comet"], encode_call("borrowBalanceOf(address)", w), key=("comet", c))
                  for c, row in rows.items() if row["deploy_block"] <= block]
        jobs.append((block, calls))
    results = _multicalls(client, settings, jobs)
    totals: dict[int, list[tuple[int, float, list[str]]]] = defaultdict(list)
    loaded = None
    for (n, t, _block), res in sorted(zip(reads, results, strict=True), key=lambda x: x[0][1]):
        month = iso(t)[:7]
        if month != loaded:
            valuer.load_month(month)
            loaded = month
        usd, failed = 0.0, []
        for x in res:
            kind, market = x.key
            if not x.success:
                failed.append(market)
                continue
            if kind == "aave":
                debt = int(decode_return(["uint256"] * 6, x.data)[1])
                if (market, month) not in units:
                    path = store.partition(R05, market=market, month=month)
                    u = None
                    if path.is_file():
                        col = store.read(path, columns=["base_currency_unit"]).column(0).drop_null()
                        u = int(col[0].as_py()) if len(col) else None
                    units[(market, month)] = u or 10**8
                usd += debt / units[(market, month)]
            else:
                bal = int(decode_return(["uint256"], x.data)[0])
                price = valuer.base_price(market, t)
                usd += float("inf") if bal and price is None else bal * (price or 0)
        totals[n].append((t, usd, failed))
    out = []
    for n, s in enumerate(samples):
        seen = sorted(totals.get(n, []))
        worst = max((u for _t, u, _f in seen), default=None)
        at_t = next((u for t, u, _f in seen if t == s["hour"]), None)
        failed = sorted({m for _t, _u, f in seen for m in f})
        if s["category"] == "debtor":
            ok = at_t is not None and at_t >= DEBT_FLOOR_USD
        else:
            ok = worst is not None and worst < PURE_LIMIT_USD
        out.append({"category": s["category"], "wallet": s["wallet"], "hour": iso(s["hour"]),
                    "owed at the hour (USD)": None if at_t is None else round(at_t, 4),
                    "most owed in the 24 h (USD)": None if worst is None else round(worst, 4),
                    "agree": ok and not failed, "failed reads": ", ".join(failed)})
    return out


# ---------------------------------------------------------------------------- the report

def qa_positions(settings, store, hour_index, client=None, registry=None, comets=None) -> bool:
    eras_path = store.file(*ERAS_FILE)
    eras = {}
    if eras_path.is_file():
        for r in store.read(eras_path).to_pylist():
            eras[r["token"]] = (r["reserve"], r["token_type"])
    markets = list(settings.markets) + list(settings.comets)
    built, stale, missing, problems = [], [], [], Counter()
    months_by_market: dict[str, list[str]] = {}
    ledger_bad, compared_months = [], 0
    held: dict[str, dict[str, tuple[int, int]]] = {}  # the market's own collateral, carried from month to month
    coll_hours, coll_gaps, debt_rows, d2_rows = 0, [], [], []
    for market in markets:
        expected = P.chains(settings, store, market)
        if not expected:
            continue
        months_by_market[market] = list(expected)
        comet = comets.market(market) if comets and market in settings.comets else None
        if market in settings.comets and comet is None:
            continue
        kinds: Counter = Counter()
        for month, chain in expected.items():
            path = store.partition(P.D2, market=market, month=month)
            if not path.is_file():
                missing.append(f"{market} {month}")
                continue
            params = store.manifest(path).get("params", {})
            if params.get("chain") != chain:
                stale.append(f"{market} {month}")
            built.append((market, month))
            problems.update({k: v for k, v in params.get("stats", {}).items() if k in _D2_PROBLEMS})
            kinds.update(params.get("rows_by_kind", {}))
            ledger_bad += ledger_differences(settings, store, market, month, eras, comet)
            compared_months += 1
            if market in settings.comets:
                n, gaps = collateral_gaps(store, market, month, comet["comet"], held.setdefault(market, {}))
                coll_hours += n
                coll_gaps += gaps
        d2_rows.append({"market": market, "months": len(expected), "rows": sum(kinds.values()),
                        **{f"{k} rows": v for k, v in sorted(kinds.items())}})
        if market in settings.comets and store.files(DEBT_STATE):
            debt_rows.append(reconcile_debt(store, market))
    if not months_by_market:
        raise SystemExit("D2 (position spells) missing: run `ch1runs positions` (chunk 8).")
    chain_breaks = []
    for market, months in months_by_market.items():
        for a, b in itertools.pairwise(months):
            if not (store.partition(P.D2, market=market, month=a).is_file()
                    and store.partition(P.D2, market=market, month=b).is_file()):
                continue
            ends = _open_at_end(store, market, a)
            t = store.read(store.partition(P.D2, market=market, month=b),
                           columns=["owner", "reserve", "kind", "valid_from_tx", "supply", "variable_debt",
                                    "stable_debt"])
            t = t.filter(pc.equal(t["valid_from_tx"], -1)).to_pydict()
            starts = {(o, r, k): (int(s), int(v or 0), int(sd or 0))
                      for o, r, k, s, v, sd in zip(t["owner"], t["reserve"], t["kind"], t["supply"],
                                                   t["variable_debt"], t["stable_debt"], strict=True)
                      if k != "collateral"}
            if ends != starts:
                chain_breaks.append(f"{market} {b}")
    # D3
    d3_stale, d3_bad, d3_problems, d3_rows = [], [], Counter(), []
    digest = None
    try:
        read, report, have = S._months(settings, store, markets)
        _decimals, _symbols, comet_rows = S._registries(settings, store)
        digest = S._digest(store, S.input_paths(settings, store, read, have, comet_rows), S._rules())
    except SystemExit:
        report = []
    for m in report:
        path = store.partition(S.D3, month=m)
        if not path.is_file():
            d3_stale.append(f"{m} (missing)")
            continue
        p = store.manifest(path).get("params", {})
        if p.get("digest") != digest:
            d3_stale.append(m)
        d3_problems.update({k: v for k, v in p.get("stats", {}).items() if k in _D3_PROBLEMS})
        d3_bad += status_consistency(store.read(path), m)
        hours = max(p.get("wallet_hours", 0), 1)
        d3_rows.append({"month": m, "wallets": p.get("wallets"), "runs": p.get("rows"),
                        "wallet-hours": p.get("wallet_hours"),
                        "pure": f"{p.get('pure_wallet_hours', 0) / hours:.1%}",
                        "pure without the $1 floor": f"{p.get('pure_strict_wallet_hours', 0) / hours:.1%}",
                        "with debt": f"{p.get('debt_wallet_hours', 0) / hours:.1%}",
                        "with Morpho Blue debt": f"{p.get('morpho_wallet_hours', 0) / hours:.2%}",
                        "unlabelled wallets": p.get("unlabelled_wallets")})
    # the endpoint
    aave_rows, comet_rows_out, status_rows = [], [], []
    if client is not None:
        if registry is not None:
            aave_rows = check_aave_state(client, settings, _aave_jobs(settings, store, registry, hour_index,
                                                                      months_by_market))
        if comets is not None:
            comet_rows_out = check_comet_state(client, settings, _comet_jobs(settings, store, comets, hour_index,
                                                                             months_by_market))
        if report and all(store.partition(S.D3, month=m).is_file() for m in report):
            first_blocks = {m: registry.first_block(m) for m in settings.markets} if registry else {}
            samples = _status_samples(store, settings, report)
            status_rows = check_status(client, settings, store, hour_index, registry, comets, samples,
                                       {k: v for k, v in first_blocks.items() if v is not None})
    debt_bad = [r for r in debt_rows if r["hours_beyond_tolerance"]]
    by_cat = Counter(r["category"] for r in status_rows)
    bad_status = [r for r in status_rows if not r["agree"]]
    checks = [
        {"check": "every month of every market's D2 built from its current inputs (the ledger, R02, R06), each month "
                  "starting with the positions the last one ended with",
         "pass": not missing and not stale and not chain_breaks,
         "detail": f"{len(built)} market-months; {len(missing)} missing, {len(stale)} built from older inputs, "
                   f"{len(chain_breaks)} not starting where the last ended"
                   + (f" (first: {(missing + stale + chain_breaks)[0]}; run `ch1runs positions`)"
                      if missing or stale or chain_breaks else "")},
        {"check": "D2 built without problems (every log with its transaction's index; Compound v3 collateral never "
                  "below zero and absorbed whole)",
         "pass": not problems, "detail": ", ".join(f"{k} {v}" for k, v in sorted(problems.items())) or "none"},
        {"check": "the positions open at each month's end are the ledger's balances then (D1_state; for Compound v3 "
                  "the supply principals and D1_comet_debt_state), exactly",
         "pass": compared_months > 0 and not ledger_bad,
         "detail": f"{compared_months} market-months; {len(ledger_bad)} positions differ"},
        {"check": "Compound v3 collateral in D2 adds up to R07's total of each asset at every hour, exactly, but for "
                  "what the market itself holds (absorbed collateral kept until sold, 2022), which changes only "
                  "across an absorption or a sale and is never below zero",
         "pass": not settings.comets or (coll_hours > 0 and not coll_gaps),
         "detail": f"{coll_hours} asset-hours; {len(coll_gaps)} apart; the markets' own at the end: "
                   + (", ".join(f"{m} {a[:10]} {g}" for m, d in held.items() for a, (_b, g) in sorted(d.items()) if g)
                      or "none")},
        {"check": f"Compound v3 debt principals add up to R07's total borrow base at every hour (within "
                  f"{DEBT_TOLERANCE:g})",
         "pass": not settings.comets or (bool(debt_rows) and not debt_bad),
         "detail": "; ".join(f"{r['market']}: {r['hours']} hours, largest gap {r['max_share_apart']:.1e}"
                             for r in debt_rows) or "D1_comet_debt missing: run `ch1runs ledger`"},
        {"check": "D3 built for every month from state_start from its current inputs, its runs in order and its "
                  "flags consistent (debt at the hour's start implies debt in 24 hours implies debt in 30 days)",
         "pass": bool(report) and not d3_stale and not d3_bad and not d3_problems,
         "detail": f"{len(report)} months; {len(d3_stale)} missing or stale, {len(d3_bad)} rows inconsistent; "
                   + (", ".join(f"{k} {v}" for k, v in sorted(d3_problems.items())) or "no problems")},
        {"check": "a sample of Aave-family wallets read from the endpoint at month ends: scaled balances, collateral "
                  "and borrowing flags and e-mode as in D2, exactly",
         "pass": client is not None and bool(aave_rows) and all(r["agree"] for r in aave_rows),
         "detail": "no endpoint (set ETH_RPC_URL)" if client is None else
                   f"{len(aave_rows)} wallets; {sum(not r['agree'] for r in aave_rows)} differ"},
        {"check": "a sample of Compound v3 accounts read from the endpoint at month ends: principal (userBasic) within "
                  "a millionth and collateral (userCollateral) exactly as in D2",
         "pass": not settings.comets or (client is not None and bool(comet_rows_out)
                                         and all(r["agree"] for r in comet_rows_out)),
         "detail": "no endpoint (set ETH_RPC_URL)" if client is None else
                   f"{len(comet_rows_out)} accounts; {sum(not r['agree'] for r in comet_rows_out)} differ"},
        {"check": f"pure-supplier status both ways (A4): pure wallet-hours owe under ${PURE_LIMIT_USD} at the hour and "
                  f"12 and 24 hours before; wallet-hours with debt owe at least ${DEBT_FLOOR_USD} (endpoint)",
         "pass": client is not None and bool(status_rows) and not bad_status,
         "detail": "no endpoint (set ETH_RPC_URL)" if client is None else
                   ", ".join(f"{k} {v}" for k, v in by_cat.items()) + f"; {len(bad_status)} disagree"},
    ]
    return _write(settings, "chunk8_positions", "Chunk 8: position spells (D2) and wallet status (D3)", checks, {
        "D2 by market": d2_rows, "D3 by month": d3_rows, "Compound v3 debt": debt_rows,
        "D2 positions that differ from the ledger": ledger_bad[:LISTED],
        "Collateral apart from R07": coll_gaps[:LISTED],
        "D3 rows inconsistent": [{"row": x} for x in d3_bad[:LISTED]],
        "Aave-family wallets read": aave_rows, "Compound v3 accounts read": comet_rows_out,
        "Pure-supplier check": status_rows})
