# Pipeline: twelve chunks

The code is built in twelve chunks. Each chunk produces tables that the next ones read, ends with checks
that must pass before its tables are used, and maps onto the raw tables (R1 to R19), derived tables
(D1 to D9) and weeks of *Experimental design v2*. Chunks 1 to 4 are written (version 0.2.4) and have
been run against Ethereum; chunks 1 to 3 pass their checks, and chunk 4's are in progress. The rest are planned and will be added in order.

| Chunk | Builds | Design tables | Weeks (gate) | Status |
| --- | --- | --- | --- | --- |
| 1 | Foundations (configuration, RPC client, storage, manifests, CLI); hour index | R1 | W1 | Run, checks pass |
| 2 | Market registry; raw logs; pool, token and configuration events for Aave Core, Aave Prime and SparkLend | R2, R3, R4 | W2 to W3 | Run, checks pass |
| 3 | Hourly contract state of every reserve in those markets | R5 | W3 | Run, checks pass |
| 4 | Compound v3 logs and hourly state; Sky savings rates; D3M and Spark Liquidity Layer | R6, R7, R8, R9 | W4 | Run, checks in progress |
| 5 | Exchange prices (Binance, Coinbase) and on-chain prices (DEX, exchange rates, PT, BTC wrappers, Chainlink), with price checks | R10, R11 | W5 | Planned |
| 6 | Token transfers, transaction metadata, wallet labels, governance and incident list; optional Morpho borrows | R12, R13, R15, R18, R19 | W3 to W6 | Planned |
| 7 | Ledger of balance changes with the attribution rules; supply reconciliation; attribution audit | D1 | W6 | Planned |
| 8 | Position spells and wallet status; pure-supplier check; manual checks of the 500 largest suppliers | D2, D3 | W7 | Planned |
| 9 | Exposure shares, asset returns, and the pool × hour panel with S1 and S2 | D4, D5, D6 | W8 | Planned |
| 10 | Remaining checks (indexes, spare cash, coverage, published figures); data report; freeze and deposit of data v2.0 | all | W9 (G1, Fri 11 Dec) | Planned |
| 11 | Pilot with S1 blinded and power simulation; code registered; equation (1) once; falsification, randomisation inference, robustness with failed withdrawals; replications | R14 | W10, W13 (G2, Fri 8 Jan), W14 to W16 (G3, Fri 29 Jan) | Planned |
| 12 | Secondary analyses (H1-S, H2 to H6) with backstops and the Lido queue; exit histories, borrowing events, episode blocks; prospective run; reproducibility package | R16, R17, D7, D8, D9 | W17 to W22, W26, W32 | Planned |

Dependencies: 1 → 2 → 3; 4 needs chunk 1, and chunk 2's R03 for the balances in R09; 5 and 6 need only
chunk 1; 7 needs 2, 4 and 6; 8 needs 7; 9 needs 3 to 8; 10 needs every earlier chunk; 11 needs 10; 12
needs 11.

Gates bind: no pilot before G1, no confirmatory run before G2. Chunk 11's analysis code is written and
tested on the pilot window only, and registered at G2 before it touches the confirmatory window.

## Chunk 1: foundations and the hour index (R01)

**Modules.** `config.py` (settings from `config/*.yaml` and `.env`), `rpc.py` (JSON-RPC client:
batching, rate limit, retries, error classes), `storage.py` (Parquet with manifests), `timeindex.py`
(R01 and the `HourIndex` used by every later chunk), `cli.py`, `qa.py`.

**What it does.** For every hourly boundary T from 1 August 2022 00:00 UTC (the earlier of
`extraction.history_start` and `extraction.comet_history_start`; Compound v3 needs 2022, from version
0.2.0) to 1 October 2026 00:00 UTC, R01 stores B(T), the last block whose timestamp is strictly before T,
and the block after it. Then a
block b belongs to the hour starting at T_k when B(T_k) < b ≤ B(T_k+1), and the state "at the start of
hour T" is the state after block B(T). This is the design's rule "hour = block time rounded down"
without storing every block.

