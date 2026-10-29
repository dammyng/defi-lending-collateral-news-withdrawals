"""Chunk 11, R14 (failed.py): the withdrawals that failed, from BigQuery's traces, answered by a fake BigQuery, and
the same query run for real on DuckDB (when duckdb and sqlglot are installed).

The world: D6_pools and D6_state for October to December 2023, in which Aave Core's USDC pool passes 95% utilisation
in October and Compound v3's USDC market in December; in November only a pool of neither class does.
"""

import dataclasses
import datetime as dt
import json
from types import SimpleNamespace

import pyarrow as pa
import pytest
from eth_abi import encode

from ch1runs import failed as F
from ch1runs.abi import selector
from ch1runs.bq import GIB, Job, leaves

OCT, NOV, DEC = "2023-10", "2023-11", "2023-12"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
LINK = "0x514910771af9ca656af840dff83e8264ecf986ca"
OTHER_RESERVE = "0x" + "77" * 20
USER, GATEWAY, BULKER, ROUTER = ("0x" + c * 20 for c in ("a1", "b2", "c3", "d4"))
WITHDRAW = "0x" + selector("withdraw(address,uint256,address)").hex()
COMET_WITHDRAW = "0x" + selector("withdraw(address,uint256)").hex()
WITHDRAW_FROM = "0x" + selector("withdrawFrom(address,address,address,uint256)").hex()
NESTED = ["block_timestamp", "block_number", "transaction_hash", "trace_address", "trace_type", "action.from_address",
          "action.to_address", "action.input", "action.call_type", "result.output", "error"]
FLAT = ["block_timestamp", "transaction_hash", "trace_address", "from_address", "to_address", "input", "output", "error",
        "status"]


@pytest.fixture()
def s(settings):
    return dataclasses.replace(settings, state_start=dt.date(2023, 10, 1), extraction_end=dt.date(2023, 12, 31))


@pytest.fixture()
def world(s, store):
    """D6_pools and D6_state: which pools passed 95% in which month."""
    pools = [("aave_core", USDC, "USDC", "lending"), ("aave_core", LINK, "LINK", "low utilisation"),
             ("aave_core", OTHER_RESERVE, "XYZ", "neither"), ("comet_usdc", USDC, "USDC", "lending")]
    store.write(pa.Table.from_pylist([dict(zip(("market", "reserve", "symbol", "class"), p, strict=True))
                                      for p in pools]), store.file(*F.POOLS_FILE), name="D6_pools")
    peaks = {(OCT, "aave_core"): {USDC: 0.97, LINK: 0.2, OTHER_RESERVE: 0.5},
             (NOV, "aave_core"): {USDC: 0.9, LINK: None, OTHER_RESERVE: 0.99},
             (DEC, "aave_core"): {USDC: 0.95, LINK: 0.1, OTHER_RESERVE: 0.3},
             (DEC, "comet_usdc"): {USDC: 0.96}}
    for (month, market), by_reserve in peaks.items():
        rows = [{"reserve": r, "utilisation": u} for r, u in by_reserve.items()]
        rows += [{"reserve": r, "utilisation": 0.5} for r in by_reserve]        # another hour of each
        store.write(pa.Table.from_pylist(rows, schema=pa.schema([("reserve", pa.string()), ("utilisation",
                                                                                            pa.float64())])),
                    store.partition(F.D6_STATE, market=market, month=month), name="D6_state")
    return SimpleNamespace(settings=s, store=store)


def _call(args_types, args, sel):
    return sel + encode(args_types, args).hex()


def row(month_day, tx, target, data, *, trace="[]", caller=USER, error="Reverted", status=0, sender=USER,
        tx_target=None, output=None, index=3):
    t = dt.datetime(2023, *month_day, 12, 30, tzinfo=dt.UTC)
    return {"block_number": 18_000_000 + tx, "block_timestamp": t, "transaction_hash": "0x" + f"{tx:064x}",
            "transaction_index": index, "trace_address": trace, "caller": caller, "target": target, "input": data,
            "error": error, "output": output, "sender": sender, "tx_target": tx_target or target, "status": status}


