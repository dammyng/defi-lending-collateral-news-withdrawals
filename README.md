# Liquidity buffers and run incentives in decentralised lending: data pipeline (Chapter 1)

This repository rebuilds, from public Ethereum data, every input to Chapter 1 of the thesis, following
*Experimental design v2* (5 October 2026). Each table is read from the chain, stored as Parquet with a
manifest, and checked before the next step uses it. The one exception, as the design planned, is the
transaction metadata of chunk 6 (R13), which comes from Google's public Ethereum dataset on BigQuery and is
checked there against the logs read from the chain, log by log, and against the endpoint on a sample.

**Reviewers of the Economics Letters submission** can start with [REVIEWERS.md](REVIEWERS.md), which checks the
pre-specification and reproduces the main result from the deposited tables in a few minutes.

**Status, version 0.25.0 (29 October 2026).** Chunks 1 to 10 of 12 are written and run, and chunk 11 has begun;
the code passes 366 offline tests (a simulated chain, Aave, Compound v3 and Morpho Blue markets, Sky contracts, stablecoins,
governance contracts, DEX pools, exchange files and a fake BigQuery; no network; R12's query also runs on
DuckDB when it is installed). Chunks 1 to 7 have been run against Ethereum up to September 2026 (from
January 2023; chunk 4, R13 and the Compound v3 ledger from August 2022) and pass their checks, the hand audit
of the ledger's attribution included: Aave Core's, Aave Prime's and SparkLend's balances add up to the
contracts' totals exactly at every hour, and every Compound v3 market's within 6 x 10^-10. 0.6.9 completed
chunk 6 with the rest of R12, the transfers of withdrawn funds out of the withdrawers' wallets within an hour,
and on from the addresses they reached within a day (to tell an exchange's deposit addresses), from
BigQuery's token transfers: run on 25 October 2026, its sample agreeing with the endpoint in every transfer.
0.7.0 adds chunk 8: Compound v3 debt account by account, the position spells D2 and the wallet status D3, the
pure-supplier status of the design (A4, with a $1 floor). Tried on the Mac's data on 25 October 2026, every
position open at a month's end equals the ledger's, Compound v3 collateral and debt add up to the contracts'
totals at every hour (the debt within 4 x 10^-6), and 64% of the Aave-family suppliers above $1 at the end of
September 2026 were pure suppliers, with 25.8% of the supply; `qa positions` passed on the Mac the same day,
its samples agreeing with the endpoint. The hand checks of the 500 largest suppliers are done (their scripts are
in `tools/hand_checks/`). 0.8.0 adds chunk 9: the asset returns D5 with the episodes, the exposure shares and
near-liquidation debt D4, and the pool × hour panel D6, its shocks (S1, S2) in a table apart from its outcomes.
Tried on the Mac's data on 25 October 2026, every check passes, the design's spare-cash, index and
published-figure checks among them (Aave Core's available liquidity of $9.77bn and $5.75bn on 18 and 19 April
2026 matched within 0.3%); 0.8.1 applies the decisions taken on those results (S2 the design's band, the pool
rules). 0.9.0 begins chunk 10: withdrawals net of same-transaction round trips (flash loans run through the
pools) in every outcome, and the design's 5-minute timing outcome. 0.10.0 adds where withdrawn funds go within
the hour (D6_destinations: another lending venue, an exchange, a swap, held, unidentified or unobserved), with the
exchanges' published wallets, a reading of every contract that received withdrawn funds, and a hand check of
the exchanges' deposit addresses. 0.11.0 to 0.13.0 follow ether paid out for WETH, add the MEV bots' wallets (a
falsification group) and write the data report; the data were frozen as data v2.0 (G1) on 26 October 2026, git
tag `data-v2.0`. 0.14.0 begins chunk 11 with notebooks (`notebooks/`, run in VS Code): one to explore the frozen
data, and one that draws the blinding's secret and builds the blinded analysis panel. 0.15.0 adds a robustness
outcome, the 24-hour outflow without what each wallet puts back into the pool within a day (decided on 26 October
2026), rebuilding D6_outcomes alone: data v2.1. 0.16.0 adds the pilot regression (notebook 03) on the blinded
pilot: equation (1) with its fixed effects taken out by hand, the Driscoll–Kraay errors with fixed-b critical
values, and randomisation inference, S1 shifted by whole days (`ch1runs.analysis.randomisation`). 0.17.0 adds the
design's power simulation (`power`), on the estimator as a module (`estimation`): power at the smallest effect of
interest is 100%, so the widening rule leaves the sample as it is. 0.17.1 closes a flaw in the blinding: a gap
in the data moved with the shocks, and its new place showed the secret number; the number was drawn again.
0.17.2 refuses what the blinding could not move far enough from its own hours. 0.18.0 begins notebook 04, the
registered test of H1 and its decision rule (`ch1runs.analysis.confirmatory`), rehearsed on the blinded pilot; the
confirmatory window waits for G2. 0.19.0 adds the design's falsification tests (`falsification`, with the placebo
of collateral elsewhere, `elsewhere`), reported beside the decision. 0.20.0 adds the checks on the errors
(`inference`) and the robustness set (`robustness`, with the shock variants of `variants`), and makes A6 the
design's rule as written, the wider exclusion a robustness check. 0.21.0 settles three choices before G2: the hours
of cover over days, the two-way check's larger error, and a second pre-shock placebo, with utilisation 25 hours
earlier, beside the first. 0.22.0 makes Aave v3's lending pools with 100 or more suppliers of their own the
primary sample, every lending pool the robustness check, and lets H1-P count through its override alone, its
equivalence reported with the narrowest band it shows. 0.23.0 adds notebook 04's part 4, the secondary horizons and
the replications, and R14's scan of BigQuery's traces for the withdrawals that failed, run on 29 October with the
revert data (0.23.2 decodes their reasons in full). 0.24.0 makes A5's check read R14, with the outflow wanted,
and adds the horizons of 12 and 48 hours to D6_outcomes: data v2.2, frozen on 29 October 2026 (git tag
`data-v2.2`). 0.25.0 writes gate G2's record and its check (`ch1runs g2`), adds R14's checks (`qa failed`) and
stops `report` and `checksums` writing over the files a data tag records; the uncovered-loss covariate stays out
of equation (1) (decided with the author). G2 was passed on 29 October 2026 (git tag `code-g2`): the code and the
pilot-based numbers are registered, and the blinding is lifted. G3 followed that evening: notebook 04, run once on
the confirmatory window, gives a Precise null (β −0.00001, its 95% interval −0.00105 to 0.00104, below the
smallest effect of interest, 0.00173; docs/pipeline.md, G3). 0.26.0 begins chunk 12: the code of the secondary
hypotheses H1-S, H2 and H4 (`ch1runs.secondary`) and notebook 05, rehearsed on the blinded pilot, with the family's
record and its check (`ch1runs g2s`), to be registered by the tag `code-g2s` before their one run on the
confirmatory window; H4's flat-rate events are those below the kink (decided with the author). G2s was passed on 30
October 2026 (git tag `code-g2s`), and notebook 05 run once: H1-S's β_c is significant with the sign against its
prediction (−0.00096, p = 0.007, 0.029 after Holm's adjustment), and H2 and H4 are not (0.48 and 0.43 after it;
docs/pipeline.md, G3s). 0.27.0 adds notebook 06, exploratory, on why H1-S's sign turned: on the primary
sample, the response flattening as spare cash runs out rather than concentration, though with every lending pool
concentration, and one pool, Core DAI, carries it. 0.28.0 builds the wallets' exit histories (D7), H3's
risk-set sample, with their checks (`qa exits`) and a checksum file of their own, to be frozen beside data
v2.2 (git tag `exits-v1`, set the same day). 0.29.0 writes H3's code (`ch1runs.h3`) and notebook 07,
rehearsed on the blinded pilot, with H3's record and its check (`ch1runs g2h3`), to be registered by the tag
`code-g2h3` before its one run, which completes the family's Holm table. H3 was registered the same morning
(git tag `code-g2h3`) and notebook 07 run once: β_w is not significant (p = 0.60, the same after Holm's
adjustment), so H1-S's reversal stays the family's one rejection (docs/pipeline.md, G3s, H3). The rest of
chunk 12 is planned in [docs/pipeline.md](docs/pipeline.md). 0.30.0 adds notebook 08, exploratory, for the paper:
the direct holders and the managed suppliers apart; neither amplifies, and holder type makes no difference. 0.31.0
builds R20, the allocators' own flows and idle cash, and 0.32.0 adds notebook 09, their cash hoarding, its readings
and the paper's go/no-go written before it reads them. 0.33.0 adds notebook 10, H5: contagion through borrowing
when a pool is full, its readings written before it is run; 0.34.0 adds notebook 11, H6: the loss buffers.

