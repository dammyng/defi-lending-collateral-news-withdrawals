"""Chunk 6, R13: transaction metadata from a fake BigQuery, checked against a fake endpoint.

The fake chain is the Aave and Compound v3 worlds of worlds.py on one chain, with one transaction per block of
lending logs, plus a call to the Aave pool that failed (no logs), a contract creation that supplies to the pool,
a set-code (type 4) transaction, and a transaction whose only lending log is the shared Compound v3
configurator's event about another market. The fake BigQuery answers the R13 query from the same chain, and can
be told to lose logs, transactions or receipts, to hold a transaction twice, to get a field wrong, or to lose the
rows of a job it ran.
"""

import dataclasses
import datetime as dt
import hashlib
import json
import shutil
from collections import defaultdict

import pyarrow as pa
import pytest

from ch1runs import tx_meta
from ch1runs.bq import GIB, Budget, Job
from ch1runs.cli import main
from ch1runs.comet import LOGS_TABLE as COMET_LOGS
from ch1runs.comet import CometRegistry, build_comet_registry, extract_comet_month
from ch1runs.config import load_settings
from ch1runs.logs import TABLE as LOGS_TABLE
from ch1runs.logs import extract_market_month
from ch1runs.qa_tx import qa_tx
from ch1runs.registry import Registry, build_registry
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.tx_meta import (
    JOB_FILE,
    PROBE_BLOCK,
    R13,
    REQUIRED,
    SAMPLE,
    SOURCE,
    TABLES,
    _num,
    _rpc_row,
    build_tx_meta,
    plan_month,
    probe,
    probe_markdown,
)
from ch1runs.util import to_hex

from conftest import REPO, raw_log, word
from worlds import OTHER_COMET, USER, U, comet_spec, make_aave_world, make_comet_world, spec, topic

MONTHS = ["2023-09", "2023-10"]
SUPPLY = "0x617ba037"
ANSWER = pa.schema([
    ("block_number", pa.int64()), ("transaction_hash", pa.string()), ("transaction_index", pa.int64()),
    ("from_address", pa.string()), ("to_address", pa.string()), ("selector", pa.string()), ("value", pa.string()),
    ("gas", pa.string()), ("max_fee_per_gas", pa.string()), ("max_priority_fee_per_gas", pa.string()),
    ("transaction_type", pa.string()), ("in_transactions", pa.bool_()), ("in_receipts", pa.bool_()),
    ("status", pa.string()), ("gas_used", pa.string()), ("effective_gas_price", pa.string()),
    ("block_timestamp", pa.timestamp("us", tz="UTC")), ("base_fee_per_gas", pa.string()),
    ("lending_logs", pa.list_(pa.struct([("log_index", pa.int64()), ("address", pa.string())]))),
    ("copies", pa.int64()),
])


def both(settings, aave_from=dt.date(2023, 9, 29)):
    start, end = dt.date(2023, 9, 29), dt.date(2023, 10, 2)
    return dataclasses.replace(settings, markets={"aave_core": settings.markets["aave_core"]},
                               comets={"comet_usdc": settings.comets["comet_usdc"]}, history_start=aave_from,
                               comet_history_start=start, state_start=start, extraction_end=end)


class Chain:
    """The fake chain's transactions, answered as an endpoint would (JSON-RPC batches)."""

    def __init__(self, client):
        self.client = client
        self.txs: dict[str, dict] = {}
        self.overpaid: set[str] = set()  # transactions whose effective gas price breaks EIP-1559's rule

    @staticmethod
    def base(block: int) -> int:
        return 10**9 + block % 997

    def add(self, h, block, to, *, status=1, kind=2, index=3):
        self.txs[h] = {"block": block, "index": index, "from": "0x" + h[2:42], "to": to,
                       "input": SUPPLY + "00" * 64, "value": 0 if kind == 2 else 10**18, "gas": 400_000,
                       "type": kind, "max_fee": 60 * 10**9, "priority": 2 * 10**9, "gas_price": 30 * 10**9,
                       "status": status, "gas_used": 210_000 if status else 400_000}

    def effective(self, h) -> int:
        t = self.txs[h]
        if t["type"] in (0, 1):
            return t["gas_price"]
        return min(t["max_fee"], self.base(t["block"]) + t["priority"]) + (h in self.overpaid)

    def logs_of(self, h):
        return [x for x in self.client.logs if x["transactionHash"] == h]

    def batch(self, requests, allow_null=False):
        out = []
        for method, params in requests:
            if method == "eth_getTransactionByHash":
                t, h = self.txs[params[0]], params[0]
                tx = {"hash": h, "blockNumber": to_hex(t["block"]), "transactionIndex": to_hex(t["index"]),
                      "from": t["from"], "to": t["to"], "input": t["input"], "value": to_hex(t["value"]),
                      "gas": to_hex(t["gas"]), "type": to_hex(t["type"])}
                if t["type"] >= 2:
                    tx |= {"maxFeePerGas": to_hex(t["max_fee"]), "maxPriorityFeePerGas": to_hex(t["priority"]),
                           "gasPrice": to_hex(self.effective(h))}
                else:
                    tx["gasPrice"] = to_hex(t["gas_price"])
                out.append(tx)
            elif method == "eth_getTransactionReceipt":
                t = self.txs[params[0]]
                out.append({"status": to_hex(t["status"]), "gasUsed": to_hex(t["gas_used"]),
                            "effectiveGasPrice": to_hex(self.effective(params[0])),
                            "logs": [{"address": x["address"], "logIndex": x["logIndex"], "topics": x["topics"]}
                                     for x in self.logs_of(params[0])]})
            elif method == "eth_getBlockByNumber":
                n = int(params[0], 16)
                out.append({"number": params[0], "timestamp": to_hex(self.client.chain.timestamp(n)),
                            "baseFeePerGas": to_hex(self.base(n))})
            else:
                raise AssertionError(method)
        return out