class FakeTraces:
    """Answers R14's queries with the rows given for each month; the dry run's estimate depends on the output."""

    library = "fake-bigquery"

    def __init__(self, answers=None, estimate=40 * GIB, with_output=55 * GIB, names=NESTED):
        self.answers, self.estimate, self.with_output, self.names = answers or {}, estimate, with_output, names
        self.dry_runs, self.runs, self.finished = [], [], {}

    def describe(self, table):
        if table.endswith(".traces"):
            names = self.names
        elif table.endswith(".transactions"):
            names = ["block_timestamp", "block_number", "transaction_hash", "transaction_index", "from_address",
                     "to_address", "input"]
        else:
            names = ["block_timestamp", "transaction_hash", "status"]
        cols = [{"name": n, "type": "STRING", "mode": "NULLABLE"} for n in names]
        return {"kind": "TABLE", "columns": [c for c in cols if "." not in c["name"]], "leaves": cols}

    def dry_run(self, sql, params):
        self.dry_runs.append((params["start"].strftime("%Y-%m"), "AS output" in sql))
        return self.with_output if "AS output" in sql else self.estimate

    def run(self, sql, params, *, max_bytes_billed, labels, on_done=None, on_cancel=None):
        assert labels["table"] == "r14" and "traces" in sql and max_bytes_billed >= self.estimate
        month = params["start"].strftime("%Y-%m")
        assert month == labels["month"] and params["targets"] and params["selectors"]
        self.runs.append(month)
        job = Job(job_id=f"f{len(self.runs)}", location="US", bytes_processed=self.estimate,
                  bytes_billed=self.estimate, cache_hit=False, started_utc=None, ended_utc=None, slot_ms=1)
        if on_done is not None:
            on_done(job)
        rows = self.answers.get(month, [])
        names = [f.name for f in F.ANSWER_SCHEMA if f.name != "output" or "AS output" in sql]
        table = pa.Table.from_pylist([{k: r[k] for k in names} for r in rows],
                                     schema=pa.schema([F.ANSWER_SCHEMA.field(n) for n in names]))
        self.finished[job.job_id] = (table, job)
        return table, job

    def recover(self, job_id, project=None):
        return self.finished.get(job_id)


def test_the_months_are_those_with_a_lending_or_low_utilisation_pool_above_95_percent(world):
    assert F.full_months(world.store, world.settings) == {OCT: ["aave_core USDC"], DEC: ["comet_usdc USDC"]}
    assert F.full_months(world.store, world.settings, first=NOV) == {DEC: ["comet_usdc USDC"]}  # 95% is not above
    assert F.full_months(world.store, world.settings, last=NOV) == {OCT: ["aave_core USDC"]}


def test_without_the_panel_there_are_no_months(s, store):
    with pytest.raises(SystemExit, match="ch1runs panel"):
        F.full_months(store, s)


def test_the_targets_are_every_market_s_pool_with_its_selectors(s):
    t = {x.market: x for x in F.targets(s)}
    assert t["aave_core"].address == s.markets["aave_core"].pool.lower() and t["aave_core"].base_token is None
    assert set(t["aave_core"].functions) == {WITHDRAW} and WITHDRAW == "0x69328dec"
    assert set(t["comet_usdc"].functions) == {COMET_WITHDRAW, WITHDRAW_FROM, "0xc3b35a7e"}
    assert t["comet_usdc"].base_token == USDC and len(t) == len(s.markets) + len(s.comets)


def test_the_columns_are_read_from_the_tables_metadata():
    nested = F.columns(FakeTraces(), "d")
    assert (nested["to_address"], nested["input"], nested["output"]) == ("action.to_address", "action.input",
                                                                         "result.output")
    flat = F.columns(FakeTraces(names=FLAT), "d")
    assert (flat["to_address"], flat["input"], flat["output"]) == ("to_address", "input", "output")
    assert F.columns(FakeTraces(names=[n for n in NESTED if n != "result.output"]), "d")["output"] == ""
    with pytest.raises(SystemExit, match=r"traces\.action\.input or input"):
        F.columns(FakeTraces(names=[n for n in NESTED if n != "action.input"]), "d")
    sql = F.query_sql("d", nested, revert_data=True)
    assert "action.to_address IN UNNEST(@targets)" in sql and "result.output AS output" in sql
    assert "{" not in F.query_sql("d", nested, revert_data=False) and "output" not in F.query_sql(
        "d", nested, revert_data=False).split("WITH")[1]
    with pytest.raises(SystemExit, match="--revert-data"):
        F.query_sql("d", {**nested, "output": ""}, revert_data=True)