| Chunk | Builds | Design tables | Status |
| --- | --- | --- | --- |
| 1 | Foundations; hour index R01 | R1 | Run, checks pass |
| 2 | Market registry; event logs R02 to R04 (Aave Core, Aave Prime, SparkLend) | R2 to R4 | Run, checks pass |
| 3 | Hourly contract state R05 (same markets) | R5 | Run, checks pass |
| 4 | Compound v3 events R06 and hourly state R07; Sky savings-rate changes R08; Sky vaults and balances R09 | R6 to R9 | Run, checks pass; R07 extended back to August 2022 (22 Oct 2026) |
| 5 | Exchange prices R10 (Binance, Coinbase); on-chain prices R11 (Uniswap v3 and v4, Curve and Balancer pools, exchange rates, Pendle PTs, Chainlink) | R10, R11 | Run (17 Oct 2026), checks pass (with 0.5.1's rule on fees, 22 Oct) |
| 6 | Transaction metadata R13 (BigQuery, checked against the logs and the endpoint); Morpho Blue borrows R19 and USDC and USDT issuance (R12); governance actions and incidents R18; wallet labels R15; transfers out of withdrawers' wallets (R12, BigQuery) | R12, R13, R15, R18, R19 | Run, checks pass: R13 (17 Oct 2026), R19 and issuance (23 Oct), R18 and R15 (24 Oct), R12's transfers (25 Oct) |
| 7 | Ledger of balance changes D1 with the attribution rules; supply and debt reconciliation; the hand audit | D1 | Run (0.5.1, 22 Oct 2026), checks pass, hand audit done |
| 8 | Compound v3 debt (beside D1); position spells D2; wallet status D3 with the pure-supplier status; hand checks of the 500 largest suppliers | D2, D3 | Run (0.7.0, 25 Oct 2026), checks pass, endpoint samples included; hand checks done |
| 9 | Asset returns D5 and episodes; exposure shares and near-liquidation debt D4; the pool × hour panel D6 (state, outcomes, shocks, pool list) | D4, D5, D6 | Run (0.8.0, 25 Oct 2026), checks pass; 0.8.1 rebuilds the shocks and the pool list |
| 10 | Where withdrawn funds go (D6_destinations); the 5-minute timing; data report and freeze | D6 | Done: data v2.0 frozen (G1, 26 Oct 2026), git tag `data-v2.0` |
| 11 | Confirmatory analysis: notebooks, the blinding, the pilot and power, equation (1) | R14 | Done (0.14.0 to 0.25.0): exploration, the blinding, the blinded panel, the pilot regression and power, notebook 04 rehearsed on the pilot (parts 1 to 4), R14, data v2.2 frozen (29 Oct 2026), git tag `data-v2.2`, G2 passed (29 Oct 2026), git tag `code-g2`, and G3: notebook 04 run once, a Precise null (29 Oct 2026) |
| 12 | Secondary analyses and the prospective run | R16, R17, D7 to D9 | Begun (0.26.0): H1-S, H2 and H4 registered (git tag `code-g2s`) and run once (notebook 05, 30 Oct 2026): H1-S significant against its prediction, H2 and H4 not significant; D7 built and frozen (0.28.0, git tag `exits-v1`); H3 registered (git tag `code-g2h3`) and run once (notebook 07, 30 Oct 2026): not significant |

## Contents

1. [Quick start](#quick-start)
2. [Repository layout](#repository-layout)
3. [Data availability and provenance](#data-availability-and-provenance)
4. [Computational requirements](#computational-requirements)
5. [Running the chunks](#running-the-chunks)
6. [Outputs](#outputs)
7. [Quality checks](#quality-checks)
8. [Reproducibility and blinding](#reproducibility-and-blinding)
9. [The replication package](#the-replication-package-osf-at-the-end)
10. [Citation, licence and contact](#citation-licence-and-contact)

## Quick start

On macOS or Linux, from this folder:

```bash
make setup        # Python 3.11 virtual environment in .venv with the pinned packages
make test         # 366 offline tests, a few minutes, no network (the analysis's 57 skip without its packages)
cp .env.example .env
#   then edit .env: ETH_RPC_URL (an archive endpoint) and CH1RUNS_DATA_DIR (outside iCloud)
make smoke        # fifteen probes: are the endpoint and the exchanges good enough for chunks 1 to 5?
make trial        # chunks 1 to 3 for 1-7 March 2024, written to ~/ch1-trial
make chunk1       # the real run, one chunk at a time
make chunk2
make chunk3
make chunk4
make chunk5
.venv/bin/pip install -r requirements-analysis.txt   # the notebooks' packages (notebooks/README.md)
.venv/bin/nbstripout --install                       # and the notebooks' outputs kept out of git
```

Chunk 6 (R13) also needs Google BigQuery: see [BigQuery](#bigquery-chunk-6) below.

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
├── requirements-bigquery.lock.txt  the BigQuery client for chunk 6 (exact versions)
├── requirements-dev.txt    test and lint tools
├── requirements-analysis.txt  the notebooks' packages: pandas, matplotlib, DuckDB, the kernel (exact versions)
├── Makefile                setup, test, smoke, trial, chunk1-5, qa, checksums
├── .env.example            template for the endpoint and paths (.env itself is never committed)
├── config/
│   ├── study.yaml          windows, extraction dates, grid, RPC limits, BigQuery dataset and cost limits
│   ├── markets.yaml        market and Sky addresses, with sources and the dates checked
│   ├── prices.yaml         assets to price, exchange pairs, reference tokens, DEX and oracle addresses
│   ├── episodes.yaml       named stress episodes, left out of the price agreement checks
│   ├── sources.yaml        Morpho Blue and the stablecoins read in chunk 6, with sources
│   ├── governance.yaml     governance contracts, and the accounts that change configurations without a vote
│   ├── incidents.yaml      hand-coded incidents, each with its sources (R18)
│   └── labels.yaml         the registries and lists that name contract wallets (R15)
├── src/ch1runs/            the package (one module per step; see docs/pipeline.md)
│   ├── analysis/           what the notebooks share: reading the tables, the charts' look, the blinding, the panel,
│   │                       the estimator, randomisation inference, the power simulation
│   ├── secondary/          the secondary hypotheses H1-S, H2 and H4, and the family's record (chunk 12)
│   ├── h3/                 H3, equation (4), on the exit histories, and its record (chunk 12)
│   └── exploratory/        analyses written after a registered result, to read it (chunk 12)
├── notebooks/              the analysis, run in VS Code (see notebooks/README.md)
├── tests/                  offline tests: fake chain, fake RPC, simulated markets (tests/worlds.py)
├── tools/hand_checks/      the scripts of the hand checks of the 500 largest suppliers, kept as run
├── tools/simulations/      checks of design choices by simulation (the randomisation test's shifts)
├── docs/
│   ├── pipeline.md         the 12 chunks: inputs, outputs, commands, schedule
│   ├── data_dictionary.md  every table and column, with types and units
│   ├── decisions.md        choices that differ from, or add to, the design
│   ├── blinding_fingerprint.txt  the blinding's fingerprint (the secret stays in the data folder)
│   ├── g2_record.json      gate G2's record of the registered analysis (`ch1runs g2`)
│   ├── g2s_record.json     the secondary family's record (`ch1runs g2s`), written at its registration
│   └── g2h3_record.json    H3's record (`ch1runs g2h3`), written at its registration
├── data/                   created by the pipeline (git ignores it; see data/README.md)
└── reports/                QA reports (git ignores it; see reports/README.md)
```

Settings live in `config/`, secrets in `.env`, code in `src/`, outputs in `data/` and `reports/`. No
output is edited by hand, and no code reads from `reports/`.

## Data availability and provenance

**Source.** All data but the exchange prices and R13 come from Ethereum mainnet (chain id 1), read through
the JSON-RPC interface of an archive node: event logs (`eth_getLogs`), block headers (`eth_getBlockByNumber`)
and contract state at past blocks (`eth_call`, bundled through Multicall3 at
`0xcA11bde05977b3631167028862bE2a173976CA11`). These are public records. Anyone can rebuild these tables
with this code and any archive endpoint (an own node or a hosted provider); no account, licence or
payment is needed beyond access to an endpoint.

**Transaction metadata (R13)** comes from Google's public Ethereum dataset on BigQuery
(`bigquery-public-data.goog_blockchain_ethereum_mainnet_us`, Google's Blockchain Analytics;
[tables](https://docs.cloud.google.com/blockchain-analytics/docs/schema)), the source the design names:
sender, target, method, fees, status and gas of the 4 to 5 million transactions that touched the lending
contracts. Reading them one by one from an endpoint would take some 9 million calls. BigQuery's answer is
stored as returned (`source/bigquery_tx_meta/`), with the query's text, job id and bytes billed in its
manifest, and checked when R13 is built: every lending log against the logs read from the chain (chunks 2
and 4), and every field of 12 transactions a month against the endpoint. Rebuilding R13 needs a Google
Cloud project, billed for the queries beyond the free tier (see [BigQuery](#bigquery-chunk-6)).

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
Morpho Blue's address comes from Morpho's documentation
([addresses](https://docs.morpho.org/get-started/resources/addresses/), opened 22 October 2026), and USDC's
and USDT's are the tokens already pinned for chunks 4 and 5; all three are in `config/sources.yaml`, and
`qa morpho` and `qa issuance` hold their events to the contracts' own figures.

**Event and function signatures** are copied from the protocols' published interfaces
(aave-v3-core, aave-v3-origin, gho-core, comet, sky-ecosystem's sUSDS and dss, morpho-blue, Circle's
stablecoin-evm, Tether's verified source), with sources listed in `src/ch1runs/events_aave.py`,
`src/ch1runs/events_comet.py`, `src/ch1runs/sky.py`, `src/ch1runs/morpho.py` and
`src/ch1runs/stablecoins.py`. Logs that match no
known signature are kept and counted, never dropped.

**Which endpoint was used** is recorded in the manifest of every file read from it (R01, the raw and
registry logs, the registries, R05, R07 to R09, R11 and its Balancer and Uniswap v4 tables, R12, R13, R19), as scheme
and host only; keys are never written to disk outside `.env`. R10's manifests record the file or request
downloaded; BigQuery's answers record the dataset, the query's SHA-256 and the job.

**Data deposit.** Extracted data are not in this repository: they are large and the code rebuilds them.
At gate G1 (data freeze v2.0) the frozen tables, their manifests, `CHECKSUMS.sha256` and the QA reports
are deposited (see [The replication package](#the-replication-package-osf-at-the-end)). Whether the exchanges' terms allow R10 itself
to be redistributed is to check before then (docs/decisions.md, Open questions); the code rebuilds it.

## Computational requirements

**Software.** Python 3.11 or later (tested with 3.11.15) and the packages pinned in
`requirements.lock.txt`; for chunk 6, Google's BigQuery client in `requirements-bigquery.lock.txt` and the
gcloud CLI (for credentials). GNU make is optional. macOS or Linux; on Windows use WSL.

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
| 5 | about 250,000 to 400,000 | `eth_call` for R11: about 5 to 10 bundles of 60 reads an hour over 27,000 hours, depending on how many pools are kept (`price-sources` prints the count), and 1 to 5 more an hour for Balancer's pools and Uniswap v4's (`balancer-sources` and `uniswap-v4-sources` print how many they kept; two reads a v4 pool an hour); a few thousand `eth_getCode` and `eth_getLogs` to date sources, find Balancer's pools (about 700 requests over the two Vaults' histories), find Uniswap v4's pools and their changes of liquidity (about 1,000 to 2,000 requests from January 2025) and fetch Chainlink answers. Plus about 850 Binance files (about 2 GB) and about 20,000 Coinbase requests (some 1.5 hours at 4 a second), which do not use the endpoint |

Chunk 7 calls no endpoint: about five minutes for the Aave-family markets and one for Compound v3, with at
most about 1.5 GB of memory (Aave Core's busiest month). Chunk 8 calls none either but for `qa positions`'s
samples (about 250 `eth_call` bundles): on 25 October 2026 the Compound v3 debt took under a minute, D2 and D3
about two minutes each, with at most 1.7 GB of memory (D3). Chunk 9 calls none: on 25 October 2026 D5 took about
three minutes, D4 about five, D6 about nine and its shocks under a minute, with at most 1.5 GB of memory.

Chunk 6's R13 runs one BigQuery query a month (about 50) and about 2,000 endpoint calls (a sample of 12
transactions a month, three calls each, and any transaction BigQuery lacks). The queries scan whole monthly
partitions of the columns they read, the calldata column above all: an estimated 2 to 4 TiB in all, about
$10 to $25 at $6.25 per TiB before the free TiB a month. `ch1runs tx-meta --dry-run` gives the exact
figure, free, before anything is billed. R12's transfers (0.6.9) scan Google's token transfers twice a month
for the 36 months from October 2023, eight columns each time (not the transaction hash, the widest): on the
run of 25 October 2026, 835 GiB in 72 scans (about $5.10 at list price) in 28 minutes, and no endpoint calls
but `qa transfers`'s sample (about 250 `eth_getLogs`); `ch1runs transfers --dry-run` gives the figure. R19 and R12's issuance part (0.6.0) need a few hundred to a few
thousand `eth_getLogs` (filtered on the events used) and a handful of `eth_call` bundles a month: minutes.
R18 (0.6.1) needs a few hundred `eth_getLogs` for the seven governance contracts, a few thousand block
headers, a few hundred `eth_call` for the spells' and payloads' descriptions, and one request for each Aave
proposal's text on IPFS (about 810, six at a time): minutes through an IPFS node of your own, an hour or more
through the public gateways, which limit how fast they answer.
R15 (0.6.2) needs about 4,500 eth_calls for the month-start reads of code (each a few million gas, for 380
addresses), up to 30 more a month for every 380 wallets whose code changed, about one more for each change on a
day the wallet had events (some 1,000 to 3,000 a month since EIP-7702 in May 2025), and about 2,000 Multicall3
bundles to ask the contracts what they are: some 40,000 to 55,000 calls in all, 3 to 4.5 million Infura credits
at 80 a call. Infura's free plan gives 3 million a day and 500 a second (about 6 calls), so set `RPC_MAX_RPS=5` there:
then a month of locating changes takes some 10 to 20 minutes. The step logs how many months are left, each
stage of a month, a line a minute with its calls and pace, and each month's calls and time when it is written.
Every probe answer is kept as it comes, so a run stopped part way (Ctrl-C, or the daily limit, which resets at
midnight UTC) carries on where it was and asks again for nothing.

`RPC_MAX_RPS` (in `.env`) caps the rate in calls per second, counting each call inside a batch, because
providers meter them one by one, and a request carries no more than a second's worth of calls (an endpoint that
meters credits a second counts a batch at once). When the endpoint answers that it is asked too fast, the pace
halves (down to one call every 2 s), a refused batch goes again in smaller requests, and the pace climbs back by a
quarter after 100 calls without complaint. At the default of 10, chunks 1 to 3 need roughly 12 to 16 hours of
unattended running and chunk 4 about 4 hours; an own node at 100 or more calls per second needs a
fraction of that. Check the total against your provider's monthly allowance before starting.

**Disk and memory.** Plan for 20 GB of free disk for chunks 1 to 4 (an estimate: raw logs dominate;
chunk 4 adds about 1 GB) and about 2 GB more for chunk 5. Keep `CH1RUNS_DATA_DIR` outside folders synced by iCloud, OneDrive or Dropbox.
8 GB of memory is enough: the largest object is one month of one market's logs.

**Interruptions.** Every command can be stopped and restarted. Each output file is written atomically
with its manifest, and months whose manifest matches the request are skipped; `uniswap-v4-sources` keeps the
events it reads a month at a time too (from 0.4.2). If the endpoint's daily or monthly allowance runs out
(Infura answers HTTP 402), the command stops at once with exit status 75, rather than retrying for nothing, and
the same command carries on where it stopped once the allowance resets.

## Running the chunks

**1. Commit the code first.** Manifests record the git commit and whether the working tree had
uncommitted changes, so commit each version before running it:

```bash
git add -A && git commit -m "ch1runs 0.4.0"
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
              # uniswap-v4-sources; uniswap-v4-prices; chainlink-logs; qa prices
```

Chunk 5 needs the hour index and the registries of chunks 2 and 4 (they name the assets to price), and its
checks compare market prices with R05 and R07. `cex-prices` uses no endpoint and can run first, on its
own; `price-sources` prints how many pools it kept, which sets the cost of `onchain-prices`;
`balancer-sources` (which needs `price-sources` first) does the same for `balancer-prices`, and
`uniswap-v4-sources` (which needs both, run since `price-sources` last ran) for `uniswap-v4-prices`. Each search has a `--dry-run` that reports
how the pools kept would change, and what that costs, without writing anything. A month whose only change is
its pools is updated in place: rows of pools no longer kept are removed and only the pools added are read.
Any edit of `config/prices.yaml` makes the three searches run again (no month is read again unless its pools
change).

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

### BigQuery (chunk 6)

R13 queries Google's public dataset from a Google Cloud project of yours, which is billed for the bytes the
queries scan (on demand: $6.25 per TiB, the first TiB each month free). Once:

1. In the [Cloud console](https://console.cloud.google.com/), create a project, link a billing account to it,
   and note its id. BigQuery's API is on in new projects. Optionally, under Billing → Budgets & alerts, set
   a budget alert (it warns; it does not stop spending).
2. Install the gcloud CLI (`brew install --cask gcloud-cli` on a Mac), then
   `gcloud auth application-default login` and
   `gcloud auth application-default set-quota-project <project id>`. The credentials stay in gcloud's own
   folder, never in this repository.
3. Add `GOOGLE_CLOUD_PROJECT=<project id>` to `.env`, and install the client:
   `.venv/bin/pip install -r requirements-bigquery.lock.txt`.

Then:

```bash
ch1runs bq-probe          # credentials, the dataset's columns and types, a dry run of one month; one 10 MB query
ch1runs tx-meta --dry-run # what every month's query would scan and cost (free; nothing written)
ch1runs tx-meta           # R13: queries, then checks against the stored logs and the endpoint
ch1runs qa tx             # chunk 6's checks for R13
ch1runs transfers --dry-run  # R12's transfers: what each month's two scans would read and cost (free)
ch1runs transfers         # R12's transfers (after chunk 7's ledger D1)
ch1runs qa transfers      # their checks, with a sample read again from the endpoint
```

**Spending a free allowance first.** BigQuery's first TiB of queries each month is free for each billing
account, and a project without billing (the BigQuery sandbox) gets that TiB and nothing more, so it can never
be charged. To use one before a paid project:

1. Set `GOOGLE_CLOUD_PROJECT` to the free project (and `gcloud auth application-default set-quota-project`
   to it), and run `ch1runs tx-meta --max-gib 1000`. Months are queried oldest first while their estimates
   add up to 1,000 GiB, a little under the TiB; the rest are left (the summary names them).
2. Set both to the paid project and run `ch1runs tx-meta` again: it queries only the months left. The stored
   answers do not depend on the project that paid, and `reports/bigquery/jobs.jsonl` names it for each job.

A sandbox project that runs out part way stops with a message, and what it answered is kept. Querying under
someone else's project needs your Google account added to it, with the BigQuery User role (and Service Usage
Consumer, to make it the quota project).

Three guards keep the cost known: every query is dry-run first (free) and not run above
`bigquery.max_gib_per_query` (400 GiB); a command stops before running anything if its queries add up to
more than `bigquery.max_usd_per_command` ($40, or `--max-usd`); and each job is capped at its estimate plus
10% (at least 100 MB more, never above the per-query limit), so BigQuery refuses rather than bills more. Every
job is logged in `reports/bigquery/jobs.jsonl` as soon as it finishes; if its rows then fail to download, the
next run fetches them from the finished job, free, as long as BigQuery still keeps them (about a day; after
that the month is queried again), and stops rather than pay twice if the fetch itself fails. Answers are stored, so rerunning costs
nothing: `tx-meta --force` rebuilds R13 from them. A month is queried again only with `--requery`, or when its
query changes (an edit of the SQL, the dataset, the month's blocks or its contracts). `bq-probe` needs the
hour index and the registries of chunks 2 and 4 (to know a month's blocks and contracts).

### The ledger (chunk 7)

Chunk 7 reads only what earlier chunks stored (R01 to R07 and R13) and calls no endpoint. Compound v3's
balances need its hourly state from each market's launch, so `comet-state` first reads the months from
August 2022 that R07 lacks (`extraction.comet_state_start`; about 20,000 calls):

```bash
make chunk7   # ch1runs comet-state; qa comet; ledger; qa ledger; ledger-audit
```

`ch1runs ledger` builds D1 month by month for every market (`--market` for one, `--force` to rebuild all); a
month already built from the same inputs is skipped, and a month whose inputs changed is built again with every
later one. `ch1runs qa ledger` writes `reports/qa/chunk7_ledger.md`; every check passes but the two of the
attribution audit until it is done by hand:

1. `ch1runs ledger-audit` writes `reports/ledger/attribution_audit.csv`, 100 routed withdrawals drawn at random
   (by hash, so the draw repeats), and `attribution_audit_routers.csv`, enough more of each of the ten routers
   that carried the most routed withdrawals to have five of each checked (18 on the real data), each with its
   instructions beside it (`.md`). Each is written once: to draw again, move the file away.
2. For each row open the `etherscan` link, check that the aToken moved from `owner` to `routed_via` and was
   then burnt in the same transaction, and write `yes` or `no` in `correct` (with a `note` for a no).
3. `ch1runs qa ledger` passes the checks when every row of both files says yes.

**Moving from 0.5.0 to 0.5.1** (data built with 0.5.0): `ch1runs ledger` builds the Compound v3 months
again (their inputs now include R06's configuration table and R07's collateral table; the Aave months are
skipped), then `ch1runs qa ledger`, `ch1runs ledger-audit` (it keeps the random sample and adds the top-up by
router) and `ch1runs qa prices` (the rule on fees).

### Where withdrawn funds go (chunk 10, 0.10.0)

Put the exchanges' files in `<data>/reference/` first (`docs/pipeline.md`, chunk 10, says where each comes
from): the DefiLlama-Adapters repository's zip, `binance_por_address.json` and `bybit_por_<YYYYMM>.csv`. Then:

```bash
ch1runs exchange-wallets     # R12_exchange_wallets, from the files (offline)
ch1runs destination-probes   # R12_destination_probes: one reading of each address that received withdrawn funds
ch1runs destinations         # D6_deposit_addresses, then D6_destinations (offline)
ch1runs qa destinations      # writes reports/hand_checks/d6_deposit_addresses.csv once
```

`qa destinations` lists the contracts not recognised that received the most; a venue added to
`config/destinations.yaml` (with its source) rebuilds every month. The deposit addresses are checked by hand on
50 (`tools/hand_checks/README.md`). WETH paid out as ether is followed through the owners' own payments of ether
(0.11.0): `ch1runs transfers --ether` (BigQuery; `--dry-run` first, free), then `destination-probes`,
`destinations` and `qa destinations` again (docs/pipeline.md, chunk 10). The wallets linked to the named MEV bots
(0.12.0; `ch1runs bot-links`, which `panel` and `destinations` run first) give the panel's group `pure_no_bots`,
for the falsification test without them; the panel therefore runs after `ch1runs transfers`.

### Asset returns, exposure shares and the panel (chunk 9, 0.8.0)

Chunk 9 reads what chunks 2 to 8 stored and calls no endpoint. In order:

```bash
ch1runs positions         # D3 again, now with pure_strict (D2's months are skipped)
ch1runs returns           # D5, D5_five_minute, D5_episodes
ch1runs exposure          # D4: exposure shares at 00:00; debt entering the 5% band, liquidation, underwater
ch1runs panel             # D6_state and D6_outcomes, then D6_pools
ch1runs shocks            # D6_shocks
ch1runs qa positions      # again, for pure_strict (its samples read the endpoint)
ch1runs qa returns        # then qa exposure, qa panel, qa shocks
```

Each command skips the months already built from the same inputs (`--market`, `--month` and `--force` as
before), so a run cut short resumes. `panel` builds D6_pools only when run for every market and month. The
shocks and the outcomes are separate tables for the blinding: `qa panel` reads the state, outcomes and pool
list, `qa shocks` the shocks, and neither reads the other's tables. `qa exposure` also writes
`reports/hand_checks/d4_largest_collateral.csv`, the design's hand check of the largest collateral on five dates
against public risk dashboards; `tools/hand_checks/README.md` says how to make it.

### Positions and wallet status (chunk 8, 0.7.0)

Chunk 8 reads what chunks 2 to 7 stored and calls no endpoint but for its checks:

```bash
ch1runs ledger            # 0.7.0 adds the Compound v3 debt (D1_comet_debt); D1's months already built are skipped
ch1runs positions         # D2, the position spells of the eight markets, then D3, the wallet status
ch1runs qa positions      # D2 against the ledger and R07; D3's consistency; samples read from the endpoint
```

`positions` builds D2 month by month for every market (`--market` for some, then D3 waits for all; `--force`
to rebuild), skipping months already built from the same inputs, and then D3, which it rebuilds whole when
any input changed. `qa positions` writes `reports/qa/chunk8_positions.md`; its last three checks read the
endpoint (a few hundred calls): a sample of wallets at month ends, and the design's check of the
pure-supplier status both ways (wallet-hours called pure must owe under $1.50 at the hour and 12 and 24 hours
before, and wallet-hours with debt at least $0.50).

### Morpho Blue borrows and stablecoin issuance (chunk 6, 0.6.0)

Both read only the chain, from the hour index on (chunk 1), and nothing built before needs rebuilding:

```bash
ch1runs morpho-borrows      # R19: Morpho Blue's logs from its deployment, decoded, and month-end reads
ch1runs qa morpho           # borrow shares from the events against the contract's, at every month's end
ch1runs stablecoin-supply   # R12's issuance part: USDC and USDT mints and burns, and their total supply
ch1runs qa issuance         # mints less burns against the change in total supply, every month
```

Each command takes `--start-month`, `--end-month` and `--force`, and skips months already complete.

### Wallet labels (chunk 6, 0.6.2)

R15 labels every wallet in the ledger, so it needs chunk 7 (D1) and R06:

```bash
ch1runs labels              # code read over time, changes located, contracts asked what they are, labels
ch1runs qa labels           # the probe checked against eth_getCode, every wallet labelled over its events
```

The first thing `labels` does is check, on three known addresses, that the endpoint runs the deployless code
probe correctly (or, failing that, its form with a state override), and it stops with a message if neither
agrees with eth_getCode. `qa labels` lists the unnamed contracts with the most events: to name one, add it to
`config/labels.yaml` (`manual`, with a source), and run `ch1runs labels` again (only the labels are rebuilt).

### Transfers out of withdrawers' wallets (chunk 6, 0.6.9)

The rest of R12 follows the ledger's withdrawals (D1), timed by R13, so it needs chunk 7 first, and BigQuery
(above), but no endpoint:

```bash
ch1runs transfers --dry-run          # free: the GiB each month's two scans read, and the largest parameters
ch1runs transfers --max-gib 1000     # a free project's TiB: months oldest first, the rest left for later
ch1runs transfers                    # with another project, or next month: the months left
ch1runs qa transfers                 # every month built from current answers; a sample against the endpoint
```

For each withdrawal it keeps the withdrawn token's transfers out of the owner's wallet within the hour after
it, and, when the funds were paid to another address (a gateway, a router, another wallet), that address's
transfers of them later in the same transaction; then, for the addresses the funds reached, their transfers
of the token within a day (an exchange's deposit address forwards what it receives to the exchange's own
wallets). Months go oldest first, as a month's second scan needs the previous month's first; `--max-gib`
stops between months, so a free project's TiB can be used before a paid one. Which destinations are lending
venues or exchanges is settled in chunk 10 (D6's destinations; docs/decisions.md, 24 and 25 October). Ether is not followed: WETH paid out as ether, by Aave's WETH
gateways or Compound's bulker, leaves no token transfer, and its receiver names the gateway.

### Withdrawals that failed (R14, chunk 11, 0.23.0)

A withdrawal that failed through a router, a gateway or a wallet contract left no log and is not in R13, so R14
reads BigQuery's traces, in the months in which a lending or low-utilisation pool passed 95% utilisation (31 of
36). It needs chunk 9's D6_state and D6_pools, and BigQuery (above), but no endpoint:

```bash
ch1runs failed-withdrawals --dry-run              # free: each month's GiB, with and without the revert data
ch1runs failed-withdrawals --start-month 2024-04  # the confirmatory window's months only
ch1runs failed-withdrawals --revert-data          # with each call's revert data, which names its error
```

The traces table is partitioned by month and not clustered, so a month's query pays for the calls' input over the
whole month; the dry run also writes its figures to reports/bigquery/r14_dry_run.json.

Its dry run of 29 October 2026: 31 months, 5,866 GiB ($35.80 at the list price, before the free TiB a month), or
6,443 GiB ($39.33) with the revert data. The months from September 2025 on scan 203 to 328 GiB each (359 with the
revert data), hence the limit per query of 400 GiB. A project without billing (1 TiB a month) answers a few
months; the same command, under another project, carries on from there.

Run on 29 October 2026 with the revert data: 36,000 calls in the 31 months, of which 18,956 failed themselves and
17,044 went through in a transaction that failed; 6.28 TiB billed ($39.28 at the list price). `ch1runs
failed-withdrawals --force` rebuilds R14 from the stored answers with no query, as after 0.23.2's change to its
reasons.

A5's check (notebook 04, section 20) reads R14 through D6_outcomes: after `failed-withdrawals`, `ch1runs panel`
rebuilds the Aave-family markets' outcomes (R14 is in their digest), and the data are frozen again (data v2.2,
frozen on 29 October 2026: docs/pipeline.md).

`ch1runs qa failed` checks R14 (0.25.0): its months the design's, each built from its stored answer under the
current rules, every answer the code's query with the revert data, the rows well formed, and A5's reading of them
(the `Panic(0x11)` calls above the hour's spare cash at least half the time, the owner's own refusals at most a
tenth).

### The exit histories (D7, chunk 12, 0.28.0)

H3's risk-set sample reads what chunks 7 to 9 stored (D1 to D3, R05, R13 and D6_pools) and calls no endpoint:

```bash
ch1runs exit-histories                   # D7, month by month in order (--market, --month and --force as before)
ch1runs qa exits                         # reports/qa/chunk12_exits.md
ch1runs exit-histories --checksums       # CHECKSUMS_D7.sha256, for D7's freeze (docs/pipeline.md, chunk 12)
```

A month reads D7's four months before it (the sit-outs that cross into it and the 90-day exits), so the months are
built in order and a change to one leaves those after it to be rebuilt. `--checksums` does not write over the file
an `exits-v*` tag records, unless `--force`; data v2.2's `CHECKSUMS.sha256` is never touched.

### The allocators' flows (R20, chunk 12, 0.31.0)

For the paper's cash-hoarding analysis: the vaults that lend in the study's pools, their own deposits and
redemptions, and their idle cash at the end of each day. It reads the endpoint and resumes month by month:

```bash
ch1runs vault-flows                      # the vault list, then each month's logs, flows and daily cash
ch1runs qa allocators                    # reports/qa/chunk12_allocators.md
```

### Governance actions and incidents (chunk 6, 0.6.1)

R18 reads the governance contracts in `config/governance.yaml` over the whole hour index, and joins them to
the configuration changes of R04 and R06 through R13, so it needs chunks 2, 4 and R13 first:

```bash
ch1runs governance          # logs, events, titles (IPFS and description()), actions, proposals, incidents
ch1runs qa governance       # times in order, every rate change's caller known, incidents on chain
```

`--no-titles` skips the titles (no IPFS requests), `--retry-titles` fetches again the ones that failed,
and `--force` rebuilds everything. Aave's titles come from the IPFS gateways listed in
`config/governance.yaml`, tried in turn; every text is checked against the hash on chain, so any gateway can
be added. The first is an IPFS node of your own, if one runs (Kubo, `brew install ipfs`, then `ipfs init` and
`ipfs daemon`; or IPFS Desktop): the public gateways limit how fast they answer, and the step slows down for
them as they ask. The step logs its progress and the time left every 50 titles or 30 seconds, leaves out a
gateway it cannot reach, and stops once 25 texts in a row have failed on every gateway. If `qa governance` lists unidentified callers of rate changes, name them in
`config/governance.yaml` with a source and a confidence, then run `ch1runs governance` again (only the
actions and proposals are rebuilt). `config/incidents.yaml` is hand-coded; its rule for what is listed is at
the top of the file, and every incident needs at least two sources.

**After changing `extraction.end`** (for the prospective run in week 26), run `ch1runs hours`, then
`ch1runs registry` and `ch1runs comet-registry`, then the other steps: the registries must cover the
longer window, and the later steps stop with a message if they do not. Months already extracted are kept.
For chunk 5, run `ch1runs price-sources`, `balancer-sources` and `uniswap-v4-sources`, then
`onchain-prices`, `balancer-prices`, `uniswap-v4-prices` and `chainlink-logs` with `--start-month` set to the
first new month, or over every month to bring the months built already to the new pools in place
(docs/pipeline.md, chunk 5).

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
| Balancer and Uniswap v4 pools | `registry/balancer_pools.parquet`, `uniswap_v4_pools.parquet`, `uniswap_v4_liquidity.parquet` | pool candidate; change of liquidity | 5 |
| Uniswap v4 raw logs | `source/uniswap_v4_logs/kind=…/month=…/` | log, as returned (kept as the search reads them) | 5 |
| R11 Balancer prices | `raw/R11_balancer_prices/month=…/` | pool candidate × hour start | 5 |
| R11 Uniswap v4 prices | `raw/R11_uniswap_v4_prices/month=…/` | pool candidate × hour start | 5 |
| R11 Chainlink answers | `raw/R11_chainlink_answers/feed=…/month=…/` | answer | 5 |
| BigQuery's answers | `source/bigquery_tx_meta/month=…/` | transaction, as returned | 6 |
| R13 transaction metadata | `raw/R13_tx_meta/month=…/` | transaction | 6 |
| Stablecoin raw logs | `source/stablecoin_logs/month=…/` | log, as returned | 6 |
| R12 stablecoin issuance | `raw/R12_stablecoin_supply/month=…/` | mint, burn or destruction | 6 |
| R12 total supply | `raw/R12_stablecoin_total_supply/month=…/` | token × the month's first and last boundary | 6 |
| Morpho Blue raw logs | `source/morpho_logs/month=…/` | log, as returned | 6 |
| R19 Morpho Blue borrows | `raw/R19_morpho_borrows/month=…/` | borrow, repayment or liquidation | 6 |
| R19 Morpho Blue markets | `raw/R19_morpho_markets/month=…/` | market | 6 |
| R19 month-end reads | `raw/R19_morpho_reads/month=…/` | market, or sampled position, at the month's end | 6 |
| Governance raw logs and titles | `source/governance_logs/contract=…/`, `source/governance_titles.parquet` | log, as returned; title | 6 |
| R18 governance events | `raw/R18_governance_events/` | governance event | 6 |
| R18 proposals | `raw/R18_proposals/` | proposal, payload or spell | 6 |
| R18 configuration actions | `raw/R18_config_actions/` | transaction that changed a configuration | 6 |
| R18 incidents | `raw/R18_incidents/` | incident | 6 |
| R15 wallets | `raw/R15_universe/` | wallet | 6 |
| R15 code read | `raw/R15_code_probes/month=…/`, `raw/R15_code_changes/month=…/` | wallet × month start; change of code | 6 |
| R15 contract answers, probe check | `raw/R15_interface_probes/`, `raw/R15_probe_check/` | stretch of contract code; sampled read | 6 |
| R15 wallet labels | `raw/R15_wallet_labels/` | wallet × stretch of time | 6 |
| BigQuery's answers for R12 | `source/bigquery_transfers/hop=1|2/month=…/` | window × transfer, as returned | 6 |
| R12 withdrawal windows | `raw/R12_withdrawal_windows/month=…/` | withdrawal × month searched | 6 |
| R12 withdrawal transfers | `raw/R12_withdrawal_transfers/month=…/` | withdrawal × transfer within its hour | 6 |
| R12 forward windows | `raw/R12_forward_windows/month=…/` | address × receipt of withdrawn funds | 6 |
| R12 forward transfers | `raw/R12_forward_transfers/month=…/` | receipt × transfer on within a day | 6 |
| D1 ledger | `derived/D1_ledger/market=…/month=…/` | balance change | 7 |
| D1 hourly totals | `derived/D1_hourly_totals/market=…/month=…/` | token × hour start | 7 |
| D1 balances at month end | `derived/D1_state/market=…/month=…/` | token × wallet | 7 |
| D1 token eras | `derived/D1_token_eras.parquet` | token × implementation | 7 |
| D1 Compound v3 debt | `derived/D1_comet_debt/market=…/month=…/` (state and hourly totals in `D1_comet_debt_state/`, `D1_comet_debt_totals/`) | change in an account's debt | 8 |
| D2 position spells | `derived/D2_position_spells/market=…/month=…/` (month-end state in `D2_state/`) | wallet × reserve × stretch of time | 8 |
| D3 wallet status | `derived/D3_wallet_status/month=…/` | wallet × run of hours | 8 |
| Attribution audit | `reports/ledger/attribution_audit.csv` and `attribution_audit_routers.csv` (and `.md`) | routed withdrawal | 7 |

Example query with DuckDB (`pip install duckdb`; replace `data/` with your `CH1RUNS_DATA_DIR`):

```sql
SELECT market, count(*) AS supplies
FROM read_parquet('data/raw/R02_lending_pool_logs/*/*/*.parquet', hive_partitioning = true)
WHERE event = 'Supply'
GROUP BY market;
```

## Quality checks

`ch1runs qa hours|logs|state|comet|sky|prices|tx|morpho|issuance|governance|ledger|labels|transfers|positions|returns|exposure|panel|shocks|destinations|failed|exits|allocators|all`
reads the data, never changes it, and writes `reports/qa/<check>.md` (to read) and `.json` (for scripts). The
command exits with status 1 if any check fails; `qa all` skips the checks of chunks 4 to 12 until they have data.

| Chunk | Checks |
| --- | --- |
| 1 | every boundary present; `ts(B(T)) < T <= ts(B(T)+1)`; blocks never go backwards; blocks per hour plausible (wider bounds before the Merge; hours of network incidents listed) |
| 2 | every market-month has raw logs and is decoded; no decode errors; unknown topics below 0.1% of logs; no market goes 24 hours without a log once it is busy |
| 3 | core reads succeed; utilisation within [0, 1.05]; normalised income at least the stored index; every active reserve priced |
| 4, Compound v3 | as chunk 2 for the logs (the gap rule gating only continuously busy markets); every collateral in the events read hourly; every read succeeds; one row per market and hour; utilisation, reserves and both rates equal what the contract's own formulas give (exactly); indexes never fall; collateral rows only ever added |
| 4, Sky | every rate change confirmed by the contract; every daily move since August 2022 and every hourly move since October 2023 matched by a logged change; vault and balance reads succeed; the D3M hub uses the configured pools; each vault type's debt sits in its configured vault |
| 5 | a price at every hour in the series that turn prices into dollars (venue outages of up to a day excepted), and a dollar price for ETH, WBTC, USDC and USDT at every hour; Binance and Coinbase within 0.5% in 99.9% of hours outside named episodes; every asset with $25m supplied configured, priced in 99% of the hours in which it is material (all but a day at least), within 10% of its other market quotes and within a factor of two of the oracle in all but 0.1% of hours; exchange-traded assets and stablecoins within 1% of the oracle at the median; every month of R11 and of its Balancer table present with at most 5% failed reads, and a Balancer quote from each venue every month; every Chainlink feed answering at least every 25 hours |
| 6, R13 | every month with stored lending logs has R13, built from the stored logs as they are now; every transaction of those logs in R13, once; no lending log in BigQuery (or in a receipt read from the endpoint) missing from the stored logs; daily counts of lending logs within 0.1% of BigQuery's (the design's coverage check); 12 transactions a month agreeing with the endpoint in every field; transactions with lending logs succeeded; gas used within the limit; the effective gas price equal to the base fee plus the tip EIP-1559 allows |
| 6, R19 | every month from Morpho Blue's deployment has its logs, R19 and month-end reads, built from the current inputs; every log decoded and every read succeeded; at every month's end, each market's borrow shares from the events equal the contract's `totalBorrowShares`, and up to 25 sampled positions the contract's, exactly; no position below zero; borrows and repayments every month |
| 6, R12 issuance | every month has its logs, rows and total-supply reads, built from the current inputs; every log decoded and every read succeeded; each month, each token's mints less its burns (and USDT's destroyed funds) equal the change in its total supply, exactly |
| 6, R18 | every governance contract's logs read over the whole hour index, and R18 built from them; every log decoded; every contract has events; each proposal's, payload's and spell's times in order; every transaction that changed a configuration in R13; every change of interest-rate parameters with a known caller; every incident with at least two sources and its first transaction, if named, on chain within an hour of its start |
| 6, R15 | the wallets those of D1 and R06 as they are now; the code of every wallet read at every month start around its activity, every read succeeded; the probe equal to eth_getCode on a sample; every change of code located to the day, and to the event where the wallet had events that day; every stretch of contract code asked what it is; every wallet labelled from before its first event to after its last; the configured D3M and Liquidity Layer accounts labelled as such |
| 6, R12 transfers | every month from `state_start` has R12's four tables, built from the current BigQuery answers, D1 and R13; every withdrawal timed by its block (R13), every receiver window searched, every amount stored; a sample of windows (a few a month of each kind, not cut short) read again with `eth_getLogs` gives the same transfers, recipients and amounts |
| 7 | every month of every market has its ledger, built from its current inputs; wallets' scaled aToken balances sum to R05's scaled total supply at every hour, exactly, and their scaled variable debt to R05's; every event's balance increase equals the ledger's; every Mint and Burn matches a pool action; no balance below zero; every rounding test fits Aave's rule of its implementation; Compound v3: the gap between the principals and R07's total supply base moving, hour to hour, by no more than the error the ledger declares, and within 10^-6 of it, none below zero beyond the index's possible error; 100 routed withdrawals checked by hand, all correct, and five of each of the ten busiest routers |
| 8 | every month of every market's D2 built from its current inputs, each starting where the last ended, without problems; the positions open at each month's end equal to the ledger's balances, wallet by wallet, exactly; Compound v3 collateral adding up to R07's totals at every hour (but for the market's own, 2022) and debt within 10^-5 of R07's total borrow base; D3 built from its current inputs, its flags consistent; from the endpoint, 30 Aave-family wallets and 20 Compound v3 accounts as D2 has them at month ends, and the pure-supplier status both ways on 100 wallet-hours |
| 9, D5 | every month current and complete; the episodes current; a month built alone equal to one built with its neighbours; the material assets priced; no halving or doubling outside episodes; the 5-minute bars adding up to the hour's return in 99.9% of hours |
| 9, D4 | every month current; shares summing to one per pool-day; each pool's debt equal to the protocol's total to 10^-9; the hourly zones shares; the largest collateral of the main pools on five dates listed for the hand check |
| 9, D6 | (`qa panel`) every month current, one row per pool and hour (and group); supply less borrows within 0.01% of the cash or virtual balance; stored indexes and rates equal to the last ReserveDataUpdated log (sample months); the published figures of February and April 2026 within 1%; balances adding up to supply, groups partitioning them; utilisation in range; the outcomes shares, growing with the horizon, empty exactly where their window runs out; withdrawals net of same-transaction round trips, recomputed from D1 in sample months; the 5-minute timing outcome consistent with the 24-hour outflow. (`qa shocks`) every month current and complete; S1 recomputed apart from the build; the shocks in range and missing together; the 5-minute bar where founded |
| 10, D6_destinations | the exchanges' wallets built from the reference files as they are now; every address that received withdrawn funds probed at the extraction's last block (at most 1% of reads failed); the deposit addresses current; every month current; each row's classes adding up to its withdrawals, none below zero; the groups' withdrawals adding up to D6_state's, pool by pool and month by month; every withdrawal with its R12 window; no shock or exposure table among the inputs; 50 deposit addresses drawn for the hand check |
| 11, R14 | the months those in which a lending or low-utilisation pool passed 95% utilisation, and no other; every month built from its stored answer under the current rules; every answer the code's query (its SQL for one of the layouts of `traces`, the dataset, the pools and selectors, the month's bounds) with the revert data; no row malformed; every row a failed withdrawal; revert data and reasons only on the calls that failed; A5's reading: on the Aave-family Pools, `Panic(0x11)` above the hour's spare cash at least half the time, each of the owner's own refusals at most a tenth of the time (where it has 20 calls) |
| 12, D7 | (`qa exits`) every market-month D6 has for Aave v3 built under the current rules and from its current inputs; each pool-hour's count of pure suppliers holding $1 or more D6_outcomes'; every stratum one exit and at most 20 controls at its pool-hour, none of which exits there; every exit starting in hour t + 1, reaching half its feasible exit over 24 hours and holding $1 or more, no wallet starting two exits from a pool within 24 hours; the weights of each pool-hour adding up to its risk set, and the weighted balances to the risk sets' within 5%; 50 exits, drawn by hash, re-derived from D1 alone; the gas cost known in 99% of rows or more |
| 12, R20 | (`qa allocators`) the vault list built, every vault with its asset's decimals; every month with its logs, decoded flows and daily cash reads, current; every log decoded; 99% of the vault-days read |

These checks gate the next chunk. The design's supply reconciliation is made with D1 (chunk 7); its other
reconciliation checks (indexes, spare cash, published figures) with D6 (chunk 9, `qa panel`); the coverage check
against BigQuery is made, log by log, with R13.

**The data report and the freeze (G1, 0.13.0).** `ch1runs report` writes `reports/data_report.md` (and `.json`)
from the QA reports, every table's manifest, the hand checks and docs/decisions.md, reading no table: how each of
the design's eleven checks stands and which QA checks carry it, whether each QA report passes and is current (no
file it checks built after it), the hand checks against their pass rules, every table's files, rows, size, months
and the code that built it, and the open questions. It exits 1 until the data may be frozen; then `ch1runs
checksums` and a git tag freeze them (docs/pipeline.md, the freeze). Once frozen, `report` and `checksums` refuse
to write over the report or the checksums a data tag records (`--force` writes them all the same, and the data
are then frozen again under a new tag; 0.25.0).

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
* **Pinned environment.** `requirements.lock.txt` fixes every runtime package version,
  `requirements-bigquery.lock.txt` the BigQuery client's, and `requirements-dev.txt` the test and lint tools.
* **Blinding.** No command relates withdrawals to shocks. The panel's shocks (D6_shocks) and outcomes
  (D6_outcomes) are separate tables, which only the analysis loader (`ch1runs.analysis.panel`) joins, and no
  check reads both. Until gate G2 the loader moves every shock column by a secret whole number of days (30 to
  153), each pool's gaps staying where they are, drawn once by `ch1runs blind` or notebook 02 and kept in the data
  folder; its SHA-256 fingerprint is committed (`docs/blinding_fingerprint.txt`) and e-mailed to the supervisors,
  so that at unblinding anyone can check that the number in use was fixed before any result was seen (it was drawn
  again once, on 27 October 2026, after a flaw in the code had shown the first: docs/decisions.md). Unblinding
  needs the git tag of the registered code, `code-g2`, set on 29 October 2026; the number, shown at unblinding,
  was 81 days, and it matches the fingerprint committed on 27 October (docs/blinding_fingerprint.txt).
  Confirmatory outcomes stay unexamined until the analysis code is frozen at G2 (a tagged release; nothing is
  registered while the work is under way); the trial uses the pilot window.
* **Gate G2.** `ch1runs g2 --write` records what is registered in `docs/g2_record.json`: the data tag and its
  hashes, the blinding's fingerprint, the registered test as the code states it, the smallest effect of interest
  from the pilot, the power the notebooks report, and the SHA-256 of every file the test is made of. `ch1runs g2`
  checks the record against the code, the data, the blinding and the tag `code-g2`, which carries the record's
  SHA-256 and lifts the blinding (docs/pipeline.md, gate G2). Passed on 29 October 2026.
* **The secondary family.** H1-S, H2 and H4 (`ch1runs.secondary`, notebook 05) follow the same rule after G2:
  written and rehearsed on the blinded pilot, then registered by `ch1runs g2s --write`, `docs/g2s_record.json` and
  the tag `code-g2s`, before their one run on the confirmatory window, which the package refuses until the tag
  exists (docs/pipeline.md, chunk 12). Passed on 30 October 2026, and run once that night (G3s).
* **H3.** `ch1runs.h3` and notebook 07 (0.29.0) follow the same rule: rehearsed on the blinded pilot, then
  registered by `ch1runs g2h3 --write`, `docs/g2h3_record.json` and the tag `code-g2h3`, which
  `h3.claims.check_window` requires for the confirmatory window; the record also names D7's freeze, the tag
  `exits-v1`. Its one run completes the family's Holm table.

Choices that differ from, or add to, the design document are explained in
[docs/decisions.md](docs/decisions.md) and should be copied into the design's deviations log.

## The replication package (OSF, at the end)

The package for the Economics Letters submission is deposited at [osf.io/h4k5w](https://osf.io/h4k5w/), private
until publication, with a view-only link for the reviewers ([REVIEWERS.md](REVIEWERS.md) lists what it holds).

Nothing is registered or published while the work is under way (decided on 26 October 2026): the design's gates
G0 to G3 are internal milestones, each recorded by a git tag and, for the data, by `CHECKSUMS.sha256`, and the
deviations log keeps its role as the record of every change. When the chapter is done, one replication package
goes to OSF:

1. **Placeholders.** Author names, ORCID and `repository-code` in `CITATION.cff`, the copyright holder in
   `LICENSE`, and the contact below.
2. **Code.** A zip of the tagged release (`git archive --format=zip -o ch1runs-<version>.zip v<version>`), or
   the repository on GitHub linked from OSF. `.env` is never included; `.gitignore` already excludes it, along
   with `data/` and `reports/`.
3. **Data.** Run `ch1runs checksums` (with `--without-source` if the raw logs stay out), then package the frozen
   tables with their manifests, `CHECKSUMS.sha256`, `reports/qa/` and `reports/hand_checks/`. OSF Storage caps
   private projects at 5 GB and public projects at 50 GB, with files of at most 5 GB
   ([OSF Support](https://help.osf.io/article/555-add-ons-storage-api-integration-faq-s), checked 7 October
   2026). If the data exceed the cap, deposit them in a data repository (the university's or a general one) and
   link the deposit from OSF. Raw logs in `source/` can be left out: the code rebuilds them, and the manifests of
   the decoded tables record their SHA-256. R10 goes in too (decided on 26 October 2026); Binance's and
   Coinbase's terms are to be read again then, and Coinbase asked for its consent (docs/decisions.md, open
   questions).
4. **Design.** The design document exported to PDF, with its deviations log, and `docs/decisions.md`.
5. **Instructions.** This README's quick start and run order, the lock files, and the commands that rebuild each
   table from the endpoint and BigQuery.

## Citation, licence and contact

* **Citation:** see `CITATION.cff` (GitHub and Zenodo read it automatically).
* **Licence:** the code is released under the MIT licence (`LICENSE`). Suggested for the deposited data
  and documentation: CC BY 4.0 (to be confirmed before the deposit).
* **Contact:** Damilola Kassim, Aston University.