class FakeBigQuery:
    """Answers the R13 query (and bq-probe's) from the chain; `drop_*`, `alter`, `copies` and `lose_rows` make it
    wrong on purpose."""

    library = "fake-bigquery"

    def __init__(self, chain: Chain, estimate: int = 40 * GIB):
        self.chain, self.estimate = chain, estimate
        self.dry_runs, self.runs, self.recovered, self.recovered_from = [], [], [], []
        self.drop_logs: set[tuple[int, int]] = set()
        self.drop_txs: set[str] = set()
        self.drop_receipts: set[str] = set()
        self.alter: dict[str, dict] = {}
        self.copies: dict[str, int] = {}
        self.lose_rows: set[str] = set()      # months whose rows fail to download once, after the job ran
        self.finished: dict[str, tuple] = {}
        self.expired: set[str] = set()        # jobs whose rows BigQuery no longer keeps
        self.unreachable = False              # fetching a job's rows fails for another reason
        self.columns = {t: [*c, "extra"] for t, c in REQUIRED.items()}
        self.types: dict[tuple[str, str], str] = {}
        self.partitioning = "MONTH on block_timestamp"
        self.kind = "TABLE"                   # Google's dataset holds views, which show no partitioning
        self.prunes = True                    # a filter on block_timestamp keeps a scan to the month

    def tables(self, dataset):
        return sorted([*self.columns, "traces"])

    def describe(self, table):
        name = table.rsplit(".", 1)[1]
        view = self.kind == "VIEW"
        return {"kind": self.kind,
                "columns": [{"name": c, "type": self.types.get((name, c), "INTEGER"), "mode": "NULLABLE"}
                            for c in self.columns[name]],
                "partitioning": None if view else self.partitioning, "clustering": [],
                "rows": 0 if view else 10, "bytes": 0 if view else GIB}

    def dry_run(self, sql, params):
        self.dry_runs.append(params)
        if sql.startswith("SELECT block_number FROM"):  # bq-probe's test of pruning: one column, whole or a month
            whole = 2_000 * GIB
            return whole // 120 if "start" in params and self.prunes else whole
        return 5_000_000 if "block" in params else self.estimate

    def run(self, sql, params, *, max_bytes_billed, labels, on_done=None, on_cancel=None):
        estimate = self.dry_run(sql, params)
        assert max_bytes_billed >= estimate and labels["pipeline"] == "ch1runs"
        self.runs.append(params)
        job = Job(job_id=f"job{len(self.runs)}", location="US", bytes_processed=estimate, bytes_billed=estimate,
                  cache_hit=False, started_utc=None, ended_utc=None, slot_ms=1)
        if on_done is not None:
            on_done(job)
        if "block" in params:  # bq-probe's tiny query
            n = params["block"]
            when = dt.datetime.fromtimestamp(self.chain.client.chain.timestamp(n), dt.UTC)
            return pa.table({"block_number": [n], "block_timestamp": [when],
                             "base_fee_per_gas": [str(self.chain.base(n))]}), job
        table = pa.Table.from_pylist(self.answer(params), schema=ANSWER)
        self.finished[job.job_id] = (table, job)
        if labels.get("month") in self.lose_rows:
            self.lose_rows.discard(labels["month"])
            raise RuntimeError("the download broke off")
        return table, job

    def recover(self, job_id, project=None):
        self.recovered.append(job_id)
        self.recovered_from.append(project)
        if self.unreachable:
            raise SystemExit(f"could not fetch the rows of BigQuery job {job_id}: run the command again later")
        return None if job_id in self.expired else self.finished.get(job_id)

    def answer(self, p):
        lo, hi, logs_from, calls_to = p["first_block"], p["last_block"], set(p["log_addresses"]), set(p["call_addresses"])
        logs = defaultdict(list)
        for x in self.chain.client.logs:
            b, i, h = int(x["blockNumber"], 16), int(x["logIndex"], 16), x["transactionHash"]
            if lo <= b <= hi and x["address"].lower() in logs_from and (b, i) not in self.drop_logs \
                    and h not in self.drop_txs:
                logs[h].append({"log_index": i, "address": x["address"].lower()})
        hashes = set(logs) | {h for h, t in self.chain.txs.items()
                              if lo <= t["block"] <= hi and t["to"] in calls_to and h not in self.drop_txs}
        rows = []
        for h in hashes:
            t = self.chain.txs[h]
            receipt = h not in self.drop_receipts
            row = {"block_number": t["block"], "transaction_hash": h, "transaction_index": t["index"],
                   "from_address": t["from"], "to_address": t["to"], "selector": t["input"][:10],
                   "value": str(t["value"]), "gas": str(t["gas"]),
                   "max_fee_per_gas": str(t["max_fee"]) if t["type"] >= 2 else None,
                   "max_priority_fee_per_gas": str(t["priority"]) if t["type"] >= 2 else None,
                   "transaction_type": str(t["type"]), "in_transactions": True, "in_receipts": receipt,
                   "status": str(t["status"]) if receipt else None,
                   "gas_used": str(t["gas_used"]) if receipt else None,
                   "effective_gas_price": str(self.chain.effective(h)) if receipt else None,
                   "block_timestamp": dt.datetime.fromtimestamp(self.chain.client.chain.timestamp(t["block"]), dt.UTC),
                   "base_fee_per_gas": str(self.chain.base(t["block"])),
                   "lending_logs": sorted(logs.get(h, []), key=lambda x: x["log_index"]),
                   "copies": self.copies.get(h, 1)}
            row.update(self.alter.get(h, {}))
            rows.append(row)
        return sorted(rows, key=lambda r: (r["block_number"], r["transaction_index"]))