def test_the_dry_run_estimates_every_month_with_and_without_the_revert_data_and_runs_nothing(world):
    fake = FakeTraces()
    out = F.build_failed(world.settings, world.store, fake, dry_run=True)
    assert out["months_with_a_pool_above_95%"] == 2 and out["months_without"] == [NOV]
    assert out["gib_by_month"] == {OCT: 40.0, DEC: 40.0} and out["gib_to_scan"] == 80.0
    assert out["with_revert_data"]["gib_to_scan"] == 110.0 and out["pools_above_95%_by_month"][DEC] == [
        "comet_usdc USDC"]
    assert fake.runs == [] and not world.store.files(F.SOURCE) and not world.store.files(F.R14)
    report = world.settings.reports_dir / "bigquery" / "r14_dry_run.json"
    assert out["written_to"] == str(report) and json.loads(report.read_text())["gib_to_scan"] == 80.0
    assert sorted(fake.dry_runs) == [(OCT, False), (OCT, True), (DEC, False), (DEC, True)]


def test_a_month_above_the_query_cap_is_shown_by_the_dry_run_and_stops_a_run(world):
    cap = world.settings.bigquery.max_gib_per_query
    fake = FakeTraces(estimate=int((cap + 1) * GIB))
    out = F.build_failed(world.settings, world.store, fake, dry_run=True)
    assert set(out["months_above_max_gib_per_query"]["months"]) == {OCT, DEC}
    with pytest.raises(SystemExit, match="max_gib_per_query"):
        F.build_failed(world.settings, world.store, fake)
    assert fake.runs == []


def test_the_failed_calls_are_decoded_with_where_they_came_from(world):
    s = world.settings
    core, comet = s.markets["aave_core"].pool.lower(), s.comets["comet_usdc"].comet.lower()
    answers = {
        OCT: [
            row((10, 5), 1, core, _call(["address", "uint256", "address"], [USDC, 5_000_000, USER], WITHDRAW)),
            row((10, 6), 2, core, _call(["address", "uint256", "address"], [WETH, F.MAX_UINT, GATEWAY], WITHDRAW),
                trace="[0]", caller=GATEWAY, tx_target=GATEWAY),
            row((10, 7), 3, core, WITHDRAW + "00" * 40, trace="[2]", caller=ROUTER, tx_target=ROUTER),  # cut short
        ],
        DEC: [
            row((12, 1), 4, comet, _call(["address", "address", "address", "uint256"], [USER, ROUTER, USDC, 100],
                                         WITHDRAW_FROM), trace="[1,0]", caller=BULKER, error=None, status=0,
                tx_target=BULKER),
            row((12, 2), 5, comet, _call(["address", "uint256"], [WETH, 7], COMET_WITHDRAW), status=1),
        ],
    }
    fake = FakeTraces(answers)
    out = F.build_failed(s, world.store, fake)
    assert fake.runs == [OCT, DEC] and out["months_to_scan"] == 2
    oct_ = world.store.read(world.store.partition(F.R14, month=OCT)).to_pylist()
    direct, gateway, cut = oct_
    assert (direct["market"], direct["function"], direct["asset"], direct["amount"], direct["owner"],
            direct["receiver"], direct["direct"], direct["depth"]) == ("aave_core", "withdraw", USDC, "5000000", USER,
                                                                       USER, True, 0)
    assert direct["call_failed"] and direct["tx_failed"] and direct["base_asset"] and not direct["malformed"]
    assert (gateway["owner"], gateway["receiver"], gateway["withdraw_all"], gateway["sender"], gateway["tx_target"],
            gateway["trace_address"], gateway["direct"]) == (GATEWAY, GATEWAY, True, USER, GATEWAY, "[0]", False)
    assert cut["malformed"] and cut["amount"] is None and cut["asset"] == "0x" + "00" * 20
    dec = world.store.read(world.store.partition(F.R14, month=DEC)).to_pylist()
    bulker, collateral = dec
    assert (bulker["market"], bulker["function"], bulker["owner"], bulker["receiver"], bulker["caller"],
            bulker["depth"], bulker["trace_address"]) == ("comet_usdc", "withdrawFrom", USER, ROUTER, BULKER, 2,
                                                          "[1,0]")
    assert not bulker["call_failed"] and bulker["tx_failed"] and bulker["base_asset"]
    assert collateral["base_asset"] is False and collateral["call_failed"] and not collateral["tx_failed"]
    assert collateral["owner"] == collateral["receiver"] == USER and collateral["reason"] is None
    manifest = world.store.manifest(world.store.partition(F.R14, month=OCT))["params"]
    assert (manifest["calls"], manifest["through_contracts"], manifest["malformed"]) == (3, 2, 1)
    again = F.build_failed(s, world.store, fake)
    assert fake.runs == [OCT, DEC] and again["months_to_scan"] == 0 and again["built"] == "all months already complete"
    rebuilt = F.build_failed(s, world.store, fake, force=True)
    assert fake.runs == [OCT, DEC] and [b["status"] for b in rebuilt["built"]] == ["built", "built"]


