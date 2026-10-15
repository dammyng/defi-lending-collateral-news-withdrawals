# Liquidity buffers and run incentives in decentralised lending: data pipeline (Chapter 1)

This repository rebuilds, from public Ethereum data, every input to Chapter 1 of the thesis, following
*Experimental design v2* (5 October 2026). Nothing is taken from third-party databases: each table is
read from the chain, stored as Parquet with a manifest, and checked before the next step uses it.

**Status, version 0.3.2 (15 October 2026).** Chunks 1 to 5 of 12 are written and pass 96 offline tests
(a simulated chain, Aave and Compound v3 markets, Sky contracts, DEX pools and exchange files; no
network). Chunks 1 to 4 have been run against Ethereum up to September 2026 (from January 2023; chunk 4
from August 2022) and pass their checks; chunk 5 (prices) has been run, and 0.3.2 adds Balancer's pools
and settles its checks.
Chunks 6 to 12 are planned in [docs/pipeline.md](docs/pipeline.md).

| Chunk | Builds | Design tables | Status |
| --- | --- | --- | --- |
| 1 | Foundations; hour index R01 | R1 | Run, checks pass |
| 2 | Market registry; event logs R02 to R04 (Aave Core, Aave Prime, SparkLend) | R2 to R4 | Run, checks pass |
| 3 | Hourly contract state R05 (same markets) | R5 | Run, checks pass |
| 4 | Compound v3 events R06 and hourly state R07; Sky savings-rate changes R08; Sky vaults and balances R09 | R6 to R9 | Run, checks pass |
| 5 | Exchange prices R10 (Binance, Coinbase); on-chain prices R11 (Uniswap v3, Curve and Balancer pools, exchange rates, Pendle PTs, Chainlink) | R10, R11 | Run; Balancer added in 0.3.2, to be run |
| 6 to 12 | Transactions and labels, ledger, panels, checks, analysis | R12 to R19, D1 to D9 | Planned |

## Contents

