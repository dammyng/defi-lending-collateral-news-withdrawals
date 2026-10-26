"""Checks for chunk 10, where withdrawn funds go (D6_destinations), with the tables it is built from.

`ch1runs qa destinations` writes reports/qa/chunk10_destinations.md (and .json). D6_destinations is an outcome
table: its checks read D6_state (the pools' withdrawals and the hour's dollar price) and never a shock or exposure
table (D4, D5, D6_shocks; the blinding, docs/decisions.md, 25 October 2026).

* the inputs: R12_exchange_wallets built from the files in <data>/reference/ as they are now, every address valid;
  R12_destination_probes holding every address that first received withdrawn funds, read at the extraction's last
  block, with at most 1% of reads failed; D6_deposit_addresses built from the current wallets and R12's forwards;
* every market-month of D6_destinations built from its current inputs;
* each row's classes add up to its withdrawals, none below zero;
* the groups partition the withdrawals: pure, levered, Sky's and the treasury's, with those of wallets of unknown
  status, add up to D6_state's withdrawals, pool by pool and month by month; the strict and direct pure, and the
  pure without the bots' wallets (`pure_no_bots`), are parts of the pure;
* every withdrawal R12 should have followed has its window, and every address its funds reached was probed;
* the blinding: D6_destinations' inputs include no shock or exposure table;
* the hand check of the forwarding rule (tools/hand_checks/README.md): a seeded sample of 50 deposit addresses,
  written once to reports/hand_checks/d6_deposit_addresses.csv and never overwritten; the report counts what has
  been filled in.

Tables, not checks: where pure suppliers' withdrawals went, by market and year, in dollars (the exchanges' lists
are recent, so earlier years may find fewer exchange wallets: compare the years); the same by group; the
contracts not recognised that received the most (to add to config/destinations.yaml); what went back to the
study's own markets; how the withdrawals were followed; the exchanges' wallets; the deposit addresses found, by
exchange and year.
"""

from __future__ import annotations

import csv
import math
import random
import re
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from eth_abi import decode as abi_decode
from eth_utils import keccak

from ch1runs import destinations as D
from ch1runs import panel as P
from ch1runs.qa import _write
from ch1runs.qa_panel import _join
from ch1runs.util import iso, iter_months, unix_seconds

TOLERANCE = 1e-9              # a row's classes against its withdrawals, relative
PARTITION_TOLERANCE = 1e-6    # the groups' withdrawals against D6_state's, relative, by pool and month
FAILED_PROBES_SHARE = 0.01
SAMPLE_SIZE = 50
SAMPLE_SEED = 20261026
WORKSHEET = "d6_deposit_addresses.csv"
WORKSHEET_KEYS = ("address", "exchange", "token", "first_forward_block", "exchange_wallet")
PATTERNS = ("deposit", "wallet", "other", "unclear")
PASS_SHARE = 0.9              # of the sample read `deposit` (45 of 50): the hand check's pass rule
LISTED = 25
ETHERSCAN = "https://etherscan.io/address/"
UNIDENTIFIED_KINDS = (*D.NAMED, "study_collateral", "contracts", "accounts", "zero_address", "not_probed")
HOWS = ("paid_to_the_owner", "routed", "paid_to_another_address", "paid_as_ether_followed", "paid_as_ether",
        "receiver_not_searched", "without_window")
GATEWAY_SAMPLE = 100          # withdrawals paid out as ether by a gateway, read from the endpoint
GATEWAY_SHARE = 0.95          # of those whose call can be read, at least this share must pay the owner
WITHDRAW_ETH = keccak(text="withdrawETH(address,uint256,address)")[:4]
WITHDRAW_ETH_PERMIT = keccak(text="withdrawETHWithPermit(address,uint256,address,uint256,uint8,bytes32,bytes32)")[:4]
BULKER_INVOKE = keccak(text="invoke(bytes32[],bytes[])")[:4]
ACTION_WITHDRAW_NATIVE = b"ACTION_WITHDRAW_NATIVE_TOKEN".ljust(32, b"\0")
_ADDRESS = re.compile(r"0x[0-9a-f]{40}")