def test_the_revert_data_names_the_error(world):
    s = world.settings
    core = s.markets["aave_core"].pool.lower()
    text = F.ERROR_STRING + encode(["string"], ["32"]).hex()
    custom = "0x" + selector("NotEnoughAvailableUserBalance()").hex()
    panic = F.PANIC + encode(["uint256"], [0x11]).hex()
    unknown = "0x12345678"
    returned = "0x" + encode(["uint256"], [1]).hex()            # what a call that went through returned
    data = _call(["address", "uint256", "address"], [USDC, 1, USER], WITHDRAW)
    fake = FakeTraces({OCT: [row((10, 5), 1, core, data, output=text), row((10, 6), 2, core, data, output=custom),
                             row((10, 7), 3, core, data, output=panic), row((10, 8), 4, core, data, output=unknown),
                             row((10, 9), 5, core, data, output=returned, error=None, status=0)]})
    F.build_failed(s, world.store, fake, revert_data=True, last=NOV)
    a, b, c, d, e = world.store.read(world.store.partition(F.R14, month=OCT)).to_pylist()
    assert (a["reason"], b["reason"], a["revert_data"]) == ("32", "NotEnoughAvailableUserBalance()", text)
    assert (c["reason"], d["reason"], c["revert_data"]) == ("Panic(0x11)", unknown, panic)
    assert e["tx_failed"] and not e["call_failed"] and e["revert_data"] is None and e["reason"] is None
    assert world.store.manifest(world.store.partition(F.R14, month=OCT))["params"]["failed_with_revert_data"] == 4
    assert world.store.manifest(world.store.partition(F.R14, month=OCT))["params"]["revert_data"] is True
    plain = F.build_failed(s, world.store, fake, last=NOV)       # the answer with the revert data serves it too
    assert plain["months_to_scan"] == 0 and fake.runs == [OCT] and plain["built"] == "all months already complete"


def test_a5_reads_the_calls_that_failed_for_want_of_cash(world):
    """failed.cash_failures (A5, 29 October 2026): the market's calls that failed themselves with Panic(0x11), in
    the months R14 has; not another error, not a call that went through, not another market's."""
    base = {f.name: None for f in F.R14_SCHEMA}
    base.update(market="aave_core", block_number=1, block_timestamp=dt.datetime(2023, 10, 5, tzinfo=dt.UTC),
                transaction_hash="0x01", transaction_index=1, trace_address="[]", depth=0, direct=True, sender=USER,
                tx_target=USER, caller=USER, target=USER, function="withdraw", asset=USDC, amount="5",
                withdraw_all=False, owner=USER, receiver=USER, base_asset=True, call_failed=True, tx_failed=True,
                error="Reverted", malformed=False)
    panic = F.PANIC + encode(["uint256"], [0x11]).hex()
    rows = [{**base, "revert_data": panic.upper().replace("0X", "0x")},                     # kept, in any case
            {**base, "revert_data": F.PANIC + encode(["uint256"], [0x12]).hex()},           # another panic
            {**base, "revert_data": "0x" + selector("HealthFactorLowerThanLiquidationThreshold()").hex()},
            {**base, "revert_data": panic, "call_failed": False},                          # went through
            {**base, "revert_data": panic, "market": "sparklend"},                         # another market
            {**base, "revert_data": panic, "amount": None, "withdraw_all": True, "owner": GATEWAY}]
    world.store.write(pa.Table.from_pylist(rows, schema=F.R14_SCHEMA), world.store.partition(F.R14, month=OCT),
                      name="R14_failed_withdrawals")
    t = F.cash_failures(world.store, "aave_core", [OCT, NOV])
    assert t.num_rows == 2 and t.column_names == ["owner", "sender", "block_number", "block_timestamp", "asset",
                                                   "amount", "withdraw_all"]
    assert t.column("owner").to_pylist() == [USER, GATEWAY] and t.column("withdraw_all").to_pylist() == [False, True]
    assert F.cash_failures(world.store, "aave_core", [NOV]) is None and panic == F.PANIC_UNDERFLOW