**How.** The first boundary is found by interpolation search from the finalised head. Each later one
uses post-Merge slot arithmetic: blocks are at least one 12-second slot apart, so the previous boundary
bounds the next from above, and four headers around the guess (centred by a moving average of missed
slots) usually settle it; otherwise the bounds they give are narrow enough to read the rest directly,
with binary search as the fallback for long outages. Before the Merge (15 September 2022) blocks came at
irregular intervals, so each boundary is bracketed forward from the previous one and found by
interpolation search. About five headers per boundary either way, checked against brute force in the
tests (including 20% missed slots, 80-minute outages and a simulated Merge).

**Command.** `ch1runs hours` (or `make chunk1`). Options: `--start`, `--end`, `--grid-minutes`,
`--force`. A 5-minute grid writes a separate table, `raw/R01_hour_blocks_5min/`, for episodes only. It
keeps one file per month and each run replaces that month's file, so build whole months, for example
`ch1runs hours --grid-minutes 5 --start 2026-04-01 --end 2026-04-30`. Keep `extraction.grid_minutes` at
60: the later steps read the hourly table.

**Output.** `raw/R01_hour_blocks/month=YYYY-MM/part-0.parquet`. Each month's file ends with the next
month's first boundary, so neighbouring files share one row; `HourIndex` removes the duplicate.

**Checks** (`ch1runs qa hours`): every boundary present; ts(B(T)) < T ≤ ts(B(T)+1); first block = last
block + 1; blocks never go backwards; blocks per hour between 50% and 100% of the 300 slots after the
Merge, and between 150 and 450 in the proof-of-work hours before it. The first four checks already fix
every B(T) exactly, so the last one only guards against gross anomalies; hours after the Merge with fewer
than 80% of slots filled are listed in the report. They are network incidents, not extraction errors: the
worst are the finality losses of 11-12 May 2023 and the client bug after the Fusaka upgrade on
4 December 2025, with about 70% of slots filled.

## Chunk 2: registry and lending events (R02 to R04)

**Modules.** `registry.py`, `logs.py`, `abi.py`, `events_aave.py`, `decode.py`, `multicall.py`.

**Registry** (`ch1runs registry`). For each market in `config/markets.yaml`:

1. checks that the market exists by the end of the window (a market deployed later is skipped);
2. checks that its `PoolAddressesProvider` still points to the configured pool and configurator, and
   warns if the oracle has changed (oracles are followed through events);
3. finds the provider's deployment block by binary search on `eth_getCode`;
4. reads every provider and configurator log from deployment to the end of the window;
5. lists reserves from `ReserveInitialized` (aToken, debt tokens, first rate strategy, listing block),
   drops from `ReserveDropped`, strategies from `ReserveInterestRateStrategyChanged` and
   `ReserveInterestRateDataChanged`, oracles from `PriceOracleUpdated` (and `AddressSet` for
   `PRICE_ORACLE`);
6. cross-checks each reserve's strategy at the end of the window; a strategy no event announced is
   registered from its own deployment block;
7. reads symbols and decimals, and warns if any reserve was listed before `extraction.history_start`.

Each address carries the block from which it is valid, so the address list for a month never changes
when the registry is rebuilt for a longer window. The registry also records the last block it covers;
`logs` and `state` stop with a message rather than run past it, since reserves listed later would be
missed.

**Raw logs** (`ch1runs logs`). For each market and month, one `eth_getLogs` filter over every address
valid by the month's last block. Block ranges adapt to the provider: a refused range is halved or cut to
the range the provider suggests, a sparse one is widened, and a single block that is still too large is
split by address. Logs are stored as returned (block number, transaction index and log index as
integers, hex lower-cased; a log flagged as removed stops the run), sorted by block and log index, and
checked for duplicates and for logs outside the query.

**Decoding** (`ch1runs decode`). Each log is matched by contract role and topic to the union of event
declarations from Aave v3.0 to the current aave-v3-origin main branch (plus GHO's tokens and proxy
events), then decoded with exact integers. Pool events go to R02; aToken and debt-token events to R03,
except their `Initialized` and proxy events; configuration, oracle, rate, initialisation and upgrade
events to R04 (long format, one row per changed parameter). Every row also keeps all its
arguments in `args_json`. Unknown topics and decoding errors are counted per month in
`reports/qa/decode/<market>/<month>.json`; the logs themselves stay in `source/`.

