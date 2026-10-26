"""Chunk 10, R12's third scan (ether.py): the owners' own payments of ether after WETH paid out as ether, answered
by a fake BigQuery from a small world of transactions, and the same query run for real on DuckDB.

The world is test_transfers' (blocks every 12 seconds from 1 September 2023; R12 over October and November 2023):
R12's transfers are built first, then the ether scan reads the withdrawals of WETH paid to an address that sent no
WETH on (here Aave's gateway) and the payments of ether their owners made.
"""

import dataclasses
import datetime as dt

import pyarrow as pa
import pytest
from eth_abi import encode
from test_transfers import DEX, HOT, NOV, OCT, OTHER, OWNER, ROUTER, USDC, WALLET, WETH, World, addr, at, block

from ch1runs import ether as E
from ch1runs.bq import GIB, Job

GATEWAY = "0xd01607c3c5ecaba394d8be377a08590149325722"
OWNER2, OWNER3 = addr("a3"), addr("a4")


class EtherWorld(World):
    """test_transfers' world, with the chain's transactions that carry ether."""

    def __init__(self, settings, store):
        super().__init__(settings, store)
        self.txs: list[dict] = []

    def pay(self, t, frm, to, wei, *, tx=5, status=1):
        self.txs.append({"block": block(t), "ts": t, "index": tx, "from": frm, "to": to, "value": str(wei),
                         "status": status})


@pytest.fixture()
def world(settings, store):
    s = dataclasses.replace(settings, state_start=dt.date(2023, 10, 1), extraction_end=dt.date(2023, 11, 30))
    return EtherWorld(s, store)


def answer(txs, p):
    """The ether query's answer, from its parameters, written out in Python."""
    wallets, first, lo, hi = p["wallets"], p["first_block"], int(p["start"].timestamp()), int(p["stop"].timestamp())
    out = []
    for chunk in p["windows"]:
        for w in chunk.split(";"):
            i, wi, b, tx, stop, cap = (int(x) for x in w.split("|"))
            wallet, sb, end = wallets[wi], first + b, lo + stop
            got = sorted((t for t in txs if t["from"] == wallet and lo <= t["ts"] < hi
                          and first <= t["block"] <= p["last_block"] and t["value"] != "0" and t["status"] == 1
                          and (t["block"] > sb or (t["block"] == sb and t["index"] > tx)) and t["ts"] <= end),
                         key=lambda t: (t["block"], t["index"]))[:cap + 1]
            out += [{"window_id": i, "n": n + 1, "block_number": t["block"],
                     "block_timestamp": dt.datetime.fromtimestamp(t["ts"], dt.UTC), "transaction_index": t["index"],
                     "to_address": t["to"], "value": t["value"]} for n, t in enumerate(got)]
    return out


class FakeEther:
    """Answers R12's ether scans from the world's transactions, reading the windows as the SQL does."""

    library = "fake-bigquery"

    def __init__(self, world, estimate=6 * GIB, value="value_lossless"):
        self.world, self.estimate, self.value = world, estimate, value
        self.dry_runs, self.runs, self.finished = [], [], {}

    def describe(self, table):
        if table.endswith(".transactions"):
            cols = {"block_number": "INTEGER", "block_timestamp": "TIMESTAMP", "transaction_index": "INTEGER",
                    "from_address": "STRING", "to_address": "STRING", "value": "BIGNUMERIC", "input": "STRING"}
            if self.value == "value_lossless":
                cols["value_lossless"] = "STRING"
        else:
            assert table.endswith(".receipts")
            cols = {"block_number": "INTEGER", "block_timestamp": "TIMESTAMP", "transaction_index": "INTEGER",
                    "status": "INTEGER"}
        return {"kind": "VIEW", "columns": [{"name": c, "type": t, "mode": "NULLABLE"} for c, t in cols.items()]}

    def dry_run(self, sql, params):
        self.dry_runs.append(params)
        return self.estimate

    def run(self, sql, params, *, max_bytes_billed, labels, on_done=None, on_cancel=None):
        assert labels["hop"] == "3" and "transactions" in sql and max_bytes_billed >= self.estimate
        self.runs.append(labels["month"])
        job = Job(job_id=f"e{len(self.runs)}", location="US", bytes_processed=self.estimate,
                  bytes_billed=self.estimate, cache_hit=False, started_utc=None, ended_utc=None, slot_ms=1)
        if on_done is not None:
            on_done(job)
        table = pa.Table.from_pylist(answer(self.world.txs, params), schema=E.ANSWER_SCHEMA)
        self.finished[job.job_id] = (table, job)
        return table, job

    def recover(self, job_id, project=None):
        return self.finished.get(job_id)


