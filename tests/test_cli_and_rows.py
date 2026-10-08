import json

from ch1runs.cli import build_parser, main
from ch1runs.decode import R02_SCHEMA, _config_rows, _Rows

from conftest import REPO


def test_rows_flush_in_batches(monkeypatch):
    monkeypatch.setattr(_Rows, "FLUSH", 2)
    rows = _Rows(R02_SCHEMA)
    for i in range(5):
        rows.add({"market": "m", "block_number": i, "hour_utc": 1_700_000_000, "transaction_hash": "0x",
                  "log_index": i, "contract": "0x", "event": "Supply", "amount": 10**30})
    table = rows.table()
    assert table.num_rows == 5 and len(rows.batches) == 3
    assert table.column("amount").to_pylist() == [str(10**30)] * 5


def test_config_rows_pair_old_and_new():
    rows = _config_rows({"market": "m"}, "configurator", "SupplyCapChanged",
                        {"asset": "0x" + "11" * 20, "oldSupplyCap": 1, "newSupplyCap": 2})
    assert rows == [{"market": "m", "contract_role": "configurator", "args_json": rows[0]["args_json"],
                     "asset": "0x" + "11" * 20, "parameter": "supply_cap", "old_value": 1, "new_value": 2}]
    assert json.loads(rows[0]["args_json"])["newSupplyCap"] == "2"


def test_cli_info_offline(settings, capsys):
    assert main(["--config-dir", str(REPO / "config"), "info", "--offline"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out["markets"]) == {"aave_core", "aave_prime", "sparklend"}
    assert out["history_start"] == "2023-01-01"


def test_parser_lists_every_command():
    choices = build_parser()._subparsers._group_actions[0].choices
    assert set(choices) == {"info", "smoke", "hours", "registry", "logs", "decode", "state", "qa", "checksums"}