def tx_hash(block: int) -> str:
    return "0x" + hashlib.sha256(f"tx {block}".encode()).hexdigest()


def build_world(settings, store, aave_from=dt.date(2023, 9, 29)):
    """Both worlds on one chain, one transaction per block, logs and registries stored (chunks 1, 2 and 4)."""
    s = both(settings, aave_from)
    client, _deploy, _change = make_aave_world(s)
    client, w = make_comet_world(s, client)
    pool, comet = s.markets["aave_core"].pool, s.comets["comet_usdc"].comet
    kink = comet_spec("configurator", "SetBorrowKink")
    other_block, created, coded = w["b2"] + 7, w["b2"] + 11, w["b2"] + 13
    client.logs += [
        raw_log(other_block, 0, w["configurator"], [kink.topic0, "0x" + word(OTHER_COMET)], "0x" + word(1) + word(2)),
        raw_log(created, 0, pool, [spec("pool", "Supply").topic0, topic(U), topic(USER), topic(0)],
                "0x" + word(USER) + word(7)),  # a contract that supplies from its constructor
        raw_log(coded, 0, comet, [comet_spec("comet", "Supply").topic0, topic(USER), topic(USER)], "0x" + word(9)),
    ]
    chain = Chain(client)
    for x in client.logs:
        b = int(x["blockNumber"], 16)
        x["transactionHash"], x["transactionIndex"] = tx_hash(b), to_hex(3)
    for b in sorted({int(x["blockNumber"], 16) for x in client.logs}):
        first = min((x for x in client.logs if int(x["blockNumber"], 16) == b), key=lambda x: int(x["logIndex"], 16))
        chain.add(tx_hash(b), b, first["address"].lower(), kind=0 if b == w["b1"] else 4 if b == coded else 2)
    chain.txs[tx_hash(created)]["to"] = None
    failed = tx_hash(w["b2"] + 3)
    chain.add(failed, w["b2"] + 3, pool, status=0)
    client.batch = chain.batch
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    build_registry(s, client, store, hidx, ["aave_core"])
    build_comet_registry(s, client, store, hidx, ["comet_usdc"])
    registry, comets = Registry.from_store(store), CometRegistry.from_store(store)
    for month in MONTHS:
        if month >= aave_from.strftime("%Y-%m"):
            extract_market_month(s, client, store, registry, hidx, "aave_core", month)
        extract_comet_month(s, client, store, comets, hidx, "comet_usdc", month)
    return s, client, chain, hidx, registry, comets, {"failed": failed, "other": tx_hash(other_block),
                                                       "created": tx_hash(created), "coded": tx_hash(coded), **w}


def run(s, store, bq, client, hidx, registry, comets, **kw):
    return build_tx_meta(s, store, bq, client, hidx, registry, comets, MONTHS, **kw)


def r13(store):
    return {r["transaction_hash"]: r for r in store.read_all(R13).to_pylist()}


def params_of(store, month):
    return store.manifest(store.partition(R13, month=month))["params"]


def test_r13_from_bigquery(settings, store):
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    bq = FakeBigQuery(chain)

    # dry run: estimates only, nothing written or billed
    out = run(s, store, bq, None, hidx, registry, comets, dry_run=True)
    assert out["months_to_query"] == 2 and out["gib_by_month"] == {"2023-09": 40.0, "2023-10": 40.0}
    assert out["usd_at_list_price"] == round(80 / 1024 * 6.25, 2) and not bq.runs and not store.files(SOURCE)

    out = run(s, store, bq, client, hidx, registry, comets)
    assert len(bq.runs) == 2 and [b["status"] for b in out["built"]] == ["built", "built"]
    rows = r13(store)
    first, last = hidx.block_range(hidx.first_unix, hidx.last_unix)
    stored_txs = {x["transactionHash"] for x in client.logs if first <= int(x["blockNumber"], 16) <= last}
    assert set(rows) == (stored_txs - {w["other"]}) | {w["failed"]}  # another market's event is not a lending one
    failed = rows[w["failed"]]
    assert failed["status"] == 0 and failed["lending_logs"] == [] and failed["markets"] == ["aave_core"]
    governance = rows[tx_hash(w["add_block"])]  # configurator events about the market, and the market's upgrade
    assert [x["log_index"] for x in governance["lending_logs"]] == [0, 1, 2, 5]
    assert governance["markets"] == ["comet_usdc"]
    legacy = rows[tx_hash(w["b1"])]
    assert legacy["transaction_type"] == 0 and legacy["max_fee_per_gas"] is None
    assert legacy["effective_gas_price"] == 30 * 10**9 and legacy["value_wei"] == 10**18
    created, coded = rows[w["created"]], rows[w["coded"]]
    assert created["to_address"] is None and created["markets"] == ["aave_core"]
    assert coded["transaction_type"] == 4 and coded["max_priority_fee_per_gas"] == 2 * 10**9
    supply = next(r for r in rows.values() if r["markets"] == ["aave_core"] and len(r["lending_logs"]) == 3)
    assert supply["selector"] == SUPPLY and supply["source"] == "bigquery" and supply["gas_used"] == 210_000
    assert supply["effective_gas_price"] == chain.base(supply["block_number"]) + 2 * 10**9
    assert supply["block_timestamp"].timestamp() == client.chain.timestamp(supply["block_number"])
    man = params_of(store, "2023-10")
    assert man["missing_in_bigquery"]["count"] == man["missing_in_stored_logs"]["count"] == 0
    assert len(man["sampled"]) == man["sample_pool"] <= SAMPLE
    assert params_of(store, "2023-09")["other_markets_configurator"] == 1
    ledger = [json.loads(line) for line in (s.reports_dir / "bigquery" / "jobs.jsonl").read_text().splitlines()]
    assert [e["what"] for e in ledger] == ["R13 2023-09", "R13 2023-10"] and ledger[0]["job_id"] == "job1"
    assert not list(store.root.rglob(JOB_FILE))
    assert qa_tx(s, store)

    # nothing to query again; --force rebuilds from the stored answers, free
    out = run(s, store, bq, client, hidx, registry, comets)
    assert out["built"] == "all months already complete" and len(bq.runs) == 2
    out = run(s, store, bq, client, hidx, registry, comets, force=True)
    assert [b["status"] for b in out["built"]] == ["built", "built"] and len(bq.runs) == 2


