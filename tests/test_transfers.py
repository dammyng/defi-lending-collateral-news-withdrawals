"""Chunk 6, R12's transfers: windows from the ledger's withdrawals, answered by a fake BigQuery from a small
world of token transfers, and the same query run for real on DuckDB (when duckdb and sqlglot are installed).

The world: blocks every 12 seconds from 1 September 2023; R12 covers October and November 2023. Each test
builds its withdrawals (D1 and R13 rows) and transfers, and the fake BigQuery answers each scan by reading the
windows from the query's parameters, as the SQL does, but written out in Python.
"""

import dataclasses
import datetime as dt
import json

import numpy as np
import pyarrow as pa
import pytest

from ch1runs import transfers as tr
from ch1runs.bq import GIB, Job
from ch1runs.ledger import D1
from ch1runs.qa_transfers import TRANSFER, qa_transfers
from ch1runs.timeindex import HourIndex
from ch1runs.transfers import (
    ANSWER_SCHEMA,
    R12_FORWARD_WINDOWS,
    R12_FORWARDS,
    R12_TRANSFERS,
    R12_WINDOWS,
    SOURCE,
    Context,
    build_transfers,
    query_sql,
    table_columns,
)
from ch1runs.tx_meta import R13
from ch1runs.util import to_hex

T0 = int(dt.datetime(2023, 9, 1, tzinfo=dt.UTC).timestamp())
T1 = int(dt.datetime(2023, 12, 2, tzinfo=dt.UTC).timestamp())
N0 = 18_000_000
OCT, NOV = "2023-10", "2023-11"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"