def test_the_place_in_the_transaction_is_read_in_either_form():
    assert [F._trace(x) for x in ("[]", "[0,2]", '"0,2"', '""', None, "null", "{")] == [[], [0, 2], [0, 2], [], [],
                                                                                         [], None]


def test_a_record_s_fields_are_named_through_it():
    def f(name, kind="STRING", mode="NULLABLE", fields=()):
        return SimpleNamespace(name=name, field_type=kind, mode=mode, fields=list(fields))

    schema = [f("error"), f("action", "RECORD", fields=[f("to_address"), f("input")]),
              f("result", "RECORD", fields=[f("output"), f("inner", "RECORD", fields=[f("x")])]),
              f("logs", "RECORD", "REPEATED", fields=[f("data")])]
    assert [c["name"] for c in leaves(schema)] == ["error", "action.to_address", "action.input", "result.output",
                                                    "result.inner.x", "logs"]


def test_the_query_on_duckdb(world):
    """The real SQL, translated from BigQuery's dialect by sqlglot, keeps the failed calls to the pools with a
    withdrawal's selector, and the calls undone by their transaction, in the month only."""
    duckdb = pytest.importorskip("duckdb")
    sqlglot = pytest.importorskip("sqlglot")
    s = world.settings
    core = s.markets["aave_core"].pool.lower()
    tgts = F.targets(s)
    cols = F.columns(FakeTraces(), "test")
    sql = sqlglot.transpile(F.query_sql("test", cols, revert_data=True), read="bigquery", write="duckdb")[0]
    con = duckdb.connect()
    con.execute("CREATE SCHEMA test")
    con.execute("CREATE TABLE test.traces (block_timestamp TIMESTAMPTZ, transaction_hash VARCHAR, "
                "trace_address BIGINT[], trace_type VARCHAR, "
                "action STRUCT(from_address VARCHAR, to_address VARCHAR, input VARCHAR, call_type VARCHAR), "
                "result STRUCT(output VARCHAR), error VARCHAR)")
    con.execute("CREATE TABLE test.transactions (block_timestamp TIMESTAMPTZ, block_number BIGINT, "
                "transaction_hash VARCHAR, transaction_index BIGINT, from_address VARCHAR, to_address VARCHAR)")
    con.execute("CREATE TABLE test.receipts (block_timestamp TIMESTAMPTZ, transaction_hash VARCHAR, status VARCHAR)")
    data = _call(["address", "uint256", "address"], [USDC, 9, USER], WITHDRAW)
    cases = [  # (tx, day of month, target, input, error, transaction status): kept?
        (1, (10, 3), core, data, "Reverted", 1, True),       # the call failed
        (2, (10, 4), core, data, None, 0, True),             # its transaction failed
        (3, (10, 5), core, data, None, 1, False),            # it went through
        (4, (10, 6), core, "0x617ba037" + data[10:], "Reverted", 0, False),   # a supply, not a withdrawal
        (5, (10, 7), ROUTER, data, "Reverted", 0, False),    # not a pool
        (6, (11, 1), core, data, "Reverted", 0, False),      # another month
        (7, (10, 8), core, data.upper().replace("0X", "0x"), "Reverted", 0, True),   # upper-case hex
    ]
    for tx, (m, d), target, inp, error, status, _ in cases:
        ts, h = dt.datetime(2023, m, d, 5, tzinfo=dt.UTC), f"0x{tx:064x}"
        con.execute("INSERT INTO test.traces VALUES (?, ?, ?, 'call', {'from_address': ?, 'to_address': ?, "
                    "'input': ?, 'call_type': 'call'}, {'output': ?}, ?)",
                    [ts, h, [0, 1], GATEWAY, target, inp, "0xdead", error])
        con.execute("INSERT INTO test.transactions VALUES (?, ?, ?, ?, ?, ?)", [ts, 100 + tx, h, 2, USER, GATEWAY])
        con.execute("INSERT INTO test.receipts VALUES (?, ?, ?)", [ts, h, str(status)])     # status as text
    got = con.execute(sql, F.params(s, OCT, tgts)).fetchall()
    names = [d[0] for d in con.description]
    assert names == [f.name for f in F.ANSWER_SCHEMA]
    kept = [dict(zip(names, r, strict=True)) for r in got]
    assert [int(r["transaction_hash"], 16) for r in kept] == [tx for tx, *_, keep in cases if keep]
    first = kept[0]
    assert (first["trace_address"], first["caller"], first["target"], first["sender"], first["tx_target"],
            first["status"], first["output"], first["block_number"], first["transaction_index"]) == (
        "[0,1]", GATEWAY, core, USER, GATEWAY, 1, "0xdead", 101, 2)