def _scene(world):
    """A gateway's withdrawal of WETH and its owner's payments of ether; withdrawals that are not candidates."""
    t = at(10, 12)
    world.withdraw(t, OWNER, WETH, receiver=GATEWAY, routed=GATEWAY, tx=3)
    world.pay(t, OWNER, HOT, 10, tx=2)                    # earlier in the block: before the withdrawal
    world.pay(t, OWNER, HOT, 1_000, tx=5)                 # later in the block
    world.pay(t + 600, OWNER, HOT, 2_000)
    world.pay(t + 700, OWNER, DEX, 3_000, status=0)       # failed: nothing paid
    world.pay(t + 800, OWNER, DEX, 0)                     # no value
    world.pay(t + 3600, OWNER, WALLET, 4_000)             # the hour's end, included
    world.pay(t + 3612, OWNER, WALLET, 5_000)             # after it
    world.pay(t + 100, OTHER, WALLET, 6_000)              # not an owner of a candidate
    world.withdraw(at(11, 9), OTHER, WETH)                # paid to the owner: WETH
    world.withdraw(at(11, 10), OTHER, USDC, receiver=GATEWAY)   # not WETH
    world.withdraw(at(12, 9), OWNER2, WETH, receiver=ROUTER, tx=7)
    world.send(at(12, 9), ROUTER, DEX, token=WETH, log=12, tx=7)  # the router sent the WETH on
    return t


def test_the_owner_s_payments_of_ether_within_the_hour(world):
    t = _scene(world)
    world.pay(t + 900, OWNER, None, 7_000)                # created a contract: no recipient
    world.run()
    fake = FakeEther(world)
    out = E.build_ether(world.settings, world.store, fake, world.hour_index, [OCT, NOV])
    assert fake.runs == [OCT] and out["months_to_scan"] == 2                 # November has no window
    (w,) = world.read(E.R12_ETHER_WINDOWS, OCT)
    assert (w["owner"], w["receiver"], w["payments"], w["capped"], w["carried"]) == (OWNER, GATEWAY, 4, False, False)
    assert w["transaction_index"] == 3
    pays = world.read(E.R12_ETHER_PAYMENTS, OCT)
    assert [(p["to_address"], int(p["amount"])) for p in pays] == [(HOT, 1_000), (HOT, 2_000), (None, 7_000),
                                                                    (WALLET, 4_000)]
    assert [p["seconds_after"] for p in pays] == [0, 600, 900, 3600]
    manifest = world.store.manifest(world.store.partition(E.R12_ETHER_PAYMENTS, month=OCT))
    assert manifest["params"]["contract_creations"] == 1
    again = E.build_ether(world.settings, world.store, fake, world.hour_index, [OCT, NOV])
    assert fake.runs == [OCT] and again["built"] == "all months already complete"


def test_merged_windows_a_month_s_end_and_a_window_cut_short(world):
    t1, t2 = at(31, 23, 0), at(31, 23, 30)
    world.withdraw(t1, OWNER2, WETH, receiver=GATEWAY, tx=3)
    world.withdraw(t2, OWNER2, WETH, receiver=GATEWAY, tx=3, log=11)
    world.pay(at(31, 23, 10), OWNER2, HOT, 1)             # the first's only
    world.pay(at(31, 23, 45), OWNER2, HOT, 2)             # both
    world.pay(at(1, 0, 10, month=11), OWNER2, HOT, 3)     # November: the second's only (the first ended at 00:00)
    t3 = at(20, 8)
    world.withdraw(t3, OWNER3, WETH, receiver=GATEWAY, tx=3)
    for i in range(E.CAP + 2):                            # more than a window keeps
        world.pay(t3 + 12 * (i + 1), OWNER3, WALLET, 7)
    world.run()
    fake = FakeEther(world)
    E.build_ether(world.settings, world.store, fake, world.hour_index, [OCT, NOV])
    assert fake.runs == [OCT, NOV]
    octw = {(w["owner"], w["log_index"]): w for w in world.read(E.R12_ETHER_WINDOWS, OCT)}
    assert octw[(OWNER2, 10)]["payments"] == 2 and octw[(OWNER2, 11)]["payments"] == 1
    assert octw[(OWNER3, 10)]["payments"] == E.CAP and octw[(OWNER3, 10)]["capped"]
    novw = {(w["owner"], w["log_index"]): w for w in world.read(E.R12_ETHER_WINDOWS, NOV)}
    assert novw[(OWNER2, 11)]["carried"] and novw[(OWNER2, 11)]["payments"] == 1
    assert [int(p["amount"]) for p in world.read(E.R12_ETHER_PAYMENTS, NOV)] == [3]


