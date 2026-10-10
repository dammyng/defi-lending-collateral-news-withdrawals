# Liquidity buffers and run incentives in decentralised lending: data pipeline (Chapter 1)

This repository rebuilds, from public Ethereum data, every input to Chapter 1 of the thesis, following
*Experimental design v2* (5 October 2026). Nothing is taken from third-party databases: each table is
read from the chain, stored as Parquet with a manifest, and checked before the next step uses it.

**Status, version 0.1.3 (10 October 2026).** Chunks 1 to 3 of 12 are written and pass 34 offline tests
(a simulated chain and a simulated Aave market; no network). They have not yet been run against Ethereum.
Chunks 4 to 12 are planned in [docs/pipeline.md](docs/pipeline.md).

| Chunk | Builds | Design tables | Status |
| --- | --- | --- | --- |
| 1 | Foundations; hour index R01 | R1 | Written, tested offline |
| 2 | Market registry; event logs R02 to R04 (Aave Core, Aave Prime, SparkLend) | R2 to R4 | Written, tested offline |
| 3 | Hourly contract state R05 (same markets) | R5 | Written, tested offline |
| 4 to 12 | Compound v3 and Sky, prices, transactions and labels, ledger, panels, checks, analysis | R6 to R19, D1 to D9 | Planned |

## Contents