def test_months_before_a_protocols_logs_start(settings, store):
    """Aave's contracts exist before its logs are stored (history_start): those months cover Compound v3 only."""
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store, aave_from=dt.date(2023, 10, 1))
    assert registry.addresses_for("aave_core", plan_month(s, store, None, comets, hidx, "2023-09").last_block)
    september = plan_month(s, store, registry, comets, hidx, "2023-09")
    assert set(september.market_of.values()) == {"comet_usdc"}
    bq = FakeBigQuery(chain)
    run(s, store, bq, client, hidx, registry, comets)
    assert set(params_of(store, "2023-09")) and {m for r in r13(store).values() if r["block_number"] <= september.last_block
                                                 for m in r["markets"]} == {"comet_usdc"}
    assert qa_tx(s, store)


def test_gaps_in_bigquery_are_filled_and_counted(settings, store):
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    bq = FakeBigQuery(chain)
    lost_tx = tx_hash(w["b2"])                    # Compound v3: withdrawal and absorption
    no_receipt, twice, no_gas = tx_hash(w["b1"]), tx_hash(w["deploy"]), tx_hash(w["add_block"])
    lost_log = next((int(x["blockNumber"], 16), int(x["logIndex"], 16)) for x in client.logs
                    if x["transactionHash"] == tx_hash(w["add_block"]) and int(x["logIndex"], 16) == 5)
    bq.drop_txs, bq.drop_receipts, bq.drop_logs = {lost_tx}, {no_receipt}, {lost_log}
    bq.copies[twice] = 2
    bq.alter[no_gas] = {"effective_gas_price": None}
    run(s, store, bq, client, hidx, registry, comets)
    rows = r13(store)
    assert {h for h, r in rows.items() if r["source"] == "rpc"} == {lost_tx, no_receipt, twice, no_gas}
    assert [x["log_index"] for x in rows[lost_tx]["lending_logs"]] == [0, 1, 2, 3, 4]
    assert rows[no_receipt]["gas_used"] == 210_000 and rows[no_receipt]["status"] == 1
    assert rows[no_gas]["effective_gas_price"] == chain.effective(no_gas)
    assert [x["log_index"] for x in rows[no_gas]["lending_logs"]] == [0, 1, 2, 5]  # the stored log is kept
    man = params_of(store, "2023-09")
    assert man["missing_in_bigquery"]["count"] == 6 and man["from_endpoint"] == 4  # five logs of one tx, and one
    assert man["days_beyond_tolerance"]  # a handful of logs a day: one missing is far beyond 0.1%
    assert not qa_tx(s, store)
    report = (s.reports_dir / "qa" / "chunk6_tx_meta.md").read_text()
    assert "| daily counts of lending logs match BigQuery within 0.1% (Experimental design v2, coverage) | FAIL" \
        in report


def test_too_many_gaps_stop_the_month(settings, store, monkeypatch):
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    monkeypatch.setattr(tx_meta, "FILL_MIN", 1)
    monkeypatch.setattr(tx_meta, "FILL_SHARE", 0.0)
    bq = FakeBigQuery(chain)
    bq.drop_txs = {tx_hash(w["b2"]), tx_hash(w["b1"])}
    with pytest.raises(SystemExit, match="BigQuery lacks 2 of the month's transactions"):
        run(s, store, bq, client, hidx, registry, comets)
    assert not store.files(R13)


def test_a_log_the_endpoint_missed_fails_the_checks(settings, store):
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    late = raw_log(w["b1"], 7, s.comets["comet_usdc"].comet, ["0x" + "77" * 32], "0x", tx=tx_hash(w["b1"]))
    client.logs.append(late)  # on chain (BigQuery has it) but not in the stored logs
    run(s, store, FakeBigQuery(chain), client, hidx, registry, comets)
    row = r13(store)[tx_hash(w["b1"])]
    assert 7 in [x["log_index"] for x in row["lending_logs"]]
    man = params_of(store, "2023-09")
    assert man["missing_in_stored_logs"]["count"] == 1 and man["missing_in_stored_logs"]["first"][0]["log_index"] == 7
    assert not qa_tx(s, store)

    # once the month's logs are fetched again, R13 is stale until rebuilt, which needs no query
    extract_comet_month(s, client, store, comets, hidx, "comet_usdc", "2023-09", force=True)
    assert not qa_tx(s, store)
    bq = FakeBigQuery(chain)
    out = run(s, store, bq, client, hidx, registry, comets)
    assert not bq.runs and [b["status"] for b in out["built"]] == ["built"]
    assert qa_tx(s, store)