def _f(col) -> np.ndarray:
    return P._num(col)


def _years(seconds: np.ndarray) -> np.ndarray:
    return np.asarray(seconds, dtype="datetime64[s]").astype("datetime64[Y]").astype(np.int64) + 1970


def _hours_of(hour_index, blocks) -> np.ndarray:
    """The start of the hour holding each block (clipped to the hour index)."""
    b = np.asarray(blocks, dtype=np.int64)
    k = np.clip(np.searchsorted(hour_index.blocks, b, side="left") - 1, 0, len(hour_index.times) - 1)
    return hour_index.times[k]


def _shock_tables() -> tuple[str, ...]:
    from ch1runs.exposure import D4, D4_HOURLY
    from ch1runs.returns import D5, D5_FIVE
    from ch1runs.shocks import D6_SHOCKS

    return tuple(f"{t}/" for t in (D4, D4_HOURLY, D5, D5_FIVE, D6_SHOCKS))


def _share(x: float, of: float) -> str:
    return f"{x / of:.1%}" if of > 0 else ""


def _m(dollars: float) -> float:
    """Millions of dollars, to six significant figures."""
    return float(f"{dollars / 1e6:.6g}")


# ---------------------------------------------------------------------------- the hand check's worksheet

def worksheet_rows(store, hour_index, symbol: dict[str, str]) -> list[dict[str, Any]]:
    """A seeded sample of SAMPLE_SIZE deposit addresses, each with its first forward to an exchange's wallet."""
    path = store.file(*D.DEPOSITS_FILE)
    if not path.is_file():
        return []
    first: dict[str, dict] = {}
    for r in sorted(store.read(path).to_pylist(), key=lambda r: (r["address"], r["first_block"], r["token"])):
        first.setdefault(r["address"], r)
    addresses = sorted(first)
    pick = random.Random(SAMPLE_SEED).sample(addresses, min(SAMPLE_SIZE, len(addresses)))
    hours = dict(zip(pick, _hours_of(hour_index, [first[a]["first_block"] for a in pick]).tolist(), strict=True))
    out = []
    for a in sorted(pick, key=lambda a: (first[a]["exchange"], a)):
        r = first[a]
        out.append({"address": a, "exchange": r["exchange"], "token": symbol.get(r["token"], r["token"]),
                    "forwards": r["forwards"], "first_forward_block": r["first_block"],
                    "first_forward_hour_utc": iso(int(hours[a])), "exchange_wallet": r["wallet"],
                    "address_page": f"{ETHERSCAN}{a}#tokentxns", "wallet_page": f"{ETHERSCAN}{r['wallet']}",
                    "pattern": "", "label_seen": "", "checked": ""})
    return out


def _pattern(text: str | None) -> str:
    """The word a `pattern` cell starts with (`deposit`, or `deposit: sweeps to Binance 14`); `blank` if none."""
    m = re.match(r"\s*([A-Za-z]+)", text or "")
    return m.group(1).lower() if m else "blank"