1. [Quick start](#quick-start)
2. [Repository layout](#repository-layout)
3. [Data availability and provenance](#data-availability-and-provenance)
4. [Computational requirements](#computational-requirements)
5. [Running the chunks](#running-the-chunks)
6. [Outputs](#outputs)
7. [Quality checks](#quality-checks)
8. [Reproducibility and blinding](#reproducibility-and-blinding)
9. [Publishing on OSF](#publishing-on-osf)
10. [Citation, licence and contact](#citation-licence-and-contact)

## Quick start

On macOS or Linux, from this folder:

```bash
make setup        # Python 3.11 virtual environment in .venv with the pinned packages
make test         # 96 offline tests, a few seconds, no network
cp .env.example .env
#   then edit .env: ETH_RPC_URL (an archive endpoint) and CH1RUNS_DATA_DIR (outside iCloud)
make smoke        # fifteen probes: are the endpoint and the exchanges good enough for chunks 1 to 5?
make trial        # chunks 1 to 3 for 1-7 March 2024, written to ~/ch1-trial
make chunk1       # the real run, one chunk at a time
make chunk2
make chunk3
make chunk4
make chunk5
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
├── Makefile                setup, test, smoke, trial, chunk1-5, qa, checksums
├── .env.example            template for the endpoint and paths (.env itself is never committed)
├── config/
│   ├── study.yaml          windows, extraction dates, grid, RPC limits
│   ├── markets.yaml        market and Sky addresses, with sources and the dates checked
│   ├── prices.yaml         assets to price, exchange pairs, reference tokens, DEX and oracle addresses
│   └── episodes.yaml       named stress episodes, left out of the price agreement checks
├── src/ch1runs/            the package (one module per step; see docs/pipeline.md)
├── tests/                  offline tests: fake chain, fake RPC, simulated markets (tests/worlds.py)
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

**Source.** All data but the exchange prices come from Ethereum mainnet (chain id 1), read through the
JSON-RPC interface of an archive node: event logs (`eth_getLogs`), block headers (`eth_getBlockByNumber`)
and contract state at past blocks (`eth_call`, bundled through Multicall3 at
`0xcA11bde05977b3631167028862bE2a173976CA11`). These are public records. Anyone can rebuild every table
with this code and any archive endpoint (an own node or a hosted provider); no account, licence or
payment is needed beyond access to an endpoint.

**Exchange prices (R10)** come from Binance's public data
([data.binance.vision](https://github.com/binance/binance-public-data): monthly 1-minute files, each
checked against the SHA-256 published beside it) and Coinbase's public candles
([Exchange API](https://docs.cdp.coinbase.com/exchange/reference/exchangerestapi_getproductcandles)), both
without an account. The pairs, products, reference tokens, Uniswap v3 factory, Curve MetaRegistry, Aave
oracle and Chainlink feeds are pinned in `config/prices.yaml` with their sources, checked on 11 October
2026; each Chainlink proxy's description is checked on-chain, and pools, rate getters and Pendle markets
are discovered on-chain.

**Contract addresses** come from Aave's address book
([bgd-labs/aave-address-book](https://github.com/bgd-labs/aave-address-book)) and Spark's registry
([sparkdotfi/spark-address-registry](https://github.com/sparkdotfi/spark-address-registry)), checked on
7 October 2026; Compound's deployment files
([compound-finance/comet](https://github.com/compound-finance/comet), `deployments/mainnet/*/roots.json`)
and Sky's chainlog as published in
[sky-ecosystem/spells-mainnet](https://github.com/sky-ecosystem/spells-mainnet), checked on 10 October
2026. All are pinned in `config/markets.yaml` and checked on-chain: the registry stops if an Aave-family
pool or configurator disagrees with its provider, the Compound v3 registry stops if a market reports
another base token, and `sky-state` stops if a configured vault reports another vault type. Everything
else (reserves, tokens, rate strategies, oracles, collateral, deployment blocks) is discovered on-chain.

**Event and function signatures** are copied from the protocols' published interfaces
(aave-v3-core, aave-v3-origin, gho-core, comet, sky-ecosystem's sUSDS and dss), with sources listed in
`src/ch1runs/events_aave.py`, `src/ch1runs/events_comet.py` and `src/ch1runs/sky.py`. Logs that match no
known signature are kept and counted, never dropped.

**Which endpoint was used** is recorded in the manifest of every file read from it (R01, the raw and
registry logs, the registries, R05, R07 to R09, R11 and its Balancer table), as scheme and host only; keys are never written to
disk outside `.env`. R10's manifests record the file or request downloaded.

**Data deposit.** Extracted data are not in this repository: they are large and the code rebuilds them.
At gate G1 (data freeze v2.0) the frozen tables, their manifests, `CHECKSUMS.sha256` and the QA reports
are deposited (see [Publishing on OSF](#publishing-on-osf)). Whether the exchanges' terms allow R10 itself
to be redistributed is to check before then (docs/decisions.md, Open questions); the code rebuilds it.

## Computational requirements

**Software.** Python 3.11 or later (tested with 3.11.15) and the packages pinned in
`requirements.lock.txt`; GNU make is optional. macOS or Linux; on Windows use WSL.

**Endpoint.** An archive Ethereum endpoint that supports `eth_getLogs` with topic filters; `eth_call` and
`eth_getCode` at past blocks; `eth_getBlockByNumber` with the `finalized` tag; and JSON-RPC batches. From
chunk 4 it must also keep blocks and receipts from before the Merge (August and September 2022), which
some providers dropped in 2025 (history expiry, EIP-4444). An own node (Erigon, Reth or Geth in archive
mode) is fastest; hosted providers with archive access also work. `make smoke` tests each of these and
prints PASS or FAIL.

**Volume.** Estimates for the full extraction. The manifests record the real counts.

| Chunk | Calls | Kind |
| --- | --- | --- |
| 1 | about 190,000 | block headers: about five per hourly boundary, 36,500 boundaries from August 2022 (chunk 4 adds the 3,650 of 2022 to an existing index: about 20,000) |
| 2 | about 10,000 to 40,000 | `eth_getLogs`, depending on the provider's range and result caps; plus about 1,000 registry calls |
| 3 | about 250,000 to 300,000 | `eth_call`, each a Multicall3 bundle of up to 150 contract reads |
| 4 | about 120,000 | about 5,000 to 10,000 `eth_getLogs` (Compound v3 and the savings rates) and 1,000 registry calls; about 80,000 `eth_call` for R07 (three bundles an hour for all five markets) and 26,000 for R09 (one an hour) |
| 5 | about 250,000 to 400,000 | `eth_call` for R11: about 5 to 10 bundles of 60 reads an hour over 27,000 hours, depending on how many pools are kept (`price-sources` prints the count), and 1 to 5 more an hour for Balancer's pools (`balancer-sources` prints how many it kept); a few thousand `eth_getCode` and `eth_getLogs` to date sources, find Balancer's pools (about 700 requests over the two Vaults' histories) and fetch Chainlink answers. Plus about 850 Binance files (about 2 GB) and about 20,000 Coinbase requests (some 1.5 hours at 4 a second), which do not use the endpoint |

`RPC_MAX_RPS` (in `.env`) caps the rate in calls per second, counting each call inside a batch, because
providers meter them one by one. At the default of 10, chunks 1 to 3 need roughly 12 to 16 hours of
unattended running and chunk 4 about 4 hours; an own node at 100 or more calls per second needs a
fraction of that. Check the total against your provider's monthly allowance before starting.

**Disk and memory.** Plan for 20 GB of free disk for chunks 1 to 4 (an estimate: raw logs dominate;
chunk 4 adds about 1 GB) and about 2 GB more for chunk 5. Keep `CH1RUNS_DATA_DIR` outside folders synced by iCloud, OneDrive or Dropbox.
8 GB of memory is enough: the largest object is one month of one market's logs.

**Interruptions.** Every command can be stopped and restarted. Each output file is written atomically
with its manifest, and months whose manifest matches the request are skipped.

## Running the chunks

**1. Commit the code first.** Manifests record the git commit and whether the working tree had
uncommitted changes, so commit each version before running it:

```bash
git add -A && git commit -m "ch1runs 0.3.2"
```

**2. Configure.** Copy `.env.example` to `.env`, set `ETH_RPC_URL`, and set `CH1RUNS_DATA_DIR` to a
folder outside synced storage (for example `~/ch1-data`). Check with `ch1runs info --offline`, which
prints the windows, markets and paths without contacting the endpoint.

**3. Probe the endpoint.** `make smoke` runs fifteen checks: chain id; the `finalized` block tag;
JSON-RPC batches; `eth_getCode` and `eth_call` at block 17,000,000 (archive state); `eth_getLogs` over 100
blocks, with decoding; Multicall3 at a past block; `eth_getLogs` with a topic filter; a block header and
logs at block 15,400,000, before the Merge; and, for chunk 5, Binance's files (a checksum, and a 404 for a
month without a file), Coinbase's candles (all 60 minutes of an hour), the Uniswap v3 factory, the Curve
MetaRegistry, a Chainlink feed and Balancer's contracts. Do not continue until it prints `Ready`.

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
make chunk4   # ch1runs hours; qa hours; comet-registry; comet-logs; comet-decode; comet-state;
              # sky-rates; sky-state; qa comet; qa sky
make chunk5   # ch1runs cex-prices; price-sources; onchain-prices; balancer-sources; balancer-prices;
              # chainlink-logs; qa prices
```

Chunk 5 needs the hour index and the registries of chunks 2 and 4 (they name the assets to price), and its
checks compare market prices with R05 and R07. `cex-prices` uses no endpoint and can run first, on its
own; `price-sources` prints how many pools it kept, which sets the cost of `onchain-prices`, and
`balancer-sources` (which needs `price-sources` first) does the same for `balancer-prices`. Both searches
have a `--dry-run` that reports how the pools kept would change, and what that costs, without writing
anything. A month whose only change is its pools is updated in place: rows of pools no longer kept are
removed and only the pools added are read.

Chunk 4 needs the hour index from 1 August 2022 (`extraction.comet_history_start`): `make chunk4` runs
`ch1runs hours` first, which adds the five months of 2022 to an existing index and skips the rest; the
Compound v3 commands stop with a message if the index starts later. `sky-state` also reads chunk 2's R03,
to find the reserves in which Sky's vaults and the Spark Liquidity Layer hold aTokens.

Useful options (all commands accept `--help`):

```bash
ch1runs logs --market aave_core --start-month 2024-04 --end-month 2024-06   # part of the work
ch1runs decode --force --start-month 2024-05 --end-month 2024-05            # rebuild one month
ch1runs comet-logs --market comet_usdc --start-month 2022-08                # one Compound v3 market
ch1runs -v state                                                            # more detail in the log
```

**After changing `extraction.end`** (for the prospective run in week 26), run `ch1runs hours`, then
`ch1runs registry` and `ch1runs comet-registry`, then the other steps: the registries must cover the
longer window, and the later steps stop with a message if they do not. Months already extracted are kept.
For chunk 5, run `ch1runs price-sources` and `balancer-sources`, then `onchain-prices`, `balancer-prices`
and `chainlink-logs` with `--start-month` set to the first new month, or over every month to bring the
months built already to the new pools in place (docs/pipeline.md, chunk 5).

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
| Compound v3 registry | `registry/comet_markets.parquet`, `registry/comet_assets.parquet` | market; collateral asset | 4 |
| Compound v3 raw logs | `source/comet_logs/market=…/month=…/` | log, as returned | 4 |
| R06 Compound v3 events | `raw/R06_comet_logs/market=…/month=…/` | market event | 4 |
| R06 Compound v3 configuration | `raw/R06_comet_config_logs/market=…/month=…/` | changed parameter | 4 |
| R07 Compound v3 hourly state | `raw/R07_comet_hourly_state/month=…/` | market × hour start | 4 |
| R07 Compound v3 collateral | `raw/R07_comet_collateral_hourly/month=…/` | market × collateral × hour start | 4 |
| R08 savings-rate changes | `raw/R08_sky_rate_changes/` (raw logs in `source/sky_logs/`) | rate change | 4 |
| R09 savings rates | `raw/R09_sky_hourly/month=…/` | hour start | 4 |
| R09 Sky vaults | `raw/R09_d3m_hourly/month=…/` | vault type × hour start | 4 |
| R09 holders' balances | `raw/R09_liquidity_layer_balances/month=…/` | holder × aToken × hour start | 4 |
| R10 exchange prices | `raw/R10_cex_prices/venue=…/symbol=…/month=…/` | pair × minute | 5 |
| Price sources | `registry/price_assets.parquet`, `price_pools.parquet`, `pendle_markets.parquet`, `chainlink_aggregators.parquet` | asset; pool candidate; PT; feed phase | 5 |
| R11 on-chain prices | `raw/R11_onchain_prices/month=…/` | source × hour start | 5 |
| R11 Balancer prices | `raw/R11_balancer_prices/month=…/` | pool candidate × hour start | 5 |
| R11 Chainlink answers | `raw/R11_chainlink_answers/feed=…/month=…/` | answer | 5 |

Example query with DuckDB (`pip install duckdb`; replace `data/` with your `CH1RUNS_DATA_DIR`):

```sql
SELECT market, count(*) AS supplies
FROM read_parquet('data/raw/R02_lending_pool_logs/*/*/*.parquet', hive_partitioning = true)
WHERE event = 'Supply'
GROUP BY market;
```

## Quality checks

`ch1runs qa hours|logs|state|comet|sky|prices|all` reads the data, never changes it, and writes
`reports/qa/<check>.md` (to read) and `.json` (for scripts). The command exits with status 1 if any check
fails; `qa all` skips the checks of chunks 4 and 5 until they have data.

| Chunk | Checks |
| --- | --- |
| 1 | every boundary present; `ts(B(T)) < T <= ts(B(T)+1)`; blocks never go backwards; blocks per hour plausible (wider bounds before the Merge; hours of network incidents listed) |
| 2 | every market-month has raw logs and is decoded; no decode errors; unknown topics below 0.1% of logs; no market goes 24 hours without a log once it is busy |
| 3 | core reads succeed; utilisation within [0, 1.05]; normalised income at least the stored index; every active reserve priced |
| 4, Compound v3 | as chunk 2 for the logs (the gap rule gating only continuously busy markets); every collateral in the events read hourly; every read succeeds; one row per market and hour; utilisation, reserves and both rates equal what the contract's own formulas give (exactly); indexes never fall; collateral rows only ever added |
| 4, Sky | every rate change confirmed by the contract; every daily move since August 2022 and every hourly move since October 2023 matched by a logged change; vault and balance reads succeed; the D3M hub uses the configured pools; each vault type's debt sits in its configured vault |
| 5 | a price at every hour in the series that turn prices into dollars (venue outages of up to a day excepted), and a dollar price for ETH, WBTC, USDC and USDT at every hour; Binance and Coinbase within 0.5% in 99.9% of hours outside named episodes; every asset with $25m supplied configured, priced in 99% of the hours in which it is material (all but a day at least), within 10% of its other market quotes and within a factor of two of the oracle in all but 0.1% of hours; exchange-traded assets and stablecoins within 1% of the oracle at the median; every month of R11 and of its Balancer table present with at most 5% failed reads, and a Balancer quote from each venue every month; every Chainlink feed answering at least every 25 hours |

These checks gate the next chunk. The reconciliation checks in the design (supply, indexes, spare cash,
coverage against BigQuery, published figures) need later chunks and are listed in
[docs/pipeline.md](docs/pipeline.md).

## Reproducibility and blinding

* **Finalised blocks only.** Nothing beyond the endpoint's `finalized` head is read, so no row can change
  after a chain reorganisation.
* **Exact numbers.** Token amounts, rates and indexes are integers of up to 256 bits; they are stored
  exactly, as decimal strings, never as floats (yearly savings rates in R08 and R09 are float
  conveniences beside the exact values). Prices (R10, R11) are floats, and R11 keeps the integer each
  on-chain price came from.
* **Time.** All times are UTC. A block's hour is its timestamp rounded down to the hour; state "at hour
  T" is the state after the last block before T.
* **Provenance.** Every Parquet file has a manifest (`<file>.json`) with its row count, SHA-256, the
  package version and git commit, the parameters used, and the SHA-256 of every input file. A file
  without a matching manifest is treated as missing and rebuilt.
* **Pinned environment.** `requirements.lock.txt` fixes every runtime package version, and
  `requirements-dev.txt` the test and lint tools.
* **Blinding.** No command in chunks 1 to 5 relates withdrawals to shocks. Confirmatory outcomes stay
  unexamined until the design and code are registered (gate G2); the trial uses the pilot window.

Choices that differ from, or add to, the design document are explained in
[docs/decisions.md](docs/decisions.md) and should be copied into the design's deviations log.

## Publishing on OSF

1. Fill in the placeholders: author names, ORCID and `repository-code` in `CITATION.cff`, the copyright
   holder in `LICENSE`, and the contact below.
2. Create an OSF project with three components: *Design and registration*, *Code* and *Data*.
3. **Code.** Push this repository to GitHub and connect it to the *Code* component, or upload it as a
   zip of a tagged release (`git tag v0.3.2`). Never upload `.env`; `.gitignore` already excludes it,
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
   `source/` can be left out: the code rebuilds them, and the manifests of the decoded tables record
   their SHA-256.

## Citation, licence and contact

* **Citation:** see `CITATION.cff` (GitHub and Zenodo read it automatically).
* **Licence:** the code is released under the MIT licence (`LICENSE`). Suggested for the deposited data
  and documentation: CC BY 4.0 (to be confirmed before the deposit).
* **Contact:** `<name, institution, email>`.