def test_a_configurator_event_the_endpoint_missed_is_found_outside_the_sample(settings, store, monkeypatch):
    """Chunk 4 reads the shared configurator with a topic filter; an event about the study's market that it missed
    looks, in BigQuery's answer, like another market's. The receipt's topics tell them apart."""
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    kink = comet_spec("configurator", "SetBorrowKink")
    missed = raw_log(w["add_block"], 6, w["configurator"], [kink.topic0, "0x" + word(w["comet"])],
                     "0x" + word(3) + word(4), tx=tx_hash(w["add_block"]))
    client.logs.append(missed)  # after chunk 4 stored the month
    monkeypatch.setattr(tx_meta, "_sample", lambda month, hashes, k=SAMPLE: [])
    run(s, store, FakeBigQuery(chain), client, hidx, registry, comets)
    man = params_of(store, "2023-09")
    assert man["configurator_receipts_read"] == 2  # the governance transaction and another market's
    assert man["missing_in_stored_logs"]["count"] == 1 and man["missing_in_stored_logs"]["first"][0]["log_index"] == 6
    assert [x["log_index"] for x in r13(store)[tx_hash(w["add_block"])]["lending_logs"]] == [0, 1, 2, 5, 6]
    assert not qa_tx(s, store)


def test_a_field_bigquery_gets_wrong_stops_the_month(settings, store):
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    bq = FakeBigQuery(chain)
    bq.alter[tx_hash(w["b2"])] = {"gas_used": "1"}
    with pytest.raises(SystemExit, match=r"(?s)disagree.*gas_used: BigQuery 1, endpoint 210000"):
        run(s, store, bq, client, hidx, registry, comets)
    assert not store.partition(R13, month="2023-09").is_file()
    bq.alter[tx_hash(w["b2"])] = {"gas_used": "2.1e+5"}  # what a column that rounds would give
    with pytest.raises(SystemExit, match="not written as a whole number"):
        run(s, store, bq, client, hidx, registry, comets, requery=True)


def test_rows_lost_after_the_job_ran_are_fetched_not_bought_again(settings, store):
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store)
    bq = FakeBigQuery(chain)
    bq.lose_rows = {"2023-10"}
    with pytest.raises(RuntimeError, match="broke off"):
        run(s, store, bq, client, hidx, registry, comets)
    job_file = store.partition(SOURCE, month="2023-10").with_name(JOB_FILE)
    assert json.loads(job_file.read_text())["job"]["job_id"] == "job2"
    ledger = (s.reports_dir / "bigquery" / "jobs.jsonl").read_text().splitlines()
    assert len(ledger) == 2  # the job is billed, and recorded, though its rows never arrived
    out = run(s, store, bq, client, hidx, registry, comets, dry_run=True)  # the fetch is free: not estimated
    assert out["finished_jobs_to_fetch_first"] == ["2023-10"] and out["months_to_query"] == 0
    bq.unreachable = True  # a passing fault while fetching: stop, keep the record, query nothing
    with pytest.raises(SystemExit, match="run the command again later"):
        run(s, store, bq, client, hidx, registry, comets)
    assert job_file.is_file() and len(bq.runs) == 2
    bq.unreachable = False
    out = run(s, store, bq, client, hidx, registry, comets)
    assert bq.recovered == ["job2", "job2"] and len(bq.runs) == 2 and out["months_to_query"] == 0
    assert store.manifest(store.partition(SOURCE, month="2023-10"))["params"]["recovered"] is True
    assert not job_file.exists() and qa_tx(s, store)


def test_a_free_allowance_first_then_another_project(settings, store):
    """`max_gib` queries months, oldest first, while they fit; a later run under another project queries only the
    months left (the stored answers do not depend on who paid), and the ledger and job records name the project."""
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store)
    free = dataclasses.replace(s, bigquery=dataclasses.replace(s.bigquery, project="free-project"))
    bq = FakeBigQuery(chain)  # 40 GiB a month
    out = run(free, store, bq, client, hidx, registry, comets, dry_run=True, max_gib=50)
    assert out["months_to_query"] == 1 and out["months_left_for_a_later_run"] == "1: 2023-10 to 2023-10"
    assert not bq.runs
    out = run(free, store, bq, client, hidx, registry, comets, max_gib=50)
    assert len(bq.runs) == 1 and out["gib_to_scan"] == 40.0
    assert [b["month"] for b in out["built"]] == ["2023-09"]  # October is neither queried nor built
    assert not store.partition(R13, month="2023-10").exists()

    paid = dataclasses.replace(s, bigquery=dataclasses.replace(s.bigquery, project="paid-project"))
    bq.lose_rows = {"2023-10"}  # the paid run's job finishes, its rows are lost: the record names its project
    with pytest.raises(RuntimeError, match="broke off"):
        run(paid, store, bq, client, hidx, registry, comets)
    job_file = store.partition(SOURCE, month="2023-10").with_name(JOB_FILE)
    assert json.loads(job_file.read_text())["project"] == "paid-project"
    out = run(free, store, bq, client, hidx, registry, comets)  # back under the free project: fetched from its own
    assert bq.recovered_from == ["paid-project"] and len(bq.runs) == 2 and out["months_to_query"] == 0
    ledger = [json.loads(line) for line in (s.reports_dir / "bigquery" / "jobs.jsonl").read_text().splitlines()]
    assert [e["project"] for e in ledger] == ["free-project", "paid-project"]
    assert qa_tx(s, store)