# ---------------------------------------------------------------------------- the checks (qa_failed.py)

@pytest.fixture()
def a5world(s, store):
    """D6_pools and D6_state with the hours' spare cash (Aave Core's USDC above 95% in October, Compound v3's USDC
    in December), and the registry's decimals."""
    pools = [("aave_core", USDC, "USDC", "lending"), ("comet_usdc", USDC, "USDC", "lending")]
    store.write(pa.Table.from_pylist([dict(zip(("market", "reserve", "symbol", "class"), p, strict=True))
                                      for p in pools]), store.file(*F.POOLS_FILE), name="D6_pools")
    schema = pa.schema([("reserve", pa.string()), ("hour_utc", pa.timestamp("s", tz="UTC")),
                        ("utilisation", pa.float64()), ("spare_cash", pa.float64())])
    for month, market, day, peak in ((OCT, "aave_core", 5, 0.97), (DEC, "comet_usdc", 1, 0.96)):
        y, m = int(month[:4]), int(month[5:])
        rows = [{"reserve": USDC, "hour_utc": dt.datetime(y, m, d, 12, tzinfo=dt.UTC), "utilisation": 0.5,
                 "spare_cash": 1_000.0} for d in range(1, 20)]
        rows[day - 1]["utilisation"] = peak
        store.write(pa.Table.from_pylist(rows, schema=schema), store.partition(F.D6_STATE, market=market,
                                                                               month=month), name="D6_state")
    store.write(pa.Table.from_pylist([{"market": "aave_core", "reserve": USDC, "decimals": 6}]),
                store.file("registry", "reserves.parquet"), name="registry_reserves")
    store.write(pa.Table.from_pylist([{"market": "comet_usdc", "base_token": USDC, "base_decimals": 6}]),
                store.file("registry", "comet_markets.parquet"), name="registry_comet_markets")
    return SimpleNamespace(settings=s, store=store)


def _a5_answers(s, panic_amounts, own=("32", 200)):
    """Aave Core's calls in October: Panic(0x11) at each amount (USDC), one refusal for the owner's balance, one call
    that went through in a failed transaction; Compound v3's in December: one that failed with no revert data."""
    core, comet = s.markets["aave_core"].pool.lower(), s.comets["comet_usdc"].comet.lower()
    panic = F.PANIC + encode(["uint256"], [0x11]).hex()
    rows = [row((10, 2 + i), 1 + i, core, _call(["address", "uint256", "address"], [USDC, a * 10**6, USER], WITHDRAW),
                output=panic) for i, a in enumerate(panic_amounts)]
    code, amount = own
    rows.append(row((10, 15), 50, core, _call(["address", "uint256", "address"], [USDC, amount * 10**6, USER],
                                              WITHDRAW), output=F.ERROR_STRING + encode(["string"], [code]).hex()))
    rows.append(row((10, 16), 51, core, _call(["address", "uint256", "address"], [USDC, 5, USER], WITHDRAW),
                    error=None, status=0, output="0x" + encode(["uint256"], [5]).hex()))
    return {OCT: rows, DEC: [row((12, 3), 60, comet, _call(["address", "uint256"], [USDC, 7], COMET_WITHDRAW),
                                 output="0x")]}