def _write_rows(path, rows: list[dict]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def keep_worksheet(path, rows: list[dict]) -> str:
    """Write the worksheet if there is none; keep one that exists (it is filled in by hand), say how far it has
    been filled in, and write the sample as built now beside it when its addresses differ."""
    if not rows:
        return "no deposit addresses yet"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        _write_rows(path, rows)
        return f"written: {len(rows)} addresses to check"
    with path.open(newline="", encoding="utf-8-sig") as fh:
        got = list(csv.DictReader(fh))
    kept = [tuple((r.get(k) or "").strip() for k in WORKSHEET_KEYS) for r in got]
    now = [tuple(str(r.get(k) if r.get(k) is not None else "").strip() for k in WORKSHEET_KEYS) for r in rows]
    filled = Counter(_pattern(r.get("pattern")) for r in got)
    done = len(got) - filled.get("blank", 0)
    odd = sorted(w for w in filled if w not in (*PATTERNS, "blank"))     # words the README does not name
    tally = ", ".join([f"{filled[p]} {p}" for p in (*PATTERNS, "blank") if filled.get(p)]
                      + ([f"{sum(filled[w] for w in odd)} not one of the four words: {', '.join(odd)}"] if odd
                         else [])) or "none"
    need = math.ceil(PASS_SHARE * len(got) - 1e-9)
    verdict = ("the pass rule is met" if filled.get("deposit", 0) >= need
               else "the pass rule cannot be met" if done - filled.get("deposit", 0) > len(got) - need
               else "the pass rule is not met yet")
    out = f"kept; {done} of {len(got)} checked ({tally}): {verdict}"
    spilt = [i + 2 for i, r in enumerate(got) if r.get(None) or any((v or "").strip() for k, v in r.items()
                                                                    if k is not None and k not in rows[0])]
    if spilt:                                   # a comma inside an unquoted note splits it over the next cells
        s_ = "s" if len(spilt) > 1 else ""
        out += (f"; {len(spilt)} row{s_} with cells beyond the worksheet's columns (line{s_} "
                f"{', '.join(map(str, spilt[:5]))}): a comma inside a note? Put the note in double quotes")
    if kept != now:
        side = path.with_name(path.stem + "_current.csv")
        _write_rows(side, rows)
        differ = sum(1 for a, b in zip(kept, now, strict=False) if a != b) + abs(len(kept) - len(now))
        out += (f"; {differ} of its rows differ from the sample of D6_deposit_addresses as built now, which is in "
                f"{side.name}: the checks made on the worksheet refer to the addresses it shows")
    return out


# ---------------------------------------------------------------------------- ether paid out (R12's third scan)

def ether_recipient(tx: dict) -> str | None:
    """Whom a gateway's `withdrawETH` (or `withdrawETHWithPermit`) or the bulker's `invoke` paid the ether to,
    from the transaction's input; None if the call cannot be read so (made through another contract)."""
    data = bytes.fromhex((tx.get("input") or "0x")[2:])
    sel, args = data[:4], data[4:]
    try:
        if sel in (WITHDRAW_ETH, WITHDRAW_ETH_PERMIT):
            return abi_decode(["address", "uint256", "address"], args[:96])[2].lower()
        if sel == BULKER_INVOKE:
            actions, datas = abi_decode(["bytes32[]", "bytes[]"], args)
            for a, d in zip(actions, datas, strict=False):
                if a == ACTION_WITHDRAW_NATIVE:
                    return abi_decode(["address", "address", "uint256"], d)[1].lower()
    except Exception:             # any input that is not such a call
        return None
    return None


def _gateway_sample(store, gateways: set[str]) -> list[dict]:
    """A seeded sample of withdrawals paid to a gateway (which pays out WETH only) that sent nothing on:
    transaction, owner, gateway."""
    from ch1runs.transfers import R12_WINDOWS

    rows = []
    vs = pa.array(sorted(gateways), pa.string())
    for f in store.files(R12_WINDOWS):
        t = store.read(f, columns=["transaction_hash", "owner", "receiver", "receiver_transfers"])
        t = t.filter(pc.and_(pc.is_in(pc.utf8_lower(t["receiver"]), value_set=vs),
                             pc.equal(t["receiver_transfers"], 0)))
        rows += [{"tx": h, "owner": o.lower(), "gateway": r.lower()} for h, o, r in zip(
            t["transaction_hash"].to_pylist(), t["owner"].to_pylist(), t["receiver"].to_pylist(), strict=True)]
    rows = sorted({r["tx"]: r for r in rows}.values(), key=lambda r: r["tx"])
    return random.Random(SAMPLE_SEED).sample(rows, min(GATEWAY_SAMPLE, len(rows)))


def _ether_checks(settings, store, client, lists, checks: list[dict]) -> None:
    from ch1runs.ether import R12_ETHER_WINDOWS, ether_months
    from ch1runs.transfers import R12_WINDOWS

    built = ether_months(store)
    study = set(iter_months(settings.state_start, settings.extraction_end))
    r12 = {p.parent.name.split("=", 1)[1] for p in store.files(R12_WINDOWS)} & study
    check = ("R12's ether scan (the payments of ether the owners made within the hour) covers every month R12 does, "
             "or none yet")
    if not built:
        checks.append({"check": check, "pass": True,
                       "detail": "not built: WETH paid out as ether is unobserved (`ch1runs transfers --ether`)"})
        return
    missing = sorted(r12 - built)
    stats = Counter()
    for p in store.files(R12_ETHER_WINDOWS):
        for k, v in store.manifest(p).get("params", {}).items():
            if k in ("candidates", "with_a_payment", "payments", "capped", "index_unknown"):
                stats[k] += v
    checks.append({"check": check, "pass": not missing,
                   "detail": (f"missing for {', '.join(missing[:5])}; " if missing else f"{len(built)} months; ")
                             + f"{stats['candidates']:,} candidates, {stats['with_a_payment']:,} with a payment "
                               f"within the hour, {stats['payments']:,} payments, {stats['capped']:,} windows cut "
                               f"short, {stats['index_unknown']:,} without their transaction's index"})
    check = (f"the ether a gateway paid out went to the owner: in a sample of {GATEWAY_SAMPLE} withdrawals read from "
             f"the endpoint, at least {GATEWAY_SHARE:.0%} of the calls that can be read name the owner")
    if client is None:
        checks.append({"check": check, "pass": False, "detail": "no endpoint (set ETH_RPC_URL)"})
        return
    sample = _gateway_sample(store, set(lists["gateways"]))
    txs = client.batch([("eth_getTransactionByHash", [r["tx"]]) for r in sample]) if sample else []
    read = owner = 0
    other: list[str] = []
    for r, tx in zip(sample, txs, strict=True):
        to = ether_recipient(tx or {}) if tx and (tx.get("to") or "").lower() == r["gateway"] else None
        if to is None:
            continue
        read += 1
        if to == r["owner"]:
            owner += 1
        else:
            other.append(r["tx"])
    ok = bool(sample) and read >= len(sample) / 2 and owner >= GATEWAY_SHARE * read
    checks.append({"check": check, "pass": ok,
                   "detail": f"{len(sample)} sampled, {read} read (the rest called through another contract): "
                             f"{owner} paid the owner, {len(other)} another address"
                             + (f" (e.g. {other[0]})" if other else "")})


# ---------------------------------------------------------------------------- the checks

def _inputs(settings, store, hour_index, checks: list[dict], tables: dict[str, list[dict]]) -> None:
    # the exchanges' wallets
    wl = store.file(*D.WALLETS_FILE)
    _sources, hashes = D.reference_files(settings)
    if wl.is_file():
        t = store.read(wl)
        addresses = t.column("address").to_pylist()
        bad = sum(1 for a in addresses if not _ADDRESS.fullmatch(a))
        built = store.manifest(wl).get("params", {}).get("files")
        by = Counter(t.column("exchange").to_pylist())
        files: dict[str, set] = defaultdict(set)
        for ex, f in zip(t.column("exchange").to_pylist(), t.column("file").to_pylist(), strict=True):
            files[ex].add(f)
        checks.append({"check": "R12_exchange_wallets is built from the files in <data>/reference/ as they are now, "
                                "and every address in it is valid", "pass": built == hashes and bad == 0 and bool(by),
                       "detail": f"{len(set(addresses)):,} addresses of {len(by)} exchanges, from "
                                 f"{', '.join(sorted(hashes))}; {bad} invalid"
                                 + ("" if built == hashes else "; the files have changed since: run "
                                    "`ch1runs exchange-wallets`")})
        tables["The exchanges' wallets (R12_exchange_wallets)"] = [
            {"exchange": ex, "addresses": n, "files": ", ".join(sorted(files[ex]))} for ex, n in by.most_common()]
    else:
        checks.append({"check": "R12_exchange_wallets is built from the files in <data>/reference/ as they are now, "
                                "and every address in it is valid", "pass": False,
                       "detail": "not built: run `ch1runs exchange-wallets`"})
    # the probes
    pr = store.file(*D.PROBES_FILE)
    want = D.destination_addresses(store)
    block = hour_index.block_before(hour_index.last_unix)
    check = (f"R12_destination_probes holds every address that first received withdrawn funds, read at the "
             f"extraction's last block, with at most {FAILED_PROBES_SHARE:.0%} of the reads failed")
    if pr.is_file():
        t = store.read(pr, columns=["address", "block", "code", "asset", "underlying", "base_token", "token0",
                                    "pool_tokens"])
        have = set(t.column("address").to_pylist())
        missing = [a for a in want if a not in have]
        codes = Counter(t.column("code").to_pylist())
        blocks = set(t.column("block").to_pylist())
        failed = codes.get("failed", 0)
        rows = t.to_pylist()
        checks.append({"check": check, "pass": not missing and blocks <= {block}
                       and failed <= FAILED_PROBES_SHARE * max(1, len(have)),
                       "detail": f"{len(want):,} addresses, {len(want) - len(missing):,} probed ({len(missing):,} "
                                 f"missing{': ' + ', '.join(missing[:3]) if missing else ''}); "
                                 + ", ".join(f"{k} {v:,}" for k, v in sorted(codes.items()))
                                 + f"; {sum(1 for r in rows if r['asset']):,} vaults, "
                                   f"{sum(1 for r in rows if r['underlying'] or r['base_token']):,} lending markets, "
                                   f"{sum(1 for r in rows if r['token0'] or r['pool_tokens']):,} pools"
                                 + ("" if blocks <= {block} else f"; read at {sorted(blocks)[:3]}, not {block}: run "
                                    "`ch1runs destination-probes`")})
    else:
        checks.append({"check": check, "pass": False, "detail": "not built: run `ch1runs destination-probes`"})
    # the deposit addresses
    dp = store.file(*D.DEPOSITS_FILE)
    _paths, digest = D.deposit_inputs(store)
    current = store.is_complete(dp, {"digest": digest, "rules": D.RULES})
    check = "D6_deposit_addresses is built from the current exchanges' wallets and R12's forwards"
    if dp.is_file():
        t = store.read(dp, columns=["address", "exchange", "first_block"])
        first: dict[str, tuple[int, str]] = {}
        for a, ex, b in zip(*(t.column(c).to_pylist() for c in ("address", "exchange", "first_block")), strict=True):
            if a not in first or b < first[a][0]:
                first[a] = (b, ex)
        years = _years(_hours_of(hour_index, [b for b, _ex in first.values()])) if first else np.zeros(0)
        by = Counter((ex, int(y)) for (_b, ex), y in zip(first.values(), years.tolist(), strict=True))
        checks.append({"check": check, "pass": current,
                       "detail": f"{len(first):,} addresses: "
                                 + ", ".join(f"{ex} {n:,}" for ex, n in Counter(ex for _b, ex in first.values())
                                             .most_common())
                                 + ("" if current else "; stale: run `ch1runs destinations`")})
        tables["Deposit addresses found (D6_deposit_addresses), by exchange and the year of their first forward"] = [
            {"exchange": ex, "year": y, "addresses": n} for (ex, y), n in sorted(by.items())]
    else:
        checks.append({"check": check, "pass": False, "detail": "not built: run `ch1runs destinations`"})


def qa_destinations(settings, store, hour_index, client=None) -> bool:
    from ch1runs.shocks import pools_of

    checks: list[dict[str, Any]] = []
    tables: dict[str, list[dict]] = {}
    pools = pools_of(settings, store)
    symbol = {r: s for m in pools.values() for r, s in m.items()}
    _inputs(settings, store, hour_index, checks, tables)
    _ether_checks(settings, store, client, D.load_lists(settings), checks)
    markets = [m for m in list(settings.markets) + list(settings.comets) if pools.get(m)]
    shock_tables = _shock_tables()
    missing, stale, no_state, shock_inputs = [], [], [], []
    before_state = 0                      # empty market-months before the market's first in D6_state
    rc = Counter()
    part_bad: list[dict] = []
    part_n = 0
    hows: dict[str, Counter] = defaultdict(Counter)
    not_probed = 0
    # dollars: (market, year, group) -> column -> value
    usd: dict[tuple, Counter] = defaultdict(Counter)
    unknown: dict[tuple, Counter] = defaultdict(Counter)
    lend: dict[str, Counter] = defaultdict(Counter)
    kinds: dict[str, Counter] = defaultdict(Counter)
    for month in iter_months(settings.state_start, settings.extraction_end):
        frame = P.Frame(settings, hour_index, month)
        if not frame.H:
            continue
        digest = D.month_digest(settings, store, month, D.month_inputs(settings, store, month), pools)
        first_market = True
        for mk in markets:
            p = store.partition(D.D6_DESTINATIONS, market=mk, month=month)
            if not p.is_file():
                missing.append(f"{mk} {month}")
                continue
            man = store.manifest(p)
            params = man.get("params", {})
            if not store.is_complete(p, {"digest": digest}):
                stale.append(f"{mk} {month}")
            shock_inputs += [i["path"] for i in man.get("inputs", []) if i["path"].startswith(shock_tables)]
            for how, n in params.get("stats", {}).items():
                hows[mk][how] += n
            if first_market:
                not_probed += params.get("month_stats", {}).get("destinations_not_probed", 0)
                first_market = False
            t = store.read(p)
            n = t.num_rows
            wdr = _f(t.column("withdrawn"))
            cls = {c: _f(t.column(c)) for c in D.CLASSES}
            cut = _f(t.column("windows_cut_short"))
            count = np.asarray(t.column("withdrawals").to_numpy(zero_copy_only=False), dtype=np.int64)
            total = np.sum([cls[c] for c in D.CLASSES], axis=0) if n else np.zeros(0)
            neg = wdr < -1e-12
            for c in D.CLASSES:
                neg |= cls[c] < -1e-12
            rc["rows"] += n
            rc["off"] += int((np.abs(total - wdr) > TOLERANCE * np.abs(wdr) + 1e-12).sum())
            rc["negative"] += int(neg.sum())
            rc["cut_beyond"] += int((cut > wdr * (1 + TOLERANCE) + 1e-12).sum())
            rc["empty"] += int((count < 1).sum())
            grp = np.asarray(t.column("group").to_pylist(), dtype=object)
            res = np.asarray(t.column("reserve").to_pylist(), dtype=object)
            hrs = unix_seconds(t.column("hour_utc"))
            # the subsets of the pure, hour by hour
            mp = grp == "pure"
            for g in ("pure_strict", "pure_direct", "pure_no_bots"):
                m = grp == g
                j, ok = _join(res[m], hrs[m], res[mp], hrs[mp])
                cap = np.where(ok, wdr[mp][j] if mp.any() else 0.0, 0.0)
                rc["subset"] += int((wdr[m] > cap * (1 + TOLERANCE) + 1e-12).sum())
            # against D6_state: the pools' withdrawals, and the hour's price
            sp = store.partition(P.D6_STATE, market=mk, month=month)
            if not sp.is_file():
                if n == 0 and not any(params.get("ungrouped_tokens", {}).values()):
                    before_state += 1     # a market not yet live: nothing withdrawn, nothing to compare
                else:
                    no_state.append(f"{mk} {month}")
                continue
            st = store.read(sp, columns=["reserve", "hour_utc", "price_usd", "withdrawn"])
            s_res = np.asarray([x.lower() for x in st.column("reserve").to_pylist()], dtype=object)
            s_wd, s_price = _f(st.column("withdrawn")), _f(st.column("price_usd"))
            ungrouped = params.get("ungrouped_tokens", {})
            in_part = np.isin(grp, list(D.PARTITION))
            for r in sorted(set(s_res.tolist()) | set(res.tolist())):
                ours = float(wdr[(res == r) & in_part].sum()) + float(ungrouped.get(r, 0.0))
                theirs = float(np.nansum(s_wd[s_res == r]))
                part_n += 1
                if abs(ours - theirs) > PARTITION_TOLERANCE * max(1.0, abs(theirs)):
                    part_bad.append({"market": mk, "pool": symbol.get(r, r), "month": month,
                                     "D6_destinations": round(ours, 6), "D6_state": round(theirs, 6)})
            mean_price = {r: float(np.nanmean(s_price[s_res == r])) if np.isfinite(s_price[s_res == r]).any()
                          else float("nan") for r in set(s_res.tolist())}
            idx, found = _join(res, hrs, s_res, unix_seconds(st.column("hour_utc")))
            price = np.where(found, s_price[idx] if len(s_price) else np.nan, np.nan)
            priced = np.isfinite(price)
            year = int(month[:4])
            for g in np.unique(grp).tolist():
                m = grp == g
                mm = m & priced
                c_ = usd[(mk, year, g)]
                c_["withdrawals"] += int(count[m].sum())
                c_["unpriced_rows"] += int((m & ~priced).sum())
                c_["withdrawn"] += float((wdr[mm] * price[mm]).sum())
                c_["windows_cut_short"] += float((cut[mm] * price[mm]).sum())
                for c in D.CLASSES:
                    c_[c] += float((cls[c][mm] * price[mm]).sum())
            for tok, items in params.get("unidentified_contracts", {}).items():
                pr_ = mean_price.get(tok, float("nan"))
                for contract, v in items:
                    u = unknown[(mk, tok, contract)]
                    u["usd"] += v * pr_ if np.isfinite(pr_) else 0.0
                    u["months"] += 1
            for name in ("lending", "lending_to_study_markets"):
                for tok, v in params.get(name, {}).items():
                    pr_ = mean_price.get(tok, float("nan"))
                    if np.isfinite(pr_):
                        lend[mk][name] += v * pr_
            for kind in UNIDENTIFIED_KINDS:
                for tok, v in params.get(f"unidentified_to_{kind}", {}).items():
                    pr_ = mean_price.get(tok, float("nan"))
                    if np.isfinite(pr_):
                        kinds[mk][kind] += v * pr_
                        kinds["all"][kind] += v * pr_
    checks.append({"check": "every market-month of D6_destinations is built from its current inputs",
                   "pass": not missing and not stale,
                   "detail": (f"missing: {', '.join(missing[:5])}{' …' if len(missing) > 5 else ''}; "
                              if missing else "")
                             + (f"stale: {', '.join(stale[:5])}{' …' if len(stale) > 5 else ''}" if stale
                                else "all current" if not missing else "")})
    checks.append({"check": f"each row's classes add up to its withdrawals (to {TOLERANCE:.0e} of them), none below "
                            "zero, the part in windows cut short no more than the withdrawals, each row with a "
                            "withdrawal", "pass": not (rc["off"] or rc["negative"] or rc["cut_beyond"] or rc["empty"]),
                   "detail": f"{rc['off']} rows off, {rc['negative']} below zero, {rc['cut_beyond']} cut short beyond, "
                             f"{rc['empty']} without a withdrawal, of {rc['rows']:,} rows"})
    checks.append({"check": "the groups partition the withdrawals: pure, levered, Sky's and the treasury's, with "
                            "those of wallets of unknown status, add up to D6_state's withdrawals pool by pool and "
                            f"month by month (to {PARTITION_TOLERANCE:.0e}); the strict and direct pure, and the "
                            "pure without the bots' wallets, no more than the pure",
                   "pass": not part_bad and not no_state and rc["subset"] == 0,
                   "detail": f"{len(part_bad)} of {part_n:,} pool-months differ"
                             + (f" (first: {part_bad[0]['market']} {part_bad[0]['pool']} {part_bad[0]['month']}, "
                                f"{part_bad[0]['D6_destinations']} against {part_bad[0]['D6_state']})" if part_bad
                                else "")
                             + f"; {rc['subset']} pool-hours with a pure subset above the pure"
                             + (f"; D6_state missing for {', '.join(no_state[:5])}: run `ch1runs panel`" if no_state
                                else "")
                             + (f"; {before_state} empty market-months before the market's first in D6_state" if
                                before_state else "")})
    tables["Pool-months whose withdrawals differ from D6_state's"] = part_bad[:LISTED]
    total_how = Counter()
    for c in hows.values():
        total_how.update(c)
    checks.append({"check": "every withdrawal R12 should have followed has its window, and every address its funds "
                            "reached was probed",
                   "pass": total_how.get("without_window", 0) == 0 and not_probed == 0,
                   "detail": f"{total_how.get('withdrawals', 0):,} withdrawals: "
                             + ", ".join(f"{h.replace('_', ' ')} {total_how.get(h, 0):,}" for h in HOWS)
                             + f"; {not_probed:,} transfers to addresses not probed"})
    tables["How the withdrawals were followed (counts, all months)"] = [
        {"market": mk, "withdrawals": c.get("withdrawals", 0), **{h: c.get(h, 0) for h in HOWS}}
        for mk, c in sorted(hows.items())]
    checks.append({"check": "the blinding: D6_destinations' inputs include no shock or exposure table (D4, D5, "
                            "D6_shocks)", "pass": not shock_inputs,
                   "detail": ", ".join(sorted(set(shock_inputs))[:5]) or "none"})
    out = settings.reports_dir / "hand_checks" / WORKSHEET
    sample = worksheet_rows(store, hour_index, symbol)
    checks.append({"check": f"the hand check's worksheet (reports/hand_checks/{WORKSHEET}: {SAMPLE_SIZE} deposit "
                            "addresses, seeded) is written once and never overwritten", "pass": True,
                   "detail": keep_worksheet(out, sample)})
    tables[f"The hand check's sample of deposit addresses (reports/hand_checks/{WORKSHEET}; how to check it: "
           "tools/hand_checks/README.md)"] = [
        {k: r[k] for k in ("address", "exchange", "token", "forwards", "first_forward_hour_utc", "exchange_wallet")}
        for r in sample]
    # tables in dollars
    cols = ("withdrawn", *D.CLASSES, "windows_cut_short")

    def row(label: dict, c: Counter) -> dict:
        w = c["withdrawn"]
        return {**label, "withdrawals": int(c["withdrawals"]), "withdrawn_usd_m": _m(w),
                **{k: _share(c[k], w) for k in cols[1:]}, "rows_unpriced": int(c["unpriced_rows"])}

    by_year: dict[tuple, Counter] = defaultdict(Counter)
    by_group: dict[str, Counter] = defaultdict(Counter)
    for (mk, y, g), c in usd.items():
        if g == "pure":
            by_year[(mk, y)].update(c)
            by_year[("all", y)].update(c)
        by_group[g].update(c)
    tables["Where pure suppliers' withdrawals went, by market and year (dollars at the hour's price; shares of the "
           "withdrawn)"] = [row({"market": mk, "year": y}, c) for (mk, y), c in
                            sorted(by_year.items(), key=lambda kv: (kv[0][0] == "all", kv[0][0], kv[0][1]))]
    tables["Where each group's withdrawals went, all markets and months (dollars)"] = [
        row({"group": g}, by_group[g]) for g in P.GROUPS if g in by_group]
    tables["Contracts not recognised that received the most (all months; from each month's 20 largest per pool, in "
           "dollars at the month's mean price): candidates for config/destinations.yaml"] = [
        {"market": mk, "pool": symbol.get(tok, tok), "contract": contract, "usd_m": _m(c["usd"]),
         "months": int(c["months"]), "page": f"{ETHERSCAN}{contract}"}
        for (mk, tok, contract), c in sorted(unknown.items(), key=lambda kv: -kv[1]["usd"])[:LISTED]]
    tables["What the unidentified went to, all withdrawals (dollars at the month's mean price): bots, bridges, Sky's "
           "and flash lenders as named in config/destinations.yaml; collateral posted to the study's Comets; other "
           "contracts, which can be named there; accounts, wallets (of other users, of the same owner, or deposit "
           "addresses of exchanges that publish no list); the zero address, burns"] = [
        {"market": mk, "unidentified_usd_m": _m(sum(c.values())),
         **{k: _share(c[k], sum(c.values())) for k in UNIDENTIFIED_KINDS}}
        for mk, c in sorted(kinds.items(), key=lambda kv: (kv[0] == "all", kv[0]))]
    tables["Lending to another of the study's pools (dollars at the month's mean price; what went back to the same "
           "pool is the class `same_pool`)"] = [
        {"market": mk, "lending_usd_m": _m(c["lending"]),
         "to_another_study_pool": _share(c["lending_to_study_markets"], c["lending"])}
        for mk, c in sorted(lend.items())]
    return _write(settings, "chunk10_destinations", "Chunk 10: where withdrawn funds go (D6_destinations)", checks,
                  tables)
