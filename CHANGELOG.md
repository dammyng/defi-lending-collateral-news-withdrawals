# Changelog

All notable changes to the pipeline. Changes to the design itself go in the design document's deviations
log; [docs/decisions.md](docs/decisions.md) lists the ones made while writing the code.

## 0.1.2, 9 Oct 2026

- Chunk 2 gap check: counted from each market's first busy month (a log in at least half of its hours)
  rather than a week after its first listing. SparkLend was listed in March 2023 but opened on
  8 May 2023, and its quiet pre-launch weeks failed the old rule although no data were missing.
- RPC client: "missing state" errors (for example "header not found") get three retries before the run
  stops, because a lagging server behind a load balancer reports them for blocks another server has.

## 0.1.1, 8 Oct 2026

- RPC client: an empty (null) answer is retried instead of accepted. Public endpoints that spread
  requests over many servers return null when a request lands on a server that is behind; chunk 1
  stopped with "block … not found" on such answers. No stored data were affected.
- Chunk 2 check: no market may go 24 hours without a log after its first week, which catches gaps
  left by servers that answer an empty list instead of failing.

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
