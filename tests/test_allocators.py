"""Chunk 12's R20, the allocators' flows and idle cash (allocators.py, qa_allocators.py), on a fake chain across the
end of January 2024: two ERC-4626 vaults of one asset, the first with deposits, a redemption and idle cash, the
second a wrapper that holds none; the vault list from R15 and D1, the logs decoded, the daily reads, the checks."""

import dataclasses
import datetime as dt
import json

import pyarrow as pa
from eth_abi import encode

from ch1runs import allocators as A
from ch1runs.abi import selector
from ch1runs.labels import R15, R15_INTERFACES
from ch1runs.qa_allocators import qa_allocators
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, raw_log, utc, word

ASSET = "0x" + "a5" * 20
VAULT, WRAPPER, PLAIN = "0x" + "ee" * 20, "0x" + "ef" * 20, "0x" + "11" * 20
ALICE = "0x" + "a1" * 20
DEC = 10**6


def t(x):
    return "0x" + word(x)


def world(settings, store):
    s = dataclasses.replace(settings, comets={}, history_start=dt.date(2024, 1, 30), state_start=dt.date(2024, 1, 30),
                            extraction_end=dt.date(2024, 2, 3))
    chain = FakeChain(utc(2024, 1, 29, 20), days=5)
    client = FakeClient(chain)

    def blk(m, d, h):
        target = to_unix(utc(2024, m, d, h))
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= target)

    dep, red = blk(1, 30, 10), blk(2, 1, 15)
    deposit = next(s_ for s_ in A.EVENTS.specs("erc4626") if s_.name == "Deposit")
    withdraw = next(s_ for s_ in A.EVENTS.specs("erc4626") if s_.name == "Withdraw")
    client.logs = [raw_log(dep, 3, VAULT, [deposit.topic0, t(ALICE), t(ALICE)], "0x" + word(500 * DEC) + word(490)),
                   raw_log(red, 4, VAULT, [withdraw.topic0, t(ALICE), t(ALICE), t(ALICE)],
                           "0x" + word(200 * DEC) + word(195))]
    cash = {VAULT: [(0, 1_000 * DEC), (dep, 500 * DEC), (red, -200 * DEC)], WRAPPER: [(0, 0)]}
    total = {VAULT: [(0, 5_000 * DEC), (dep, 500 * DEC), (red, -200 * DEC)], WRAPPER: [(0, 7_000 * DEC)]}
    client.register(ASSET, selector("decimals()"), lambda a, b: encode(["uint8"], [6]))
    client.register(ASSET, selector("balanceOf(address)"), lambda a, b: encode(
        ["uint256"], [sum(x for at, x in cash.get("0x" + a[12:32].hex(), [(0, 0)]) if at <= b)]))
    for v in (VAULT, WRAPPER):
        client.register(v, selector("totalAssets()"), lambda a, b, v=v: encode(
            ["uint256"], [sum(x for at, x in total[v] if at <= b)]))
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    # R15: the two vaults and a plain wallet; D1: each with an event in a study pool
    store.write(pa.table({"address": [VAULT, WRAPPER, PLAIN], "type": ["vault", "vault", "plain"],
                          "detail": [f"ERC-4626 vault of {ASSET}"] * 2 + [None]}), store.partition(R15), name="R15")
    store.write(pa.table({"address": [VAULT, WRAPPER, PLAIN], "block_number": pa.array([dep, dep, dep], pa.int64()),
                          "vault_asset": [ASSET, ASSET, None]}), store.partition(R15_INTERFACES), name="R15_probes")
    h = to_unix(utc(2024, 1, 31, 4))
    store.write(pa.table({"market": ["aave_core"] * 3, "reserve": ["0x" + "77" * 20] * 3,
                          "owner": [VAULT, WRAPPER, PLAIN], "block_number": pa.array([dep + 50] * 3, pa.int64()),
                          "hour_utc": pa.array([h] * 3, pa.timestamp("s", tz="UTC"))}),
                store.partition(A.D1, market="aave_core", month="2024-01"), name="D1_ledger")
    return s, client, hidx, {"dep": dep, "red": red}