def test_saved_jobs_that_cannot_serve(settings, store, caplog):
    """A saved job of an older query, an unreadable record and a job BigQuery no longer keeps: each time the month
    is queried again (and estimated as such)."""
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store)
    bq = FakeBigQuery(chain)
    bq.lose_rows = {"2023-09"}
    with pytest.raises(RuntimeError):  # September's job ran (job1), its rows were lost; October never reached
        run(s, store, bq, client, hidx, registry, comets)
    sept = store.partition(SOURCE, month="2023-09").with_name(JOB_FILE)
    saved = json.loads(sept.read_text())
    saved["query_key"]["sql_sha256"] = "an older query"
    sept.write_text(json.dumps(saved))
    out = run(s, store, bq, client, hidx, registry, comets, dry_run=True)
    assert "finished_jobs_to_fetch_first" not in out and out["months_to_query"] == 2
    sept.write_text("{not json")
    bq.lose_rows = {"2023-09"}
    with pytest.raises(RuntimeError):  # September queried again (job2), and its rows lost again
        run(s, store, bq, client, hidx, registry, comets)
    assert "unreadable" in caplog.text and json.loads(sept.read_text())["job"]["job_id"] == "job2"
    bq.expired = {"job2"}
    out = run(s, store, bq, client, hidx, registry, comets, dry_run=True)
    assert out["finished_jobs_to_fetch_first"] == ["2023-09"] and out["months_to_query"] == 1
    run(s, store, bq, client, hidx, registry, comets)  # job2 expired: September queried again (job3), October too
    assert bq.recovered == ["job2"] and len(bq.runs) == 4 and not sept.exists() and qa_tx(s, store)


def test_budget_stops_before_anything_runs(settings, store):
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store)
    cap = s.bigquery.max_gib_per_query
    with pytest.raises(SystemExit, match=r"above bigquery\.max_gib_per_query"):
        run(s, store, FakeBigQuery(chain, estimate=int((cap + 1) * GIB)), client, hidx, registry, comets)
    bq = FakeBigQuery(chain, estimate=150 * GIB)
    with pytest.raises(SystemExit, match=r"about \$1.83 .* above the limit of \$1.00"):
        run(s, store, bq, client, hidx, registry, comets, max_usd=1.0)
    assert not bq.runs and not store.files(SOURCE)
    budget = Budget(s.bigquery, s.reports_dir, "test")
    assert budget.cap(GIB) == int(1.1 * GIB) and budget.cap(10) == 10 + 100_000_000
    assert budget.cap(int((cap - 1) * GIB)) == int(cap * GIB)      # never above the limit per query


def test_stored_logs_must_be_current(settings, store):
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store)
    plan = plan_month(s, store, registry, comets, hidx, "2023-10")
    assert plan.configurators == {s.comets["comet_usdc"].configurator} and plan.comets == {s.comets["comet_usdc"].comet}
    assert s.comets["comet_usdc"].configurator in plan.log_addresses
    assert s.comets["comet_usdc"].configurator not in plan.call_addresses
    store.manifest_path(store.partition(COMET_LOGS, market="comet_usdc", month="2023-10")).unlink()
    with pytest.raises(SystemExit, match=r"comet_usdc \(`ch1runs comet-logs`\)"):
        plan_month(s, store, registry, comets, hidx, "2023-10")
    assert plan_month(s, store, registry, comets, hidx, "2023-10", require_sources=False).month == "2023-10"
    shutil.rmtree(store.partition(LOGS_TABLE, market="aave_core", month="2023-09").parent)
    with pytest.raises(SystemExit, match=r"aave_core \(`ch1runs logs`\)"):
        build_tx_meta(s, store, FakeBigQuery(chain), client, hidx, registry, comets, ["2023-09"])


def test_qa_rules_and_duplicates(settings, store):
    s, client, chain, hidx, registry, comets, w = build_world(settings, store)
    chain.overpaid.add(tx_hash(w["b2"]))  # the chain itself reports a price EIP-1559 does not allow
    run(s, store, FakeBigQuery(chain), client, hidx, registry, comets)
    assert not qa_tx(s, store)
    report = json.loads((s.reports_dir / "qa" / "chunk6_tx_meta.json").read_text())
    failing = {c["check"] for c in report["checks"] if not c["pass"]}
    assert failing == {"no row where effective gas price is not base fee + min(priority cap, fee cap - base fee)"}

    chain.overpaid.clear()
    run(s, store, FakeBigQuery(chain), client, hidx, registry, comets, requery=True)
    path = store.partition(R13, month="2023-10")
    man, table = store.manifest(path), store.read(path)
    inputs = [store.partition(SOURCE, month="2023-10"), store.partition(LOGS_TABLE, market="aave_core", month="2023-10"),
              store.partition(COMET_LOGS, market="comet_usdc", month="2023-10")]
    store.write(pa.concat_tables([table, table.slice(0, 1)]), path, name="R13_tx_meta", params=man["params"],
                inputs=inputs)
    assert not qa_tx(s, store)
    report = json.loads((s.reports_dir / "qa" / "chunk6_tx_meta.json").read_text())
    assert {c["check"] for c in report["checks"] if not c["pass"]} == {"one row per transaction"}