def test_the_checks_pass_on_r14_as_built_and_read_a5_s_cause(a5world):
    """qa_failed: the design's months, current, one query with the revert data, the rows well formed; A5's reading
    (two of three Panic(0x11) calls above the hour's spare cash of 1,000, the balance refusal below it)."""
    from ch1runs.qa_failed import qa_failed, sql_hashes

    s, store = a5world.settings, a5world.store
    F.build_failed(s, store, FakeTraces(_a5_answers(s, [5_000, 2_000, 500])), revert_data=True)
    assert qa_failed(s, store)
    out = json.loads((s.reports_dir / "qa" / "chunk11_failed.json").read_text())
    assert out["pass"] and all(c["pass"] for c in out["checks"]) and len(out["checks"]) == 8
    a5 = next(c for c in out["checks"] if c["check"].startswith("A5's reading"))
    assert a5["detail"].startswith("Panic(0x11): 67% of 3 above") and "balance 0% of 1" in a5["detail"]
    months = {r["month"]: r for r in out["tables"]["R14 month by month"]}
    assert set(months) == {OCT, DEC} and months[OCT]["calls"] == 5 and months[OCT]["failed themselves"] == 4
    assert months[OCT]["only the transaction failed"] == 1 and months[OCT]["pools above 95%"] == "aave_core USDC"
    causes = {(r["protocol"], r["cause"]): r for r in out["tables"][
        "the calls that failed themselves, by protocol and cause (all months)"]}
    assert causes[("Aave family", "Panic(0x11)")]["above the spare cash"] == "67%"
    assert causes[("Aave family", "balance")]["matched to D6_state"] == 1
    assert causes[("Compound v3", "no revert data")]["calls"] == 1
    key = store.manifest(store.partition(F.SOURCE, month=OCT))["params"]["query_key"]
    assert key["sql_sha256"] in sql_hashes(key["dataset"], True) and key["sql_sha256"] not in sql_hashes(
        key["dataset"], False)


def test_the_checks_fail_on_a_month_missing_stale_or_without_the_revert_data_and_on_a5_s_reading(a5world):
    from ch1runs.qa_failed import qa_failed

    s, store = a5world.settings, a5world.store
    F.build_failed(s, store, FakeTraces(_a5_answers(s, [500, 600, 5_000], own=("35", 4_000))), revert_data=True)
    oct_r14, dec_r14 = store.partition(F.R14, month=OCT), store.partition(F.R14, month=DEC)
    m = json.loads(store.manifest_path(oct_r14).read_text())
    m["params"]["rules"] = F.RULES - 1                                        # built under older rules
    store.manifest_path(oct_r14).write_text(json.dumps(m))
    src = store.partition(F.SOURCE, month=OCT)
    m = json.loads(store.manifest_path(src).read_text())
    m["params"]["query_key"]["revert_data"] = False                           # answered without the revert data
    store.manifest_path(src).write_text(json.dumps(m))
    dec_r14.unlink()                                                          # December's R14 gone
    assert not qa_failed(s, store)
    out = {c["check"].split(":")[0][:40]: c for c in json.loads(
        (s.reports_dir / "qa" / "chunk11_failed.json").read_text())["checks"]}
    failing = {k for k, c in out.items() if not c["pass"]}
    assert any(k.startswith("R14's months are the design's") for k in failing)
    assert any(k.startswith("every month of R14 is built from its st") for k in failing)
    assert any(k.startswith("every answer has the revert data") for k in failing)
    assert any(k.startswith("every answer is the code's query") for k in failing)       # its SQL had the output
    assert any(k.startswith("A5's reading") for k in failing)
    a5 = next(c for k, c in out.items() if k.startswith("A5's reading"))
    assert "Panic(0x11): 33% of 3 above" in a5["detail"] and "health factor 100% of 1" in a5["detail"]
