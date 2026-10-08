# Data folder

Created by the pipeline; nothing here is edited by hand. Git ignores everything except this note.
Set `CH1RUNS_DATA_DIR` in `.env` to keep the data elsewhere (recommended: outside synced folders).

    source/logs/market=<m>/month=<YYYY-MM>/part-0.parquet          raw eth_getLogs results
    source/registry_logs/market=<m>/part-0.parquet                 provider and configurator logs since deployment
    registry/market_addresses.parquet, registry/reserves.parquet   who is who in each market
    raw/R01_hour_blocks/month=<YYYY-MM>/part-0.parquet             hour index
    raw/R02_lending_pool_logs/market=<m>/month=<YYYY-MM>/...       pool events
    raw/R03_lending_token_logs/...                                 aToken and debt-token events
    raw/R04_lending_config_logs/...                                configuration, rate and upgrade events
    raw/R05_lending_hourly_state/...                               hourly contract state

Every `*.parquet` has a `*.parquet.json` manifest (rows, SHA-256, code version, parameters, inputs).
`ch1runs checksums` writes `CHECKSUMS.sha256` for a deposit. Column definitions: ../docs/data_dictionary.md.