def test_the_vaults_their_flows_and_their_daily_cash(settings, store):
    s, client, hidx, _b = world(settings, store)
    months = A.vault_months(s)
    assert months == ["2024-01", "2024-02"]
    out = A.build_allocators(s, client, store, hidx, months)
    assert out[0] == {"step": "vaults", "status": "built", "vaults": 2, "assets": 1}
    v = A.read_vaults(store)
    assert [x["address"] for x in v] == [VAULT, WRAPPER] and all(x["asset_decimals"] == 6 for x in v)
    assert v[0]["reads_from_utc"] == to_unix(utc(2024, 1, 30))                 # 31 days before, clipped
    flows = store.read_all(A.FLOWS).to_pylist()
    assert [(f["kind"], int(f["assets"]) // DEC, int(f["shares"]), f["owner"]) for f in flows] == [
        ("deposit", 500, 490, ALICE), ("redemption", 200, 195, ALICE)]
    assert flows[1]["receiver"] == ALICE
    cash = sorted(store.read_all(A.CASH).to_pylist(), key=lambda r: (r["vault"], r["day_utc"]))
    mine = [(int(r["cash"]) // DEC, int(r["total_assets"]) // DEC) for r in cash if r["vault"] == VAULT]
    assert mine == [(1_500, 5_500), (1_500, 5_500), (1_300, 5_300), (1_300, 5_300)]   # 30 Jan to 2 Feb, at their ends
    assert {int(r["cash"]) for r in cash if r["vault"] == WRAPPER} == {0} and all(r["cash_ok"] for r in cash)
    again = A.build_allocators(s, client, store, hidx, months)
    assert all(o.get("status") == "skipped (complete)" for o in again), again
    assert qa_allocators(s, store)
    report = json.loads((s.reports_dir / "qa" / "chunk12_allocators.json").read_text())
    assert all(c["pass"] for c in report["checks"]), report["checks"]


def test_the_checks_catch_a_vault_list_that_moved(settings, store):
    s, client, hidx, _b = world(settings, store)
    A.build_allocators(s, client, store, hidx, A.vault_months(s))
    A.build_vault_list(s, client, store, hidx, vaults=[{**A.read_vaults(store)[0], "address": "0x" + "ab" * 20}])
    assert not qa_allocators(s, store)


def test_the_reads_before_a_vault_exists_are_counted_apart(settings, store):
    s, client, hidx, b = world(settings, store)
    # the wrapper enters the pools only on 1 February, and has no totalAssets() before: those two days fail apart
    d1 = store.read(store.partition(A.D1, market="aave_core", month="2024-01")).to_pylist()
    rows = [r for r in d1 if r["owner"] != WRAPPER]
    h = to_unix(utc(2024, 2, 1, 16))
    store.write(pa.table({"market": [r["market"] for r in rows], "reserve": [r["reserve"] for r in rows],
                          "owner": [r["owner"] for r in rows],
                          "block_number": pa.array([r["block_number"] for r in rows], pa.int64()),
                          "hour_utc": pa.array([to_unix(r["hour_utc"]) for r in rows], pa.timestamp("s", tz="UTC"))}),
                store.partition(A.D1, market="aave_core", month="2024-01"), name="D1_ledger")
    store.write(pa.table({"market": ["aave_core"], "reserve": ["0x" + "77" * 20], "owner": [WRAPPER],
                          "block_number": pa.array([b["red"] + 50], pa.int64()),
                          "hour_utc": pa.array([h], pa.timestamp("s", tz="UTC"))}),
                store.partition(A.D1, market="aave_core", month="2024-02"), name="D1_ledger")

    def total(a, block, born=b["red"]):
        if block < born:
            raise ValueError("no contract yet")
        return encode(["uint256"], [7_000 * DEC])

    client.register(WRAPPER, selector("totalAssets()"), total)
    A.build_allocators(s, client, store, hidx, A.vault_months(s))
    assert A.read_vaults(store)[1]["first_event_utc"] == h
    cash = store.read_all(A.CASH).to_pylist()
    assert sum(not r["total_ok"] for r in cash if r["vault"] == WRAPPER) == 2
    assert qa_allocators(s, store)
    report = json.loads((s.reports_dir / "qa" / "chunk12_allocators.json").read_text())
    read = next(c for c in report["checks"] if "first study-pool event" in c["check"])
    assert read["pass"] and "2 of 3 failed" in read["detail"], read           # the vault's own 30 January read