**Checks** (`ch1runs qa logs`): every market-month after deployment has raw logs and is decoded; no
decoding errors; unknown topics below 0.1% of logs; no market goes 24 hours without a log once it is busy, that is
from its first month with a log in at least half of its hours (a day-long gap then almost always means
an endpoint answered an empty list rather than failing; quiet weeks before a soft launch are not
counted).

**Not yet in R04:** the design's caller type (vote, steward, risk oracle). It needs the transaction
sender, which comes with transaction metadata (R13, chunk 6), and is joined on `transaction_hash`.

## Chunk 3: hourly contract state (R05)

**Modules.** `state.py`, `reserveconfig.py`, `multicall.py`.

**What it does** (`ch1runs state`). At every boundary T from 1 October 2023 (`extraction.state_start`),
it reads each reserve listed and not dropped at B(T), at block B(T), in two rounds of Multicall3
bundles with `allowFailure`:

1. `getReserveData`, `getReserveNormalizedIncome`, `getReserveNormalizedVariableDebt`,
   `getVirtualUnderlyingBalance` (v3.1 on), `getReserveDeficit` (v3.3 on), scaled supply of the aToken
   and the variable debt token, total supply of the stable debt token (up to v3.1), the aToken's balance
   of the underlying, and the provider's oracle;
2. the oracle's base currency unit and each reserve's price, and the rate curve from the reserve's
   strategy: `getInterestRateData(reserve)` for v3.1 strategies, or `OPTIMAL_USAGE_RATIO` and the slope
   getters for older ones (the interface found is remembered per strategy).

A read that does not exist in a version fails harmlessly and is listed in `failed_reads`. The bundles for
24 hours are sent together, in JSON-RPC batches of up to 50 calls; a bundle that fails as a whole is
split in half until the failing read is isolated. An hour that still lacks a core read (reserve data,
normalised income or debt, supplies, the aToken's balance) is read again, up to three times, before the
month is written.

**Checks** (`ch1runs qa state`): core reads succeeded; utilisation within [0, 1.05]; normalised income at
least the stored liquidity index; every active reserve has a price. The report adds utilisation
quantiles by reserve, for feasibility only.

## Chunk 4: Compound v3 and Sky (R06 to R09)

**Modules.** `comet.py`, `events_comet.py`, `sky.py`; the log fetcher now takes topic filters.

**Before it runs.** The hour index must reach back to 1 August 2022: `make chunk1` (or `ch1runs hours`)
adds the five months of 2022 and skips the rest. `comet-logs`, `comet-decode` and `sky-rates` stop with a
message if it does not (`comet-registry`, `comet-state` and `sky-state` do not need those months). The
endpoint must also keep blocks and receipts from before the Merge, which some providers have dropped
(history expiry, EIP-4444): `make smoke` probes block 15,400,000.

**Compound v3 registry** (`ch1runs comet-registry`). For each market in `config/markets.yaml`
(`compound_v3:`): checks that it reports the configured base token, finds its deployment block by
binary search on `eth_getCode`, and reads its collateral assets (`getAssetInfo`), symbols and decimals at
the end of the window; it stops if any of these reads fails, rather than write an incomplete collateral
list. Writes `registry/comet_markets.parquet` and `registry/comet_assets.parquet`. A market without code
by the end of the window is skipped.

**Raw logs** (`ch1runs comet-logs`). For each market and month from the market's deployment: all logs of
the market's contract, and the shared configurator's logs whose first indexed argument is the market
(topic filter `[any, market]`), fetched with the adaptive ranges of chunk 2 and stored together in
`source/comet_logs/`. Two guards against dropped history: blocks before the Merge are read again until
two answers agree (at most four reads), and the deployment block must contain the proxy's constructor
events; if the endpoint returns none there, the run stops when the market predates the Merge and warns
otherwise.

**Decoding** (`ch1runs comet-decode`). Market events go to `R06_comet_logs`, one row each: base supply,
withdrawal and transfer; collateral supply, withdrawal and transfer; absorptions; collateral purchases;
reserve withdrawals; pauses; approvals. Configurator events and the market's proxy events go to
`R06_comet_config_logs`, one row per changed parameter, as R04: `SetConfiguration` is compared field by
field (collateral by asset), `UpdateAsset` likewise, and every `Set…` and `UpdateAsset…` event gives one
row. Unknown topics and decoding errors are counted in `reports/qa/decode_comet/`. Configurator events
record what governance set; it takes effect when the market is upgraded (`Upgraded`, usually in the same
transaction).

**Hourly state** (`ch1runs comet-state`). At every boundary from 1 October 2023, two rounds of Multicall3
reads for all deployed markets at once: round 1 reads `totalsBasic`, `totalSupply`, `totalBorrow`,
`getUtilization`, `getReserves`, the base asset held by the market, the rate curve (kinks and per-second
slopes), `targetReserves`, the base price feed, and, for each collateral asset in the registry,
`getAssetInfoByAddress` and `totalsCollateral`; round 2 reads `getSupplyRate` and `getBorrowRate` at the
utilisation from round 1, and the prices. Output: `R07_comet_hourly_state` (market × hour) and
`R07_comet_collateral_hourly` (market × collateral × hour), one file per month for all markets. A read
that fails with return data is the contract's answer (`getAssetInfoByAddress` reverts with `BadAsset` for
collateral not listed yet); one that fails without data is a request that did not complete: it is named
in `failed_reads`, and the hour is read again, up to three times. Prices are the one read that reaches
outside the market (`getPrice` calls the asset's price feed, and reverts when the feed does or reports a
price of zero or less). A price read that fails without data is first asked for once more on its own,
outside Multicall3, and its hour is read again only if that fails too; a price the chain refuses, with
or without data, is recorded as `ap:reverted` (collateral) or `bp:reverted` (base asset) with a null
price, and the month's manifest lists such reads with what the revert said.