def test_a_dry_run_prices_the_months_and_runs_nothing(world):
    _scene(world)
    world.run()
    fake = FakeEther(world, value="value")                # no value_lossless: the exact value, as text
    out = E.build_ether(world.settings, world.store, fake, world.hour_index, [OCT, NOV], dry_run=True)
    assert fake.runs == [] and out["months_to_scan"] == 2 and out["gib_to_scan"] == pytest.approx(12.0)
    assert out["candidates_by_month"] == {OCT: 1, NOV: 0}
    assert E.table_columns(fake, "d") == {"value": "CAST(value AS STRING)"}
    with pytest.raises(SystemExit, match=r"receipts\.status"):
        E.table_columns(type("T", (FakeEther,), {"describe": lambda self, t: {"columns": []}})(world), "d")


def test_the_query_on_duckdb(world):
    """The real SQL, translated from BigQuery's dialect by sqlglot, gives the fake's answer on the same rows."""
    duckdb = pytest.importorskip("duckdb")
    sqlglot = pytest.importorskip("sqlglot")
    _scene(world)
    world.run()
    ectx = E.EtherContext(world.settings, world.store, world.hour_index)
    params = ectx.plan(OCT).params()
    sql = sqlglot.transpile(E.query_sql("test", {"value": "value_lossless"}), read="bigquery", write="duckdb")[0]
    con = duckdb.connect()
    con.execute("CREATE SCHEMA test")
    con.execute("CREATE TABLE test.transactions (block_number BIGINT, block_timestamp TIMESTAMPTZ, "
                "transaction_index BIGINT, from_address VARCHAR, to_address VARCHAR, value_lossless VARCHAR)")
    con.execute("CREATE TABLE test.receipts (block_number BIGINT, block_timestamp TIMESTAMPTZ, "
                "transaction_index BIGINT, status BIGINT)")
    for x in world.txs:
        ts = dt.datetime.fromtimestamp(x["ts"], dt.UTC)
        con.execute("INSERT INTO test.transactions VALUES (?, ?, ?, ?, ?, ?)",
                    [x["block"], ts, x["index"], x["from"], x["to"], x["value"]])
        con.execute("INSERT INTO test.receipts VALUES (?, ?, ?, ?)", [x["block"], ts, x["index"], x["status"]])
    got = con.execute(sql, params).fetchall()
    want = answer(world.txs, params)
    assert len(got) == len(want) == 3
    assert [(r[0], r[1], r[2], r[4], r[5], r[6]) for r in got] == [
        (w["window_id"], w["n"], w["block_number"], w["transaction_index"], w["to_address"], w["value"]) for w in want]


def test_the_ether_recipient_is_read_from_the_call():
    from ch1runs.qa_destinations import (
        ACTION_WITHDRAW_NATIVE,
        BULKER_INVOKE,
        WITHDRAW_ETH,
        WITHDRAW_ETH_PERMIT,
        ether_recipient,
    )

    pool, to = "0x" + "11" * 20, "0x" + "22" * 20
    plain = WITHDRAW_ETH + encode(["address", "uint256", "address"], [pool, 5, to])
    permit = WITHDRAW_ETH_PERMIT + encode(["address", "uint256", "address", "uint256", "uint8", "bytes32", "bytes32"],
                                          [pool, 5, to, 9, 27, b"\x01" * 32, b"\x02" * 32])
    other = b"ACTION_SUPPLY_NATIVE_TOKEN".ljust(32, b"\0")
    bulker = BULKER_INVOKE + encode(["bytes32[]", "bytes[]"], [[other, ACTION_WITHDRAW_NATIVE], [
        encode(["address", "address", "uint256"], [pool, pool, 1]), encode(["address", "address", "uint256"],
                                                                           [pool, to, 5])]])
    for data in (plain, permit, bulker):
        assert ether_recipient({"input": "0x" + data.hex()}) == to
    assert ether_recipient({"input": "0x12345678"}) is None and ether_recipient({}) is None