1. [Quick start](#quick-start)
2. [Repository layout](#repository-layout)
3. [Data availability and provenance](#data-availability-and-provenance)
4. [Computational requirements](#computational-requirements)
5. [Running chunks 1 to 3](#running-chunks-1-to-3)
6. [Outputs](#outputs)
7. [Quality checks](#quality-checks)
8. [Reproducibility and blinding](#reproducibility-and-blinding)
9. [Publishing on OSF](#publishing-on-osf)
10. [Citation, licence and contact](#citation-licence-and-contact)

## Quick start

On macOS or Linux, from this folder:

```bash
make setup        # Python 3.11 virtual environment in .venv with the pinned packages
make test         # 34 offline tests, a few seconds, no network
cp .env.example .env
#   then edit .env: ETH_RPC_URL (an archive endpoint) and CH1RUNS_DATA_DIR (outside iCloud)
make smoke        # seven probes: is the endpoint good enough for chunks 1 to 3?
make trial        # chunks 1 to 3 for 1-7 March 2024, written to ~/ch1-trial
make chunk1       # the real run, one chunk at a time
make chunk2
make chunk3
```

`make setup` needs `python3.11` on the path (`brew install python@3.11` on a Mac; on Debian or Ubuntu
also the `python3.11-venv` package). With
[uv](https://docs.astral.sh/uv/) instead:

```bash
uv venv --python 3.11 .venv
uv pip install -r requirements.lock.txt
uv pip install --no-deps -e .
uv pip install -r requirements-dev.txt
```

Every `make` target is a thin wrapper around the command-line tool, which can be used directly
(`.venv/bin/ch1runs --help`, or `ch1runs --help` with the environment activated).

## Repository layout

```text
ch1-liquidity-runs/
├── README.md               this file
├── LICENSE                 MIT licence for the code
├── CITATION.cff            how to cite (fill in before depositing)
├── CHANGELOG.md            changes by version
├── pyproject.toml          package metadata; test and lint settings
├── requirements.lock.txt   exact package versions used to test the code
├── requirements-dev.txt    test and lint tools
├── Makefile                setup, test, smoke, trial, chunk1-3, qa, checksums
├── .env.example            template for the endpoint and paths (.env itself is never committed)
├── config/
│   ├── study.yaml          windows, extraction dates, grid, RPC limits
│   └── markets.yaml        market addresses, with sources and the date checked
├── src/ch1runs/            the package (one module per step; see docs/pipeline.md)
├── tests/                  offline tests: fake chain, fake RPC, fake Aave market
├── docs/
│   ├── pipeline.md         the 12 chunks: inputs, outputs, commands, schedule
│   ├── data_dictionary.md  every table and column, with types and units
│   └── decisions.md        choices that differ from, or add to, the design
├── data/                   created by the pipeline (git ignores it; see data/README.md)
└── reports/                QA reports (git ignores it; see reports/README.md)
```

Settings live in `config/`, secrets in `.env`, code in `src/`, outputs in `data/` and `reports/`. No
output is edited by hand, and no code reads from `reports/`.

## Data availability and provenance

**Source.** All data come from Ethereum mainnet (chain id 1), read through the JSON-RPC interface of an
archive node: event logs (`eth_getLogs`), block headers (`eth_getBlockByNumber`) and contract state at
past blocks (`eth_call`, bundled through Multicall3 at `0xcA11bde05977b3631167028862bE2a173976CA11`).
These are public records. Anyone can rebuild every table with this code and any archive endpoint (an
own node or a hosted provider); no account, licence or payment is needed beyond access to an endpoint.

**Contract addresses** come from Aave's address book
([bgd-labs/aave-address-book](https://github.com/bgd-labs/aave-address-book)) and Spark's registry
([sparkdotfi/spark-address-registry](https://github.com/sparkdotfi/spark-address-registry)), checked on
7 October 2026 and pinned in `config/markets.yaml`. `ch1runs registry` reads them back on-chain and stops
if the pool or configurator disagree. Everything else (reserves, tokens, rate strategies, oracles) is
discovered on-chain from each market's `PoolAddressesProvider`.

**Event and function signatures** are copied from the protocols' published interfaces
(aave-v3-core, aave-v3-origin, gho-core), with sources listed in `src/ch1runs/events_aave.py`. Logs that match no known signature are kept and counted, never dropped.

**Which endpoint was used** is recorded in the manifest of every file read from it (R01, the raw and
registry logs, the registry and R05), as scheme and host only; keys are never written to disk outside
`.env`.

**Data deposit.** Extracted data are not in this repository: they are large and the code rebuilds them.
At gate G1 (data freeze v2.0) the frozen tables, their manifests, `CHECKSUMS.sha256` and the QA reports
are deposited (see [Publishing on OSF](#publishing-on-osf)).

## Computational requirements

**Software.** Python 3.11 or later (tested with 3.11.15) and the packages pinned in
`requirements.lock.txt`; GNU make is optional. macOS or Linux; on Windows use WSL.

**Endpoint.** An archive Ethereum endpoint that supports `eth_getLogs`; `eth_call` and `eth_getCode` at
past blocks; `eth_getBlockByNumber` with the `finalized` tag; and JSON-RPC batches. An own node (Erigon,
Reth or Geth in archive mode) is fastest; hosted providers with archive access also work. `make smoke`
tests each of these and prints PASS or FAIL.

**Volume.** Estimates for the full extraction (January 2023 to September 2026, three markets). The first
run records the real counts in the manifests.

| Chunk | Calls | Kind |
| --- | --- | --- |
| 1 | about 170,000 | block headers: about five per hourly boundary, 33,000 boundaries |
| 2 | about 10,000 to 40,000 | `eth_getLogs`, depending on the provider's range and result caps; plus about 1,000 registry calls |
| 3 | about 250,000 to 300,000 | `eth_call`, each a Multicall3 bundle of up to 150 contract reads |

`RPC_MAX_RPS` (in `.env`) caps the rate in calls per second, counting each call inside a batch, because
providers meter them one by one. At the default of 10, chunks 1 to 3 need roughly 12 to 16 hours of
unattended running; an own node at 100 or more calls per second needs a fraction of that. Check the total
against your provider's monthly allowance before starting.

**Disk and memory.** Plan for 20 GB of free disk for chunks 1 to 3 (an estimate: raw logs dominate; the
trial run gives a better one). Keep `CH1RUNS_DATA_DIR` outside folders synced by iCloud, OneDrive or
Dropbox. 8 GB of memory is enough: the largest object is one month of one market's logs.

**Interruptions.** Every command can be stopped and restarted. Each output file is written atomically
with its manifest, and months whose manifest matches the request are skipped.

## Running chunks 1 to 3

**1. Commit the code first.** Manifests record the git commit and whether the working tree had
uncommitted changes, so put the folder under version control before any real run:

```bash
git init && git add -A && git commit -m "ch1runs 0.1.3"
```

**2. Configure.** Copy `.env.example` to `.env`, set `ETH_RPC_URL`, and set `CH1RUNS_DATA_DIR` to a
folder outside synced storage (for example `~/ch1-data`). Check with `ch1runs info --offline`, which
prints the windows, markets and paths without contacting the endpoint.

**3. Probe the endpoint.** `make smoke` runs seven checks: chain id; the `finalized` block tag; JSON-RPC
batches; `eth_getCode` and `eth_call` at block 17,000,000 (archive state); `eth_getLogs` over 100 blocks,
with decoding; and Multicall3 at a past block. Do not continue until it prints `Ready`.

**4. Trial.** `make trial` runs chunks 1 to 3 for 1-7 March 2024, inside the pilot window, into
`~/ch1-trial`. It takes a few thousand calls. Read `~/ch1-trial/reports/qa/*.md`. Expected: the
registry warns that reserves were listed before the start of the hour index (true, and harmless for a
trial); markets not yet live that week report `market not deployed yet`; the unknown-topic check may
fail on such a small sample and lists the topics in `reports/qa/decode/`.

**5. Full run.** Each chunk ends with its checks; a failing check stops `make`.

```bash
make chunk1   # ch1runs hours; ch1runs qa hours
make chunk2   # ch1runs registry; ch1runs logs; ch1runs decode; ch1runs qa logs
make chunk3   # ch1runs state; ch1runs qa state
```

Useful options (all commands accept `--help`):

```bash
ch1runs logs --market aave_core --start-month 2024-04 --end-month 2024-06   # part of the work
ch1runs decode --force --start-month 2024-05 --end-month 2024-05            # rebuild one month
ch1runs -v state                                                            # more detail in the log
```

**After changing `extraction.end`** (for the prospective run in week 26), run `ch1runs hours`, then
`ch1runs registry`, then the other steps: the registry must cover the longer window, and `logs` and
`state` stop with a message if it does not. Months already extracted are kept.

## Outputs

All under `CH1RUNS_DATA_DIR` (default `./data`), as Parquet files in Hive-style folders
(`market=…/month=…/part-0.parquet`), each with its manifest beside it. Any Parquet reader opens a single
file. To read a whole table, give DuckDB a glob (below) or, in Python, use this package's
`Store(data_dir).read_all("raw/R02_lending_pool_logs")`, which returns an Arrow table (`.to_pandas()` for
pandas). Pointing Arrow or pandas at a table folder fails, because the manifests sit beside the files.
Column definitions and units: [docs/data_dictionary.md](docs/data_dictionary.md).

| Table | Path | Grain | Chunk |
| --- | --- | --- | --- |
| R01 hour index | `raw/R01_hour_blocks/month=…/` | hourly boundary | 1 |
| Raw logs | `source/logs/market=…/month=…/` | log, as returned | 2 |
| Registry | `registry/market_addresses.parquet`, `registry/reserves.parquet` | address; reserve | 2 |
| R02 pool events | `raw/R02_lending_pool_logs/market=…/month=…/` | pool event | 2 |
| R03 token events | `raw/R03_lending_token_logs/market=…/month=…/` | aToken or debt-token event | 2 |
| R04 configuration events | `raw/R04_lending_config_logs/market=…/month=…/` | changed parameter | 2 |
| R05 hourly state | `raw/R05_lending_hourly_state/market=…/month=…/` | reserve × hour start | 3 |

Example query with DuckDB (`pip install duckdb`; replace `data/` with your `CH1RUNS_DATA_DIR`):

```sql
SELECT market, count(*) AS supplies
FROM read_parquet('data/raw/R02_lending_pool_logs/*/*/*.parquet', hive_partitioning = true)
WHERE event = 'Supply'
GROUP BY market;
```

## Quality checks

`ch1runs qa hours|logs|state|all` reads the data, never changes it, and writes `reports/qa/<check>.md`
(to read) and `.json` (for scripts). The command exits with status 1 if any check fails.

| Chunk | Checks |
| --- | --- |
| 1 | every boundary present; `ts(B(T)) < T <= ts(B(T)+1)`; blocks never go backwards; blocks per hour plausible |
| 2 | every market-month has raw logs and is decoded; no decode errors; unknown topics below 0.1% of logs; no market goes 24 hours without a log once it is busy |
| 3 | core reads succeed; utilisation within [0, 1.05]; normalised income at least the stored index; every active reserve priced |

These checks gate the next chunk. The reconciliation checks in the design (supply, indexes, spare cash,
coverage against BigQuery, published figures) need later chunks and are listed in
[docs/pipeline.md](docs/pipeline.md).

## Reproducibility and blinding

* **Finalised blocks only.** Nothing beyond the endpoint's `finalized` head is read, so no row can change
  after a chain reorganisation.
* **Exact numbers.** Token amounts, rates and indexes are integers of up to 256 bits; they are stored
  exactly, as decimal strings, never as floats.
* **Time.** All times are UTC. A block's hour is its timestamp rounded down to the hour; state "at hour
  T" is the state after the last block before T.
* **Provenance.** Every Parquet file has a manifest (`<file>.json`) with its row count, SHA-256, the
  package version and git commit, the parameters used, and the SHA-256 of every input file. A file
  without a matching manifest is treated as missing and rebuilt.
* **Pinned environment.** `requirements.lock.txt` fixes every runtime package version, and
  `requirements-dev.txt` the test and lint tools.
* **Blinding.** No command in chunks 1 to 3 relates withdrawals to shocks. Confirmatory outcomes stay
  unexamined until the design and code are registered (gate G2); the trial uses the pilot window.

Choices that differ from, or add to, the design document are explained in
[docs/decisions.md](docs/decisions.md) and should be copied into the design's deviations log.

## Publishing on OSF

1. Fill in the placeholders: author names, ORCID and `repository-code` in `CITATION.cff`, the copyright
   holder in `LICENSE`, and the contact below.
2. Create an OSF project with three components: *Design and registration*, *Code* and *Data*.
3. **Code.** Push this repository to GitHub and connect it to the *Code* component, or upload it as a
   zip of a tagged release (`git tag v0.1.3`). Never upload `.env`; `.gitignore` already excludes it,
   along with `data/` and `reports/`.
4. **Registrations.** Gate G0 (week 1): register the design. Gate G2 (week 13): register the tagged code
   version and the pilot-based numbers that the confirmatory run will use. An OSF registration is a
   frozen, time-stamped copy.
5. **Data (gate G1).** Run `ch1runs checksums` (with `--without-source` if the raw logs stay out of the
   deposit), then deposit the frozen tables with their manifests,
   `CHECKSUMS.sha256` and `reports/qa/`. OSF Storage caps private projects at 5 GB and public projects
   at 50 GB, with files of at most 5 GB ([OSF Support](https://help.osf.io/article/555-add-ons-storage-api-integration-faq-s),
   checked 7 October 2026). If the frozen data exceed the cap, deposit them in a data repository (the
   university's or a general one) and link the deposit from the *Data* component. Raw logs in
   `source/` can be left out: the code rebuilds them, and the manifests of R02 to R04 record their
   SHA-256.

## Citation, licence and contact

* **Citation:** see `CITATION.cff` (GitHub and Zenodo read it automatically).
* **Licence:** the code is released under the MIT licence (`LICENSE`). Suggested for the deposited data
  and documentation: CC BY 4.0 (to be confirmed before the deposit).
* **Contact:** `<name, institution, email>`.