**Savings rates** (`ch1runs sky-rates`). Logs of the Pot (DSR) and sUSDS (SSR) over the whole hour index,
fetched with topic filters: the Pot's anonymous LogNote records of `file(bytes32,uint256)` with "dsr", and
sUSDS's `File` with "ssr". Each change is checked against the contract: the rate read at its block must
equal the new value, and the rate read at the block before gives the old value. Then both rates are read
at every midnight of the index (about 1,500 reads), and every move between two days must have a logged
change in between; the result is in the manifest. Output: `R08_sky_rate_changes`, rebuilt from the
stored logs while a change is unconfirmed or a move unexplained.

**Vaults and balances** (`ch1runs sky-state`). First, the pairs of holder and aToken to read: every
aToken Transfer to a holder in `config/markets.yaml` (`sky: holders:`) found in R03, from its block. Then,
at every boundary from 1 October 2023, one Multicall3 bundle: the DSR and SSR with their accumulators;
for each vault type in the config, the Vat's debt and ceiling, the configured urn's debt, the AutoLine's
ceiling rule and, for D3Ms, the hub's pool and plan; and each pair's aToken balance. Output:
`R09_sky_hourly`, `R09_d3m_hourly`, `R09_liquidity_layer_balances`; their manifests list the R03 files in
which each pair was found. Before reading, each configured urn's `ilk()` is compared with its vault type,
and the run stops on a mismatch.

**Checks** (`ch1runs qa comet` and `ch1runs qa sky`). Compound v3: every month after deployment has raw
logs and is decoded from the current raw file; no decoding errors; unknown topics below 0.1%; no
continuously busy market (a log in at least 90% of its hours once busy) goes 24 hours without a log,
thinner markets being reported only; every collateral asset named in the events is in the registry;
every read completes once a market has opened; one row per market and hour; three identities that hold
exactly on-chain: utilisation equals borrows over supply from `totalsBasic`, reserves equal base held
minus supply plus borrows, and both rates equal the curve read that hour at that utilisation; indexes
never fall; every collateral read (listing, total, price) completes; collateral rows are only ever added.
Prices the chain refused are listed in the report, not failed; a read that did not complete fails its
check, which names the months to rebuild.
Sky: every rate change confirmed by the contract; every daily move of the DSR or SSR since August 2022
has a logged change; savings rates read every hour; every hourly change has a logged change in that hour;
vault reads succeed; the D3M hub's pool is the configured one; each vault type's debt sits in its
configured urn; balance reads succeed. The report lists every rate change, the vaults' latest and largest
debt, and the holders' balances.