def addr(tag: str) -> str:
    return "0x" + tag * (40 // len(tag))


OWNER, OTHER, ROUTER, DEPOSIT, HOT, DEX, WALLET = (addr(t) for t in ("a1", "a2", "b1", "d1", "e1", "f1", "c1"))


def at(day: int, hour: int, minute: int = 0, month: int = 10) -> int:
    """Unix seconds of a time in 2023 that falls on a block (every 12 seconds from T0)."""
    t = int(dt.datetime(2023, month, day, hour, minute, tzinfo=dt.UTC).timestamp())
    return t - (t - T0) % 12


def block(t: int) -> int:
    return N0 + (t - T0) // 12


def hour_index() -> HourIndex:
    times = np.arange(T0, T1 + 1, 3600, dtype=np.int64)
    return HourIndex(times, N0 + -(-(times - T0) // 12) - 1)  # B(T): the last block strictly before T


@pytest.fixture()
def r12(settings, store):
    s = dataclasses.replace(settings, state_start=dt.date(2023, 10, 1), extraction_end=dt.date(2023, 11, 30))
    return World(s, store)


class World:
    """Withdrawals (written as D1 and R13 rows) and the chain's token transfers."""

    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.withdrawals: list[dict] = []
        self.transfers: list[dict] = []
        self.hour_index = hour_index()
        self._n = 0

    def withdraw(self, t, owner=OWNER, token=USDC, *, receiver=None, routed=None, log=10, tx=3, market="aave_core",
                 timed=True):
        self._n += 1
        h = f"0x{self._n:064x}"
        self.withdrawals.append({"market": market, "block_number": block(t), "hour_utc": t - t % 3600,
                                 "transaction_hash": h, "transaction_index": tx, "log_index": log, "part": 0,
                                 "reserve": token, "owner": owner, "channel": "withdrawal",
                                 "counterparty": receiver or owner, "routed_via": routed, "t": t, "timed": timed})
        return h

    def send(self, t, frm, to, amount=1_000, token=USDC, *, log=20, tx=5):
        self.transfers.append({"block_number": block(t), "ts": t, "transaction_index": tx, "log_index": log,
                               "token": token, "from_address": frm, "to_address": to, "quantity": str(amount)})

    def write(self):
        for month in (OCT, NOV, "2023-09"):
            for market in ("aave_core", "comet_usdc"):
                rows = [w for w in self.withdrawals if w["market"] == market
                        and dt.datetime.fromtimestamp(w["t"], dt.UTC).strftime("%Y-%m") == month]
                d1 = pa.table({
                    "market": pa.array([w["market"] for w in rows], pa.string()),
                    "block_number": pa.array([w["block_number"] for w in rows], pa.int64()),
                    "hour_utc": pa.array([w["hour_utc"] for w in rows], pa.timestamp("s", tz="UTC")),
                    "transaction_hash": pa.array([w["transaction_hash"] for w in rows], pa.string()),
                    "transaction_index": pa.array([w["transaction_index"] for w in rows], pa.int32()),
                    "log_index": pa.array([w["log_index"] for w in rows], pa.int32()),
                    "part": pa.array([w["part"] for w in rows], pa.int16()),
                    "reserve": pa.array([w["reserve"] for w in rows], pa.string()),
                    "owner": pa.array([w["owner"] for w in rows], pa.string()),
                    "channel": pa.array([w["channel"] for w in rows], pa.string()),
                    "counterparty": pa.array([w["counterparty"] for w in rows], pa.string()),
                    "routed_via": pa.array([w["routed_via"] for w in rows], pa.string())})
                self.store.write(d1, self.store.partition(D1, market=market, month=month), name="D1_ledger")
            timed = [w for w in self.withdrawals if w["timed"]
                     and dt.datetime.fromtimestamp(w["t"], dt.UTC).strftime("%Y-%m") == month]
            r13 = pa.table({"transaction_hash": pa.array([w["transaction_hash"] for w in timed], pa.string()),
                            "block_timestamp": pa.array([w["t"] for w in timed], pa.timestamp("s", tz="UTC")),
                            "transaction_index": pa.array([w["transaction_index"] for w in timed], pa.int32())})
            self.store.write(r13, self.store.partition(R13, month=month), name="R13_tx_meta")

    def run(self, bq=None, months=(OCT, NOV), **kw):
        self.write()
        bq = bq or FakeBigQuery(self)
        out = build_transfers(self.settings, self.store, bq, self.hour_index, None, None, list(months), **kw)
        return bq, out

    def read(self, table, month):
        return self.store.read(self.store.partition(table, month=month)).to_pylist()


class FakeBigQuery:
    """Answers R12's scans from the world's transfers, reading the windows as the SQL does."""

    library = "fake-bigquery"

    def __init__(self, world, estimate=30 * GIB):
        self.world, self.estimate = world, estimate
        self.dry_runs, self.runs, self.recovered = [], [], []
        self.finished = {}
        self.lose_rows: set[str] = set()   # "month/hop" whose rows fail to download once, after the job ran
        self.drop: set[tuple[int, int]] = set()  # transfers the dataset lacks
        self.columns = ["block_hash", "block_number", "block_timestamp", "transaction_hash", "transaction_index",
                        "event_index", "batch_index", "address", "event_type", "from_address", "to_address",
                        "quantity", "removed"]

    def describe(self, table):
        assert table.endswith(".token_transfers")
        return {"kind": "VIEW", "columns": [{"name": c, "type": "STRING" if c in ("quantity",) else "INTEGER",
                                             "mode": "NULLABLE"} for c in self.columns]}

    def dry_run(self, sql, params):
        self.dry_runs.append(params)
        return self.estimate

    def run(self, sql, params, *, max_bytes_billed, labels, on_done=None, on_cancel=None):
        assert max_bytes_billed >= self.estimate and labels["table"] == "r12"
        self.runs.append((labels["month"], int(labels["hop"])))
        job = Job(job_id=f"job{len(self.runs)}", location="US", bytes_processed=self.estimate,
                  bytes_billed=self.estimate, cache_hit=False, started_utc=None, ended_utc=None, slot_ms=1)
        if on_done is not None:
            on_done(job)
        table = pa.Table.from_pylist(answer(self.world.transfers, params, self.drop), schema=ANSWER_SCHEMA)
        self.finished[job.job_id] = (table, job)
        tag = f"{labels['month']}/{labels['hop']}"
        if tag in self.lose_rows:
            self.lose_rows.discard(tag)
            raise RuntimeError("the download broke off")
        return table, job

    def recover(self, job_id, project=None):
        self.recovered.append(job_id)
        return self.finished.get(job_id)


def answer(transfers, p, drop=frozenset()):
    """The query's answer, from its parameters, written out in Python."""
    tokens, wallets, first, lo = p["tokens"], p["wallets"], p["first_block"], int(p["start"].timestamp())
    hi = int(p["stop"].timestamp())
    month = [t for t in transfers if lo <= t["ts"] < hi and first <= t["block_number"] <= p["last_block"]
             and (t["block_number"], t["log_index"]) not in drop]
    out = []
    for chunk in p["windows"]:
        for item in chunk.split(";"):
            i, wi, ti, b, start_log, s, tx, cap = (int(x) for x in item.split("|"))
            wallet, token, start = wallets[wi], tokens[ti], first + b
            got = sorted((t for t in month if t["from_address"] == wallet and t["token"] == token
                          and (t["block_number"], t["log_index"]) > (start, start_log) and t["ts"] <= lo + s
                          and (tx < 0 or (t["block_number"] == start and t["transaction_index"] == tx))),
                         key=lambda t: (t["block_number"], t["log_index"]))[:cap + 1]
            out += [{"window_id": i, "n": n + 1, "block_number": t["block_number"],
                     "block_timestamp": dt.datetime.fromtimestamp(t["ts"], dt.UTC),
                     "transaction_index": t["transaction_index"], "log_index": t["log_index"], "token": t["token"],
                     "from_address": t["from_address"], "to_address": t["to_address"], "quantity": t["quantity"]}
                    for n, t in enumerate(got)]
    return out


# ---------------------------------------------------------------------------- tests

def test_where_withdrawn_funds_go(r12):
    t = at(10, 12)
    r12.withdraw(t)                                      # USDC to the owner's wallet
    r12.send(t + 600, OWNER, DEPOSIT, 700)               # 10 minutes later, to a deposit address
    r12.send(t + 3600, OWNER, WALLET, 50, log=21)        # exactly an hour later: in
    r12.send(t + 3612, OWNER, WALLET, 60)                # 12 seconds too late: out
    r12.send(t + 1200, OWNER, WALLET, 5, token=WETH)     # another token: out
    r12.send(t + 1800, DEPOSIT, HOT, 700)                # the deposit address forwards to the exchange
    r12.send(t + 600 + 86_400 + 12, DEPOSIT, HOT, 1)     # a day and 12 seconds after: out
    bq, out = r12.run()
    assert out["scans"] == 4 and bq.runs == [(OCT, 1), (OCT, 2)]  # November has no withdrawals: no job
    [w] = r12.read(R12_WINDOWS, OCT)
    assert (w["owner_transfers"], w["owner_capped"], w["receiver_transfers"], w["time_exact"]) == (2, False, None,
                                                                                                    True)
    got = r12.read(R12_TRANSFERS, OCT)
    assert [(r["to_address"], int(r["amount"]), r["seconds_after"], r["kind"]) for r in got] == [
        (DEPOSIT, 700, 600, "owner"), (WALLET, 50, 3600, "owner")]
    fw = {r["candidate"]: r for r in r12.read(R12_FORWARD_WINDOWS, OCT)}
    assert set(fw) == {DEPOSIT, WALLET} and fw[DEPOSIT]["owners"] == [OWNER] and fw[DEPOSIT]["forwards"] == 1
    [f] = r12.read(R12_FORWARDS, OCT)
    assert (f["candidate"], f["to_address"], f["seconds_after"]) == (DEPOSIT, HOT, 1200)
    # A second run queries nothing; --force rebuilds from the stored answers, free.
    bq2, out2 = r12.run()
    assert bq2.runs == [] and bq2.dry_runs == [] and out2["built"] == "all months already complete"
    bq3, out3 = r12.run(force=True)
    assert bq3.runs == [] and len(out3["built"]) == 2


def test_overlapping_withdrawals_share_one_window(r12):
    t = at(3, 9)
    r12.withdraw(t)
    r12.withdraw(t + 1800, log=11)
    r12.send(t + 1200, OWNER, WALLET, 1)   # after the first only
    r12.send(t + 4200, OWNER, WALLET, 2)   # 70 minutes after the first: the second's only
    bq, _ = r12.run()
    hop1 = bq.dry_runs[0]
    assert sum(len(c.split(";")) for c in hop1["windows"]) == 1   # one merged window
    got = r12.read(R12_TRANSFERS, OCT)
    assert sorted((r["withdrawal_log_index"], int(r["amount"])) for r in got) == [(10, 1), (11, 2)]


def test_a_router_and_a_withdrawal_paid_to_another_address(r12):
    t = at(5, 14)
    # Routed: the router receives the USDC and, in the same transaction, sends part to the owner and part to a pool.
    r12.withdraw(t, receiver=ROUTER, routed=ROUTER, log=10, tx=7)
    r12.send(t, ROUTER, OWNER, 400, log=12, tx=7)
    r12.send(t, ROUTER, DEX, 600, log=13, tx=7)
    r12.send(t, ROUTER, DEX, 9, log=9, tx=7)          # before the withdrawal's log: out
    r12.send(t + 12, ROUTER, WALLET, 5, tx=1)          # the router's next transaction: someone else's
    r12.send(t + 60, OWNER, DEPOSIT, 400)              # the owner moves it on
    # Paid straight to another wallet, which forwards it within the day.
    r12.withdraw(t + 7200, owner=OTHER, receiver=DEPOSIT, log=30, tx=2)
    r12.send(t + 9000, DEPOSIT, HOT, 999)
    r12.run()
    windows = {(w["owner"], w["log_index"]): w for w in r12.read(R12_WINDOWS, OCT)}
    routed = windows[(OWNER, 10)]
    assert (routed["owner_transfers"], routed["receiver_transfers"], routed["receiver"]) == (1, 2, ROUTER)
    got = r12.read(R12_TRANSFERS, OCT)
    assert sorted((r["kind"], r["to_address"], int(r["amount"])) for r in got if r["owner"] == OWNER) == [
        ("owner", DEPOSIT, 400), ("receiver", OWNER, 400), ("receiver", DEX, 600)]
    fw = {r["candidate"]: r for r in r12.read(R12_FORWARD_WINDOWS, OCT)}
    assert OWNER not in fw                                 # the router paying the owner back is not a receipt
    assert fw[DEX]["receipt_kind"] == "receiver" and fw[DEX]["receipt_from"] == ROUTER
    deposit = {r["receipt_kind"]: r for r in r12.read(R12_FORWARD_WINDOWS, OCT) if r["candidate"] == DEPOSIT}
    assert {k: (r["owners"], r["forwards"]) for k, r in deposit.items()} == {"owner": ([OWNER], 1),
                                                                            "direct": ([OTHER], 1)}


def test_hubs_caps_and_first_receipts(r12, monkeypatch):
    monkeypatch.setattr(tr, "CAP", 2)
    monkeypatch.setattr(tr, "CAP_FORWARD", 1)
    t = at(8, 6)
    owners = [addr(f"{k:02x}") for k in range(16, 22)]
    for k, o in enumerate(owners):                      # six owners' funds reach the same pool: a hub
        r12.withdraw(t + k * 7200, owner=o)
        r12.send(t + k * 7200 + 60, o, DEX, 10)
    r12.send(t + 70_000, DEX, WALLET, 1)
    r12.withdraw(at(9, 6))                              # one owner, three transfers: cut at two
    for k in range(3):
        r12.send(at(9, 6) + 60 * (k + 1), OWNER, DEPOSIT, k + 1, log=20 + k)
    for k in range(3):                                  # the deposit address forwards three times
        r12.send(at(9, 9) + 60 * k, DEPOSIT, HOT, 1, log=40 + k)
    r12.run()
    rows = {r["candidate"]: r for r in r12.read(R12_FORWARD_WINDOWS, OCT)}
    assert rows[DEX]["searched"] is False and rows[DEX]["reason"].startswith("hub: funds of 6 owners")
    w = next(r for r in r12.read(R12_WINDOWS, OCT) if r["owner"] == OWNER)
    assert (w["owner_transfers"], w["owner_capped"]) == (2, True)
    deposit = [r for r in r12.read(R12_FORWARD_WINDOWS, OCT) if r["candidate"] == DEPOSIT]
    assert len(deposit) == 2 and all(r["capped"] and r["forwards"] == 1 for r in deposit)  # first two receipts only


def test_a_capped_merged_window_marks_the_withdrawals_it_cut(r12, monkeypatch):
    monkeypatch.setattr(tr, "CAP", 1)
    t = at(12, 10)
    r12.withdraw(t)
    r12.withdraw(t + 600, log=11)         # merged with the first: the window keeps 2 transfers
    r12.withdraw(t + 3000, log=12)        # merged too: 3 transfers allowed
    for k in range(5):
        r12.send(t + 100 + 60 * k, OWNER, WALLET, k + 1, log=30 + k)   # all within ten minutes of the first
    r12.run()
    w = {r["log_index"]: r for r in r12.read(R12_WINDOWS, OCT)}
    assert w[10]["owner_capped"] and w[11]["owner_capped"] and w[12]["owner_capped"]
    got = r12.read(R12_TRANSFERS, OCT)
    assert sorted(int(r["amount"]) for r in got if r["withdrawal_log_index"] == 10) == [1, 2, 3]


def test_windows_across_the_month_end(r12):
    t = at(31, 23, 50)
    r12.withdraw(t)
    r12.send(t + 1200, OWNER, DEPOSIT, 5)           # 1 November 00:10
    r12.send(at(31, 22), WALLET, OWNER, 1)          # unrelated
    r12.withdraw(at(31, 21), owner=OTHER)
    r12.send(at(31, 21, 30), OTHER, WALLET, 3)      # received on 31 October...
    r12.send(at(1, 9, month=11), WALLET, HOT, 3)    # ...and forwarded on 1 November
    r12.run()
    oct_windows = {r["owner"]: r for r in r12.read(R12_WINDOWS, OCT)}
    assert oct_windows[OWNER]["owner_transfers"] == 0 and not oct_windows[OWNER]["owner_capped"]
    nov = r12.read(R12_WINDOWS, NOV)
    assert len(nov) == 1 and nov[0]["withdrawal_time"].day == 31 and nov[0]["owner_transfers"] == 1
    assert nov[0]["searched_from"] == dt.datetime(2023, 11, 1, tzinfo=dt.UTC)
    [moved] = r12.read(R12_TRANSFERS, NOV)
    assert moved["withdrawal_block"] == block(t) and moved["seconds_after"] == 1200
    carried = [r for r in r12.read(R12_FORWARD_WINDOWS, NOV) if r["carried"]]
    assert [r["candidate"] for r in carried] == [WALLET]
    [f] = r12.read(R12_FORWARDS, NOV)
    assert (f["candidate"], f["to_address"]) == (WALLET, HOT)


def test_a_withdrawal_past_the_extraction_end_and_one_without_r13(r12):
    r12.withdraw(at(30, 23, 30, month=11))
    r12.withdraw(at(20, 5, month=11), owner=OTHER, timed=False)
    r12.send(at(20, 5, 59, month=11), OTHER, WALLET, 1)
    r12.run()
    w = {r["owner"]: r for r in r12.read(R12_WINDOWS, NOV)}
    assert w[OWNER]["beyond_extraction"] and w[OWNER]["searched_to"] == dt.datetime(2023, 11, 30, 23, 59, 59,
                                                                                      tzinfo=dt.UTC)
    assert not w[OTHER]["time_exact"] and w[OTHER]["owner_transfers"] == 1
    assert r12.read(R12_TRANSFERS, NOV)[0]["seconds_after"] is None


def test_rows_lost_after_the_job_ran_are_fetched_not_bought_again(r12):
    r12.withdraw(at(4, 4))
    r12.send(at(4, 4) + 60, OWNER, DEPOSIT)
    bq = FakeBigQuery(r12)
    bq.lose_rows.add(f"{OCT}/1")
    with pytest.raises(RuntimeError):
        r12.run(bq)
    assert r12.store.partition(SOURCE, hop="1", month=OCT).with_name("job.json").is_file()
    r12.run(bq)
    assert bq.recovered == ["job1"] and bq.runs.count((OCT, 1)) == 1
    ledger = [json.loads(x) for x in (r12.settings.reports_dir / "bigquery" / "jobs.jsonl").read_text().splitlines()]
    assert [e["what"] for e in ledger][:2] == [f"R12 {OCT} hop 1", f"R12 {OCT} hop 2"]


def test_budget_free_tier_and_months_in_order(r12):
    for month in (10, 11):
        r12.withdraw(at(4, 4, month=month))
        r12.send(at(4, 4, month=month) + 60, OWNER, DEPOSIT)
    bq, out = r12.run(dry_run=True)
    assert out["scans"] == 4 and out["gib_to_scan"] == 120 and bq.runs == []
    assert set(out["gib_by_month"]) == {OCT, NOV} and "largest_parameters_hop1" in out
    with pytest.raises(SystemExit, match="above the limit"):
        r12.run(max_usd=0.1)
    with pytest.raises(SystemExit, match="need the hop-1 answer of 2023-10"):
        r12.run(months=[NOV])
    bq, out = r12.run(max_gib=60)                     # one month's two scans
    assert bq.runs == [(OCT, 1), (OCT, 2)] and out["months_left_for_a_later_run"] == f"1: {NOV} to {NOV}"
    bq, out = r12.run(months=[NOV])
    assert bq.runs == [(NOV, 1), (NOV, 2)]
    bq, out = r12.run(requery=True, months=[NOV])
    assert bq.runs == [(NOV, 1), (NOV, 2)]


def test_a_changed_ledger_scans_again(r12):
    r12.withdraw(at(4, 4))
    r12.send(at(4, 4) + 60, OWNER, DEPOSIT)
    r12.run()
    r12.withdraw(at(31, 23), owner=OTHER)             # D1 rebuilt with one more withdrawal, on October's last evening
    r12.send(at(31, 23, 30), OTHER, WALLET)
    bq, _ = r12.run()
    assert bq.runs == [(OCT, 1), (OCT, 2), (NOV, 1), (NOV, 2)]  # its hour, and its receipt's day, run into November
    bq, _ = r12.run()
    assert bq.runs == []


def test_columns_of_the_dataset(r12):
    bq = FakeBigQuery(r12)
    assert table_columns(bq, "d") == {"log_index": "event_index", "removed": True}
    assert "removed IS NOT TRUE" in query_sql("d", table_columns(bq, "d"))
    bq.columns = [c for c in bq.columns if c not in ("event_index", "removed")]
    with pytest.raises(SystemExit, match="lacks log_index"):
        table_columns(bq, "d")
    bq.columns.append("log_index")
    assert table_columns(bq, "d") == {"log_index": "log_index", "removed": False}
    assert "removed" not in query_sql("d", table_columns(bq, "d"))


def test_lending_contracts_are_not_searched_for_forwards(r12):
    class Registry:
        def markets(self):
            return ["aave_core"]

        def addresses_for(self, market, up_to_block):
            return [DEPOSIT.upper().replace("0X", "0x")]

    t = at(10, 12)
    r12.withdraw(t)
    r12.send(t + 60, OWNER, DEPOSIT, 1)
    r12.write()
    ctx = Context(r12.settings, r12.store, r12.hour_index, Registry(), None)
    assert DEPOSIT in ctx.excluded(OCT)


class FakeEndpoint:
    """eth_getLogs over the world's transfers."""

    def __init__(self, world):
        self.world = world
        self.calls = 0

    def get_logs(self, addresses, from_block, to_block, topics):
        self.calls += 1
        sender = "0x" + topics[1][-40:]
        assert topics[0] == TRANSFER
        return [{"blockNumber": to_hex(t["block_number"]), "logIndex": to_hex(t["log_index"]),
                 "transactionIndex": to_hex(t["transaction_index"]), "data": to_hex(int(t["quantity"])),
                 "topics": [TRANSFER, "0x" + "0" * 24 + t["from_address"][2:], "0x" + "0" * 24 + t["to_address"][2:]]}
                for t in self.world.transfers if t["token"] in addresses and t["from_address"] == sender
                and from_block <= t["block_number"] <= to_block]


def test_qa_compares_a_sample_with_the_endpoint(r12, monkeypatch):
    from ch1runs import qa_transfers as qt

    monkeypatch.setattr(qt, "SAMPLE", {"owner": (5, 5), "receiver": (5, 5), "forward": (5, 5)})
    t = at(10, 12)
    r12.withdraw(t)
    r12.send(t + 600, OWNER, DEPOSIT, 700)
    r12.send(t + 1800, DEPOSIT, HOT, 700)
    r12.withdraw(at(11, 12), owner=OTHER, receiver=ROUTER, tx=4)
    r12.send(at(11, 12), ROUTER, WALLET, 5, tx=4)
    r12.withdraw(at(12, 12, month=11))
    bq = FakeBigQuery(r12)
    r12.run(bq)
    endpoint = FakeEndpoint(r12)
    assert qa_transfers(r12.settings, r12.store, r12.hour_index, endpoint)
    assert endpoint.calls >= 4
    report = json.loads((r12.settings.reports_dir / "qa" / "chunk6_transfers.json").read_text())
    assert all(c["pass"] for c in report["checks"])
    # BigQuery missing a transfer the endpoint has fails the check (rebuilt from a new answer).
    bq.drop.add((block(t + 600), 20))
    r12.run(bq, requery=True)
    assert not qa_transfers(r12.settings, r12.store, r12.hour_index, FakeEndpoint(r12))
    assert not qa_transfers(r12.settings, r12.store, r12.hour_index, None)


def test_the_query_on_duckdb(r12):
    """The real SQL, translated from BigQuery's dialect by sqlglot, gives the fake's answer on the same rows."""
    duckdb = pytest.importorskip("duckdb")
    sqlglot = pytest.importorskip("sqlglot")
    t = at(10, 12)
    r12.withdraw(t)
    r12.withdraw(t + 1800, log=11)
    r12.send(t + 600, OWNER, DEPOSIT, 700)
    r12.send(t + 3600, OWNER, WALLET, 50, log=21)
    r12.send(t + 5000, OWNER, WALLET, 51, log=21)
    r12.send(t + 9000, OWNER, WALLET, 52, log=21)
    r12.withdraw(at(5, 14), receiver=ROUTER, tx=7)
    r12.send(at(5, 14), ROUTER, OWNER, 400, log=12, tx=7)
    r12.send(at(5, 14), ROUTER, DEX, 600, log=13, tx=7)
    r12.send(at(5, 14), ROUTER, DEX, 9, log=9, tx=7)
    r12.send(at(5, 14) + 12, ROUTER, WALLET, 5, tx=1)
    r12.send(t + 60, OTHER, WALLET, 8)
    r12.write()
    ctx = Context(r12.settings, r12.store, r12.hour_index)
    params = ctx.plan(1, OCT).params()
    columns = {"log_index": "event_index", "removed": True}
    sql = sqlglot.transpile(query_sql("test", columns), read="bigquery", write="duckdb")[0]
    con = duckdb.connect()
    con.execute("CREATE SCHEMA test")
    con.execute("CREATE TABLE test.token_transfers (block_number BIGINT, block_timestamp TIMESTAMPTZ, "
                "transaction_index BIGINT, event_index BIGINT, address VARCHAR, from_address VARCHAR, "
                "to_address VARCHAR, quantity VARCHAR, removed BOOLEAN)")
    for x in r12.transfers:
        con.execute("INSERT INTO test.token_transfers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [x["block_number"], dt.datetime.fromtimestamp(x["ts"], dt.UTC), x["transaction_index"],
                     x["log_index"], x["token"], x["from_address"], x["to_address"], x["quantity"], False])
    con.execute("INSERT INTO test.token_transfers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",  # undone by a reorg
                [block(t + 60), dt.datetime.fromtimestamp(t + 60, dt.UTC), 5, 99, USDC, OWNER, HOT, "1", True])
    got = con.execute(sql, params).fetchall()
    want = answer(r12.transfers, params)
    assert len(got) == len(want) > 3
    assert [(r[0], r[1], r[2], r[5], r[8], r[9]) for r in got] == [
        (w["window_id"], w["n"], w["block_number"], w["log_index"], w["to_address"], w["quantity"]) for w in want]
