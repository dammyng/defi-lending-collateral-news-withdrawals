# Pipeline: twelve chunks

The code is built in twelve chunks. Each chunk produces tables that the next ones read, ends with checks
that must pass before its tables are used, and maps onto the raw tables (R1 to R19), derived tables
(D1 to D9) and weeks of *Experimental design v2*. Chunks 1 to 7 have been run against Ethereum and pass
their checks: chunks 1 to 4 first; chunk 5 with versions 0.3.0 to 0.3.3 (Balancer's pools from 0.3.2,
Uniswap v4's from 0.3.3); chunk 6 from 0.4.0 (R13, transaction metadata from BigQuery, run in full on 17
October 2026) to 0.6.9 (Morpho Blue's borrows R19 and USDC and USDT issuance in 0.6.0, governance actions and
the incident list R18 in 0.6.1, wallet labels R15 in 0.6.2, and R12's transfers out of withdrawers' wallets,
run on 25 October); and chunk 7, the ledger D1, with 0.5.0 and 0.5.1 (22 October), hand audit included.
0.5.1 also stops pools charging more than 1% from setting prices (chunk 5). Chunk 8 (0.7.0), the Compound v3
debt, the position spells D2 and the wallet status D3, was run on 25 October and passes its checks, the samples
read from the endpoint included; its manual part, the hand checks of the 500 largest suppliers, is done
(`tools/hand_checks/`). Chunk 9 (0.8.0), the asset returns D5, the exposure shares D4 and the panel D6, was run on
25 October and passes its checks; 0.8.1 applies the decisions taken on its results. Chunk 10 (0.9.0 to 0.13.0) completed D6 and ended with the freeze of data v2.0 (G1) on 26 October 2026, git tag `data-v2.0`. Chunk 11 began with 0.14.0: notebooks to explore the frozen data, the blinding's secret and the blinded panel; it ended with G2 and G3 on 29 October 2026. Chunk 12 began with 0.26.0: the code of the secondary hypotheses H1-S, H2 and H4; 0.28.0 adds the wallets' exit histories (D7) for H3, and 0.29.0 H3's code.

| Chunk | Builds | Design tables | Weeks (gate) | Status |
| --- | --- | --- | --- | --- |
| 1 | Foundations (configuration, RPC client, storage, manifests, CLI); hour index | R1 | W1 | Run, checks pass |
| 2 | Market registry; raw logs; pool, token and configuration events for Aave Core, Aave Prime and SparkLend | R2, R3, R4 | W2 to W3 | Run, checks pass |
| 3 | Hourly contract state of every reserve in those markets | R5 | W3 | Run, checks pass |
| 4 | Compound v3 logs and hourly state; Sky savings rates; D3M and Spark Liquidity Layer | R6, R7, R8, R9 | W4 | Run, checks pass |
| 5 | Exchange prices (Binance, Coinbase) and on-chain prices (DEX, exchange rates, PT, BTC wrappers, Chainlink), with price checks | R10, R11 | W5 | Run (17 Oct 2026), checks pass (with 0.5.1's rule on fees, 22 Oct) |
| 6 | Transaction metadata (0.4.0); Morpho Blue borrows and stablecoin issuance (0.6.0); governance actions and incident list (0.6.1); wallet labels (0.6.2); transfers out of withdrawers' wallets (0.6.9) | R13, R19, R12 (issuance), R18, R15; R12 (transfers) | W3 to W6 | Run, checks pass (R12's transfers on 25 Oct 2026) |
| 7 | Ledger of balance changes with the attribution rules; supply reconciliation; attribution audit | D1 | W6 | Run (0.5.1), checks pass, hand audit done |
| 8 | Compound v3 debt; position spells and wallet status; pure-supplier check; manual checks of the 500 largest suppliers | D1 (Compound v3 debt), D2, D3 | W7 | Run (0.7.0, 25 Oct 2026), checks pass; hand checks done (into R15 with 0.6.8) |
| 9 | Asset returns and episodes; exposure shares and debt near liquidation; the pool × hour panel (state, outcomes, shocks S1 and S2, pool list); the design's index, spare-cash and published-figure checks | D4, D5, D6 | W8 | Run (0.8.0, 25 Oct 2026), checks pass; 0.8.1 rebuilds the shocks and the pool list |
| 10 | Where withdrawn funds go and the 5-minute timing (the rest of D6); data report; freeze of data v2.0 | D6, all | W9 (G1, Fri 11 Dec) | Done: data v2.0 frozen (G1) on 26 Oct 2026, git tag `data-v2.0` |
| 11 | Pilot with S1 blinded and power simulation; code frozen; equation (1) once; falsification, randomisation inference, robustness with failed withdrawals; replications | R14 | W10, W13 (G2, Fri 8 Jan), W14 to W16 (G3, Fri 29 Jan) | Done (0.14.0 to 0.25.0): notebooks, the blinding, the blinded panel, the pilot regression and power, and the confirmatory test with its falsification tests, checks on the errors and robustness set; data v2.2 frozen (29 Oct 2026), git tag `data-v2.2`; G2 passed (git tag `code-g2`) and G3 run, a Precise null (29 Oct 2026) |
| 12 | Secondary analyses (H1-S, H2 to H6) with backstops and the Lido queue; exit histories, borrowing events, episode blocks; prospective run; reproducibility package | R16, R17, D7, D8, D9 | W17 to W22, W26, W32 | Begun (0.26.0): H1-S, H2 and H4 registered (git tag `code-g2s`) and run once (notebook 05, 30 Oct 2026): H1-S significant against its prediction, H2 and H4 not significant; D7 built and frozen (0.28.0, git tag `exits-v1`); H3 registered (git tag `code-g2h3`) and run once (notebook 07, 30 Oct 2026): not significant |

Dependencies: 1 → 2 → 3; 4 needs chunk 1, and chunk 2's R03 for the balances in R09; 5 needs chunk 1
and the registries of chunks 2 and 4 (they name the assets to price), and its checks read R05 and R07; 6
needs chunks 2 and 4 (R13 covers the contracts of their registries and is checked against their stored logs;
R19 and R12's issuance part need only chunk 1; R18 needs R04, R06 and R13; R15 needs D1, from chunk 7, and
R06; R12's transfers need D1 and R13);
7 needs 2, 4 and 6; 8 needs 7, and R05, R07, R15 and R19 for D3; 9 needs 3 to 8; 10 needs every earlier chunk; 11 needs 10; 12
needs 11.

Gates bind: no pilot before G1, no confirmatory run before G2. They are internal milestones (decided on 26
October 2026): nothing is registered or published while the work is under way, each gate is recorded by a git
tag (and, for the data, by `CHECKSUMS.sha256`), and one replication package goes to OSF at the end. Chunk 11's
analysis code is written and tested on the pilot window only, and frozen at G2 before it touches the
confirmatory window. Chunk 12's secondary family follows the same rule, with a record and a tag of its
own, `code-g2s` (below).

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
split by address. A range the provider does not answer within the timeout (90 s) counts as refused and is
halved at once (from 0.4.2; before, it was sent up to eight more times first, which could take a quarter of an
hour a range). Logs are stored as returned (block number, transaction index and log index as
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

## Chunk 5: prices (R10 and R11)

**Modules.** `http.py` (downloads: rate limit, retries, a clear 404), `prices_cex.py` (R10),
`prices_onchain.py` (price sources and R11), `prices_balancer.py` (Balancer's pools and R11's Balancer
table, 0.3.2), `prices_uniswap_v4.py` (Uniswap v4's pools and R11's Uniswap v4 table, 0.3.3), `prices_usd.py`
(dollar prices by asset and hour, for the checks now and for D5 in chunk 9). Settings: `config/prices.yaml`
(what is priced, and from where; hours declared without a market) and `config/episodes.yaml` (14 named stress
episodes, left out of the agreement checks).

**Window.** From 1 September 2023 (`start` in `config/prices.yaml`), a month before the hourly state, so
that 24-hour windows exist from the first hour of R05; to the end of the extraction window.

**Exchange prices** (`ch1runs cex-prices`). Binance: for each configured spot pair (22) and month, the
1-minute kline file from data.binance.vision, checked against the SHA-256 published beside it (downloaded
again once if it differs; the run stops if it differs twice). Binance's spot files give times in
milliseconds to 2024 and in microseconds from 2025; both are stored as milliseconds. A minute written
twice with the same values is kept once; written twice with different values, the file is refused. A
month with no file (a pair not listed yet, or delisted) is stored empty with status `no file`, and asked
for again while the month ended less than 15 days before. Coinbase: 60-second candles for four products,
300 minutes a request (both ends of the window included); a minute without trades has no candle.
Binance's USDT prices are turned into dollars with Coinbase's USDT-USD and its BTC prices with Binance's
BTCUSDT (`dollar_conversion`). Output: `raw/R10_cex_prices/venue=…/symbol=…/month=…/`.

**Price sources** (`ch1runs price-sources`). Finds everything R11 reads and writes four registry files:

1. `price_assets.parquet`: every asset the lending registries name (Aave Core, Aave Prime and SparkLend
   reserves; Compound v3 collateral and base assets), with its class and sources from the config. An
   asset missing from the config is listed in the log and the checks; a Pendle PT is recognised by its
   symbol.
2. `price_pools.parquet`: candidate pools for each asset against each of its reference tokens (`refs`):
   Uniswap v3 pools from the factory's `getPool` (fees 0.01%, 0.05%, 0.3% and 1%) and Curve pools from the
   MetaRegistry (`find_pools_for_coins`, `get_coin_indices`). A pool that quotes several pairs of
   configured tokens (USDC against USDT and USDT against USDC, say) is one candidate per pair. The
   candidates are read at a sample of hours (every third month, and the last hour); one is kept if it
   ever held at least 5% (`keep_share`) of the two-sided value of its asset's deepest candidate and gives
   a price. A candidate's two-sided value is its balance of the asset plus its balance of the reference
   token at its own price, and counts only while it holds both tokens (each side at least 0.01% of the
   whole; see the dollar prices below). `--dry-run` reports how the pools kept would change and what that
   costs (below), without writing anything. The Curve function that answers is learnt once, at the last hour (`get_dy` with int128 or
   uint256 indices, or `get_dy_underlying` for a metapool), and asked at the sample hours only for a pool
   that answered neither there.
3. `pendle_markets.parquet`: each PT's market (among the first addresses to receive the PT, the contract
   whose `readTokens()` names it), its SY, the SY's asset and the expiry. A market whose asset or expiry
   could not be read is noted, left out of R11 and listed in the summary (`pt_unread`).
4. `chainlink_aggregators.parquet`: for each of the nine core feeds, the proxy's description (checked
   against the config; the run stops on a mismatch), its decimals and every phase's aggregator.

Each pool, rate getter and market is dated by its first block with code (binary search on `eth_getCode`,
from the day before the first price hour), so an hour never reads a contract that did not exist yet. The
file is rebuilt when the config, the registries or the end of the window change.

**Hourly on-chain prices** (`ch1runs onchain-prices`). At every boundary from 1 September 2023, at block
B(T), Multicall3 reads in bundles of 60 (Curve's `get_dy` costs far more gas than a storage read):

* each kept pool: its price (Uniswap v3: `slot0`, the marginal price; Curve: `get_dy` for a small amount:
  0.1 of a staking token, 0.001 of a BTC wrapper, 100 of a dollar token, 1 of anything else) and its
  balances of the asset and of the reference token (native ether through Multicall3's `getEthBalance`);
* each token's exchange-rate getter (`stEthPerToken`, `getRate`, `getExchangeRate`, `exchangeRate`,
  `convertToAssets`), and, for the five assets that Aave prices through a ratio adapter, the adapter's
  `getRatio()` (on the adapter Aave's oracle named the hour before; a small second round reads the new
  one where the oracle names another);
* each Pendle market's `_storage()`: the PT's price in the market's asset is
  exp(−lnImpliedRate × time to expiry ÷ 365 days) after the market's last swap, 1 from expiry; a market
  without a rate yet gives no price.

R11 keeps these reads as they are; which pool sets an asset's price each hour is decided from them in the
dollar prices (below). Months written by 0.3.0 also held a read-time ranking of the pools (`value_asset`,
`chosen`), which proved wrong (below); `onchain-prices` rewrites such months without it, with no new reads.

A read that comes back without data inside Multicall3 is sent again on its own: a value fills it, and an
"execution reverted" answer is kept as the chain's answer. A read that reverted is taken to revert again
for about a day (7,200 blocks) before it is sent alone once more, so a drained pool costs a call a day,
not one an hour. An hour in which at least half the reads came back without data failed as a whole and is
read again, up to three times. What still fails is named in `failed_reads`. Output: `raw/R11_onchain_prices/month=…/`, one row per source and hour.

A month is read again when the sources it reads change, with one exception (0.3.2): when only the pools kept
change, the month is updated in place. The rows of pools no longer kept are removed and only the pools added
are read, at every hour of the month. That holds when the month's other sources, and the description of
every pool it holds, are those it was read with: the sources key, rebuilt from the pools in the month's rows
and the current registry, must equal the one in its manifest; otherwise the month is read in full. Pool reads
are independent of each other, so a month updated this way holds the same rows as one read afresh. The
manifest records the update (`updated`: the key the month was read with, the pools added and removed).
`price-sources --dry-run` reports the months to update, the months to read in full (a pool kept before whose
description changed) and the pool-months to read.

**Balancer pools** (`ch1runs balancer-sources`, then `ch1runs balancer-prices`; 0.3.2). Uniswap v3 and Curve
lacked an eligible pool for some staking tokens for months while hundreds of millions of dollars of them were
supplied (osETH for most of the window, ezETH from May to November 2025, rsETH from July 2026), and Balancer,
where these tokens had large pools, was not searched; its v2 and v3 pools are now a third venue (how much of
the gap they close is for the run to show). They are read into a table of their own,
`raw/R11_balancer_prices/month=…/`, so that adding them left R11's months as they were, and they compete with
the Uniswap and Curve pools under the rule of the dollar prices (below).

* Discovery: every v2 pool from the v2 Vault's `TokensRegistered` events and every v3 pool from the v3 Vault's
  `PoolRegistered` events, up to the end of the index. A pool that holds an asset and one of its references
  is a candidate for that pair (several to a pool, as for Curve); a composable pool's own token is left
  out. A reference held as an ERC-4626 wrapper (Aave's waEthWETH or waEthUSDC in a v3 boosted pool: a token
  whose `asset()` is the reference) counts, valued at the wrapper's exchange rate (`convertToAssets`); a token
  the study prices as an asset in its own right (sUSDe, sDAI, pufETH) is never taken for one. The candidates
  are read at the sample hours of `price-sources` and kept by its rule, against the deepest pool of their
  asset on any venue (the kept Uniswap and Curve pools are read again at the same blocks). A venue whose
  contracts do not exist yet at the end of the index (v3 before December 2024) is left out; the search
  stops if a venue's quotes answer for none of its candidates that hold both of their tokens. `--dry-run`
  reports how the pools kept would change and what that costs; as in R11, a month whose only change is its
  pools is updated in place. Output:
  `registry/balancer_pools.parquet`.
* Hourly reads, at B(T), in bundles of 60: each pool's balances (v2 `getPoolTokens`, v3 `getPoolTokenInfo`)
  and swap fee (v2 `getSwapFeePercentage`, v3 `getStaticSwapFeePercentage`) and each wrapper's rate; then each
  candidate's quote, Balancer's own simulation of a swap of the same small amount as for Curve: v2
  `BalancerQueries.querySwap` (an exact amount in), v3 the Router's `querySwapSingleTokenExactIn`. The quote
  prices every pool type (weighted, stable, composable, boosted) by its own maths; like `get_dy` it is net of
  the swap fee, which is recorded in `fee` (millionths; for v3 the static fee, which a pool with a
  dynamic-fee hook does not charge).
* A v3 query runs only in a static call, which the Vault recognises by a zero `tx.origin`; every `eth_call`
  is therefore sent from the zero address (most clients' default when `from` is left out, not Nethermind's).
  A v3 query also leaves its swap in the Vault's storage for the rest of the call, so an hour's balances,
  fees and rates are read before its quotes. The Router is the first v3 Router (December 2024), used
  throughout: it exists from the first v3 pools, its successor (March 2025) changed nothing in the queries,
  and Balancer describes it as still safe to use.
* A quote the pool refuses with an error of its own (paused, not initialised, an amount beyond its limits)
  is named `price:reverted` in `failed_reads`: the pool's state, not a failed read. A revert without data, or
  one that refuses the call itself (`NotStaticCall`, queries switched off), is a failed read. Each month's
  manifest counts both.

**Uniswap v4 pools** (`ch1runs uniswap-v4-sources`, then `ch1runs uniswap-v4-prices`; 0.3.3). With Balancer
read, two staking tokens still lacked a market price for months while they were supplied in size: ezETH
from the Balancer v2 exploit of 3 November 2025, which left its only eligible pool below $10,000, and rsETH
from late June 2026, after the exploit of Kelp's bridge in April. By October 2026 their largest pools were on
Uniswap v4, which was not searched (DexScreener: ezETH/ETH, initialised on 23 April 2026, and rsETH/ETH, from
mid-May 2026, both without a hook).
v4 pools are read into a table of their own, `raw/R11_uniswap_v4_prices/month=…/`, and compete under the
same rule.

* v4 keeps every pool in one contract, the PoolManager: a pool is an id (the hash of its
  key: the two currencies, fee, tick spacing and hook), and the PoolManager holds the tokens of all pools
  together, so a pool's balances cannot be read. Its depths are therefore what its liquidity positions hold
  at its price, which is what a v3 pool's balances are, less its uncollected fees.
* Discovery: every pool initialised (`Initialize` events) with an asset and one of its references, up to
  the end of the index. Pools with a hook are counted and left out: a hook can take or add tokens in a swap
  or a change of liquidity, or keep the pool's liquidity elsewhere, so a hooked pool's holdings need not be
  its positions. v4's ether pools hold native ether (currency 0) rather than WETH, so ether in either form
  counts as the reference WETH or ETH, whichever the asset lists; the candidate names what the pool holds
  (ETH, priced as WETH). Every change of liquidity of the candidates' pools (`ModifyLiquidity`: range and
  amount of liquidity) is stored in `registry/uniswap_v4_liquidity.parquet`. Candidates are kept by the rule
  of `price-sources`, against the deepest pool of their asset on any venue (R11's and Balancer's kept pools
  are read again at the same blocks), in `registry/uniswap_v4_pools.parquet`. The search stops if the
  positions rebuilt from the events do not add up to a pool's own in-range liquidity at a sampled block, or do
  not match its ticks at the end of the index (every word of its tick bitmap, and each initialised tick's
  liquidityGross and liquidityNet): the endpoint's logs were incomplete. It also stops if StateView answers
  for none of the candidates. `uniswap-v4-prices` refuses a month that ends after the last block whose
  events are stored.