def test_probe(settings, store):
    s, client, chain, hidx, registry, comets, _w = build_world(settings, store)
    s = dataclasses.replace(s, bigquery=dataclasses.replace(s.bigquery, project="my-project"))
    bq = FakeBigQuery(chain)
    for t, c in (("transactions", "from_address"), ("transactions", "to_address"), ("transactions", "input")):
        bq.types[(t, c)] = "STRING"
    ok, report = probe(s, store, bq, client, hidx, registry, comets, "2023-10")
    assert ok and report["dry_run"]["gib"] == 40.0 and report["query"]["endpoint_agrees"]
    assert report["query"]["block"] == PROBE_BLOCK
    text = probe_markdown(ok, report)
    assert "PASS  columns R13 reads: all present" in text and "| max_fee_per_gas | INTEGER | NULLABLE | yes |" in text
    bq.columns["receipts"].remove("status")
    bq.types[("transactions", "value")] = "FLOAT"
    ok, report = probe(s, store, bq, client, hidx, registry, comets, "2023-10")
    assert not ok and report["dataset"]["missing"] == {"receipts": ["status"]} and "dry_run" not in report
    text = probe_markdown(ok, report)
    assert "FAIL  columns R13 reads: receipts lacks status" in text
    assert "FAIL  whole numbers in exact types: transactions: value (FLOAT) would round" in text
    bq.columns["receipts"].append("status")
    bq.types.pop(("transactions", "value"))
    # Google's tables are views: no partitioning, rows or size in their metadata, yet a month's filter prunes
    bq.kind = "VIEW"
    ok, report = probe(s, store, bq, client, hidx, registry, comets, "2023-10")
    text = probe_markdown(ok, report)
    assert ok and report["dataset"]["unpartitioned"] == []
    assert "PASS  a month's filter on block_timestamp keeps the scan to that month" in text
    assert "logs, transactions, receipts, blocks are views" in text and "logs 16.67 of 2,000.0 GiB" in text
    assert "A view: BigQuery reports no rows, size, partitioning or clustering for it" in text
    bq.prunes = False  # a table (or view) the filter does not prune
    ok, report = probe(s, store, bq, client, hidx, registry, comets, "2023-10")
    assert not ok and report["dataset"]["unpartitioned"] == list(TABLES)
    assert "FAIL  a month's filter on block_timestamp keeps the scan to that month" in probe_markdown(ok, report)


