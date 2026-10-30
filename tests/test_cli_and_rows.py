import dataclasses
import datetime as dt
import json

import numpy as np
import pytest

from ch1runs.cli import _require_index_from, build_parser, main
from ch1runs.decode import R02_SCHEMA, _config_rows, _Rows
from ch1runs.timeindex import HourIndex

from conftest import REPO


def test_comet_commands_need_the_extended_hour_index(settings):
    index = HourIndex(np.array([1_672_531_200, 1_672_534_800]), np.array([16_308_190, 16_308_489]))  # 1 Jan 2023
    with pytest.raises(SystemExit, match="ch1runs hours"):
        _require_index_from(index, settings.comet_history_start, "extraction.comet_history_start")
    _require_index_from(index, dt.date(2023, 1, 1), "history_start")
    assert settings.index_start == dt.date(2022, 8, 1)
    assert dataclasses.replace(settings, comets={}).index_start == settings.history_start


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
    assert set(out["compound_v3"]) == {"comet_usdc", "comet_weth", "comet_usdt", "comet_wsteth", "comet_usds"}
    assert out["history_start"] == "2023-01-01" and out["index_start"] == "2022-08-01"
    assert out["comet_state_start"] == "2022-08-01"
    assert out["sky_vaults"] == ["DIRECT-SPARK-DAI", "DIRECT-SPK-AAVE-LIDO-USDS", "ALLOCATOR-SPARK-A"]
    assert out["prices"]["start"] == "2023-09-01" and out["prices"]["assets"] == 63
    assert out["prices"]["episodes"] == 14
    assert out["bigquery"]["dataset"] == "bigquery-public-data.goog_blockchain_ethereum_mainnet_us"


def test_parser_lists_every_command():
    choices = build_parser()._subparsers._group_actions[0].choices
    assert set(choices) == {"info", "smoke", "hours", "registry", "logs", "decode", "state", "comet-registry",
                            "comet-logs", "comet-decode", "comet-state", "sky-rates", "sky-state", "cex-prices",
                            "price-sources", "onchain-prices", "balancer-sources", "balancer-prices",
                            "uniswap-v4-sources", "uniswap-v4-prices", "chainlink-logs", "bq-probe", "tx-meta",
                            "morpho-borrows", "stablecoin-supply", "governance", "labels", "transfers", "ledger",
                            "ledger-audit", "positions", "returns", "exposure", "panel", "shocks", "bot-links",
                            "exchange-wallets", "destination-probes", "destinations", "qa", "blind",
                            "failed-withdrawals", "report", "checksums", "g2", "g2s", "exit-histories", "g2h3", "vault-flows"}


def test_a_used_up_allowance_ends_the_command_cleanly(settings, monkeypatch, caplog):
    from ch1runs import cli
    from ch1runs.rpc import AllowanceExhausted

    def out_of_credits(settings, args):
        raise AllowanceExhausted("HTTP 402: You have reached your daily credit limit.", code=402)

    monkeypatch.setattr(cli, "cmd_info", out_of_credits)
    assert main(["--config-dir", str(REPO / "config"), "info", "--offline"]) == 75
    assert "allowance is used up" in caplog.text and "carries on from there" in caplog.text
