# Data folder

Created by the pipeline; nothing here is edited by hand. Git ignores everything except this note.
Set `CH1RUNS_DATA_DIR` in `.env` to keep the data elsewhere (recommended: outside synced folders).

    source/logs/market=<m>/month=<YYYY-MM>/part-0.parquet          raw eth_getLogs results (chunk 2)
    source/registry_logs/market=<m>/part-0.parquet                 provider and configurator logs since deployment
    source/comet_logs/market=<m>/month=<YYYY-MM>/part-0.parquet    Compound v3 raw logs (chunk 4)
    source/sky_logs/contract=<pot|susds>/part-0.parquet            savings-rate logs (chunk 4)
    registry/market_addresses.parquet, registry/reserves.parquet   who is who in each Aave-family market
    registry/comet_markets.parquet, registry/comet_assets.parquet  Compound v3 markets and collateral
    raw/R01_hour_blocks/month=<YYYY-MM>/part-0.parquet             hour index
    raw/R02_lending_pool_logs/market=<m>/month=<YYYY-MM>/...       pool events
    raw/R03_lending_token_logs/...                                 aToken and debt-token events
    raw/R04_lending_config_logs/...                                configuration, rate and upgrade events
    raw/R05_lending_hourly_state/...                               hourly contract state
    raw/R06_comet_logs/..., raw/R06_comet_config_logs/...          Compound v3 events and configuration changes
    raw/R07_comet_hourly_state/month=<YYYY-MM>/...                 Compound v3 hourly state, all markets
    raw/R07_comet_collateral_hourly/month=<YYYY-MM>/...            Compound v3 collateral, hourly
    raw/R08_sky_rate_changes/part-0.parquet                        Dai and USDS savings-rate changes
    raw/R09_sky_hourly/, raw/R09_d3m_hourly/,
    raw/R09_liquidity_layer_balances/  (month=<YYYY-MM>/...)       Sky's rates, vaults and holders' balances, hourly
    registry/price_assets.parquet, registry/price_pools.parquet,
    registry/pendle_markets.parquet,
    registry/chainlink_aggregators.parquet                         what R11 reads (chunk 5)
    registry/balancer_pools.parquet,
    registry/uniswap_v4_pools.parquet,
    registry/uniswap_v4_liquidity.parquet                          Balancer and Uniswap v4 pools, v4 liquidity changes
    source/uniswap_v4_logs/kind=<k>/month=<YYYY-MM>/...            the v4 PoolManager's raw logs, kept a month at a time
    raw/R10_cex_prices/venue=<v>/symbol=<s>/month=<YYYY-MM>/...    Binance and Coinbase minute prices
    raw/R11_onchain_prices/month=<YYYY-MM>/...                     DEX prices, exchange rates and PT prices, hourly
    raw/R11_balancer_prices/, raw/R11_uniswap_v4_prices/
                                       (month=<YYYY-MM>/...)       Balancer and Uniswap v4 prices, hourly
    raw/R11_chainlink_answers/feed=<f>/month=<YYYY-MM>/...         every answer of the core Chainlink feeds
    source/bigquery_tx_meta/month=<YYYY-MM>/...                    BigQuery's answers, as returned (chunk 6)
    raw/R13_tx_meta/month=<YYYY-MM>/...                            transaction metadata (chunk 6)

Every `*.parquet` has a `*.parquet.json` manifest (rows, SHA-256, code version, parameters, inputs).
`ch1runs checksums` writes `CHECKSUMS.sha256` for a deposit. Column definitions: ../docs/data_dictionary.md.