* Reading the events takes hours on a hosted endpoint (the PoolManager is one of the busiest contracts, and
  Infura charges 255 credits an `eth_getLogs`, against 3 million a day on its free plan). From 0.4.2 they are
  read a month at a time and each month is kept, as it is read, in `source/uniswap_v4_logs/kind=…/month=…/`
  (blocks before the hour index, if any, in one piece of their own), so a run stopped part way, for whatever
  reason (Ctrl-C, sleep, a lost connection, the endpoint's daily allowance), reads only the months not kept;
  a month is read again only if its blocks, the contract or the filters change (a new candidate pool, say).
  From 0.4.1 the search says how far it has got every two minutes. A search whose window,
  `config/prices.yaml` and assets are those of the last one reuses that search's pools and changes of
  liquidity (read from the chain up to the same block, and checked then) and decides again only which pools to
  keep, so running it again after `price-sources` or `balancer-sources` takes minutes; `--force` reads
  everything again, every month included (the remedy when the checks find events missing: months already kept
  are otherwise reused, gaps and all). It refuses Balancer's pools if `balancer-sources` has not run since `price-sources` last
  did, or ran with another `config/prices.yaml`, since the pools kept are judged against them.
* Hourly reads, at B(T), through Uniswap's StateView lens: each pool's sqrt price, tick and
  LP fee (`getSlot0`) and its in-range liquidity (`getLiquidity`). The price is the pool's marginal price, as
  for Uniswap v3; `fee` is the LP fee (millionths). The depths are the amounts the positions hold at that
  price: the liquidity of each range, summed from the events up to B(T), turned into the two tokens with
  Uniswap's own integer maths (TickMath and SqrtPriceMath, ported exactly and rounded down): token 0 for a
  range above the price, token 1 below it, both within it. The ranges around the current tick must add up
  to the pool's in-range liquidity; where they do not, the depths are left empty and the read is named
  `positions` in `failed_reads`.

**Chainlink answers** (`ch1runs chainlink-logs`). Every `AnswerUpdated` log of each feed's aggregators,
by feed and month. Output: `raw/R11_chainlink_answers/feed=…/month=…/`.

**Dollar prices** (`prices_usd.UsdPrices`). For each asset and boundary, in this order: its exchange price
(Binance, else Coinbase, in dollars); its DEX price, from one pool (Uniswap v3 or v4, Curve or Balancer), × the
reference token's dollar price;
for a PT, its price × its market asset's dollar price; for a yield token, its exchange rate × its
underlying's dollar price; for a pegged token, its peg's price. The exchange price at T is the close of the
minute that ends at T, or of the latest minute in the hour before T; a conversion rate (USDT or BTC into
dollars) is carried over a gap of up to 12 hours.

A pool may set an asset's price only if it holds both of its tokens, each side at least 0.01% of its value
at its own price, at least $10,000 in all, and charges at most 1% a swap (from 0.5.1). Among those, the one
that held the most, in dollars, 24 hours earlier sets the price; if none was eligible then, the deepest now
does. The first test keeps out a Uniswap v3 pool left at the edge of its price range (where it quotes 10^-39
or 10^38 of the true price) and an emptied pool; a pool that sellers have drained still holds something on
both sides and its price, a fire-sale price, is kept. The second keeps out dust pools, whose prices go stale.
The third keeps out pools too dear to trade in for arbitrage to hold their price near the market's (it moves
a pool's price back only when the gap exceeds the fee): 56 of the 139 Uniswap v4 pools kept charge more than
1%, and one charging 40% would have priced rsETH at 0.77 ether for an hour on 29 June 2026, 28% below its
other pool and its exchange rate. Ranking on the day before keeps a pool that sellers are draining as the
price source during a run.

0.3.0 ranked pools at read time by their value in units of the asset, with the reference side valued at
the median price of the asset's pools against that reference. With a single pool against a reference,
that median is the pool's own price, so a dead pool at the bottom of its range looked deeper than any
other (10^35 weETH for a pool holding 2), and was chosen: the first `qa prices` found weETH, tETH, FXS
and BTC.b priced at 10^-36 or 10^41 dollars.

**Checks** (`ch1runs qa prices`):

* the series that turn other exchange prices into dollars (`dollar_conversion`: Coinbase USDT-USD and
  Binance BTCUSDT) have a price at every hour of the window (checked from the second hour, whose minutes
  are the first downloaded), except during an outage of their whole venue: an hour in which no product of
  the venue has a price, for 24 hours at most (longer is more likely data never downloaded). Outages are
  listed; Coinbase had two, on 25 October 2025 and 8 May 2026;
* ETH, WBTC, USDC and USDT, the tokens most pools quote in, have a dollar price at every hour (from an
  exchange, a conversion rate carried over an outage, or a DEX pool);
* Binance and Coinbase within 0.5% in 99.9% of the hours outside named episodes, for each asset on both;
* every asset with $25m or more supplied at some midnight (Aave, SparkLend and Compound v3 together) has
  an entry in the config, and a market price in at least 99% of the hours in which the oracle prices it and
  $25m or more of it is supplied (at the last midnight), or in all of them but a day (24 hours). Until 0.3.1
  every hour the oracle priced counted, so an asset failed on months in which it was too small to matter
  (eBTC, unpriced from July 2026 with $5m to $7m supplied). Hours declared without a market and confirmed
  by the data (next) are not counted against the asset;
* hours declared without a market (`no_market` in `config/prices.yaml`: an asset, whole days, and why) are
  confirmed by the data wherever the asset is material: it has no route to a price but its pools (no
  exchange pair, rate times underlying, peg or Pendle market), every pool found for it is kept (the three
  searches keep every pool of a declared asset, whatever its share), and each kept pool that existed was read
  in full that hour, had a dollar price for its reference, and held less than $10,000 or only one of its
  tokens, or charged more than 1% (a pool whose read failed counts as judged only if one of its sides is known
  to be empty, or it charges more than 1%). A declared
  hour that cannot be confirmed fails the check. Confirmed hours also leave the base of the coverage check. Each span is listed with its hours (material, priced, confirmed,
  not confirmed), the largest pool holding both tokens in its confirmed hours and the asset's Uniswap v4
  pools with a hook (not read); the material hours still
  without a market price are listed in their longest spans (ten an asset) with the largest pool in each, the
  evidence for a declaration or for a venue still missing (0.3.3);
* none of those is 10% or more from the median of its market quotes (its exchange prices and the pools
  that may set its price) in more than 0.1% of the hours outside named episodes that have two quotes or
  more (a stale or broken pool);
* none of those is half or twice its oracle price, or further, in more than 0.1% of the hours outside
  named episodes (wrong units, an inverted price, a dead pool). Distances from the oracle of 10% or more
  are listed with their worst hours but not gated: oracles lag depegs (rsETH traded 20 to 30% below Aave's
  rate-based price after April 2026) and some go stale (GNO, MKR), so a market price far from the oracle
  is not by itself a data error;
* those that trade on exchanges or are stablecoins: median distance from the oracle under 1%;
* R11 and its Balancer and Uniswap v4 tables have every month, and no month of any has more than 5% of its
  rows with a failed read (the sources that failed most are listed; a quote a Balancer pool refused is not a
  failed read; a v4 pool whose positions do not add up to its in-range liquidity is);
* every month, each Balancer venue gives a quote in some hour, unless every quote it lacks while a pool holds
  both of its tokens was refused by the pool itself: quotes that all fail for the call itself (an endpoint
  that does not make v3 queries static, queries switched off) are failed reads, but a venue's rows can be
  too few for the 5% gate to see them. Quotes and refusals by venue and month are listed;
* every Chainlink feed answers at least every 25 hours, in every month.

The oracle is Aave Core's price where it lists the asset, else Aave Prime's, else SparkLend's (R05), else
Compound v3's (R07, turned into dollars through the market's base asset and Aave's price for it).
Distances are absolute differences of log prices. Each named episode is padded by 24 hours after its end.

**Command.** `make chunk5` runs `cex-prices`, `price-sources`, `onchain-prices`, `balancer-sources`,
`balancer-prices`, `uniswap-v4-sources`, `uniswap-v4-prices` and `chainlink-logs` in that order, then `qa
prices`. `cex-prices` needs no endpoint; the others need the hour index and the registries of chunks 2 and 4.
`balancer-sources` needs the pools that `price-sources` kept, and `uniswap-v4-sources` those of both (each
stops if `config/prices.yaml` changed since `price-sources` ran: any edit of the file, even of `no_market`,
makes `price-sources` and `balancer-sources` search again, though no month is read again unless its pools
change).

**Extending the window** (the prospective run). `price-sources` then samples the longer window, and a pool
may cross the 5% threshold that did not before, or fall below it. Months built already are then updated in
place (only the pools added are read) when only their pools change. To keep them exactly as they are
instead, run `onchain-prices`, `balancer-prices`, `uniswap-v4-prices` and `chainlink-logs` with
`--start-month` set to the first new month: each month's manifest records the sources it was read with (for
v4, the changes of liquidity up to its last hour too). Run `price-sources --dry-run`, `balancer-sources
--dry-run` and `uniswap-v4-sources --dry-run` first to see what would change.

**Not in this chunk.** Uniswap v4 pools with a hook; Fluid, Maverick, Ekubo and other venues; the 5-minute
reads of the shock hours that time depegs within the hour (chunk 9). See docs/decisions.md.

## Chunk 6: transaction metadata (R13; 0.4.0)

**Modules.** `bq.py` (BigQuery: the client, the cost guards and the job log), `tx_meta.py` (R13 and
`bq-probe`), `qa_tx.py` (its checks). Settings: `bigquery:` in `config/study.yaml` (dataset, location, list
price and cost limits); the Google Cloud project billed comes from `GOOGLE_CLOUD_PROJECT` in `.env`.

**What R13 holds.** One row per transaction in which a lending contract of the study emitted a log, or that
was sent to one. The lending contracts are the addresses whose logs chunks 2 and 4 store: every address of
the Aave Core, Aave Prime and SparkLend registries (pools, configurators, providers, oracles, rate
strategies, aTokens and debt tokens) and each Compound v3 market, with the configurator they share, from the
month each protocol's logs start (Aave and SparkLend from `history_start`, January 2023, although Aave Core's
contracts were deployed in December 2022; Compound v3 from `comet_history_start`, August 2022). Calls
sent to them that failed, and so emitted nothing, are therefore in, with status 0; failed calls made through
a router or a wallet contract leave a trace only in the traces, which R14 reads later. Each row has the
sender, the target, the method selector (first four bytes of the input), the value sent, the gas limit and
fee caps, the status, the gas used, the effective gas price (the design's gas price), the block's base fee,
the transaction type, the lending contracts' logs in it (log index and address) and the markets they belong
to. About 4.3 million transactions touched the pools of R02 and R06 from August 2022 to September 2026
(1.5 million with a withdrawal); aToken transfers between wallets add some more.

**Source.** Google's public Ethereum dataset on BigQuery (`bigquery.dataset`; Google's Blockchain Analytics),
as the design planned: one query a month (the SQL is in `tx_meta.py`). Its tables are views over tables
partitioned by month on `block_timestamp` and not clustered (the views' metadata shows neither; `bq-probe`
checks the pruning with dry runs), so every table is filtered on that column (and on the month's blocks
from R01, the same range the stored logs cover), and each table is read once: the month's logs of the
lending contracts, grouped by transaction; the month's transactions, joined to them in full (so that a
transaction BigQuery has logs for but no row is seen), plus those sent to a lending contract; their receipts
and blocks. Numbers come back as text, so that no type BigQuery uses can round them (a number written with a
decimal point or an exponent stops the build), and each transaction comes back once, with the number of rows
the joins gave it (`copies`: more than one means the dataset holds it twice). The answer is stored as
returned in `source/bigquery_tx_meta/month=…/`, its manifest recording the dataset, the SQL's SHA-256, the
blocks, the contracts' list's SHA-256 and the job (id, bytes processed and billed). A month is queried again
only if one of those changes (any edit of the SQL, even of a comment, the dataset, the month's blocks or its
list of contracts) or with `--requery`.

**Cost.** BigQuery bills every column a query names over every partition it touches, whatever it keeps;
the calldata (`input`, read for the selector) is the largest. The whole window is estimated at 2 to 4 TiB,
about $10 to $25 at the October 2026 list price of $6.25 per TiB (the first TiB each month free). Three
guards (`bq.py`): every query is dry-run first, free, and is not run if the estimate exceeds
`max_gib_per_query` (400 GiB); a command adds up its months' estimates before running any and stops above
`max_usd_per_command` ($40; `--max-usd` overrides it); and each job is sent with `maximum_bytes_billed` at
its estimate plus 10% (and at least 100 MB more, for BigQuery's minimum of 10 MB a table; never above
`max_gib_per_query`), so BigQuery fails it rather than bill more. Every job is appended to
`reports/bigquery/jobs.jsonl`, with its bytes billed and cost at list price, as soon as it finishes and
before its rows are downloaded, and its id is kept beside the month's answer (`job.json`) until the rows are
stored: if the download fails, or the run is stopped, the next run fetches the finished job's rows (BigQuery
keeps them for about a day; after that the month is queried again) instead of paying for the query again, and
a fetch that fails for another reason stops the run, keeping the record. Ctrl-C while a job runs cancels it (a
job that had finished all the same is recorded, so its rows can be fetched). `--dry-run` lists the months
whose rows will be fetched free, apart from the estimates.

**Building R13 from the answer** (free: no query). For each month:

1. *Logs, one by one.* BigQuery's lending logs are compared with the stored logs of chunks 2 and 4, by block
   and log index. A log BigQuery has and the stored logs lack means the endpoint missed it; one the stored
   logs have and BigQuery lacks is BigQuery's gap. Both are counted and the first 20 of each named in the
   manifest, with daily counts on both sides. The shared Compound v3 configurator emits events about every
   Compound v3 market; chunk 4 keeps those about the study's markets by their first topic, which the query
   cannot read without scanning every log's topics (the costliest column). So the receipts of the
   transactions in which BigQuery has a configurator log that the stored logs lack (a few a month) are read
   from the endpoint, and the topics decide: an event about one of the study's markets is a log the stored
   logs miss; any other is another market's, and is dropped, with any transaction left without a lending log
   (another market's governance). Direct calls to the configurator are not taken to touch a market.
2. *Gaps filled from the endpoint.* A transaction of the stored logs that BigQuery lacks, or whose
   transaction, receipt, block or any field R13 needs it lacks, or that it holds twice, is read from the
   endpoint (`eth_getTransactionByHash`, `eth_getTransactionReceipt`, `eth_getBlockByNumber`) and marked
   `source = rpc`. More than 2% of a month's transactions (and over 100) stops the build: a gap that wide is a
   problem with the dataset.
3. *A sample checked against the endpoint.* Twelve transactions a month, chosen by the hash of month and
   transaction (the same on every run), are read from the endpoint, and every field must equal BigQuery's,
   and every lending log BigQuery gives must be in the receipt; any disagreement stops the build and nothing
   is written for the month. The receipts read are a third copy of the logs: a lending log in one that the
   stored logs lack is counted as missing from them.
4. Each transaction's lending logs are the union of the three copies (less the configurator's other logs).

`tx-meta --force` rebuilds R13 from the stored answers; a month is rebuilt anyway when its stored logs
change (after `logs --force`, say), with no query.