**Command.** `make chunk4` runs `ch1runs hours` and `ch1runs qa hours` (to extend the index if needed),
the six commands above in order, then both checks.

## Chunks 5 to 12 (planned)

* **5. Prices.** Binance monthly 1-minute files with their published checksums, Coinbase 60-second
  candles (R10); DEX swap prices, liquid-staking exchange rates, Pendle PT prices, BTC wrappers and
  Chainlink answers (R11); the exchange-price and on-chain-price checks.
* **6. Transactions and labels.** Token transfers out of withdrawers' wallets (R12) and transaction
  metadata (R13) from receipts or BigQuery; wallet labels with validity intervals (R15: contract or not,
  Safe, ERC-4337, EIP-7702 delegation, vaults, treasuries, exchanges, D3M, Liquidity Layer); governance
  payloads and the incident list (R18); optional Morpho Blue borrows (R19) for the pure-supplier check.
* **7. Ledger (D1).** Scaled balance changes by owner with the attribution rules (routers pass
  withdrawals back to their sender; transfers between wallets are not withdrawals; liquidations,
  repayments with aTokens and treasury mints are their own channels); supply reconciliation and the
  coverage check against BigQuery; the hand audit of 100 routed withdrawals.
* **8. Positions and wallet status (D2, D3).** Spells of constant position per wallet and reserve;
  pure-supplier status across the three protocols; the 50-hour pure-supplier check by `eth_call`.
* **9. Panel (D4 to D6).** Daily exposure shares, hourly returns with adverse and favourable parts, and
  the pool × hour panel with S1 and S2, outcomes, mechanisms and exclusion flags.
* **10. Freeze (G1).** The remaining checks, including the published figures; the data report;
  `ch1runs checksums`; deposit of data v2.0.
* **11. Confirmatory analysis.** The pilot with S1 blinded and the power simulation; registration of
  code and pilot-based numbers (G2); equation (1) once, falsification tests, randomisation inference,
  robustness with failed withdrawals (R14), replications; decision recorded (G3).
* **12. Secondary analyses and prospective run.** H1-S and H2 to H6 with backstops (R16), the Lido queue
  (R17), exit histories (D7), borrowing events (D8) and episode blocks (D9); in week 26 the frozen
  pipeline pulls 17 October 2026 to 31 March 2027 and runs equation (1) once; the reproducibility
  package in week 32.

## Module map (version 0.2.4)

| Module | Role |
| --- | --- |
| `config.py` | Reads `config/study.yaml`, `config/markets.yaml` and `.env` into frozen settings |
| `util.py` | Time helpers (UTC), month iteration, hex and address helpers, logging |
| `rpc.py` | JSON-RPC client: batches, rate limit in calls per second, retries, error classes, URL redaction |
| `storage.py` | Atomic Parquet writes, manifests, completeness checks, checksums for deposit |
| `timeindex.py` | R01 and `HourIndex` (block ↔ hour) |
| `abi.py` | Event and function signatures, log decoding, call encoding |
| `events_aave.py` | Event declarations by contract role for the Aave v3 family |
| `multicall.py` | Multicall3 `aggregate3` with failure isolation |
| `registry.py` | Markets, reserves, tokens, strategies and oracles from the chain |
| `logs.py` | Adaptive `eth_getLogs` (with optional topic filters) and the raw log table |
| `decode.py` | R02, R03 and R04 from raw logs |
| `reserveconfig.py` | Decoding of the reserve configuration bitmap |
| `state.py` | R05 |
| `events_comet.py` | Event declarations for Compound v3 markets and their configurator |
| `comet.py` | Compound v3 registry, raw logs, R06 and R07 |
| `sky.py` | R08 (savings-rate changes) and R09 (savings rates, vaults and balances, hourly) |
| `qa.py` | Checks and reports for chunks 1 to 4 |
| `cli.py` | The `ch1runs` command |