def test_commands(settings, store, monkeypatch, capsys):
    s, client, chain, _hidx, _registry, _comets, _w = build_world(settings, store)
    s = dataclasses.replace(s, bigquery=dataclasses.replace(s.bigquery, project="my-project"))
    bq = FakeBigQuery(chain)
    client.close = lambda: None
    monkeypatch.setattr("ch1runs.cli.load_settings", lambda *a, **k: s)
    monkeypatch.setattr("ch1runs.cli._client", lambda settings: client)
    monkeypatch.setattr("ch1runs.bq.LazyRunner", lambda settings: bq)
    monkeypatch.setattr("ch1runs.bq.BigQueryRunner.from_settings", lambda settings: bq)
    assert main(["tx-meta", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["months_to_query"] == 2 and not bq.runs
    assert main(["tx-meta", "--dry-run", "--max-gib", "50"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["months_to_query"] == 1 and out["months_left_for_a_later_run"] == "1: 2023-10 to 2023-10"
    assert main(["bq-probe", "--month", "2023-10"]) == 0
    printed = capsys.readouterr().out
    assert "PASS  dry run of R13's query for 2023-10" in printed and "Ready" in printed
    assert (s.reports_dir / "bigquery" / "probe.md").is_file()


def test_numbers_and_endpoint_rows():
    assert _num("1000000000000000000", "v") == 10**18 and _num("0x10", "v") == 16 and _num("true", "v") == 1
    assert _num(None, "v") is None and _num(7, "v") == 7
    for rounded in ("2.5", "1e+18", "1.0"):
        with pytest.raises(SystemExit, match="not written as a whole number"):
            _num(rounded, "v")
    got = {"tx": {"hash": "0xAB", "blockNumber": "0x10", "transactionIndex": "0x1", "from": "0xF", "to": None,
                  "input": "0x", "value": "0x0", "gas": "0x5208", "type": "0x2", "maxFeePerGas": "0x64",
                  "maxPriorityFeePerGas": "0x5"},
           "receipt": {"status": "0x1", "gasUsed": "0x5208"}, "block": {"timestamp": "0x10", "baseFeePerGas": "0x50"}}
    row = _rpc_row(got)  # no effectiveGasPrice in the receipt: EIP-1559's rule, min(fee cap, base fee + tip)
    assert row["effective_gas_price"] == 85 and row["to_address"] is None and row["selector"] is None
    got["tx"]["maxFeePerGas"] = "0x52"
    assert _rpc_row(got)["effective_gas_price"] == 82


def test_bigquery_config(tmp_path, monkeypatch):
    shutil.copytree(REPO / "config", tmp_path / "config")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    s = load_settings(tmp_path / "config", root=tmp_path)
    assert s.bigquery.project == "my-project" and s.bigquery.location == "US"
    assert s.bigquery.max_gib_per_query == 400 and s.bigquery.price_usd_per_tib == 6.25
    study = tmp_path / "config" / "study.yaml"
    study.write_text(study.read_text().replace("dataset: bigquery-public-data.goog_blockchain_ethereum_mainnet_us",
                                               "dataset: \"x`; DROP TABLE y\""))
    with pytest.raises(SystemExit, match=r"not of the form project\.dataset"):
        load_settings(tmp_path / "config", root=tmp_path)


def test_the_real_client_wrapper():
    """BigQueryRunner around a stand-in for google-cloud-bigquery's client: parameters, the job recorded before
    the download, the REST fallback, a job fetched again, Ctrl-C cancelling the job, errors explained."""
    pytest.importorskip("google.cloud.bigquery")
    import google.auth.exceptions
    from google.api_core import exceptions as gx
    from google.cloud import bigquery

    from ch1runs.bq import BigQueryRunner

    runner = object.__new__(BigQueryRunner)
    runner._bq, runner.project, runner.location = bigquery, "my-project", "US"
    params = runner._params({"start": dt.datetime(2024, 3, 1, tzinfo=dt.UTC), "first_block": 5,
                             "log_addresses": ["0xab", "0xcd"], "name": "x"})
    api = [p.to_api_repr() for p in params]
    assert [(a["name"], a["parameterType"]["type"]) for a in api] == [
        ("start", "TIMESTAMP"), ("first_block", "INT64"), ("log_addresses", "ARRAY"), ("name", "STRING")]
    assert api[2]["parameterType"]["arrayType"]["type"] == "STRING"
    with pytest.raises(ValueError, match="naive"):
        runner._params({"start": dt.datetime(2024, 3, 1)})

    class Rows:
        def to_arrow(self, create_bqstorage_client):
            if create_bqstorage_client:
                raise RuntimeError("the Storage Read API is off")
            return pa.table({"x": [1]})

    class StandInJob:
        job_id, location, total_bytes_processed, total_bytes_billed, cache_hit = "j1", "US", 5, 10_485_760, False
        started = ended = None
        slot_millis, state, error_result = 1, "DONE", None
        interrupt = False
        cancelled = False
        finished_anyway = True  # Ctrl-C came after BigQuery had finished the job

        def result(self):
            if StandInJob.interrupt:
                raise KeyboardInterrupt
            return Rows()

        def cancel(self):
            StandInJob.cancelled = True

        def reload(self):
            if not StandInJob.finished_anyway:
                self.error_result = {"reason": "stopped"}

    class StandInClient:
        def query(self, sql, job_config, location):
            self.config = job_config
            return StandInJob()

        def get_job(self, job_id, project, location):
            seen_projects.append(project)
            if job_id == "expired":
                raise gx.NotFound("Not found: Table _anon")
            return StandInJob()

    runner.client = StandInClient()
    seen, seen_projects = [], []
    table, job = runner.run("SELECT 1", {"n": 1}, max_bytes_billed=123, labels={"a": "b"}, on_done=seen.append)
    assert table.num_rows == 1 and seen == [job] and job.bytes_billed == 10_485_760
    assert runner.client.config.maximum_bytes_billed == 123 and runner.client.config.labels == {"a": "b"}
    assert runner.recover("j1")[1].job_id == "j1" and runner.recover("expired") is None
    assert runner.recover("j1", "free-project")[1].job_id == "j1"  # a job run in another project is looked up there
    assert seen_projects == ["my-project", "my-project", "free-project"]
    StandInJob.interrupt = True
    done, stopped = [], []
    with pytest.raises(KeyboardInterrupt):
        runner.run("SELECT 1", {}, max_bytes_billed=123, labels={}, on_done=done.append, on_cancel=stopped.append)
    assert StandInJob.cancelled and len(done) == 1 and not stopped  # finished: its rows can still be fetched
    StandInJob.finished_anyway = False
    with pytest.raises(KeyboardInterrupt):
        runner.run("SELECT 1", {}, max_bytes_billed=123, labels={}, on_done=done.append, on_cancel=stopped.append)
    assert len(done) == 1 and len(stopped) == 1  # cancelled: recorded as such
    StandInJob.interrupt = False

    class Unreachable(StandInClient):
        def get_job(self, job_id, project, location):
            raise gx.ServiceUnavailable("backend error")

    runner.client = Unreachable()
    with pytest.raises(SystemExit, match="run the command again later"):
        runner.recover("j1")
    with pytest.raises(SystemExit, match="It ran in project free-project: run once more with "
                                         "GOOGLE_CLOUD_PROJECT=free-project"):
        runner.recover("j1", "free-project")

    def free_tier_spent():
        raise gx.Forbidden("Quota exceeded: Your project exceeded quota for free query bytes scanned.")

    def no_quota_project():
        raise gx.Forbidden("The bigquery.googleapis.com API requires a quota project, which is not set by default.")

    with pytest.raises(SystemExit, match=r"used up an allowance.*carries on with the months left"):
        runner._call(free_tier_spent)
    with pytest.raises(SystemExit, match="Check that billing and the BigQuery API are on"):
        runner._call(no_quota_project)  # not an allowance used up

    def capped():
        raise gx.InternalServerError("Query exceeded limit for bytes billed: 123. 10485760 or higher required.")

    def expired():
        raise google.auth.exceptions.RefreshError("invalid_grant")

    with pytest.raises(SystemExit, match="exceeded limit for bytes billed"):
        runner._call(capped)
    with pytest.raises(SystemExit, match="application-default login"):
        runner._call(expired)