**Commands.** `ch1runs bq-probe` (it needs the hour index and the registries of chunks 2 and 4, to know a
month's blocks and contracts) checks the credentials and the project, lists the four tables with their kind
and columns, checks that a month's filter on `block_timestamp` keeps each table's scan to that month (two
free dry runs a table, one month against the whole: the tables are views, whose metadata shows no
partitioning; from 0.4.3), that every column the query reads exists and that whole numbers are held in types
that do not round them (integer, numeric or text, not float), dry-runs one month's query (the last, or
`--month`), and runs one tiny query (block 17,000,000's time
and base fee, billed at BigQuery's 10 MB minimum) whose answer the endpoint must confirm; the report is in
`reports/bigquery/probe.md`.
`ch1runs tx-meta --dry-run` estimates every month (free, nothing written); `ch1runs tx-meta` runs them
(`--start-month`, `--end-month` for part of the window; `--max-gib` to query, oldest first, only the months
that fit in a free allowance, leaving the rest for a later run under another project: from 0.4.4); `ch1runs qa
tx` checks R13.

**Checks** (`ch1runs qa tx`): every month with stored lending logs has R13, built from the stored logs as
they are now; every transaction of those logs is in R13, once; no lending log found in BigQuery or in a
receipt is missing from the stored logs (no tolerance: a missing withdrawal is an error however busy the
day); daily counts of lending logs match BigQuery within 0.1% (the design's coverage check; BigQuery's own
gaps count against it); every month's sample was read in full; and three rules every
transaction obeys: one with lending logs succeeded, gas used is within the gas limit, and the effective gas
price is at least the base fee and, for transactions with fee caps (type 2 on), equals the base fee plus
min(priority cap, fee cap − base fee). The report lists the months (transactions, from the endpoint,
failed, logs on each side, gaps either way, GiB billed), the days whose counts differ and the logs missing
on either side.

**Set-up.** A Google Cloud project with billing; the gcloud CLI and Application Default Credentials
(`gcloud auth application-default login`); `GOOGLE_CLOUD_PROJECT` in `.env`; the client library
(`pip install -r requirements-bigquery.lock.txt`). README, "BigQuery (chunk 6)", gives the steps.

## Chunk 6, continued: Morpho Blue borrows (R19) and stablecoin issuance (R12; 0.6.0)

**Modules.** `morpho.py` (R19), `stablecoins.py` (R12's issuance part), `qa_sources.py` (their checks).
Contracts are in `config/sources.yaml`. Both read logs through the adaptive fetcher of chunk 2 with a
filter on topic0, so only the events used are fetched, month by month.

**R19.** Morpho Blue holds every market in one contract. A borrower's debt is its borrow shares: Borrow
adds them (to `onBehalf`), Repay takes them away (from `onBehalf`), and Liquidate takes the repaid shares
and any bad-debt shares written off (from `borrower`); nothing else moves them, and they are whole numbers.
So R19 gives every position exactly, with no index, from the CreateMarket, Borrow, Repay and Liquidate
events alone (the busier AccrueInterest, Supply and Withdraw are not fetched). At each month's last
boundary the build also reads the contract: every market's totals (`market(id)`) and the positions of up
to 25 of the month's borrowers (`position(id, borrower)`), drawn by hash so that the sample is the same for
anyone who runs it. R19 serves the design's check on pure suppliers (A4: Morpho Blue debt as a check);
chunk 8 decides how it enters D3.

**R12, issuance.** USDC's Mint and Burn, and USDT's Issue, Redeem and DestroyedBlackFunds (Tether's removal
of a blacklisted holder's balance, kept as its own kind), from `extraction.history_start`, for the
net-issuance control in the stablecoin pools. Each token's `totalSupply()` is read at the first and last
boundary of every month.

**Checks** (`ch1runs qa morpho`, `ch1runs qa issuance`): every month has its logs, rows and reads, built
from the current inputs; every log decodes; every read succeeded; at every month's end, each market's
borrow shares replayed from the events equal Morpho Blue's `totalBorrowShares`, and each sampled position
equals the contract's, exactly; no position goes below zero; every month after the first has borrows and
repayments; and each month, each stablecoin's mints less its burns (and destroyed funds) equal the change
in its total supply, exactly. A log the endpoint failed to return breaks one of these equalities.

**Commands.** `ch1runs morpho-borrows` (logs, R19 and the month-end reads; `--start-month`, `--end-month`,
`--force`), `ch1runs stablecoin-supply` (the same for R12's issuance part), then `ch1runs qa morpho` and
`ch1runs qa issuance`. Both are part of `ch1runs qa all` once built.

## Chunk 6, continued: governance actions and incidents (R18; 0.6.1)

**Modules.** `governance.py` (R18), with its checks in `qa_sources.py`. The governance contracts and the
accounts that change configurations without a vote are in `config/governance.yaml`, each with its source;
the incidents are in `config/incidents.yaml`.

**Governance events.** Each governance contract's logs are read once over the whole hour index, with a
topic filter: Aave's Governance v2 (to January 2024) and v3 (its core, which records proposals and the
payloads they send, and Ethereum's payloads controller, which creates, queues and executes them);
Compound's GovernorBravo and the Compound Governor that replaced it in February 2025; Sky's pause, whose
anonymous LogNote records when a spell is scheduled (`plot`, with its earliest time) and cast (`exec`);
and Spark's StarGuard (from late 2025), through which a spell releases a Spark payload with a deadline.
Block times come from the endpoint. Titles: Aave's from IPFS (the proposal stores the SHA-256 of its text,
whose address is CIDv0), Compound's from the first line of the description, a spell's or a Spark payload's
from its `description()`. An Aave text is asked for as a raw block (`?format=raw`, the trustless-gateway
format) from the gateways of `config/governance.yaml` in turn, and kept only if its SHA-256 is the digest on
chain, or, from a gateway that sends the file itself, if the file's one-block encoding has it; a text of
several blocks is followed link by link, each block checked the same way. So no gateway has to be trusted.
Six texts are read at a time. Each gateway is paced for all of them together: two requests a second at
first; a 429 rests it for as long as its Retry-After asks (30 s if it does not say) and halves its pace (to
one request every 30 s at the slowest), and 20 answers in a row speed it up by half again, back to where it
began. The text is then asked of that gateway again, up to six times. A gateway that asks for more than 15
minutes, or that cannot be reached five times in a row, is left out of the run, and one whose next request is
more than 5 s off is asked after the others. A node of one's own, listed first, is not paced so (20 a
second) and has 120 s to answer, the others 30 s. A timeout or any other answer moves on to the next gateway.
A failure is recorded with every gateway's answer, never fatal; after 25 in a row, or once every gateway is
left out, the rest wait for the next run, and `--retry-titles` tries the failed ones again. Titles are saved
every 50 and when the step ends, so a run that stops keeps them, and progress (with the time left at the pace
so far) is logged every 50 titles or 30 seconds.

**Proposals.** One row per proposal, payload or spell, with the time of each step. An Ethereum payload is
linked to the Aave proposals that sent it and takes the title of the one that executed it: a v3 proposal's
PayloadSent; under Governance v2.5 (November 2023 to January 2024), a v2 proposal's calls to
`forwardPayloadForExecution`, read from the calls it was created with. A payload that neither names is
linked to the proposal executed in the transaction that queued it (on Ethereum the payload is queued as its
proposal executes, with no bridge between them), if that transaction executed only one. The transaction
that executed a payload gives the markets and reserves it changed, from the actions table below.

**Who changed a configuration.** Every transaction with a configuration change (R04; Compound v3's
configuration events, R06; its pauses) gets a caller type. The first rule that applies decides:

1. `vote`: a governance decision was executed in the same transaction (Aave v2 `ProposalExecuted`, Aave v3
   `PayloadExecuted`, Compound `ProposalExecuted`, Sky `exec`, StarGuard `Exec`), whoever sent it. Permissionless
   execution by a keeper or anyone else is still the vote's change.
2. `deployer`: the transaction created a contract.
3. The transaction was sent to a contract that batches calls (Safe's MultiSend or MultiSendCallOnly, listed in
   `config/governance.yaml`): the targets of the calls it made, read from its input
   (`source/governance_batches.parquet`), are matched against the actors, and if those named are all of one
   type, that is the caller's. The Risk Council's signed Safe transactions, executed together by one of its
   members, are found this way. The sender only relays them.
4. The target (`to`), then the sender (`from`), is an actor in `config/governance.yaml`: a `steward` (a risk
   council acting through risk stewards within bounds a vote set), a `risk_oracle` (automated updates
   from a risk oracle, such as Aave's Edge injectors through Chainlink Automation), a `guardian` (emergency
   freezes, pauses, LTV cuts), `automation` (keepers running fixed rules, such as Spark's cap automator) or
   a `deployer`. Each actor carries its source and a confidence: `documented` (named so in the protocol's
   address book or registry, in its own configuration, or by Etherscan's verified contract name or public
   name tag) or `inferred` (from the account's own record).
5. `deployer`: the market's own admin contract (its addresses provider or configurator; Compound v3's
   configurator or the Comet's proxy admin, which its proxy's AdminChanged event names) was called directly
   within seven days of the market's first change: the set-up at launch.
6. Otherwise `unknown`, with the target, the sender and any batched calls' targets in `evidence`.

A change of interest-rate parameters is flagged (`rate_change`), because H4's slope at the kink depends on
who set it and when.

**Incidents.** A short list, coded by hand from public sources, for the episode blocks (D9): exploits,
oracle failures, depegs, custodial losses and failures of trading venues named in the design's stress
episodes, each with a trigger time to the minute, its first transaction on Ethereum where there is one, and
at least two sources. The rule for what is listed, and what is left as an episode only, is at the top of
`config/incidents.yaml`. The build reads each first transaction's block and time from the endpoint.

**Checks** (`ch1runs qa governance`): every governance contract's logs were read over the whole hour index
and R18 built from them; every log decodes; every contract has events (its address and topics are right);
each item's times are in order (created, queued, earliest time, executed, deadline); every transaction
that changed a configuration is in R13; every change of interest-rate parameters has a known caller; and
every incident has at least two sources, with its first transaction, if named, on chain within an hour of
its start. The report also lists caller types by market, the 30 busiest unidentified callers (to be named
in `config/governance.yaml`, with a source), the risk oracle's rate changes by reserve, executed Ethereum
payloads that no proposal sent, the incidents and the titles fetched.

**Commands.** `ch1runs governance` (logs, events, titles, actions, proposals, incidents; `--force`,
`--no-titles`, `--retry-titles`), then `ch1runs qa governance`. It needs R04, R06 and R13.

## Chunk 6, continued: wallet labels (R15; 0.6.2)

**Modules.** `labels.py` (R15), `qa_labels.py` (its checks). The registries and lists that name contract wallets
are in `config/labels.yaml`, each with its source. R15 needs the ledger (D1, chunk 7) and R06: it labels every
wallet that held a position, each owner in D1 and each account with a Compound v3 position in R06 (some 240,000 on
the real data).

**Reading code over time.** One eth_call reads the code of up to 380 addresses at a block. It carries a small
contract's creation code (69 bytes) followed by the addresses, and no `to`: the node runs the constructor on a
copy of the state and returns what it returns, here a count and, for each address, its EXTCODEHASH and the
first 32 bytes of its code. Nothing is deployed. The answer is returned as if it were the new contract's code, so
EIP-170 caps it at 24,576 bytes, hence 380 addresses. Where an endpoint refuses calls without `to`, the same
probe runs from an empty address given the probe's code by a state override (1,000 addresses a call). Before
anything is read, both forms are tried on three known addresses and checked against eth_getCode; a form that
disagrees is not used. A wallet's code is read at every month start from the month of its first event to the month
after its last (about 1.6 million reads, some 4,500 calls). Where the code differs between two month starts, every
day start of that month is read for the wallets that changed (one call for up to 380 wallets a day). Where the
wallet had events that day, a binary search over those events places the change between two of them, one call a
step. No code is one value whether the account exists or not (EXTCODEHASH keccak256("") or 0): before 0.6.6 a
new address coming into existence counted as a change of code, which was 77% of the changes on the real data
and most of the calls. A change undone within the same month is not seen. While a month's changes are located,
every probe answer is written to `source/R15_probe_answers/month=YYYY-MM.csv` as it comes and taken from there by
a run started again, so a run stopped part way loses nothing; the file goes once the month is written. The step
logs the months left, each stage of a month (the day starts, then each step of the searches between events),
a line a minute with the calls made and their pace, and each month's calls and time when it is written. So a
wallet's label is right at every event even when its code changed that day: a counterfactual Safe that received
aTokens before it was deployed, or an account that delegated by EIP-7702 between a deposit and a withdrawal.

**Naming the code.** A designator (0xef0100 and an address) is an EIP-7702 delegation, recorded with its
delegate. Each stretch of contract code is asked, at the last block it was read, through Multicall3:

* VERSION() and getThreshold(): a Safe; masterCopy() among Safe's singletons (safe-deployments) makes it
  `documented`, otherwise `inferred`;
* Maker's DSProxyFactory `isProxy`, and Instadapp's InstaList `accountID`: a proxy wallet;
* entryPoint() among the EntryPoints (v0.6 to v0.9): an ERC-4337 account;
* asset() with totalAssets(): an ERC-4626 vault (`inferred`).

An EIP-1167 minimal proxy is recorded with its implementation. A label in `config/labels.yaml` comes first (a hand
label names the owner: it sets an owner's kind, `exchange`, `treasury`, `d3m` or `liquidity_layer`, for every
stretch of the address, may make a stretch of contract code another kind of contract, and leaves the code's kind
of a stretch without code or with a delegation as it is; its detail comes before the code's own), then
the D3M and Liquidity Layer accounts of `config/markets.yaml`, then the recipients of a market's treasury mints
(D1); the code's own description stays in `detail`. Exchanges are not recognised automatically (an open
question for chunk 9); the 500 largest suppliers are checked by hand in chunk 8, and their labels go in
`config/labels.yaml`.

**Checks** (`ch1runs qa labels`): the wallets are those of D1 and R06 as they are now; every month start has
the code of every wallet active around it; every read succeeded; the probe agrees with eth_getCode on a sample
(20 reads with code, 20 without, and up to two changes a month); every change between two month starts is
located to the day, and to the event where the wallet had events that day; every stretch of contract code has
been asked what it is; every wallet has a label from before its first event to after its last; and the
configured D3M and Liquidity Layer accounts are labelled as such. The report counts wallets and their events by
type, Safes and ERC-4337 accounts by kind, and the most used EIP-7702 delegates. It also lists the 30 unnamed
contracts with the most events, with the implementations of the minimal proxies among them, to be named in
`config/labels.yaml` with a source.

**Commands.** `ch1runs labels` (`--force`), then `ch1runs qa labels`. Each month's reads are stored as they
are made, so a run that stops carries on where it stopped.

## Chunk 6, continued: transfers out of withdrawers' wallets (R12; 0.6.9)

**Modules.** `transfers.py` (the windows, the query, the answers and the four tables), `qa_transfers.py` (the
checks). The design's R12 holds the transfers of lent assets out of withdrawers' wallets within an hour of a
withdrawal, for the secondary outcome on where withdrawn funds go (another lending venue, an exchange, or
held); the decision of 24 October adds a hop, so that an exchange's deposit address can be told by its
forwarding to the exchange's own wallets. Which destinations are lending venues or exchanges is chunk 9's
(D6); R12 records the transfers.

**Withdrawals.** Those of the ledger (D1, channel `withdrawal`) from `state_start`, the pilot window's start,
so that a withdrawal routed through a gateway or router belongs to the wallet whose balance fell, each timed
by its block (R13). A withdrawal R13 lacks (none is expected) is timed from the end of its hour and marked.

**Windows.** Three kinds, each the transfers of one token out of one address after one log:

* *owner*: the withdrawn token out of the owner's wallet after the withdrawal's log, until an hour after its
  block's time (both ends included). One owner's windows for a token that overlap are searched as one, and
  each transfer is given back to every withdrawal whose own hour holds it;
* *receiver*: for funds paid to another address (Withdraw's `to`), that address's transfers of them later in
  the same transaction: where a router sent them (a transfer back to the owner is followed through the
  owner's window);
* *forward* (hop 2): for each address the funds reached (from either window, or paid to it directly), its
  transfers of the token within 24 hours of receiving them, after its first two receipts of the month. An
  address reached by more than five owners' funds in a month is a hub (a pool, a router, an exchange's own
  wallet) and is not searched; a deposit address serves one customer. The study's lending contracts are
  never searched.

Each window returns its first transfers only (100 per withdrawal of an owner window, at most 20,000; 100 for a
receiver window; 10 for a forward window) and one more, so that one cut short is marked `capped`.

**Source.** Google's `token_transfers` (Blockchain Analytics), partitioned by month on `block_timestamp`, not
clustered. Each month is scanned twice, once for the owner and receiver windows and once for the forward
windows, which need the first scan's answer (and the previous month's, for receipts on its last day). A scan
reads eight columns, not the transaction hash: a transfer is known by its block and log index. The windows go
as query parameters, packed (indexes into lists of wallets and tokens, offsets from the month's first block
and start): 4.3 to 5.2 MB for the busiest months' first scans, against BigQuery's request limit of 10 MB. A
window running into the next month is searched in both months, and each transfer is filed under its own
month. The answers are stored as returned, in `source/bigquery_transfers/hop=1|2/month=…/`, with the hash of
the windows they answer; the tables are built from them and rebuilt free when only the rules change; a
change in D1 or R13 that moves no window costs no query.

**Not followed.** Ether: WETH paid out as ether (by a WETH gateway, or Compound's bulker) leaves no token
transfer; ether moves are in BigQuery's `traces`, which R12 does not read. Such a withdrawal has its receiver
recorded and an empty receiver window. In D1, from October 2023 to September 2026, a third of WETH
withdrawals by count, about 9% by amount, were paid to the five contracts that received the most WETH on
behalf of other owners (the gateways among them), so the WETH pools' destinations are partly unobserved
(docs/decisions.md, 25 October).

**Checks** (`ch1runs qa transfers`): every month has its four tables, built from the current answers, D1 and
R13; every withdrawal is timed by R13, every receiver window searched, every amount stored; and a sample of
windows a month of each kind (chosen by hash, among those not cut short) read again from the endpoint with
`eth_getLogs`, up to the last hour boundary inside each window, gives the same transfers, recipients and
amounts as BigQuery, both ways.

**Commands.** `ch1runs transfers --dry-run` (the cost, free), `ch1runs transfers` (`--start-month`,
`--end-month`, `--max-gib`, `--max-usd`, `--force` to rebuild from the stored answers, `--requery`), then
`ch1runs qa transfers`. Months run oldest first.

**First full run** (0.6.9, 25 October 2026, on the Mac). The 72 scans, October 2023 to September 2026, billed
834.8 GiB (the dry run estimated 837), about $5.10 at list price, in 28 minutes. Of 1,447,501 withdrawals,
833,479 (57.6%; between 44% and 64% a month) were followed within the hour by a transfer of the withdrawn
token out of the owner's wallet, and 465,105 paid to another address by a transfer of it on in the same
transaction. 2,409 withdrawals' windows were cut short (0.17%; at most 285 in a month). The forward windows,
582,754 month by month (one that runs into the next month counts in both), found 1,640,136 forwards; 14,213
address-months were hubs, not searched. `qa transfers` passed: every month built from the current answers
and inputs, every withdrawal timed by R13, and 252 sampled windows (245 transfers) the same at the endpoint,
both ways. Rows of `R12_withdrawal_transfers` are withdrawal × transfer, so a busy wallet repeats its
transfers: in May 2026 one wallet's overlapping windows give 1.69 million of the month's 1.84 million rows,
from 86,231 distinct transfers. D6 is to count distinct transfers, or allocate each to one withdrawal
(chunk 9).

## Chunk 7: ledger of balance changes (D1; 0.5.0, revised in 0.5.1)

**Modules.** `ledger.py` (Aave Core, Aave Prime and SparkLend), `ledger_comet.py` (Compound v3),
`qa_ledger.py` (the checks and the sample for the hand audit). The tables are described in the data
dictionary (D1).

**What D1 holds.** One row per change in a wallet's balance from one token event: aTokens, variable and
stable debt tokens in the three Aave-family markets from each reserve's listing, and base-asset supply in the
five Compound v3 markets from their launch. Each row has the owner, the channel (deposit, withdrawal,
transfer, liquidation and the rest), the scaled change, the index, the balance after the transaction, the
counterparty, the contract the tokens were routed through, and the transaction's sender and target (R13).

**Aave family: balances to the unit.** Token events report amounts in tokens, net of the interest accrued
since the wallet's last action, so each wallet's scaled balance is rebuilt event by event from listing. How
amounts are rounded changed with Aave v3.5 (7 August 2025): to v3.4 a Mint or Burn implies its scaled amount
alone; from v3.5 its value is the difference of two rounded balances, so the new balance is solved from the
old one and the wallet's last index. Which rule a token follows is decided for each of its implementation
eras (from the `Upgraded` events in R04) by the events themselves: a transfer's scaled amount against its
token amount, and a Mint's or Burn's amount against the pool event's. A month whose verdict changes is built
again with every later one. Every event then checks the ledger: its `balanceIncrease` must equal the interest
the ledger's balance earned since the wallet's last action. GHO's debt token in Aave Core burns a discount on
accrued interest, recorded as channel `discount`, and from its first upgrade (AIP 308, 1 September 2023) a
repayment of the whole debt burns the whole balance; before it, it could leave a unit. Stable debt keeps a
principal that each Mint adds to and each Burn takes from.

**Channels and attribution.** A token event takes the channel of the pool event that follows it in the
transaction (the token events of a pool call precede the pool's event). Within a transaction, aTokens that
pass through an address are followed, first in first out, from the wallet whose balance fell to where they
end: a contract that receives aTokens and withdraws them passes the withdrawal back to the wallet they came
from (`routed_via` names the first contract), aTokens deposited for one address and passed on are the
deposit of the wallet that ends with them, and transfers through intermediaries are transfers between the two
ends. Liquidations are never netted. A Mint or Burn that no pool event explains is `unmatched`.

**Compound v3.** The supply principal changes only through Transfers of base with the zero address, for the
present value of the change at the index of that moment. No event carries the index, but R07 gives at every
boundary all that Comet's accrual uses (indexes, totals, last accrual, rate curve), so each hour is replayed as
the contract runs it, and checked against R07's next index: where it ends on it to the unit, eight or nine
hours in ten, every index of the hour is exact. An upgrade of the market within the hour (R06's configuration
table) switches the replay to the curve R07 reads at the hour's end, since an upgrade does not accrue and the
first accrual after it applies the new curve to all the time since the last one (0.5.1; before it, USDT's
index after such an upgrade on 9 May 2025 was 9.3 x 10^-7 off). Elsewhere the replay is scaled to meet R07's
index, or the rate is made to follow the utilisation the events imply, and an hour's last accrual always takes
R07's own index (set out at the head of `ledger_comet.py`). Each account carries how far its balance may be
off, and a whole exit is taken only when the amount is the balance's present value to 10^-8. Comet's first
implementation (USDC, August and September 2022) emitted no Transfer for the supply an absorption left the
borrower; that supply is taken from what R07's total supply base gained over the hour (0.5.1; four
absorptions, $2.68 to $8.02). Since a principal depends on every event since launch, R07 must start at each
market's launch: `extraction.comet_state_start` (1 August 2022) in config/study.yaml; `ch1runs comet-state`
reads the months before `state_start` that it lacks.

**Incremental builds.** Each month's files record a chain: the SHA-256 of the previous month's chain, of the
month's inputs (R02, R03, R13, R01; for Compound v3 R06 and its configuration table, R07 of the month and the
next, R07's collateral table, R13, R01) and of the
rounding of every implementation era in force. A month is built again when its chain changes, and so is every
later one; the others are skipped. `D1_state` keeps every balance at the end of each month, so a later month
starts from it. `--force` rebuilds everything.

**Commands.** `ch1runs comet-state` and `ch1runs qa comet` (first, for R07 from August 2022); `ch1runs ledger`
(`--market` for one market, `--force`); `ch1runs qa ledger`, which writes `reports/qa/chunk7_ledger.md`;
`ch1runs ledger-audit`, which draws the 100 routed withdrawals for the hand audit into
`reports/ledger/attribution_audit.csv` (once: a sample being checked is never drawn again) with instructions
beside it, and the top-up by router into `attribution_audit_routers.csv` (0.5.1): enough more of each of the
ten routers that carried the most routed withdrawals to have five of each checked (18 on the real data).

**Checks** (`ch1runs qa ledger`): every month of every market has its ledger, built from its current inputs
and the settled rounding; the wallets' scaled aToken balances sum to R05's scaled total supply at every hour,
exactly, and their scaled variable debt to R05's; every event's balance increase equals the ledger's; every
Mint and Burn matches a pool action; no balance below zero; every v3.5 event fits a scaled balance; every
rounding test fits one of the two rules; Compound v3: from one hour to the next, the gap between the
principals and R07's total supply base moves by no more than the error the ledger declares for the events in
between (`error_allowance`), so a missed or misread event of any size fails, and the gap stays within 10^-6
of the total supply base (both from 0.5.1, replacing a tolerance of 10^-5), and no principal is below zero
by more than its uncertainty; the 100 routed withdrawals checked by hand, all correct; and the top-up by
router, all correct. The report adds the reconciliation by reserve, the routers the most routed rows passed
through, and each token's implementation eras with their rounding and the evidence for it.

**Tried on the real data before release** (22 October 2026, with the files of the Mac copied to the build
machine). Aave Core (45 months), Aave Prime (27) and SparkLend (43): 1,692,814 reserve-hours of aToken
supply and as many of variable debt equal R05's exactly; no event's balance increase differs, none is
unmatched, no balance goes below zero. v3.5 is found at block 23,088,584 for every upgraded token of Core
and Prime (one month built again), SparkLend's tokens were never upgraded, and Prime's collateral-only
reserves (ezETH and tETH, whose index stays at one) take their rounding from the other tokens. Compound v3's
USDT, wstETH and USDS markets (launched in 2024, after R07 began): 86%, 92% and 91% of their hours with events
replayed exactly; the principals within 6 x 10^-9, 4 x 10^-12 and 4 x 10^-10 of R07's total supply base at
every hour; no principal below zero beyond its uncertainty. USDC and WETH wait for R07 from August 2022. The Aave build took about five minutes on the build machine, Compound v3
under a minute.

**First full run** (0.5.0, 22 October 2026, on the Mac). The Aave family reproduced the trial exactly
(1,692,814 reserve-hours of each kind equal to R05's; 452,702 routed withdrawals, the same random sample of
100). Compound v3 passed the tolerance of 10^-5 but showed what it hid: USDC up to 2.7 x 10^-6 apart in its
first weeks and two balances below zero beyond their uncertainty. Version 0.5.1 traces both (absorptions
without a Transfer in 2022, an index after an upgrade) and fixes them: rebuilt on the Mac's data with 0.5.1,
all five markets keep every hourly move within its allowance, the largest gaps 5 x 10^-10 (USDC), 2 x 10^-11
(WETH), 8 x 10^-12 (USDT), 4 x 10^-12 (wstETH) and 4 x 10^-10 (USDS), with no principal below zero.

## Chunk 8: position spells and wallet status (D2, D3; 0.7.0)

**Modules.** `comet_debt.py` (Compound v3 debt, built by `ch1runs ledger`), `positions.py` (D2),
`wallet_status.py` (D3) and `qa_positions.py` (the checks). The tables are described in the data dictionary.

**Compound v3 debt (D1_comet_debt).** A Comet stores each account's base balance as one signed principal,
and D1 follows its supply side. The debt side shows in no event of its own, so it is read from each
transaction's events: a Withdraw borrowed what it did not take from supply, a Supply repaid what it did not add
to supply (all of the debt, when a supply Transfer follows), an AbsorbDebt wiped the borrower's debt, and a
transfer of base whose two sides differ moved debt between them. Each change is principal at the borrow index
of its moment: the hour's replay of Comet's accrual (chunk 7) when it ends on R07's next indexes, or within
10^-9 of them, else a line between R07's two reads of the hour; R07's own index at the hour's last accrual. A
transfer whose borrowing or repaying side no Transfer names is kept as an amount no account holds, so that the
principals add up to R07's total borrow base at every hour. It is a table beside D1, so that D1 and R15, built
on it, stay as they were.

**Position spells (D2).** For each wallet and reserve, a row for every stretch over which nothing in the
position changes, from the end of the transaction that set it: the ledger's balances after the transaction
(scaled aTokens, scaled variable debt and stable debt's principal; Compound v3's supply and debt principals),
the collateral flag and the e-mode category from R02, and Compound v3 collateral from R06. Months are built in
order from each market's launch, each from the previous month's end state (D2_state), chained as the ledger is,
and cut at their ends so that each month is read on its own.

**Wallet status (D3).** For each wallet, runs of hours with one status, from `state_start`: whether it owed $1
or more across the eight markets at the hour's start (`has_debt`), at any transaction's end in the 24 hours
(`debt_24h`) or 30 days (`debt_30d`) before, hence whether it was a pure supplier (`pure`, the design's A4 with
the $1 floor of 25 October); whether it held Morpho Blue debt in the 24 hours before (A4's check); its R15
label; and the hour of its first supply in any of the eight markets (tenure). Debt is valued in dollars at the
markets' oracle prices and indexes at each transaction that changes it. D3 reads every market's D2 month by
month, with R05, R07, R19 and R15, and is rebuilt whole when any of them changes.

**Commands.**

```bash
ch1runs ledger            # builds D1_comet_debt beside D1 (the D1 months already built are skipped)
ch1runs positions         # D2 for the eight markets, then D3 (--market for D2 alone, --force to rebuild)
ch1runs qa positions      # the checks; the samples need the endpoint (ETH_RPC_URL)
```

**Checks** (`reports/qa/chunk8_positions.md`). Every month of D2 built from its current inputs, starting from
where the last ended, with no problems; the positions open at each month's end equal to the ledger's
balances then, wallet by wallet, exactly (D1_state; D1_comet_debt_state); Compound v3 collateral adding up to
R07's totals at every hour, but for what the market itself held (2022), which may change only across an
absorption or a sale; Compound v3 debt adding up to R07's total borrow base within 10^-5 at every hour; D3
built from its current inputs, its runs in order and its flags consistent; and, from the endpoint, samples
of D2 at month ends and the pure-supplier status both ways (docs/decisions.md says how they are drawn).

**Tried on the real data** (25 October 2026, on the Mac's data, in the desktop app's Linux machine with 3 GB of
memory). The Compound v3 debt took 38 seconds; D2, 287 market-months, about two minutes (at most 1.3 GB of
memory); D3, 36 months and two read before, about two minutes (1.7 GB); the offline checks, under a minute and a
half. Every position open at a month's end equals the ledger's, in all 287 market-months; Compound v3
collateral matches R07 in all 1,065,564 asset-hours, the USDC market holding 146,437,966 wei of WETH of its
own since September 2022; the debt principals are within 3.8 × 10^-6 of R07's total borrow base at every hour
(USDC, in its first days; WETH 1.6 × 10^-10, USDT 3.3 × 10^-12, wstETH 5 × 10^-13, USDS 2.8 × 10^-9). The trial
found and fixed two things before release: the 2022 USDC market's own collateral sales (WithdrawCollateral
from the market), which took a balance below zero, and the launch hours of the USDC market, where a line
between R07's reads put the debt 1.5 × 10^-5 off, which the replayed index (within 10^-14) mends. At the end of
September 2026, 43,545 of the 67,580 Aave-family suppliers above $1 (64%) were pure suppliers, holding 25.8%
of the $34.0bn supplied.

**First run** (0.7.0, 25 October 2026, on the Mac). `ch1runs ledger`, `positions` and `qa positions` reproduced
the trial, and every check passed, those against the endpoint included: the 30 Aave-family wallets and 18
Compound v3 accounts read at month ends agreed with D2 (balances, flags, e-mode exactly; principals within a
millionth), and all 100 wallet-hours of the pure-supplier check agreed both ways: the 50 called pure owed at most
$0.79 at any of the three hours read (the 20 holding debt under $1 included), the 50 with debt at least $2.41.
Of the pure suppliers' $8.8bn at the end of September 2026, $2.1bn was Sky's (its Liquidity Layer, in
SparkLend): without Sky, 6% of SparkLend's supply was pure.

## Chunk 9: asset returns, exposure shares and the pool × hour panel (D4 to D6; 0.8.0)

**Modules.** `returns.py` (D5 and the episodes), `emode.py` (e-mode categories over time), `exposure.py` (D4),
`panel.py` (D6's state, outcomes and pool list), `shocks.py` (D6's shocks), and the checks `qa_returns.py`,
`qa_exposure.py` and `qa_panel.py`. D3 gains `pure_strict` (`wallet_status.py`, rules 2). The tables are
described in the data dictionary; the decisions they rest on are the second table of docs/decisions.md (24 and
25 October 2026).

**Asset returns (D5).** One row per asset and hour: the market price at the hour's start from chunk 5's
dollar prices (an exchange, a DEX pool, a Pendle market, an exchange rate times the underlying, or a peg), its
log return over the hour, the protocols' oracle price and return, and the gap between them; the exchange
series that traces the asset within the hour (`path`), with its twelve 5-minute returns in D5_five_minute;
dollar stablecoins' distance from the peg; whether the asset is material ($25m supplied) and usable as
collateral (e-mode included). The episodes table adds to config/episodes.yaml the oracle incidents of the
design's rule: a material collateral asset 5% or more below its oracle for six hours in a row.

**Exposure shares and debt near liquidation (D4).** At 00:00 UTC every day, each borrower's positions (D2)
at the protocol's prices and thresholds; each debt split across its collateral by value × threshold (the
design's s). The day's positions, valued at market prices at 00:00 and moved by the hour's returns, give each
borrower's health factor at every hour's start, and so the share of each pool's debt that enters the 5% band,
liquidation or the underwater zone in the hour (once a day per borrower); the same at the oracles' prices.

**The panel (D6).** For every pool and hour: state at the hour's start (supply, borrows, utilisation, spare
cash, rates and curve, caps, flags, uncovered loss, rival rates, Sky's savings rates, net issuance), the
suppliers by group (pure, pure without the floor, pure without vaults, levered, Sky's accounts, treasuries)
with their counts, concentration and cover, the hour's flows and mechanisms, and the exclusion flags
(D6_state); the outcomes of each group over the next 1 to 168 hours (D6_outcomes); the shocks (D6_shocks: S1
with its placebo and checks, S2, the design's band, with into-liquidation, underwater, oracle and fill versions,
the clustered and volatility controls, the 5-minute bar). Shocks and outcomes are separate tables, joined only by
the analysis loader (the blinding). D6_pools classes the pools by the design's frozen rules, measured before each
enters, borrowing counting as on where the borrow cap allows $1m (decided 25 October, rows 27 to 30), and flags
those with fewer than 100 non-intermediated suppliers (left out of the primary sample since 0.22.0, and kept by
a robustness check).

**Commands.**

```bash
ch1runs positions         # D3 again, with pure_strict (D2's months already built are skipped)
ch1runs returns           # D5, D5_five_minute and D5_episodes (--month to build some, --force)
ch1runs exposure          # D4 (--market, --month, --force)
ch1runs panel             # D6_state and D6_outcomes, then D6_pools (built only when every market and month is)
ch1runs shocks            # D6_shocks
ch1runs qa returns        # and qa exposure, qa panel, qa shocks; qa positions again, for pure_strict
```

Each step skips the months already built from the same inputs, so a run cut short resumes where it stopped.
Chunk 9 calls no endpoint. From 0.12.0 `ch1runs panel` also reads R12 (for the group `pure_no_bots`, below), so it
runs after `ch1runs transfers`.

**Checks.** `qa returns` (`reports/qa/chunk9_returns.md`): every month current and complete, the episodes
current, a month built alone equal to one built with its neighbours, the material assets priced, no halving
or doubling outside episodes, and the 5-minute bars adding up to the hour's return in at least 99.9% of hours.
`qa exposure` (`chunk9_exposure.md`): every month current; shares summing to one per pool-day (the design's
check); each pool's debt equal to the protocol's own total, to 10^-9; the hourly zones shares; and the design's
hand check, the largest collateral of the main pools on five dates (`reports/hand_checks/d4_largest_collateral.csv`;
how to check it: `tools/hand_checks/README.md`).
`qa panel` (`chunk9_panel.md`), on D6_state, D6_outcomes and D6_pools: every month current, one row per pool
and hour; the design's spare-cash check (supply less borrows against the cash or virtual balance, within
0.01%); the design's index and rate check (R05's stored values against the last ReserveDataUpdated log, in
sample months); the design's published figures (Aave Core's WETH at 99.85% on 15 February 2026; Core's
available liquidity from $9.77bn to $5.75bn over 18 and 19 April 2026, and WETH's from $689m to $1.5m, from
Glassnode); balances adding up to supply and the groups partitioning them; utilisation in range; the outcomes
shares, growing with the horizon, empty exactly where their window runs out; the pool list against the design's
sample table. `qa shocks` (`chunk9_shocks.md`), on D6_shocks alone: every month current and complete; S1
recomputed apart from the build for the largest and random hours; the shocks in range, S2 missing exactly
where S1 is, the fill versions equal where nothing is unpriced, the 5-minute bar where it is founded; tables
of the pools missing S1 and of market against oracle S1.

**Tried on the real data** (25 October 2026, on the Mac's data in a copy outside its data folder, in the
desktop app's Linux machine with 3 to 4 GB of memory). D3 again: two minutes (1.7 GB); 72.8% of wallet-hours
pure, 66.7% without the floor. D5: 79 assets over 37 months, about 3 to 5 seconds a month; 14 named episodes
and 2 added by the rule (rsETH, 21 April to 1 May 2026, 248 hours, at worst 20.2% below its oracle; rsETH, 8 to
10 May, 44 hours, 7.0%). D4: about four minutes for Aave Core's 36 months and a minute and a quarter for the
rest. D6: about five minutes for Aave Core, one for Aave Prime and SparkLend, two and a half for Compound v3
(at most 1.5 GB); the shocks, 40 seconds. The four checks of chunk 9 took 10 to 60 seconds each and pass. The published
figures: WETH at 99.86% at 03:00 on 15 February 2026; $9.770bn and $5.764bn, and WETH's $689.7m and $1.52m.
Glassnode's total covers ten reserves (inferred: the seven the article names, with LINK, rETH and cbETH, the
market's first reserves), and its hours, labelled by their start, end an hour later: WETH's $689m at "17:00"
is R05's at 18:00. Spare cash matched supply less borrows within 0.01% in every pool-hour but those of three pools,
whose differences are steady or tokens beyond the accounts (docs/decisions.md, known gaps). D6_pools (0.8.1): 64
pools, 12 lending, 15 low-utilisation, 35 neither; the design placebo too thin to use (8 non-intermediated
suppliers in SparkLend DAI before entry, against the design's minimum of 200). The check without pools of fewer
than 100 such suppliers keeps 8 lending pools and 3 low-utilisation ones (Aave Core's WBTC, LINK and wstETH).

**First run** (0.8.0, 25 October 2026, on the Mac): every check of chunk 9 passed, as in the trial. 0.8.1 applies
the decisions taken on the results (S2 the design's band; the pool rules): `ch1runs shocks` builds D6_shocks again
(rules 3), `ch1runs panel` builds D6_pools again (the months of D6_state and D6_outcomes are skipped), then
`ch1runs qa panel` and `ch1runs qa shocks`.

The trial found and fixed, before release: S2 first built from the oracles' prices at 00:00, which put a
depegged asset's gap back to zero at every midnight, with unpriced assets standing still in dollars and every
re-entry counted (docs/decisions.md, second table, row 22); after the fix, more than 10% of a large pool's
debt entered liquidation in 13 pool-hours of ether and bitcoin pools against 6 of stablecoin pools (the 5%
band, 61 against 28; first build, 92 against 9 and 534 against 33); every month's first hour without balances
(a month's D2 opens its positions after that hour's block; the hour is now read from the month before);
Compound v3 balances at the stored index, which lags the total supply by up to 7 × 10^-4 between accruals
(now at the index accrued to the block); shocks rows for pools before their listing; and S1 at zero rather than
missing on days a market had no exposure shares at all.

## Chunk 10, begun: round trips and the 5-minute timing (0.9.0)

**Round trips.** Flash loans run through the pools: a wallet deposits and withdraws the same amount in one
transaction, or withdraws and puts back. In the pilot window $172.8bn of the $173.3bn withdrawn from Aave Core's DAI
pool came back in the same transaction, and 71% of Core's WETH withdrawals. From 0.9.0 (rules 3 of D6_state and
D6_outcomes; docs/decisions.md, 26 October 2026) a withdrawal counts only net of what the same wallet deposits back
in the same pool and transaction, a deposit net of what it withdraws again, everywhere: the outcomes, the hour's
flows and the hours of cover. D6_state keeps what was netted (`withdrawn_round_trips`); `qa panel` recomputes it
from D1 in sample months.

**The 5-minute timing.** The design's check counts withdrawals from the 5-minute bar of the hour's largest adverse
move on. D6_outcomes' `outflow_24h_from_bar` holds twelve shares per pool, hour and group: the k-th counts the
withdrawals from bar k of hour t to the end of hour t + 24, each wallet's up to its balance at the start of hour
t. Withdrawals are placed by their blocks' times (R13, now one of D6's inputs); the analysis takes the bar from
D6_shocks' `adverse_bar`, so the outcomes still never read the shocks.

**Tried** on the trial copy for Aave Core, November 2023 (pilot window): 4.7 seconds, 0.5 GB. DAI's withdrawals fell
from 25.27bn to 28.4m tokens net (25.24bn of round trips), and the uncapped 24-hour outflow of its pure suppliers from
at most 540% of their balance to 4%; the capped outflows of DAI, WETH, USDC and USDT changed in one to three hours
each. No withdrawal lacked a block time.

**Commands.** `ch1runs panel` (every month again, as the rules changed; D6_pools after it), then
`ch1runs qa panel`. D6_shocks does not change.

## Chunk 10, continued: where withdrawn funds go (D6_destinations; 0.10.0)

The design's secondary outcome: where withdrawn funds go within an hour. Each withdrawal of D1 from
`state_start`, net of same-transaction round trips, is followed through R12's transfers and its funds classed as
`lending`, `exchange`, `swap`, `held`, `unidentified` or `unobserved` (docs/decisions.md, 24 to 26 October 2026;
the classes and the counting in docs/data_dictionary.md). D6_destinations has one row per pool, hour and group with
withdrawals; it is an outcome table and reads no shock.

**What is recognised, and from what.**

* Exchanges: the wallets they publish (R12_exchange_wallets), read from files kept in `<data>/reference/` with
  their SHA-256 and the time they were saved: the DefiLlama-Adapters repository (GitHub, DefiLlama/
  DefiLlama-Adapters, Code → Download ZIP; its CEX adapters, `cex/` and the projects that use its CEX helper,
  list each exchange's Ethereum wallets), and the two lists its adapters fetch when they run rather than list:
  Binance's proof-of-reserves addresses (`binance_por_address.json`, the JSON its adapter reads from
  binance.com's `bapi/apex/v1/public/apex/market/por/address`) and Bybit's monthly proof-of-reserves file
  (`bybit_por_<YYYYMM>.csv`, the CSV its adapter reads from api2.bybit.com). Exchanges that publish no list,
  Coinbase among them, stay unidentified. Their deposit addresses: an address that forwarded withdrawn funds to
  such a wallet within a day (R12's second hop; D6_deposit_addresses), checked by hand on 50
  (tools/hand_checks/README.md).
* Lending venues, vaults and DEX pools: by what each contract answers when asked once at the extraction's last
  block (R12_destination_probes: an ERC-4626 vault's `asset()`, an aToken's underlying, a cToken's underlying and
  comptroller, a Comet's base token, a pool's two tokens and factory, Curve's and DODO's tokens), with the study's
  own markets from the registries. Routers, aggregators, settlement contracts, Morpho Blue and the WETH gateways,
  which no answer reveals, are named in `config/destinations.yaml`, each with the page it was checked against.
  `qa destinations` lists the contracts not recognised that received the most, to add there.

**Read on 26 October** (the files in `~/ch1-data/reference/`): DefiLlama's adapters list 1,643 Ethereum addresses of
83 exchanges (OKX 238, Bitget 83, KuCoin 61, Kraken 15 among them; addresses in commented-out lines, 110 of OSL's,
are left out; Binance, Bybit and Bitstamp fetch theirs when run), Binance's list 38 (its hot wallets 14 to 18
included) and Bybit's 135: 1,816 addresses of 85 exchanges. Of R12's 1.64 million forwards, 67,950 went to these
wallets from 24,041 other addresses: D6_deposit_addresses.

**Tried** on the Mac's data on 26 October, before the probes (every contract counted as unrecognised): the 36
months of Aave Core, Aave Prime and SparkLend in about two minutes, at most 2.8 GB (May 2026). Of the $649bn
withdrawn net of round trips, 8.6% is unobserved, all of it WETH paid out as ether (37% of WETH withdrawn, 67% of
pure suppliers' WETH), and 39% of what went to lending venues went back into the same pool: two open questions
(docs/decisions.md). No withdrawal lacked its window.

**Ether (0.11.0; decided 26 October, 1a).** WETH that Aave's gateways and Compound's bulker paid out as ether
is followed through the owner's own payments of ether within the hour: R12's third scan, of BigQuery's
`transactions` with `receipts` (`ch1runs transfers --ether`; ether.py). Its candidates are the withdrawals of WETH
paid to an address that sent no WETH on in the transaction; D6_destinations follows the payments of owners that
send transactions themselves (R15's plain and EIP-7702 accounts) and leaves a contract's ether unobserved. `qa
destinations` checks, from the endpoint, that the gateways paid the owners on a sample of 100 withdrawals. Expected
at about 6 GiB a month, 210 GiB for the 36 months, inside a free TiB: dry-run first (free), scan after 1 November:

```bash
ch1runs transfers --ether --dry-run          # free: what the scan would read, month by month
ch1runs transfers --ether --max-gib 900      # from 1 November: oldest months first, up to 900 GiB this run
ch1runs destination-probes                   # reads the recipients of ether that no token reached
ch1runs destinations                         # every month again (offline)
ch1runs qa destinations                      # with the endpoint: the sample of gateway calls
```

**Commands**, in order:

1. `ch1runs exchange-wallets` (offline; again whenever a file in `<data>/reference/` changes);
2. `ch1runs destination-probes` (endpoint calls: one code probe for every address that first received withdrawn
   funds, some 250,000, and the questions above for the contracts among them; a few thousand `eth_call`s, about
   ten minutes; again only for the new addresses when R12 grows);
3. `ch1runs destinations` (offline: D6_deposit_addresses, then every month of D6_destinations; `--month` to limit);
4. `ch1runs qa destinations`, which writes `reports/qa/chunk10_destinations.md` and, once,
   `reports/hand_checks/d6_deposit_addresses.csv`.

**Run** on the Mac on 26 October (0.10.0): 248,080 addresses probed (58,805 contracts, 13,930 EIP-7702 accounts);
24,041 deposit addresses; 625,512 rows; every check of the data passed, two of the checks themselves were wrong
(0.10.1: months before a market existed, and burns to the zero address). 0.10.2 applies the decisions taken on
the run (2a, 3a): a class `same_pool`, converters and redemption queues as swaps, and bots, bridges, Sky's
contracts and flash lenders named and counted apart within `unidentified`. Of pure suppliers' $222bn withdrawn, net of
round trips: 10.5% to lending venues, 18.5% to exchanges, 5.6% swapped, 13.9% held, 43.6% unidentified and 8.1%
unobserved. The 30 contracts not recognised that received the most took $98.6bn: MEV bots ($45.6bn, nine
contracts, six labelled so on Etherscan), Sky's AllocatorBuffer ($11.5bn), venues and swap contracts that answer none of the probes' questions
(named in the config from 0.10.1), converters at par, redemption queues, bridges and flash lenders (open
questions).

**Run with the ether** on the Mac on 26 October (0.11.1): R12's ether scan covered the 36 months (148,287
candidates, 102,362 with a payment of ether within the hour, 176,379 payments; about 5.4 GiB a month), and in the
sample of gateway calls all 98 that could be read paid the owner. Of pure suppliers' $222.5bn withdrawn, net of
round trips: 9.2% to other lending venues, 2.5% back into the same pool, 19.2% to exchanges, 7.8% swapped, 15.0%
held, 44.5% unidentified and 1.9% unobserved (8.1% before the ether was followed). Of all that was unidentified
($266bn, every group), the named MEV bots took 17.2%, contracts not recognised 23.4%, accounts 43.9% and burns
7.9%. The hand check of the deposit addresses: 50 of 50 read `deposit` (the pass rule: 45); every check passed.

**The bots' wallets (0.12.0; decided 26 October, (a)).** The confirmatory sample stays the pure suppliers; the
falsification test for G2 estimates β without the wallets linked to the MEV bots that `config/destinations.yaml`
names (bots.py). D6_bot_links lists the bots, the accounts that sent the transactions creating them (each bot's
`creator`, from Blockscout, with the transaction), and funders: wallets whose withdrawal was paid to a named bot,
or that sent the withdrawn token or ether to one in the block of the withdrawal. A payment in a later block does
not count: 1,448 of the 1,641 wallets that sent withdrawn funds to the bots paid one that also fills 1inch Fusion
orders, most of them once or twice, while the 103 that paid a bot in the withdrawal's block carried 98.8% of the
dollars. D6's group `pure_no_bots` (D6_state's `pure_no_bots_balance`, D6_outcomes' and D6_destinations' rows)
leaves out the bots and creators, and a funder in the months in which it is known as one from another month; `qa
panel` checks that D6_bot_links is current and lists, pool by pool, the share of the pure balance it leaves out.
`ch1runs panel` and `ch1runs destinations` build D6_bot_links first; both rebuild every month (rules 4 and 5):

```bash
ch1runs bot-links                            # D6_bot_links, offline, in seconds (panel builds it too)
ch1runs panel                                # every month again: the group pure_no_bots
ch1runs destinations                         # every month again
ch1runs qa panel                             # and qa destinations
```

**Run** on the Mac on 26 October (0.12.0): 103 funders (32 seen in one month only); `qa panel` and `qa
destinations` pass. The group leaves out 2.4% of the pure balance (dollar-hours; Aave Core's USDT 2.2%, USDC
3.1%, WETH 4.8%), but 10.4% of pure suppliers' withdrawals by value ($23.1bn of $222.5bn) and 18.6% by number.
In the lending pools the bots' wallets hold 2.6% of the pure balance and make 9.3% of the pure suppliers' capped
24-hour outflow (Core's USDT 9.4%, USDC 10.6%, WETH 5.4%; Prime's WETH 25.5%), which averages 2.28% of the pure
balance. Measured on the outcome side only: no shock was read.

## The data report and the freeze (G1; 0.13.0)

The design's gate G1: "passing all eleven [checks] freezes data v2.0", with a data report (W9). `ch1runs report`
(report.py) writes `reports/data_report.md` and `.json` from what is already there, reading no table: the QA
reports, the manifest of every file, the hand checks' worksheets and docs/decisions.md. It sets out:

* the design's eleven checks, each with the QA checks that carry it (supply reconciliation: `qa ledger` and `qa
  positions`; indexes and rates, spare cash and the published figures: `qa panel`; coverage: `qa hours`, `qa
  logs`, `qa comet` and `qa tx`; attribution: `qa ledger`; pure suppliers: `qa positions`; exchange and on-chain
  prices: `qa prices`; exposure shares: `qa exposure` with the hand check of the largest collateral; time: `qa
  hours` and `qa tx`), met only when all of them pass and their reports are current;
* every QA report: pass or fail, and stale when a file it checks was built after it was written (every report
  records when it was written from 0.13.0; before, the file's own time);
* the hand checks against their pass rules: the routed withdrawals, the pure suppliers, the largest collateral
  (no row `no`, and a row with figures for each of Aave, SparkLend and Compound v3) and the deposit addresses (45
  of 50);
* every table: files, rows, size, months, when it was last built and by which version, and whether a QA report
  checks it; the commits that built the data, and the files built from a tree with uncommitted changes;
* the open questions and known gaps of docs/decisions.md.

It exits 1 until every QA report passes and is current, the eleven checks are met and the hand checks pass. The
freeze, in order:

```bash
ch1runs qa all                       # every check again, on the data as they are (some read the endpoint)
ch1runs report                       # reports/data_report.md: "Ready to freeze: yes"
ch1runs checksums                    # <data>/CHECKSUMS.sha256: every file hashed again against its manifest
shasum -a 256 ~/ch1-data/CHECKSUMS.sha256 ~/ch1-data/reports/data_report.md
git tag -a data-v2.0 -m "Data v2.0 (G1): CHECKSUMS.sha256 <hash>, data_report.md <hash>"
```

The tag ties the code to the data: the checksums name every file, and the report the checks they passed. From
0.25.0 `ch1runs report` and `ch1runs checksums` refuse to write over a report or checksums that a data tag records
(`report.refuse_frozen`); `--force` writes them all the same, and the data are then frozen again under a new tag.

## Chunk 11, begun: notebooks, the blinding and the blinded panel (0.14.0)

The analysis is written as notebooks (`notebooks/`, run in VS Code; `notebooks/README.md` says how to set them up),
each cell doing one job, on a small package that holds the code they share (`src/ch1runs/analysis/`). Its
packages (pandas, matplotlib, DuckDB, the notebook kernel) are installed apart from the pipeline's
(`requirements-analysis.txt`); the pipeline and its tests do not need them.

* **Exploration** (`01_explore.ipynb`, `analysis/data.py`, `analysis/style.py`). DuckDB views over the frozen
  Parquet files (the pools, the panel's state and outcomes, the destinations, the bots' wallets, the episodes, the
  wallet status, the ledger, the wallet labels, the tokens), read where they are. The notebook looks at the pools,
  their size, utilisation, spare cash and rates, who supplies them, the flows, who withdraws (the largest wallets
  from the ledger, net of same-transaction round trips, with the share they put back within 24 hours), the
  outcome, the shocks, the episodes, where withdrawn money goes and the wallets. The shocks are not among the
  views: `data.shocks_alone()` reads them on their own, and the notebook never joins them with the outcomes.
* **The blinding** (`analysis/blinding.py`, `ch1runs blind` or `02_blinding_and_panel.ipynb`; decided on 26
  October 2026, (b)). One secret whole number of days, drawn once (and again on 27 October 2026, after a flaw
  had shown the first: docs/decisions.md), uniformly between 30 and 153, by which every
  column of D6_shocks is moved forward, for all pools together, circularly within the analysis window, until G2.
  The number and a salt are kept in `<data>/blinding/s1_shift.json`; their SHA-256 goes into
  `docs/blinding_fingerprint.txt`, committed and e-mailed to the supervisors the day it is drawn. `ch1runs blind
  --check` (or the notebook) checks that the secret still matches it.
* **The blinded panel** (`analysis/panel.py`, `load_panel`). The only code that puts outcomes and shocks side by
  side: one row per pool and hour of a window (pilot, confirmatory or prospective) for a class of pools or a list
  of them and a group of suppliers, with the variables of equation (1) (`y`, `s`, `u10`, `s_u`, `s2`, `s2_u`,
  `s_prev24`, `s_prev24_u`, `y_prev24`, `y_prev168`, `log_balance`, `own_depeg`, `net_issuance_24h`), the fixed
  effects' keys (`hour_utc`, `pool_month`), the exclusion of A6 (`excluded`: from a freeze, a pause or a change to
  the pool's supply or borrow cap to 24 hours after it, as the design writes it, 0.20.0; `excluded_wide`, the same
  around any configuration change R18 records, for the robustness check) and two flags (`u_above_99`,
  `before_entry`). It moves the shocks by the secret
  number of days within the hours in which each pool has them, its gaps staying where the data have them
  (`blind_shocks`, 0.17.1: a gap moved with the shocks would show the number), computes S1's 24-hour sum and
  the 24-hour volatility again from the moved S1, refuses a pool with shocks in fewer than 174 days of the window
  (0.17.2: its shocks could wrap round to within three weeks of their own hours), stops if the secret no longer
  matches the fingerprint, and unblinds only once the repository has the tag `code-g2`.

Run on the Mac's data on 26 October 2026 (Python 3.11, the pinned packages): notebook 01 runs in about 20
seconds, and notebook 02 builds the pilot panel of Aave Core's lending pools (17,568 pool-hours, 17,188 kept, and
16,516 since 0.17.1, which leaves each pool's first week without shocks; the pools enter the sample on 1 April
2024, so the entry rule does not apply to the pilot), its secret drawn in a scratch copy of the data folder, not
the real one. To come in chunk 11: the pilot regression and the power simulation (notebook 03, below), the code
frozen at G2, then equation (1) once.

**The robustness outcome and data v2.1 (0.15.0).** Notebook 01 showed that much of what is withdrawn comes back
within a day (decided on 26 October 2026, (b); docs/decisions.md): D6_outcomes gains `outflow_24h_kept_out`, the
24-hour outflow without what each wallet puts back into the same pool in the hour of a withdrawal or the 24 after
(each deposit to the wallet's earliest withdrawals still open, first in first out, once), each wallet's counted up
to its balance at t, its window running to t + 48 (`Events.put_back`). The blinded loader takes it as `y` with
`load_panel(..., outcome="outflow_24h_kept_out")`. D6_state and D6_outcomes now carry digests of their own, so
`ch1runs panel` rebuilds D6_outcomes alone and leaves D6_state (and so D6_pools) as they are; `qa panel` checks the
new outcome (within [0, the 24-hour outflow], empty exactly where its 48 hours run past the data) and recomputes
what was put back, pool by pool, from D1 apart from the build in sample months. Tried on a copy of the Mac's data
on 26 October 2026: the rebuild took about nine minutes (D6_state untouched, D6_pools skipped), `qa panel` passes
(15 of 15; the recomputation agrees in all 382 sample pool-months), and over October 2023 to September 2026 the
pure suppliers' mean 24-hour outflow keeps 38.5% of itself in Aave Core USDC (1.12% of 2.90%), 73% in Core USDT,
83% in Core WETH, 68% in Aave Prime WETH and 88% in Compound v3 USDC. The data are frozen again as data v2.1, the
same steps as G1:

```bash
ch1runs panel                        # D6_outcomes rebuilt: "built (outcomes only)"; D6_pools skipped
ch1runs qa panel
ch1runs report                       # "Ready to freeze: yes"
ch1runs checksums
shasum -a 256 ~/ch1-data/CHECKSUMS.sha256 ~/ch1-data/reports/data_report.md
git tag -a data-v2.1 -m "Data v2.1: D6_outcomes with outflow_24h_kept_out; CHECKSUMS.sha256 <hash>, data_report.md <hash>"
```

**The pilot regression (notebook 03, 0.16.0).** Equation (1) on the blinded pilot, written in parts, each
reviewed before the next. Part 1 takes out the hour and pool-month fixed effects by alternating projections and
checks the coefficients against dummy variables on one month; part 2 computes the Driscoll–Kraay errors (Bartlett
kernel, 48 hours) and fixed-b critical values; part 3 is randomisation inference (`analysis/randomisation.py`;
decided on 27 October 2026): S1 and its 24-hour sum shifted by every whole number of days that leaves them 30 days
or more from their true alignment, for all pools together and circularly within the window, the estimation run
again on each, and β's t placed among the results. Run on the Mac's data on 27 October 2026, with S1 blinded, so
that every coefficient on a shock is noise, again after the number was drawn again, and on 28 October with A6 as
the design writes it: 16,791 pool-hours kept; the smallest effect of interest is β = 0.00173 (0.00145 for the
robustness outcome); β's Driscoll–Kraay standard error is 0.00165, so the 95% interval's half-width is 1.9 times
the smallest effect of interest; the 5% critical values are 1.995 (fixed-b) and 1.603 (the 123 shifts), and β's
spread across the shifts is about its median standard error (0.00152 and 0.00151). With the number drawn first the
standard error was 0.00135 and the shifts' critical value 1.87: both move with where the shocks sit, as does the
bandwidth check, which now has β's standard error still rising at 48 hours. The notebook runs in about 30 seconds.

**Power (notebook 03, part 4, 0.17.0).** The design's power simulation (decided on 27 October 2026), on the
estimator as a module (`analysis/estimation.py`, the code to be registered at G2). `analysis/power.py` reads the
realised S1 and utilisation of the confirmatory window from D6_state and D6_shocks only and keeps them inside a
`Simulation`; outcomes are made as β × S1 × U plus the pilot's residuals laid down a week at a time, and equation
(1) without its outcome-based terms is estimated on them with the fixed-b critical value of the confirmatory
window (1.971). Run on the Mac's data on 27 October 2026: power at the smallest effect of interest is 100% and the
minimum detectable effect 0.15 times it, so the widening rule leaves the primary sample as it is (Aave v3's eight
lending pools, 150,428 pool-hours since 0.20.0 made A6 the design's rule). Three sensitivities move the minimum
detectable effect to between 0.30 and 0.41 times: the confirmatory window's own spread of noise (larger than the
pilot's in every pool but the WETH pools), three times the noise in the 1% of hours with the largest adverse moves,
and the robustness outcome. β's precision spreads over about 229 effective days, not a dozen episodes, and leans
on the two USDS pools (67%): both are open questions before G2 (docs/decisions.md). The notebook runs in about 100
seconds.

**The confirmatory test (notebook 04, part 1, 0.18.0).** The test registered at G2 and run once after it
(`analysis/confirmatory.py`): β's 95% interval on Aave v3's lending pools with the fixed-b critical value; H1-P, the
low-utilisation pools' response at their mean utilisation, φ + β × Ū, shown equivalent to zero if its 90% interval
lies inside ±0.00173; the pre-shock placebo, equation (1) with its outcome-based terms taken 25 hours earlier;
randomisation inference's p; and the decision rule, with the cases the design's table leaves open decided on 27
October 2026. Until G2 only the pilot runs, blinded (`check_window`). The registered sample now leaves out the
hours above 99% utilisation (A5), and a regressor with no variation left once the fixed effects are out is left
out and named. Rehearsed on the Mac's data on 27 October 2026: about 35 seconds, Inconclusive, as noise must be. H1-P
is the binding condition: on the confirmatory window, with the pilot's noise, its two one-sided tests succeed 78%
of the time if the response is exactly zero (section 7; 80% before 0.20.0's A6), an open question before G2.

**The falsification tests (notebook 04, part 2, 0.19.0).** The design's table of falsification tests
(`analysis/falsification.py`), each reported beside the decision rule, which reads none of them: equation (1) with
the favourable move and its product with utilisation added (good news); with utilisation 30 days earlier and its
product with S1 (a lasting trait); with the placebo of collateral elsewhere and its product with utilisation
(`analysis/elsewhere.py`: the market's collateral that backs less than 1% of the pool's debt, decided with the
author; it joins the shocks before the blinding moves them); with the rate gaps to the other two protocols and to
Sky's savings rate, each also × S1 (β beside β without them); β without the bots' wallets and without contracts;
and β for each destination of the next 24 hours' withdrawals (D6_destinations). SparkLend's DAI and USDS and H1-S
are not run. Rehearsed on the Mac's data on 27 October 2026, blinded: the notebook runs in about 50 seconds. Three
readings were decided with the author on 28 October (docs/decisions.md): the placebo, which moves with S1 in the
stablecoin pools (correlation 0.61 to 0.84; 0.30 in WETH), is read on the WETH pools; yield-chasing is read on a
check with the outside rates themselves, since the registered gaps hold the pool's own rate, which moves with
utilisation; and the destinations are read as out of lending (exchanges and held) less another lending venue, 41%
of the withdrawals going to unidentified addresses. The bots' wallets hold 0.01% of the pilot's pure balance and
3.0% of the confirmatory window's.

**The checks on the errors and the robustness set (notebook 04, part 3, 0.20.0).** The design's checks on the
errors (`analysis/inference.py`): a wild bootstrap over days with the null imposed (Webb's weights, 9,999 draws,
each computed in the space of days), two-way clustering by pool and day read against Student's t with one fewer
degrees of freedom than pools, β without each episode (D5_episodes, newest first: the rsETH exploit of April 2026
and the two oracle-gap episodes after it come first), and β's error at 24, 48, 96 and 168 hours. The robustness
set (`analysis/robustness.py`), one change at a time, each on the pool-hours the sample rule keeps with it: five
outcomes, six shocks, six samples, two groups and S1 without each collateral that backs 10% or more of some pool's
debt (`analysis/variants.py`, with ETH's realised volatility in place of S1; both joined to the shocks before the
blinding moves them); A2's split of utilisation into its level at the month's first hour and the changes from
borrowing and from supply; and S1's variance left by the fixed effects, from D6_shocks alone. Four choices were
decided with the author on 28 October (docs/decisions.md): the collateral left out, A2's split within the
pool-month, ETH's volatility in place of S1, and A6 as the design writes it, freezes, pauses and cap changes, the
wider exclusion of 0.14.0 becoming a robustness check (in the confirmatory window it removes 8.8% of Aave v3's
lending pool-hours against A6's 1.3%). Rehearsed on the Mac's data on 28 October 2026, blinded: about 75 seconds,
every β noise. β's standard error is 0.00173 by day and 0.00126 both ways (critical value 3.18 with four pools);
at a week's bandwidth the interval is 12% wider; no episode falls in the pilot; without WETH among the collateral
β's error doubles. S1 keeps 30% of its variance after the hour effects in the pilot (40% in the confirmatory
window), carried by about 50 effective days (220 of 913).

**Three choices before G2 (0.21.0).** Settled with the author on 29 October 2026 (docs/decisions.md). The hours
of cover divide spare cash by the median day's withdrawals over 24 (`analysis/panel.py`): the design's median
hourly withdrawal is empty in most pools and made tiny by dust where it is not, while the daily median is defined in
every hour of every lending pool but Prime USDS and Spark PYUSD. The two-way check reports the largest of its
formula's error and the one-way errors (in the pilot the error by day, 0.00173, against the formula's 0.00126). The
pre-shock placebo with utilisation 25 hours earlier is reported beside the one the override reads. And the design's
reason for fixed-b critical values is reworded: β's precision spreads over a few hundred days, not a dozen episodes.

**The primary sample and H1-P's part (0.22.0).** Decided with the author on 29 October 2026, before G2, from
supplier counts and a simulation that reads no outcome (docs/decisions.md). The primary sample is Aave v3's lending
pools with 100 or more non-intermediated suppliers before entry, Core DAI, USDC, USDT and WETH and Prime WETH
(`analysis/estimation.py`), and every lending pool the robustness check: kept in, the two USDS pools would carry
67% of β's precision with a handful of suppliers. On the primary sample power at the smallest effect of interest
is 94% and the minimum detectable effect 0.78 times it (63% and 1.21 times with three times the noise in the worst
1% of hours), β's precision spread over five pools and about 156 effective days (so the design now says about
150, not a few hundred). H1-P counts through its override alone, on every low-utilisation pool, and its equivalence
is reported with the narrowest band its 90% interval shows (`analysis/confirmatory.py`), on all of them and on the
three with 100 or more suppliers: with no response the two one-sided tests at ±0.00173 would succeed 78% of the
time on all eleven, half of whose precision lies in pools of few suppliers, and 1% on the three, while the override
catches a response of that size 82% of the time (false alarms 1.6%). The robustness set's sample rows, A1's
diagnostics and the narrower groups' shares follow the primary sample.

**The secondary horizons and the replications (notebook 04, part 4, 0.23.0).** The design's evidence beside the
registered test (`analysis/replication.py`), none of it read by the decision rule: β at 1, 6 and 72 hours with 24
beside them, each at a bandwidth of twice its horizon, as a table and a figure (with 12 and 48 hours since 0.24.0:
the figure spans the design's 1 to 48 hours at five points, not every hour; below); the
replication on SparkLend's and Compound v3's lending pools together, by the primary sample's rule, with the design's
rule (the primary β's sign and a 90% interval that excludes zero) and its power on the confirmatory window from the
pilot's noise, 69% at the smallest effect of interest; Compound v3's paused pools left out of their whole episode;
and the second look, every market's lending pools together, read only after an Inconclusive outcome. Rehearsed on
the Mac's data on 29 October 2026, blinded: every β noise; the replication's standard error nearly four times the
primary sample's in the pilot. The notebook now runs in a little over two minutes.

**R14: the withdrawals that failed (0.23.0).** A withdrawal sent straight to a pool that failed is in R13; one made
through a router, a gateway or a wallet contract left no log and is a call inside its transaction. `failed.py` reads
them from BigQuery's `traces`: the calls, at any depth, to each Aave-family Pool with `withdraw` and to each Compound
v3 market with `withdraw`, `withdrawTo` or `withdrawFrom`, kept when the call failed or its transaction did, with
the transaction's sender and target (`transactions`, `receipts`), in the months in which a lending or
low-utilisation pool passed 95% utilisation (31 of 36: the design's rule saves little). The names it reads in
`traces` come from the table's metadata (free), and the revert data, which names each error, only with
`--revert-data`. Tested on a fake BigQuery and its SQL on DuckDB; `ch1runs failed-withdrawals --dry-run` prices
each month before anything is billed. Its months from September 2025 on scan 203 to 328 GiB each (359 with the
revert data), so `max_gib_per_query` is 400 GiB since 29 October (200 before). Run on 29 October with the revert
data: 36,000 calls, 18,956 of which failed themselves; 6.28 TiB billed ($39.28 at the list price). From 0.23.2
(rules 2) a reason is read only for a call that failed, with `Panic(uint256)`'s code and the known custom errors
named (`ERRORS`).

**A5 and the horizons of 12 and 48 hours; data v2.2 (0.24.0).** Both decided with the author on 29 October 2026
(docs/decisions.md). D6_outcomes gains the outflow over 12 and 48 hours, so that notebook 04's figure (section 25)
spans the design's 1 to 48 hours at 1, 6, 12, 24 and 48, with 72 beside them; and A5's outflow wanted,
`outflow_24h_with_failed`: the 24-hour outflow with the withdrawals that failed for want of cash added, from R14
(`failed.cash_failures`: an Aave-family Pool's `Panic(0x11)`), each wallet once in the window at its largest
attempt, net of what it withdrew from the window's first attempt's hour on, up to its balance at t, a router's call
counted for its sender when the router holds nothing in the pool; `outflow_24h_with_failed_strict` keeps only the
attempts above the hour's spare cash, netted from the same first attempt in the window (0.24.1: netted from its own,
it stood above the other in 92 rows, which `qa panel` caught). The robustness set reads both, and the hours above
99% kept with the first. R14 enters the outcomes' digest of the Aave-family markets and D6_state's digest keeps its
horizons, so the rebuild touches D6_outcomes alone (the last took about seven minutes), and R14 has to be built
before it: from scratch, `ch1runs panel` runs before `failed-withdrawals` (which reads D6_state) and again after it.
The data are then frozen again, the same steps as G1:

```bash
ch1runs failed-withdrawals --force   # R14 by its rules 2 (0.23.2), from the stored answers: no query
ch1runs panel                        # D6_outcomes rebuilt: "built (outcomes only)"; D6_pools skipped
ch1runs qa panel
ch1runs report                       # "Ready to freeze: yes"
ch1runs checksums
shasum -a 256 ~/ch1-data/CHECKSUMS.sha256 ~/ch1-data/reports/data_report.md
git tag -a data-v2.2 -m "Data v2.2: R14; D6_outcomes with 12 and 48 hours and A5's outflows; CHECKSUMS.sha256 <hash>, data_report.md <hash>"
```

Frozen on 29 October 2026 from 0.24.1's code (0f91343), once `qa panel` passed: git tag `data-v2.2`,
`CHECKSUMS.sha256` 92cead0ecb59fbc9aba49f2f827182918ca230faa7f940e76e5c84e329282b43 (7,306 files),
`data_report.md` dbe4959788a1a7ebaf604fc886e4a4fbe491638ea4e0ab597f0465752182eabb.

**R14's checks (0.25.0).** `ch1runs qa failed` (`qa_failed.py`, reports/qa/chunk11_failed.md) checks R14 as frozen
in data v2.2: its months are the design's (those in which a lending or low-utilisation pool passed 95% utilisation,
and no other); each is built from its stored answer under the current rules, and every answer is the code's query
(its SQL for one of the column layouts `traces` can have, the dataset, every market's pool and selectors, the
month's bounds) with the revert data; no row is malformed, every row is a failed withdrawal, and only a call that
failed itself has revert data and a reason; and A5's reading holds on the Aave-family Pools: the calls that failed
with `Panic(0x11)` and stated an amount asked for more than D6_state's spare cash at the hour's start at least half
the time, and each of the owner's own refusals (health factor, balance, a zero amount, the LTV) at most a tenth of
the time where it has 20 such calls. Its tables pool the months by protocol and cause; nothing is shown by pool or
hour. The data report counts it (`chunk11_failed`) from the next freeze; data v2.2's, frozen, does not.

## Gate G2: the registered analysis (0.25.0)

The design registers the analysis code and the pilot-based numbers at G2. Nothing is published while the work is
under way, so G2 is a git tag, `code-g2`, and a record the tag carries, `docs/g2_record.json` (`analysis/g2.py`):

* the data: the data tag whose message records the data folder's CHECKSUMS.sha256 (data-v2.2), its commit and the
  two SHA-256s;
* the blinding's fingerprint, which the number and salt must match at unblinding;
* the registered test as the code states it: the windows; equation (1)'s terms, β's term, the fixed effects, the
  Driscoll-Kraay errors at 48 hours with fixed-b critical values, the 5% level; the primary sample (Aave v3's lending
  pools with 100 or more non-intermediated suppliers before entry, the hours above 99% utilisation and A6's
  exclusions left out); H1-P (its override on every low-utilisation pool, its equivalence reported); the pre-shock
  placebo; randomisation inference (every whole-day shift 30 days or more from the true alignment); the decision rule
  and its readings; the secondary horizons and the checks on the errors;
* the pilot-based numbers: the smallest effect of interest, computed from the pilot (10% of the mean 24-hour
  outflow), and the power the notebooks report (94% at the smallest effect of interest on the primary sample, so the
  widening rule is not triggered), which the check does not recompute;
* the SHA-256 of every file the test is made of: the analysis package and notebooks 03 and 04, every ch1runs module
  they import at any remove (most of the pipeline, since the robustness set recomputes S1 with shocks.py), the
  configuration and requirements-analysis.txt. A notebook counts by its cells' sources, so running it changes
  nothing, and notebook 04's `WINDOW = "pilot"`, which becomes "confirmatory" for its one run after G2, does not
  count.

`ch1runs g2` checks that the record is what the code and the files give now, that the data folder is the tagged data,
that the blinding's secret matches the fingerprint, that the smallest effect of interest comes out the same from the
pilot and, once the tag exists, that it holds the record and its files and carries the record's SHA-256. The steps:

```bash
git status                           # the code committed
ch1runs g2 --write                   # docs/g2_record.json, from the committed code; prints its SHA-256
git add docs/g2_record.json && git commit -m "G2 record"
ch1runs g2                           # every check passing, the tag's pending
git tag -a code-g2 -m "G2: the analysis code and the pilot-based numbers registered; docs/g2_record.json sha256 <hash>; data-v2.2"
ch1runs g2                           # the tag's check passing too
```

The tag lifts the blinding (`blinding.may_unblind`): from then on the loader unblinds and notebook 04 runs on the
confirmatory window, and a change to any file of the record is a deviation, for the design's deviations log, which
`ch1runs g2` names. The supervisors confirmed the decisions of 24 to 29 October before it.

**Passed on 29 October 2026.** The tag `code-g2` is on 31ef25c, its message carrying the record's SHA-256
(d80b56cc742f99d1ea022130338ca9272529053fbe1a228445215fcfd300e7e4); `ch1runs g2` passes all seven checks. Next is
G3: notebook 04 run once on the confirmatory window, its `WINDOW` set to "confirmatory", the one change the
record allows.

## G3: the confirmatory test, run once (29 October 2026)

Notebook 04 ran once on the confirmatory window on 29 October 2026, from 18:31 to 18:37 UTC on the Mac (42 cells, no
error), on the code G2 registered: `ch1runs g2` passes after it, the notebook's `WINDOW` aside. The executed
notebook is kept with the data, `reports/g3_04_confirmatory_test.ipynb`, sha256
3637c346be882c279f44307ad16dffd373f8cef05c37f673ed5dda3f52ca883e (the repository keeps its code; nbstripout
strips its outputs).

The decision rule's outcome is a **Precise null**: β's 95% interval lies below the smallest effect of interest. The
design reads it as no run incentive of meaningful size below full utilisation, the rate design perhaps offsetting
it, which H2 and H4 then probe.

| Registered quantity | Value |
| --- | --- |
| β, the coefficient on S1 × U (the primary sample's 102,580 pool-hours) | −0.00001, standard error 0.00053 |
| β's 95% interval (fixed-b critical value 1.971) | −0.00105 to 0.00104, below the smallest effect of interest, 0.00173 |
| Randomisation inference (854 shifts) | p = 0.993 |
| H1-P's response at the low-utilisation pools' mean utilisation (every such pool) | 0.00032, standard error 0.00079: not significantly positive, so no override; 90% interval −0.00100 to 0.00163 |
| The pre-shock placebo | 0.00038, standard error 0.00052; t = 0.73 against 1.971 |

The checks agree. The wild bootstrap's p is 0.991, and two-way clustering's interval, the widest, runs from −0.00148
to 0.00147. At every bandwidth from 24 to 168 hours, without each of the 16 episodes, and in every row of the
robustness set on the outcome's own scale, β's 95% interval stays below the smallest effect of interest (the row on
another scale, the outflow over spare cash, holds zero). With the hours above 99% utilisation kept and the
withdrawals that failed for want of cash added (A5), β is −0.00021, its interval's upper end 0.00095. No
falsification test is significant; the nearest is collateral elsewhere in the WETH pools (t = 1.85 against 1.971).

Reported, not read by the rule: on the three low-utilisation pools with 100 or more suppliers (Core LINK, WBTC and
wstETH), H1-P's response is negative, −0.00223 (standard error 0.00102; 90% interval −0.00392 to −0.00054). The
outside rates' levels move the outflow (t = 2.47 and 2.33), while their products with S1 do not. The replication on
SparkLend and Compound v3 also holds zero (−0.00143; 90% interval −0.00344 to 0.00058; the rule's "does not
replicate" is about a positive β). The second look is not read after a Precise null.

**Unblinding.** The secret number of days was 81, with the salt 75251da708d7796dcb3bfcea431a92e0: the SHA-256 of
"ch1runs-blinding|75251da708d7796dcb3bfcea431a92e0|81" is 9f224c4829a5…, the fingerprint committed on 27 October 2026
(678c9ff, docs/blinding_fingerprint.txt), so the number in use from then on was fixed before any result was seen.

## Chunk 12, begun: the secondary family's code (0.26.0)

The design's other registered tests form one Holm family: H1-S, H2, H3 and H4. On 29 October 2026, after G3, the
author decided to register them in two steps (docs/decisions.md, third table): H1-S, H2 and H4 now; H3 once the
wallets' exit histories (D7) are built, to equation (4) as the design writes it, with a record of its own. The
confirmatory window has been unblinded since G2, so the family keeps H1's discipline: its code
(`src/ch1runs/secondary/`, notebook 05) is written and rehearsed on the pilot, where the loader still moves the
shocks, then frozen by a record and a tag, `code-g2s`, before it reads any of its confirmatory outcomes.
`secondary.common.check_window` refuses the confirmatory window until the tag exists.

| Hypothesis | Registered statistic (prediction) | Sample and errors | Beside it |
| --- | --- | --- | --- |
| H1-S | β_c on S1 × C, C the coverage shortfall in levels, equation (1b) (positive) | H1's primary sample, sample rule and estimator: Driscoll–Kraay errors at 48 hours, fixed-b critical value and p-value | log C; log hours of cover in place of C (negative); every Aave v3 lending pool; SparkLend and Compound v3 |
| H2 | β more than 3 pp above the kink less β from 5 pp below to it, equation (2) (negative) | As H1-S | every Aave v3 lending pool; SparkLend and Compound v3; equation (3), θ on S1 × A × slope2, the risk oracle a regime of its own |
| H4 | the sum of θ over hours 1 to 24 after flat-rate events, those below the kink after the event, equation (5) (positive) | The primary sample's pools; an event and up to five matched controls a stack; errors clustered by stack, Student's t | steep-rate events; all events; the design's median rule; controls at the same hour of the day; every Aave v3 lending pool; SparkLend; the pre-trend; S1 after events |

Each statistic is tested two-sided at 5%; Holm's adjustment runs over the four, H3's p-value counting as 1 until it
is in, which leaves the others' adjusted p-values as large as they can be, so that a rejection now stands then.
Notebook 05 runs the three and the family's table in about half a minute; its rehearsal on the pilot (29 October,
no error) is kept with the data, `reports/notebooks/05_secondary_hypotheses.executed.ipynb`.

What the confirmatory window holds, from its state and shocks alone (no outcome read): the bin more than 3 points
above the kink has 1,259 of the primary sample's 103,523 pool-hours before the sample rule, about 1%, which sets
H2's precision. H4 has 733 candidate hours, 445 first of their bursts, 402 past the borrower rule, 70 with no
adverse S1 and 55 events, 45 of them flat-rate, from all five pools; 39 of those have controls (159 windows, a
median of 133 days from their event; 44 events and 217 windows, a median of 16 days, at the same hour of the day).
The flat-rate rule is the one change to the design's text: its median rule would have split the events below the
kink by their pools' slope1 (docs/decisions.md, third table).

The record, `docs/g2s_record.json` (`secondary/record.py`), holds the data tag, the SHA-256 of G2's record (H1's
registration, unchanged), the family's settings as the code states them, and the SHA-256 of every file the three
tests are made of: the secondary package and notebook 05, every ch1runs module they import at any remove (the
analysis package G2 froze among them), the configuration and requirements-analysis.txt; notebook 05 counts by its
cells' sources, its `WINDOW` aside. The steps, as for G2:

```bash
git status                           # the code committed
ch1runs g2s --write                  # docs/g2s_record.json, from the committed code; prints its SHA-256
git add docs/g2s_record.json && git commit -m "G2s record"
ch1runs g2s                          # every check passing, the tag's pending
git tag -a code-g2s -m "G2s: the secondary family's code (H1-S, H2, H4) registered; docs/g2s_record.json sha256 <hash>; data-v2.2"
ch1runs g2s                          # the tag's check passing too
```

Then notebook 05's `WINDOW` becomes "confirmatory", the one change the record allows, and the notebook runs once.
H3 follows: the exit histories (D7: every exit and 20 non-exits per pool-hour, with sampling weights), then equation
(4) by weighted least squares, a conditional logit as its check, and a record of its own.

## G3s: the secondary family, run once (30 October 2026)

The tag `code-g2s` was set on c49664a at 00:40 UTC on 30 October 2026, its message carrying the record's SHA-256
(dc97958ff0973bf65bd56ff32d6fef785b2a232c254f305d6d4db03dc85e7a73), and `ch1runs g2s` passes all five checks. Notebook
05 then ran once on the confirmatory window on the Mac (14 code cells, no error; its executed copy saved at 01:04
UTC), its `WINDOW` the one change: its cells are those the record registers. The executed notebook is kept with the
data, `reports/05_secondary_hypotheses.ipynb`, sha256 de631ba9ac44c7e4befa5be000be3b33ee9633cfa814f00e5c95110fb371ee2f.

| Hypothesis | Registered statistic (prediction) | Estimate (standard error) and 95% interval | p, two-sided | Holm-adjusted p | Reading |
| --- | --- | --- | --- | --- | --- |
| H1-S | β_c on S1 × C, equation (1b) (positive) | −0.00096 (0.00036); −0.00167 to −0.00026 | 0.007 | 0.029 | Significant, with the sign against the prediction: at the same utilisation, the response is weaker where the ten largest claims are large beside spare cash |
| H2 | β more than 3 pp above the kink less β from 5 pp below to it, equation (2) (negative) | −0.0118 (0.0100); −0.0315 to 0.0079 | 0.241 | 0.482 | Not significant; the predicted sign |
| H3 | β_w, equation (4) (positive) | 0.000031 (0.000059); −0.000085 to 0.000146 (run after its own registration: G3s, H3, below) | 0.605 | 0.605 | Not significant; the predicted sign |
| H4 | The sum of θ over hours 1 to 24 after the flat-rate events, equation (5) (positive) | 0.0074 (0.0050); −0.0026 to 0.0175 | 0.143 | 0.430 | Not significant; the predicted sign |

The checks:

* **H1-S.** Log C gives −0.0041 (t = −3.38), and log hours of cover in its place −0.00093 (t = −2.23), the sign H1-S
  predicts for it. With every Aave v3 lending pool β_c is −0.00052 (t = −1.23); on SparkLend and Compound v3, 0.00068
  (t = 0.40).
* **H2.** Relative to 20 to 5 pp below, the response is −0.0022 more than 20 below, −0.0005 from 5 below to the
  kink, −0.0037 up to 3 above (95% interval −0.0065 to −0.0009) and −0.0123 more than 3 above, whose 652 pool-hours
  leave its interval wide (−0.0318 to 0.0071). With every Aave v3 lending pool the contrast is −0.0063, on SparkLend
  and Compound v3 −0.0001. Equation (3), reported and not tested: θ = 0.0137 (standard error 0.0064; t = 2.13
  against 1.971), the sign opposite to its prediction, with 19,334 hours in the risk oracle's regime.
* **H4.** 39 events with controls, 159 control windows a median of 133 days away. The pre-trend's contrast is
  0.00017 (p = 0.63), and S1 after the events does not differ from their controls' (−0.063, p = 0.36). The joint
  Wald test of the 23 pre-event θ rejects (79.6 on 23 degrees of freedom), but with 23 restrictions on 39 stacks that
  test over-rejects: the small-sample F, W (G − q) / (q (G − 1)) on q and G − q degrees of freedom (Pustejovsky and
  Tipton 2018), computed after the run and not registered, is 1.46, p = 0.22 (S1 after events: p = 0.61). With
  controls at the same hour of the day (44 events, a median of 16 days away) the sum is −0.0025 (p = 0.38); with
  every Aave v3 lending pool −0.0014 (p = 0.80); by the design's median rule (23 events, all WETH's) 0.0090 (p =
  0.063).

Read with G3's Precise null, the family shows no sign that scarcity amplifies the pure suppliers' response to bad
news. Its one significant result runs the other way and rests on the primary sample: with the thin pools, or on
SparkLend and Compound v3, β_c holds zero. At a given utilisation C moves with the ten largest suppliers' share of
supply and with 1 / (1 − U), so β_c mixes concentration with the response's curvature in utilisation, which H2's
bins show falling above the kink; telling the two apart would be an exploratory analysis, after the registered run.
H4's interval reaches 1.75% of balance over a day, about a typical day's outflow (1.73%), so it does not rule out an
effect of that size, and its sign turns with nearer controls.

**Exploratory, after the run.** Notebook 06 (`exploratory/concentration.py`, 0.27.0) asks why H1-S's sign turned.
Log C is the sum of three parts, log c10 + log p − log b: the top ten's share of the pure suppliers' balance
(concentration within the group whose outflow is the outcome), the pure suppliers' share of supply, and minus the
log of spare cash over supply (the buffer's scarcity). Equation (1b) frees their products with S1; equation (2)'s
bins hold the response's shape in utilisation free beside concentration; and β_c is estimated without each pool.
Its readings were written in the module and committed before it was run on the confirmatory window; it tests
nothing.

**What notebook 06 found (exploratory).** Run once on the confirmatory window on 30 October 2026, after 651d243,
the commit that holds its readings; its executed copy is kept with the data,
`reports/notebooks/06_h1s_concentration.executed.ipynb`. On the primary sample the reading is the response's
curvature in utilisation: S1 × (−log b) is −0.0127 (standard error 0.0043; 95% interval −0.0212 to −0.0042),
while S1 × log c10 holds zero (−0.0008, standard error 0.0017), and S1 × log p is −0.0112 (interval −0.0224 to
0.0000). With equation (2)'s bins leaving the shape in utilisation free, concentration still holds zero (−0.0007,
standard error 0.0018). On every Aave v3 lending pool the reading is concentration instead: S1 × log c10 is −0.0056
(interval −0.0095 to −0.0016) and S1 × (−log b) holds zero (−0.0037), the three pools of few suppliers carrying it.
And β_c rests on Core DAI: without it β_c is −0.00045, its interval holding zero (−0.0016 to 0.0007); without any
other pool it stays below zero (−0.00085 to −0.00139). So in H1's primary sample the reversal looks like the
response flattening as spare cash runs out, as H2's bins show above the kink, more than like concentration; but the
two samples read differently and one pool carries it, so it is a pattern to report as exploratory, not a finding.

## Chunk 12, continued: the exit histories (D7; 0.28.0)

H3 asks whether a wallet whose claim is large beside spare cash responds more to bad news as spare cash runs out
(equation (4)). Its unit is the wallet, so it needs what the panel does not hold: which pure suppliers exit, when,
and the wallets that could have and did not. The details the design leaves open were decided with the author on 30
October 2026, after G3s and before equation (4) was estimated on the confirmatory window (docs/decisions.md, fourth
table). D7 reads the wallets' balances, withdrawals and status, and no shock.

`exits.py` (`ch1runs exit-histories`) builds D7 month by month, in order, for Aave v3's eight lending pools, six in
Core and two in Prime. At each pool-hour t the risk set is D6's pure group holding $1 or more, as D6 counts it, less
the wallets sitting out an exit. A wallet exits at t when its withdrawals start in hour t + 1 and reach half its
feasible exit, the smaller of its balance and spare cash, by hour t + 24: D6's wallet exit, dated at the hour before
it starts so that the shock at t comes before the decision. It then sits out 24 hours, so that one sequence of
withdrawals makes one exit. Every exit is kept, with 20 controls drawn by hash from the other wallets of its
pool-hour's risk set and weighted so that the pool-hour's weights add up to the risk set. Each row carries what
equation (4) needs: e, the share of the feasible exit withdrawn over the 24 hours (at most 1), the balance, the
claim over spare cash, the wallet's type, tenure and exits in the 90 days before, and the gas cost before the
decision (R13's median effective gas price in hour t − 1, for 200,000 gas, in dollars).

`qa_exits.py` (`ch1runs qa exits`) checks that every month is built and current; that each pool-hour's count is
D6_outcomes'; the strata (one exit and at most 20 controls, none of which exits there) and the exit rule; that the
weights add up to the risk sets and the weighted balances to the risk sets' within 5%, the design's check that the
weighted sample matches the pool totals; that 50 exits drawn by hash and re-derived from D1 alone withdrew what D7
holds; and that the gas cost is known in 99% of rows or more.

Built on 30 October 2026: 63 market-months, 146,904 exits and 3,084,280 rows (165 MB), every check passing, the
weighted balances 1.010 of the risk sets' and the gas cost known in every row. Plain wallets make 85% of the rows
and 76% of the exits; contracts of no kind R15 names, 7% and 14%.

| Pool | Exits | Controls | Weighted balance ÷ the risk set's |
| --- | --- | --- | --- |
| Core USDC | 59,672 | 1,193,440 | 0.997 |
| Core USDT | 44,405 | 888,100 | 1.020 |
| Core WETH | 33,453 | 669,060 | 0.931 |
| Core DAI | 3,364 | 67,280 | 1.004 |
| Core USDe | 3,187 | 63,625 | 0.934 |
| Prime WETH | 1,451 | 29,020 | 1.067 |
| Core USDS | 1,324 | 26,380 | 1.025 |
| Prime USDS | 48 | 471 | 1.000 |

D7 is frozen beside data v2.2, not into it. G2's and G2s's records name data v2.2 by its tag and the hashes it
records, which a `CHECKSUMS.sha256` listing D7 would no longer match; so D7 has a checksum file and a tag of its
own, set once its build and checks are those of the committed code:

```bash
ch1runs exit-histories --force           # the build from the committed code: each manifest names the commit
ch1runs qa exits                         # every check passing
ch1runs exit-histories --checksums       # CHECKSUMS_D7.sha256 in the data folder; prints its SHA-256
git tag -a exits-v1 -m "D7, the exit histories: CHECKSUMS_D7.sha256 <sha256>; chunk12_exits.md <sha256>; data-v2.2"
```

D7 was built again from 2656e5c, the commit of 0.28.0, on 30 October 2026: every file came out the same bytes as
before, each manifest now naming the commit. `qa exits` passed again, `CHECKSUMS_D7.sha256` lists the 63 files
(sha256 2f6610a738203291b08157b1bc000199fb540fb7d305d3f4d24d4dd8b00be979), and the tag `exits-v1` was set on 2656e5c
at 08:17 UTC, its message carrying that SHA-256 and the QA report's
(f7d0563805b71afe617e61770dde97b7447fb435772790c4c9b2156039c580bb).

## Chunk 12, continued: H3's code (0.29.0)

H3 is the family's last hypothesis, registered on its own because it waited for D7 (docs/decisions.md, third table).
Its code, `src/ch1runs/h3/` and notebook 07, keeps the family's discipline: written and rehearsed on the pilot,
where the loader still moves the shocks, then frozen by a record and a tag, `code-g2h3`, before it puts any
confirmatory outcome beside a shock; `h3.claims.check_window` refuses the confirmatory window until the tag exists.
Its details were decided with the author on 30 October 2026 (docs/decisions.md, fourth table).

| Hypothesis | Registered statistic (prediction) | Sample and errors | Beside it |
| --- | --- | --- | --- |
| H3 | β_w on S1 × log b × U, equation (4), e the share of the feasible exit withdrawn over hours t + 1 to t + 24 and b the wallet's balance (positive) | D7's rows of the pool-hours equation (1)'s sample rule keeps in H1's primary sample; weighted least squares with D7's weights and pool × hour effects; Driscoll–Kraay errors at 48 hours, fixed-b critical value and p-value | a conditional logit on the exit indicator (unweighted, each stratum its own); every Aave v3 lending pool |

W holds log b, log tenure, the 90-day exits, the wallet's type (a plain wallet, a smart account or other) alone and
times S1, U and S1 × U, and log gas cost × log b. The pool × hour effects take out S1, U and S1 × U, so that only
wallets of the same pool and hour are compared; D7 has rows only at pool-hours with an exit, so equation (4), like
its logit, compares wallets within the pool-hours in which someone leaves. Notebook 07 runs it and then completes
the family's table: H1-S, H2 and H4 computed again by the code `code-g2s` froze, H3 beside them, Holm's adjustment
over the four.

The rehearsal on the pilot (30 October, no error, about half a minute) is kept with the data,
`reports/notebooks/07_h3_claims.executed.ipynb`: 100,464 rows, 4,784 exits with their controls in 3,958 pool-hours
of Aave Core's four lending pools, the weights adding up to the risk sets and no term left out. The exits' mean e is
0.97 and the controls' weighted mean 0.0035; exits are larger (a median balance of $51,600 against $102 over the
risk sets) and younger (a median tenure of 60 days against 142). On D7's confirmatory shape, 2.88 million rows with
the outcome and the shocks replaced by random numbers, the estimators take 14 seconds and at most 2.1 GB on the Mac.

The record, `docs/g2h3_record.json` (`h3/record.py`), holds the data tag (data v2.2), D7's (`exits-v1`, with the
SHA-256 of CHECKSUMS_D7.sha256, whose files its check hashes again), the SHA-256s of G2's and G2s's records, H3's
settings as the code states them, and the SHA-256 of every file H3 is made of: the h3 package and notebook 07, every
ch1runs module they import at any remove (the analysis and secondary packages and D7's builder among them), the
configuration and requirements-analysis.txt; notebook 07 counts by its cells' sources, its `WINDOW` aside. The
steps, as for G2s:

```bash
git status                           # the code committed
ch1runs g2h3 --write                 # docs/g2h3_record.json, from the committed code; prints its SHA-256
git add docs/g2h3_record.json && git commit -m "G2s, H3: the record"
ch1runs g2h3                         # every check passing, the tag's pending
git tag -a code-g2h3 -m "G2s, H3: H3's code registered; docs/g2h3_record.json sha256 <hash>; data-v2.2; exits-v1"
ch1runs g2h3                         # the tag's check passing too
```

Then notebook 07's `WINDOW` becomes "confirmatory", the one change the record allows, and the notebook runs once.

## G3s, H3: H3, run once (30 October 2026)

The tag `code-g2h3` was set on b9f717e at 09:07 UTC on 30 October 2026, its message carrying the record's SHA-256
(68c2f0db9abe54b73feac1a8c03d8b1e1afbb92ba6502c5ab93150cd6c9b844e), and `ch1runs g2h3` passes all seven checks.
Notebook 07 then ran once on the confirmatory window on the Mac (9 code cells, no error, 90 seconds; its executed
copy saved at 09:12 UTC), its `WINDOW` the one change: its cells are those the record registers. The executed
notebook is kept with the data, `reports/07_h3_claims.ipynb`, sha256
cd2fbb6a01fd5a8ebdc43fed9b940f3afcd4e766668bac8c7ed279149406ca1c.

The sample: 2,730,252 rows, 130,012 exits with their 2,600,240 controls in 49,130 pool-hours of the primary sample's
five pools (Core DAI, USDC, USDT and WETH; Prime WETH) over 21,888 hours: the pool-hours with an exit among the
102,699 the sample rule keeps. The weights add up to the risk sets and no row lacks a term. The exits' mean e is
0.96, the controls' weighted mean 0.0060.

| Statistic | Estimate (standard error) and 95% interval | p, two-sided | Reading |
| --- | --- | --- | --- |
| β_w on S1 × log b × U, registered (positive) | 0.000031 (0.000059); −0.000085 to 0.000146 | 0.605 (Holm-adjusted 0.605) | Not significant; the predicted sign |
| The conditional logit's β_w (check) | −0.00099 (0.0040); −0.0089 to 0.0069 | 0.81 | Holds zero, the sign turned |
| β_w on every Aave v3 lending pool (check: 8 pools, 134,241 exits) | 0.000035 (0.000058); −0.000080 to 0.000150 | 0.55 | As the registered estimate |

The family, complete (H1-S, H2 and H4 computed again by the code `code-g2s` froze, as in G3s; H3's p-value in place
of 1 leaves their adjusted values as they were):

| Hypothesis | Registered statistic (prediction) | p, two-sided | Holm-adjusted p | Reading |
| --- | --- | --- | --- | --- |
| H1-S | β_c on S1 × C, equation (1b) (positive) | 0.007 | 0.029 | Significant, the sign against the prediction |
| H2 | β more than 3 pp above the kink less β from 5 pp below to it, equation (2) (negative) | 0.241 | 0.482 | Not significant |
| H3 | β_w on S1 × log b × U, equation (4) (positive) | 0.605 | 0.605 | Not significant |
| H4 | the sum of θ over hours 1 to 24 after flat-rate events, equation (5) (positive) | 0.143 | 0.430 | Not significant |

**Reading.** H3 is not supported. After the same adverse move in the same pool and hour, the gap between a large
claim's response and a small one's does not widen detectably with utilisation: from 50% to 90% utilisation, a claim
ten times larger adds 0.03 percentage points more of its feasible exit after a 1% move, the 95% interval from −0.08
to 0.13 points, against the controls' weighted mean e of 0.60%. The logit, which reads the same comparison in odds,
holds zero with its sign turned; on every Aave v3 lending pool β_w is much as registered.

**Beside it, not tested** (section 5's chart, planned before the run): at a given utilisation a claim ten times
larger withdraws more after bad news, (λ + β_w U) log 10, from 0.055% of its feasible exit at 50% utilisation to
0.087% at 95%, its 95% band clear of zero above about 60%. Size matters for the response to news, about a tenth of
the controls' mean e for each 1% move, but not more as spare cash thins. W reads as it was meant: large wallets exit
relatively more when gas is dear (log gas cost × log b, t = 7.5); younger wallets, and those that exited in the 90
days before, exit more (t = −38 and 30); and without news the size gap in e narrows as utilisation rises (log b × U,
t = −2.8). H3's premise is also rare in these pools: nine in ten exits hold less than 0.12% of the pool's spare
cash, so the test speaks to size among claims that are small beside the buffer.

With H3 in, the family shows no sign that scarcity amplifies the pure suppliers' response to bad news, whether
measured by utilisation (H1), the largest claims' coverage (H1-S), the kink (H2) or the size of a wallet's own claim
(H3), nor that liquidity news alone moves them (H4); its one rejection remains H1-S's, against its prediction (G3s).

## For the paper: who holds the pool (notebook 08, exploratory; 30 October 2026)

The first of the two analyses added for the paper on 27 October 2026 (docs/decisions.md, second table): equation (1)
for the direct holders and the managed suppliers (vaults and other contracts) apart (`exploratory/suppliers.py`,
0.30.0). Its readings were committed in 7ff6102 before it was run once on the confirmatory window, the same morning
(no error, 23 seconds); the executed copy is kept with the data,
`reports/notebooks/08_supplier_types.executed.ipynb`. It tests nothing registered.

The managed suppliers hold a median of 1% to 10% of the pure balance pool by pool (Core USDC 10%, Core WETH 9%, Core
USDT 6%, Prime WETH 4%, Core DAI 1%), and $1m or more in 89,249 of the primary sample's 102,580 pool-hours.

| β on S1 × U (95% fixed-b interval) | The registered outflow | Without what is put back within a day |
| --- | --- | --- |
| All the pure suppliers (the registered β) | −0.00001 (−0.00105 to 0.00104) | 0.00040 (−0.00041 to 0.00120) |
| Direct holders | −0.00018 (−0.00128 to 0.00092) | 0.00027 (−0.00060 to 0.00114) |
| Managed suppliers (89,249 pool-hours) | 0.00019 (−0.00212 to 0.00251) | 0.00107 (−0.00114 to 0.00328) |
| Managed less direct | 0.00037 (−0.00215 to 0.00290) | 0.00080 (−0.00159 to 0.00319) |
| Managed less direct, on the same pool-hours | 0.00001 (−0.00256 to 0.00259) | 0.00054 (−0.00190 to 0.00298) |
| Response to S1 at mean utilisation (83%), direct | 0.00080 (−0.00021 to 0.00181) | 0.00026 (−0.00067 to 0.00118) |
| The same, managed | 0.00054 (−0.00267 to 0.00376) | 0.00195 (−0.00103 to 0.00494) |

**What it found.** Every reading comes out null: neither part amplifies, holder type makes no difference (in both
versions, for both outcomes), and neither part's response to bad news at its mean utilisation is distinguishable
from zero. The direct holders' response is 0.0008 of their balance over a day for each per cent of adverse move, its
interval reaching 0.0018, about a tenth of a typical day's outflow (1.73%). So H1's null does not hide two parts
pulling apart, and a pool whose collateral falls further than the others' in the same hour loses little more of its
suppliers' balance, leaving little for utilisation to amplify. That is narrower than no runs: the hour's fixed
effects take out whatever moves every pool at once, a market-wide run among them, and S1 is news about the
collateral, against which liquidations protect the suppliers, not about the pools' solvency. For the paper, the
reading written before the run is that the holder-type channel is absent: the case for a paper in the line of the
fund-fragility literature (Chen, Goldstein and Jiang 2010; Goldstein, Jiang and Ng 2017; Morris, Shim and Shin 2017)
rests on the allocators' cash hoarding, the second analysis of 27 October, which needs new data.

## For the paper: the allocators' flows and idle cash (R20; 0.31.0)

The second analysis added for the paper on 27 October 2026: whether ERC-4626 vaults that lend in the study's pools
hoard cash when their own depositors redeem, the analogue of Morris, Shim and Shin (2017). It needs data the
pipeline did not have: each vault's own deposits and redemptions and its idle cash, day by day. `allocators.py`
(`ch1runs vault-flows`) builds them: the vault list from R15 and D1 (454 vaults, 182 of them of USDC, 69 of USDT and
63 of WETH; 356 touch one pool), their ERC-4626 Deposit and Withdraw logs, decoded, and at the end of each day their
balance of their own asset and their totalAssets(), with Multicall3. It reads the endpoint, about 7,500 calls of
Multicall3 and the logs of 36 months, and resumes month by month; `qa_allocators.py` (`ch1runs qa allocators`)
checks that every month is built and current, every log decoded and 99% of the vault-days read.

```bash
ch1runs vault-flows                      # R20: the vaults, their flows and their daily cash (the endpoint)
ch1runs qa allocators                    # reports/qa/chunk12_allocators.md
```

The analysis follows (0.32.0, below).

## For the paper: the allocators' cash hoarding (notebook 09, exploratory; 0.32.0)

`exploratory/hoarding.py` and notebook 09 build the vault-day panel that the decision of 27 October 2026 describes,
from R20, D1 and D6_state:

* R and D, the vault's own redemptions and deposits;
* W and S, its withdrawals from and supplies to the study's pools of its own asset, each transaction netted across
  them;
* C, its idle cash at the day's end;
* each of them over its total assets at the end of the day before;
* U, its pools' utilisation at the day's start, weighted by its balances in them.

Two regressions follow, with vault and day fixed effects and errors clustered by vault and by day: the withdrawals,
and the change in idle cash, on redemptions, redemptions × U, U and deposits. Read per dollar redeemed at the mean U:

* a vault that passes redemptions through withdraws a dollar and leaves its cash alone;
* a pecking order pays from cash;
* a hoarder withdraws more and keeps the rest.

The prediction is that the cash kept rises with U. The analysis's rules (the wrappers left out, the sample, seven
checks), its readings and the paper's go/no-go were written in the module (and in docs/decisions.md, "The paper's
analyses"). They were committed before any vault's own flows or cash were read. The liquidity layers (Spark's and
Grove's ALM proxies) are described apart. Once R20 is built and its checks pass, the notebook is rehearsed on the
pilot window, then run once on the confirmatory window.

It was run once on the confirmatory window on 30 October 2026, after R20's pull finished and `qa allocators` passed
(0.34.1): the code of 9eccb23 with WINDOW "confirmatory", 11 seconds. The executed copy is kept with the data,
`reports/notebooks/09_cash_hoarding.executed.ipynb`.

Of R20's 454 vaults, 248 are wrappers by the module's rule, 37 have no pool of their own asset and 169 are
allocators. In the window the wrappers paid out $10.4bn of redemptions and the allocators $1.43bn. Only 24 allocators
reach the sample (2,789 vault-days): most never hold $1m, and the others often hold none of their asset's study pools.
The median allocator in the sample holds no idle cash at all.

| Per dollar redeemed, at the mean utilisation (72%) | Estimate (95% interval, clustered by vault and day) |
| --- | --- |
| Withdrawn from the study pools (A) | 0.97 (0.84 to 1.09) |
| Change in idle cash (B) | −0.07 (−0.16 to 0.02) |
| κ_C, per 10 points of utilisation | 0.005 (−0.019 to 0.029) |
| γ_C, cash as the pools fill | −0.0005 (−0.0054 to 0.0043) |

**Readings.** Cash shows no change and withdrawals are one for one: the allocators pass redemptions through. The
prediction is not shown and no cash is built as the pools fill. The weekly check does not agree: at weekly frequency
cash falls with redemptions (16 cents a dollar), a pecking order. For the paper the reading is **no-go**. The other
checks read as the main one does, except the check on vault-days of $10m or more, which holds four vaults and says
nothing.

**The liquidity layers.** The Spark Liquidity Layer supplied more than it withdrew in every band of utilisation, most
clearly in its fuller pools: at 95% or more, $2.17bn supplied against $1.84bn withdrawn, net supplies of 2.6% of its
balance a day. It leans against a squeeze rather than adding to it. Grove's proxy moved little.

**For the paper.** H1's null, the supplier split's absent holder-type channel and now no hoarding leave nothing to
carry a paper in the fund-fragility line. The vaults that move the pools' money are wrappers, which pass every
redemption through by construction; the allocators that choose hold no idle cash to hoard.

## H5: contagion through borrowing (notebook 10, exploratory; 0.33.0)

`exploratory/contagion.py` and notebook 10 read H5 as the design's equation (6) describes it. For every hour an
Aave-family lending pool starts at 99% utilisation or more, they trace the borrowing of its stranded pure suppliers
into the market's other pools. They report that borrowing's share of those pools' borrowing and of their rise in
utilisation, and those pools' pure outflow against matched hours. Beside them come two descriptions: the routes by
which each spell's stranded suppliers leave (withdrawals when cash appears, aToken transfers, borrowing), and the
order of exits in the named episodes (the design's D9, computed rather than stored). These are the hours H1 leaves
out (A5). The definitions and readings are in the module and in docs/decisions.md ("H5 and H6"), committed before the
run: rehearsed on the pilot window, then run once on the confirmatory window on 30 October 2026 (f07e3f4, 82 seconds;
a first attempt stopped with an error before showing anything, fixed in 0.33.2). The executed copy is kept with the
data, `reports/notebooks/10_contagion.executed.ipynb`.

The Aave-family lending pools were full in 832 pool-hours (154 spells), nearly all in the rsETH episode of April 2026:
Core WETH from 20:00 on 18 April for 259 hours, Core USDT for 135 hours from 02:00 on 19 April, Core USDC for 45 and
then 44 hours, and USDe and DAI in shorter spells.

| Pooled over the full hours | |
| --- | --- |
| Stranded borrowing | $492m |
| Its share of the borrowed pools' borrowing | 18.8% |
| Its share of their rise in utilisation (in dollars of borrowing) | 107% (other flows pulled utilisation down) |
| The borrowed pools' pure 24-hour outflow, full hours against matched hours | 3.67% against 1.83%; 29 of 43 pairs above |

**Readings.** Borrowing carries the squeeze, the borrowed pools' suppliers leave more, and contagion through borrowing
is seen. Most of it runs from Core USDT. Its stranded suppliers borrowed $298m of USDe: 78% of USDe's borrowing in
those hours, and 85% of the rise in its utilisation (29 of 34 points). They also borrowed $104m of USDC (53% of its
borrowing, 48% of its rise). WETH's stranded pure suppliers borrowed little: $14m of USDC, 3% of its borrowing then.

**Routes out**, in the spell and the day after it, as shares of the stranded pure suppliers' balance when the pool
filled:

| Pool (balance when it filled) | Withdrawn as cash appeared | aTokens transferred out | Borrowed elsewhere |
| --- | --- | --- | --- |
| Core WETH ($1.39bn) | 26% | 37% | 2% |
| Core USDT ($3.23bn) | 53% | 7% | 14% |
| Core USDC ($2.12bn) | 27% | 6% | 6% |

**Order of exits.** In the rsETH episode the 10 largest pure suppliers led in every large Core pool, in Prime WETH and
in SparkLend WETH. In Core WETH they withdrew 35% of their $881m within the day, half of it within two hours of the
exploit; the other 13,867 wallets withdrew 16% of their $313m, half of it after four hours. In Core USDT the 10
largest withdrew 42% of $1.79bn, half within 101 minutes; the rest withdrew 21%, half after ten hours. In the crash of
10 October 2025 the order was mixed.

**Limits.** One episode carries nearly all of it. The matched hours are calm hours, so the borrowed pools' higher
outflow cannot be told apart from the crisis's own news; the design asks for signs and sizes, not a test. A transfer
of aTokens moves the claim: it may be a sale or a move between one holder's wallets, and who received them is not
traced here.

**Who received the aTokens** (`exploratory/receivers.py`, 0.35.0, written before it was run and run once the same
day). The trace follows each transfer of a spell's stranded pure suppliers, in the spell and the day after it, to its
receiver, classed by what the receiver did next:

| Spell (aTokens transferred out) | Withdrew them later | Held them | Passed them on | Borrowed against them |
| --- | --- | --- | --- | --- |
| Core WETH, from 18 April ($520m, 37% of the stranded balance) | 55% | 25% | 18% | 2% |
| Core USDT, from 19 April ($238m, 7%) | 52% | 1% | 7% | 40% |
| Core USDC, from 19 April ($128m, 6%) | 84% | 0% | 3% | 13% |

None went to an exchange's or a protocol's own account. Most of Core WETH's were moved inside calls to other
contracts (81%), and the two largest receivers, unlabelled contracts, took $172m from about 700 suppliers through
Uniswap v4's Universal Router and withdrew the WETH as cash came back: stranded claims sold on a market to holders
willing to wait, at a price not measured here. In Core USDT, $96m went from one supplier through a Safe to one wallet
that then borrowed. With these, borrowing took 2.6% of Core WETH's stranded balance out (1.8% directly), 16.5% of
Core USDT's (13.5%) and 6.5% of Core USDC's (5.7%).

## H6: loss buffers (notebook 11, exploratory; 0.34.0)

`exploratory/buffers.py` and notebook 11 estimate the design's equation (7): equation (1) as registered, with S1 and
S1 × U interacted with Umbrella's cover of Core USDC, USDT and WETH from 5 June 2025. The question is whether the
covered pools' response to S1 and its utilisation gradient fall together, leaving β/φ unchanged. The readings,
written before the run, say beforehand that the prediction cannot be read where β before holds zero, as H1 found. The
pilot ends before Umbrella, so the notebook runs on the confirmatory window only; it was rehearsed on the blinded
pilot with a stand-in date. Run once on 30 October 2026 (40db5d3, 11 seconds); the executed copy is kept with the
data, `reports/notebooks/11_loss_buffers.executed.ipynb`.

| On H1's primary sample (102,580 pool-hours; covered: 30,678 before, 33,380 after) | Estimate (95% fixed-b interval) |
| --- | --- |
| The covered pools' response at their mean utilisation after (83%), old coefficients | 0.00003 (−0.00097 to 0.00104) |
| The same, new coefficients | 0.00488 (0.00200 to 0.00776) |
| Its change | 0.00485 (0.00176 to 0.00793), p = 0.002 |
| Change in β | −0.00512 (−0.01061 to 0.00037) |
| β before (and in the other pools) | 0.00072 (−0.00029 to 0.00174) |

**Readings.** The buffer raises the response, the gradient shows no change, and the prediction is not readable, β
before holding zero. So the covered pools responded more to collateral news after Umbrella, not less, the opposite of
what a buffer should do. The design warned that this is weak, and the reading should be weighed accordingly: three
pools, the Safety Module already in place, and an after period that holds the crash of October 2025 and the run of
April 2026 in the largest of them. It is described, not a test of buffers.

## Beside H5: a pool that broke the buck (exploratory; 0.36.0)

At 18:00 UTC on 6 May 2026 Aave Core's WETH reserve recorded a deficit of 52,964 WETH, about 2.6% of its supply,
still uncovered on 30 September (docs/decisions.md, 24 October, row 5). aWETH still pays out at par, so if nobody
covers the hole it falls on whoever withdraws last: the first-mover advantage that dilution gives in a fund, which
H1's pools lack. `exploratory/shortfall.py` asks whether Core WETH's pure suppliers ran. Its readings were written in
the module and committed before it was run, and before any balance, flow or utilisation of Core WETH after April 2026
was read.

A span's cohort is a pool's pure suppliers holding $1 or more at its start, a month boundary; its retained share is
the share of their balance at the start still held at the end, wallet by wallet in scaled units and capped at one.
The treated span runs from 1 May to 1 October 2026; the placebo spans are the 25 five-month spans from 1 November
2023 that end by 1 April 2026, before the exploit. Core's retained share is set against the other WETH lending pools'
(Aave Prime, SparkLend and Compound v3, each with $1m or more in its cohort, pooled in tokens) and against Prime's
alone, an Aave v3 pool like Core's and so as exposed to any pull towards Aave V4. They *ran* if both gaps are below
every placebo span's, *stayed more than usual* if the first is above every one, it is *mixed* if one of the two is
below every one, and otherwise they *stayed*; the balances are *not readable* if Core sat at 99% utilisation or more
in half the treated hours or more, when staying was not a choice. Beside them: the wanted withdrawals (A5's 24-hour
outflow from 00:00 UTC with the attempts that failed for want of cash), Core's less the controls'; the ten largest
wallets' retained share less the rest's; and a flag if Core's rival-rate gap over the span is above every placebo
span's, when yield-chasing could explain a run too. A check, which reads nothing, starts on 1 June, after the deficit
was recorded, and so leaves out the withdrawals decided in April by suppliers stuck in the full spell.

```bash
python -c "from ch1runs.config import load_settings; from ch1runs.exploratory import shortfall as S; \
r = S.run(load_settings()); print(r['reading'], r['check reading'])"
```

**What it found (exploratory).** Run once on 30 October 2026, after 2910579, the commit that holds its readings: the
cohorts and end balances read pool by pool with the module's own `shortfall.cohort` and `shortfall.scaled`, then
`shortfall.run` on them, which reads the rest. Its tables, the readings and the two scripts are kept with the data,
`reports/exploratory/shortfall_2026-10-30/`. The reading: they *stayed*; the wanted withdrawals show *no sign*; *no
difference by size*; no rival-rate flag. The check from 1 June reads the same.

| From 1 May to 1 October 2026 | Treated | Placebo spans: min, median, max (n) | p, as low |
| --- | --- | --- | --- |
| R, Core's pure cohort (13,418 wallets, 332,485 WETH at the start) | 0.456 | 0.273, 0.449, 0.702 (25) | 0.54 |
| R, the other WETH pools pooled; Prime alone | 0.664; 0.622 | | |
| G, Core less the other pools | −0.208 | −0.431, 0.005, 0.288 (25) | 0.23 |
| G_prime, Core less Prime | −0.166 | −0.347, 0.081, 0.365 (16) | 0.18 |
| D_top, the 10 largest less the rest | −0.263 | −0.464, −0.224, 0.093 (25) | 0.31 |
| W, wanted withdrawals a day, Core less the other pools | 0.0054 | −0.0110, −0.0010, 0.0115 (25) | 0.92 (as high, 0.12) |

Core sat at 99% utilisation or more in 0.5% of the treated hours; its uncovered loss averaged 2.5% of its supply over
the span, its supply rate 1.5% a year and its rival-rate gap 0.1 points (the placebo spans' median, 0.3).

**Readings.** Core WETH's pure suppliers kept 46% of their balance of 1 May by 1 October, about the median of the 25
earlier five-month spans, and the gaps to the other WETH pools and to Prime's alone sit inside their earlier ranges.
Their wanted withdrawals, 0.95% of the pure balance a day, lay in the lower part of the pool's own history (0.8% to
2.8%). From 1 June the cohort kept 68% over four months, above the median of 51%. A pool with an uncovered hole of
about 2.6% of its supply for five months shows no sign of a run by its pure suppliers.

**Limits.** The test sees only a large run: in ordinary five-month spans Core's retained share ran from 27% to 70%, so
a run would have had to take about a fifth of the balance beyond the usual turnover to fall below them all. It cannot
tell why they stayed: trust in the recovery proposed from 24 April, inattention or the cost of leaving. aWETH's price
on the secondary market after 6 May would say, and is not read here.

**A look after the run, not registered.** The five months can hide a burst, so the same cohorts' one-month retained
share was read for each month start (`after_the_run_one_month.csv`, kept with the tables). In a median month Core's
pure cohort kept 85% of its balance (26 months from November 2023 to December 2025; quartiles 79% and 88%). From 1 May
2026 it kept 61%, the third-lowest month, and from 1 June 80%. The lowest was July 2025 (37%), the week in which about
$1.7bn of ether left Aave as staking loops unwound, with no loss in sight; February 2024 (59%) came next. So May was a
heavy month, but not beyond what ordinary reallocations by large holders have produced. Whether May's exits came as
cash returned after the full spell or after the deficit was recorded on 6 May is not read here.

## Beside H5: the price of a stuck claim (exploratory; 0.37.0)

aWETH redeems one for one in WETH whenever Core WETH holds spare cash, so a sale below par is arbitraged away at once
by buying and withdrawing. In Core WETH's full spell of 18 to 29 April 2026 that arbitrage stopped: a supplier could
leave only by selling the claim, and a borrower with WETH debt could buy it below par and retire it against the debt
at par (repayWithATokens), which needs no spare cash. `exploratory/claimprice.py` reads the claim's price from the
swaps of Uniswap v3's two aWETH/WETH pools (R12_destination_probes: 0xad729a…, trading from April 2025, and 0xb6dab6…,
opened on 19 April 2026), before the exploit, in the lock and after it. After the lock the price cannot say whether
the market believed the recovery: once cash is back it is pinned at par whatever the market thinks of the deficit.
Its readings were written in the module and committed before any price was read.

The statistic is the volume-weighted discount on aWETH sold into the pools, 1 − WETH paid / aWETH sold. Before the
exploit it is *at par* below 0.1%; in the lock it shows *a discount* at 0.5% or more, and is read against a benchmark
B, the shortfall on Core WETH modelled in the first scenario of Aave's incident report of 20 April (1.54%) plus the
interest a buyer waited for (the hour's supply rate times the lock's remaining hours): *less than the modelled loss*
below half of B, *about the modelled loss* up to twice B, *more than the modelled loss (a price for liquidity)* above
it; after the lock it is *back at par* below 0.1%. Beside them: what the sellers gave up in the lock, in WETH and in
dollars, the discount day by day and pool by pool, and D1's aWETH retired against debt, withdrawn and transferred in
the lock. Trades elsewhere (CoW Protocol's solvers' own inventory, over the counter) are not seen.

The pools' logs are pulled with the pipeline's RPC (18 months, April 2025 to September 2026) into
`exploratory/E1_aweth_pool_logs`, outside the frozen data, then read:

```bash
.venv/bin/python -c "from ch1runs.config import load_settings; from ch1runs.exploratory import claimprice as P; \
print(P.pull(load_settings()))"
.venv/bin/python -c "from ch1runs.config import load_settings; from ch1runs.exploratory import claimprice as P; \
print(P.run(load_settings())['reading'])"
```

**What it found (exploratory).** The logs were pulled on 30 October 2026 (17,723 logs, 15,380 swaps, 18 months) and
the test run once, after 77072a3, the commit that holds its readings. Its tables are kept with the data,
`reports/exploratory/claimprice_2026-10-30/`.

| Period | Swaps | aWETH sold into the pools | Discount on sales | Median discount after a swap |
| --- | --- | --- | --- | --- |
| Before the exploit (4 April 2025 to 17:00 UTC on 18 April 2026) | 1,899 | 12.4 | 21.6% | 0.45% |
| The lock (20:00 on 18 April to 15:00 on 29 April) | 11,506 | 167,710 | 1.29% | 1.10% |
| After it (to 1 October) | 1,975 | 432 | 0.18% | 0.04% |

The readings: before the exploit, *below par*; in the lock, *a discount*, *about the modelled loss* (B = 1.66%: the
modelled 1.54% and 0.12% of interest waited for); after the lock, *a discount persisted*. In the lock the sellers
gave up 2,170 WETH, about $5.0m; 0xb6dab6…, opened on 19 April, took 120,473 aWETH at 0.83% below par, the older pool
47,237 at 2.48%. Day by day the discount was 2.6% on 19 April, 1.3% on the 20th, 0.8% on the 21st, 0.3% on the 22nd
and 23rd, and 0.11% to 0.22% from the 24th to the lock's end. D1 has 371,346 WETH of aWETH retired against WETH debt
in the lock (`repay_with_atokens`) and 244,283 WETH withdrawn.

**Readings.** Before the exploit the pools held almost nothing (12 aWETH sold in a year, at the prices a near-empty
pool gives), so *below par* says nothing about the claim. In the lock the claim traded on average 1.3% below par,
about the shortfall modelled on Core WETH, but the average hides a fall: from 2.6% on the first full day to within
0.3% of par by 22 April, a week before cash came back, and within 0.2% from 24 April. From then a buyer waited at
most five days at 4.25% a year (0.06% at most), so the price left about 0.1% (0.09% to 0.21%) for the expected loss
on Core's claims, a fifteenth of the modelled 1.54%. After the lock the 0.18% comes from the week to 6 May, while the
pool was still nearly full; from the deficit's recording on, aWETH traded within 0.1% of par, as the withdrawal
arbitrage keeps it (the look after the run, below).

**Limits.** Two pools only: CoW Protocol's solvers and trades over the counter are not seen. The discount mixes the
expected loss with the cost of waiting and a premium for cash at once, so the prices near par bound the expected loss
from above rather than measure it. It is the marginal trader's view, not the pure suppliers'.

**A look after the run, not registered.** The period after the lock split at the deficit's recording (18:00 UTC on 6
May): before it, 70 sales of 125 aWETH at 0.39% below par; after it, 1,181 sales of 307 aWETH at 0.10%, the median
price after a swap 0.01% to 0.05% below par month by month (`after_by_month.csv`).

## Chunks 11 and 12

* **11. Confirmatory analysis.** Done (above): data v2.2 frozen on 29 October, G2 passed the same day (0.25.0's
  record, git tag `code-g2`), and G3 that evening, notebook 04 run once on the confirmatory window: a Precise null.
* **12. Secondary analyses and prospective run.** Begun (0.26.0, above): H1-S, H2 and H4, registered and run once
  on 30 October 2026 (G3s), their borrowing events built by the code rather than stored (the design's D8); H3,
  with the exit histories (D7, 0.28.0; its code, 0.29.0), registered and run once the same day (G3s, H3); H5 and H6, exploratory, run once
  the same day (notebooks 10 and 11; the episode blocks, D9, computed rather than stored; R16 not pulled); for the
  paper, the supplier split and the allocators' cash hoarding, with R20 (notebooks 08 and 09); then the Lido queue
  (R17) and the incident event studies; in week 26 the frozen
  pipeline pulls 17 October 2026 to 31 March 2027 and runs equation (1) once; the reproducibility
  package in week 32.

## Module map (version 0.37.0)

| Module | Role |
| --- | --- |
| `config.py` | Reads `config/study.yaml`, `config/markets.yaml`, `config/prices.yaml`, `config/episodes.yaml`, `config/sources.yaml`, `config/governance.yaml`, `config/incidents.yaml`, `config/labels.yaml` and `.env` into frozen settings (`config/destinations.yaml` is read by `destinations.py` and `bots.py`) |
| `util.py` | Time helpers (UTC), month iteration, hex and address helpers, logging, and the data freezes' git tags with the hashes they record (0.25.0) |
| `rpc.py` | JSON-RPC client: batches, rate limit in calls per second, retries, error classes, URL redaction; every `eth_call` from the zero address (a static call); an endpoint whose allowance is used up (HTTP 402) stops the command with exit status 75, never recorded as a failed read |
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
| `http.py` | Downloads of exchange data: rate limit, retries with backoff, 404 told apart |
| `prices_cex.py` | R10: Binance monthly files (checked against their SHA-256) and Coinbase candles |
| `prices_onchain.py` | Price sources (pools, rate getters, Pendle markets, Chainlink aggregators), R11 and the Chainlink answers |
| `prices_balancer.py` | Balancer v2 and v3 pools (discovery and keep rule) and R11's Balancer table |
| `prices_uniswap_v4.py` | Uniswap v4 pools (discovery, changes of liquidity, keep rule; Uniswap's tick maths) and R11's Uniswap v4 table |
| `prices_usd.py` | Dollar prices by asset and hour from R10 and R11; the protocols' oracle prices from R05 and R07 |
| `bq.py` | Google BigQuery: the client (dry runs, capped jobs, downloads through the Storage Read API), the cost guards and the job log |
| `tx_meta.py` | R13: the monthly query, its stored answer, the comparison with the stored logs, gaps filled and a sample checked from the endpoint; `bq-probe` |
| `qa.py` | Checks and reports for chunks 1 to 5 |
| `qa_tx.py` | Checks and report for R13 (chunk 6) |
| `morpho.py` | R19: Morpho Blue's borrows, repayments and liquidations, its markets, and the month-end reads of the contract (chunk 6) |
| `stablecoins.py` | R12's issuance part: USDC and USDT mints and burns, and their total supply at each month's ends (chunk 6) |
| `governance.py` | R18: governance logs and events, titles, proposals with their times, the caller of every configuration change, and the incidents (chunk 6) |
| `qa_sources.py` | Checks and reports for R19, R12's issuance part and R18 (chunk 6) |
| `labels.py` | R15: the wallets, their code read over time by a deployless probe, changes located to the day or the event, each contract's kind, and the labels (chunk 6) |
| `qa_labels.py` | Checks and report for R15 (chunk 6) |
| `transfers.py` | R12's transfers: windows from D1's withdrawals, the monthly query of BigQuery's token transfers (two scans), the stored answers and the four tables (chunk 6) |
| `qa_transfers.py` | Checks and report for R12's transfers, with a sample read again by `eth_getLogs` (chunk 6) |
| `ledger.py` | D1 for the Aave family: scaled balances event by event, the rounding of each implementation era found from the events, channels, attribution through intermediaries, hourly totals, monthly checkpoints |
| `ledger_comet.py` | D1 for Compound v3: supply principals from the Transfers, the index from Comet's accrual replayed between R07's reads (or following utilisation), each account's uncertainty |
| `qa_ledger.py` | Checks and report for D1 (chunk 7); the sample of routed withdrawals for the hand audit |
| `comet_debt.py` | D1_comet_debt: Compound v3 debt account by account from the events, at the replayed borrow index; what no event attributes kept apart (chunk 8) |
| `positions.py` | D2: position spells per wallet and reserve, with collateral flags, e-mode and Compound v3 collateral, month by month (chunk 8) |
| `wallet_status.py` | D3: each wallet's debt in dollars across the eight markets, the 24-hour and 30-day windows, Morpho Blue debt, R15's label and first supply, in runs of hours (chunk 8) |
| `qa_positions.py` | Checks and report for chunk 8, with samples read from the endpoint and the pure-supplier check both ways |
| `emode.py` | Aave-family e-mode categories over time (R04): thresholds, the bitmap of v3.2 and the legacy categories, which assets each counts as collateral (chunk 9) |
| `returns.py` | D5: asset returns by hour at market and oracle prices, the 5-minute bars, and the episodes table with the oracle-divergence rule (chunk 9) |
| `qa_returns.py` | Checks and report for D5 (chunk 9) |
| `exposure.py` | D4: exposure shares at 00:00 and the debt entering the 5% band, liquidation and the underwater zone hour by hour (chunk 9) |
| `qa_exposure.py` | Checks and report for D4, with the hand-check list of the largest collateral (chunk 9) |
| `panel.py` | D6_state, D6_outcomes and D6_pools: the pool × hour state, suppliers by group, flows, outcomes (with the robustness outcome net of what is put back within a day, 0.15.0; the horizons of 12 and 48 hours and A5's outflows with the withdrawals that failed for want of cash, 0.24.0) and the pool list (chunk 9) |
| `shocks.py` | D6_shocks: S1, S2 and their checks, controls and robustness versions, kept apart from the outcomes (chunk 9) |
| `qa_panel.py` | Checks and reports for D6: `qa panel` (state, outcomes, pools; the design's index, spare-cash and published-figure checks) and `qa shocks`, which never read each other's tables (chunk 9) |
| `destinations.py` | Where withdrawn funds go: the exchanges' wallets from the reference files, the destination probes, the deposit addresses and D6_destinations (chunk 10) |
| `report.py` | `ch1runs report`: the data report for the freeze (G1), from the QA reports, the manifests, the hand checks and docs/decisions.md (0.13.0); the guard on the files a data tag records (0.25.0) |
| `bots.py` | D6_bot_links: the wallets linked to the named MEV bots (the bots, their creators, and wallets that paid one in the block of their withdrawal), for D6's group `pure_no_bots` (chunk 10, 0.12.0) |
| `ether.py` | R12's third scan: the owners' own payments of ether within the hour after WETH paid out as ether, from BigQuery's `transactions` and `receipts` (chunk 10, 0.11.0) |
| `failed.py` | R14: the withdrawals that failed, calls at any depth to the pools with a withdrawal's selector, from BigQuery's `traces`, `transactions` and `receipts`, in the months with a pool above 95% utilisation; its dry run, and its reasons decoded (chunk 11, 0.23.0; rules 2, 0.23.2); A5's failures for want of cash, `cash_failures` (0.24.0) |
| `qa_failed.py` | Checks and report for R14 and A5's reading of it, `qa failed` (chunk 11, 0.25.0) |
| `qa_destinations.py` | Checks and report for D6_destinations, with the hand-check sample of deposit addresses (chunk 10) |
| `exits.py` | D7, the wallets' exit histories: H3's risk-set sample for Aave v3's lending pools (the risk set, the exit rule and its 24-hour sit-out, every exit with 20 controls drawn by hash and their sampling weights, the gas cost of the hour before), and D7's own checksum file, `CHECKSUMS_D7.sha256` (chunk 12, 0.28.0) |
| `qa_exits.py` | Checks and report for D7: built and current, the counts against D6_outcomes, the strata and the exit rule, the weights and weighted balances against the risk sets, 50 exits re-derived from D1, the gas cost (chunk 12, 0.28.0) |
| `allocators.py` | R20, the allocators' flows and idle cash, for the paper: the vaults (R15's ERC-4626 vaults with a study-pool event in D1), their Deposit and Withdraw logs decoded, and each day's end their balance of their own asset and their totalAssets() (chunk 12, 0.31.0) |
| `qa_allocators.py` | Checks and report for R20: built and current, every log decoded, 99% of the vault-days read (chunk 12, 0.31.0) |
| `analysis/data.py` | The notebooks' reading of the frozen tables: DuckDB views over the Parquet files, never the shocks; `shocks_alone()` reads them on their own (chunk 11, 0.14.0) |
| `analysis/style.py` | The charts' look (colours, type, axes) and number formats (chunk 11) |
| `analysis/blinding.py` | The blinding's secret, drawn once (a new number only with a reason), its fingerprint and the check; the guard on unblinding, the tag `code-g2` (chunk 11) |
| `analysis/panel.py` | The blinded analysis panel, the only code that puts outcomes and shocks side by side: the shocks blinded with their gaps in place, a pool too short for it refused (`blind_shocks`), the variables of equation (1), the exclusions and flags (A6 as the design writes it, with the wider exclusion for the robustness check, 0.20.0); the placebo of collateral elsewhere and the shock variants, joined to the shocks before the blinding moves them, the destinations of the next 24 hours' withdrawals, and the outcome from the 5-minute bar of the adverse move; the hours of cover over days (chunk 11; 0.19.0; 0.20.0; 0.21.0) |
| `analysis/randomisation.py` | Randomisation inference: S1 shifted by whole days against everything else, at every shift 30 days or more from its true alignment, without revealing the blinding's secret, and refused on a blinded panel whose pools lack S1 for more than 9 days (0.17.2); the p-value and the critical value (chunk 11, 0.16.0) |
| `analysis/estimation.py` | Equation (1)'s estimator: the sample rule (A5's hours above 99% left out, 0.18.0; the pools with fewer than 100 suppliers left out, 0.22.0), the fixed effects taken out exactly, least squares, Driscoll–Kraay errors and their covariance, regressors with no variation left out and named, fixed-b critical values; the code to be registered at G2 (chunk 11, 0.17.0) |
| `analysis/confirmatory.py` | The registered test: the smallest effect of interest, β's interval (H1), H1-P's override and its band of equivalence (0.22.0), the pre-shock placebo (with utilisation at t − 25 beside it, 0.21.0), randomisation inference's p, the decision rule, and the guard that runs only the pilot before G2 (chunk 11, 0.18.0) |
| `analysis/elsewhere.py` | The falsification placebo of collateral elsewhere: the adverse move of the market's collateral that backs less than 1% of the pool's debt, from D4 and D5 alone, never beside an outcome (chunk 11, 0.19.0) |
| `analysis/falsification.py` | The design's falsification tests, reported beside the decision rule: good news, utilisation 30 days earlier, collateral elsewhere, yield-chasing, β without the bots' wallets and without contracts, and where withdrawn funds go (chunk 11, 0.19.0) |
| `analysis/variants.py` | The shock variants of the robustness set, from D4 and D5 alone: S1 without each collateral that backs 10% or more of some lending pool's debt, recomputed by shocks.py's own code, and ETH's realised volatility from its 5-minute returns (chunk 11, 0.20.0) |
| `analysis/inference.py` | The design's checks on β's errors: the wild bootstrap over days with the null imposed, two-way clustering by pool and day with Student's t (the largest of its errors, 0.21.0), leaving out each episode, and the bandwidth (chunk 11, 0.20.0) |
| `analysis/robustness.py` | The robustness set, one change at a time (outcome, shock, sample, group, collateral left out), A2's split of utilisation, S1's variance left by the fixed effects, and the checks not run, with why (chunk 11, 0.20.0; A5's outflow wanted, 0.24.0) |
| `analysis/replication.py` | The secondary horizons (1, 6, 12, 48 and 72 hours, each at twice its bandwidth; 12 and 48 from 0.24.0), the replication on SparkLend and Compound v3 with the design's rule, Compound v3's paused pools left out of their whole episode, and the second look on every market's pools (chunk 11, 0.23.0) |
| `analysis/power.py` | The design's power simulation: the realised regressors read from D6_state and D6_shocks and kept inside, the pilot's noise a week at a time, power and the minimum detectable effect, sensitivities, where β's precision comes from; for a combination of coefficients too, such as H1-P's response, and the power of two one-sided tests; the primary sample's pools, or every pool (chunk 11, 0.17.0; 0.18.0; 0.22.0) |
| `analysis/g2.py` | Gate G2: the record of the registered analysis, `docs/g2_record.json` (the data, the blinding's fingerprint, the registered test, the pilot-based numbers, every file's SHA-256), and its check, `ch1runs g2` (chunk 11, 0.25.0) |
| `secondary/common.py` | What the secondary hypotheses share: the guard that refuses the confirmatory window until the tag `code-g2s`, the loader (H1's primary sample, blinded on the pilot), the fixed-b p-value from equation (1)'s simulation, Student's t and chi-squared tails, Holm's adjustment (chunk 12, 0.26.0) |
| `secondary/coverage.py` | H1-S, equation (1b): β_c on S1 × C, the coverage shortfall in levels, with log C, log hours of cover, every Aave v3 lending pool, and SparkLend and Compound v3 beside (chunk 12, 0.26.0) |
| `secondary/kink.py` | H2, equation (2): the response in five bins of distance to the kink and the registered contrast; equation (3), slope2's regimes, reported (chunk 12, 0.26.0) |
| `secondary/events.py` | H4, equation (5): borrower-driven liquidity shocks (candidates, bursts, the borrower rule from D1 and D2, the conditions on news, governance and A6), matched controls, the stacked event study with errors clustered by stack, flat-rate events below the kink, the pre-trend and S1 after events (chunk 12, 0.26.0) |
| `secondary/family.py` | The family's table: each registered statistic, its two-sided p-value and Holm's adjustment, H3's counting as 1 until it is in (chunk 12, 0.26.0) |
| `secondary/record.py` | The secondary family's registration: the record `docs/g2s_record.json` and its check, `ch1runs g2s` (chunk 12, 0.26.0) |
| `h3/claims.py` | H3, equation (4), on D7: the loader (D7 beside the analysis panel's S1, U and sample rule), the terms, weighted least squares with pool × hour effects and Driscoll–Kraay errors, the conditional logit check, what a larger claim adds by utilisation, the family's table with all four, and the guard that refuses the confirmatory window until the tag `code-g2h3` (chunk 12, 0.29.0) |
| `h3/record.py` | H3's registration: the record `docs/g2h3_record.json` and its check, `ch1runs g2h3`, D7's freeze and files among what it checks (chunk 12, 0.29.0) |
| `exploratory/concentration.py` | Exploratory, after G3s: H1-S's C taken apart into concentration within the pure suppliers, their share of the pool and the buffer, freed in equation (1b), beside equation (2)'s bins, and β_c without each pool; its readings written in the module before it was run (chunk 12, 0.27.0) |
| `exploratory/suppliers.py` | Exploratory, for the paper (decided on 27 October 2026): equation (1) for the direct holders and the managed suppliers (vaults and other contracts) apart, the managed part's outflow exact, the difference of their β from one stacked regression with joint errors, and each part's response at its mean utilisation, with the readings written before the run (0.30.0) |
| `exploratory/hoarding.py` | Exploratory, for the paper (decided on 27 October 2026): the allocators' cash hoarding, the vault-day panel from R20, D1 and D6_state, the withdrawals and the change in idle cash on redemptions with vault and day effects and two-way clustered errors, the wrappers' rule, seven checks and the liquidity layers apart, with the readings and the paper's go/no-go written before any vault's flows or cash were read (0.32.0) |
| `exploratory/contagion.py` | Exploratory, H5: the full hours of the Aave-family lending pools, their stranded pure suppliers' borrowing in the market's other pools and its shares of those pools' borrowing and rise in utilisation, their outflow against matched hours, the routes out of each spell, and the order of exits in the named episodes (the design's D9, computed), with the readings written before the run (0.33.0) |
| `exploratory/buffers.py` | Exploratory, H6: equation (1) with S1 and S1 × U interacted with Umbrella's cover of Core USDC, USDT and WETH from 5 June 2025, the covered pools' response and gradient before and after, β/φ and its change, with the readings written before the run (0.34.0) |
| `exploratory/receivers.py` | Exploratory, beside H5: to whom the stranded pure suppliers of each full spell transferred their aTokens, each receiver classed by what it did next, by type and by how the transfer was sent, and the largest receivers with R15's label (0.35.0) |
| `exploratory/shortfall.py` | Exploratory, beside H5: whether Core WETH's pure suppliers ran after the deficit of 6 May 2026, the cohorts' retained shares against the other WETH lending pools and the five-month spans before the exploit, the wanted withdrawals and the ten largest against the rest, with the readings written before the run (0.36.0) |
| `exploratory/claimprice.py` | Exploratory, beside H5: aWETH's price on Uniswap v3's two aWETH/WETH pools before the exploit, in Core WETH's lock and after it, from their swaps (pulled into `exploratory/E1_aweth_pool_logs`), what the sellers gave up and the discount against the modelled loss, with the readings written before the run (0.37.0) |
| `cli.py` | The `ch1runs` command |
