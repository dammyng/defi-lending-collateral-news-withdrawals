# Changelog

All notable changes to the pipeline. Changes to the design itself go in the design document's deviations
log; [docs/decisions.md](docs/decisions.md) lists the ones made while writing the code.

## 0.1.0, 8 Oct 2026

First version: chunks 1 to 3 of 12, tested offline, not yet run against Ethereum.

- Chunk 1: configuration, RPC client (batches, rate limit counted in calls, retries), Parquet storage with
  manifests, command-line tool, hour index R01 (about five headers per hourly boundary).
- Chunk 2: market and reserve registry discovered on-chain; raw logs with adaptive block ranges; decoded
  R02 (pool events), R03 (aToken and debt-token events, including GHO's) and R04 (configuration, oracle,
  rate and upgrade events) for Aave v3 Core, Aave v3 Prime and SparkLend.
- Chunk 3: hourly contract state R05 through Multicall3, including stable debt, virtual balance, deficit,
  prices and rate curves.
- Quality checks and reports for chunks 1 to 3; `make smoke` and `make trial` for a first run.
- 28 offline tests with a simulated chain (including missed slots and outages) and a simulated Aave
  market; lint settings and pinned versions.
- Documentation: README, pipeline, data dictionary, decisions.
