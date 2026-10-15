# Changelog

All notable changes to the pipeline. Changes to the design itself go in the design document's deviations
log; [docs/decisions.md](docs/decisions.md) lists the ones made while writing the code.

## 0.3.2, 15 Oct 2026

Balancer, and the coverage check on the hours that matter. Written and tested offline; not yet run.

- Balancer v2 and v3 pools are a third DEX venue, in a table of their own (`raw/R11_balancer_prices`), so
  the 37 months of R11 are not read again. `ch1runs balancer-sources` finds every pool from the two Vaults'
  registration events (v2 `TokensRegistered`, v3 `PoolRegistered`), makes a candidate of each pool that
  holds an asset and one of its references, and keeps it by the rule of `price-sources`, against the
  deepest pool of the asset on any venue; `--dry-run` reports what would change. A reference held as an
  ERC-4626 wrapper (Aave's waEthWETH in v3 boosted pools) counts at the wrapper's exchange rate; the study's
  own vault tokens (sUSDe, pufETH) are never taken for wrappers. `ch1runs balancer-prices` reads each
  pool's balances, swap fee and wrapper rate, then Balancer's own quote for a small amount (v2
  `BalancerQueries.querySwap`, v3 the Router's `querySwapSingleTokenExactIn`); `prices_usd` chooses among
  the pools of every venue by the same rule. A venue whose contracts do not exist yet (v3 before December
  2024) is left out.
- Every `eth_call` is sent from the zero address: Balancer v3 answers queries only in a static call, which
  it recognises by a zero `tx.origin` (the default of most clients, not of Nethermind).
- A quote a pool refuses with its own error (paused, beyond its limits) is recorded as `price:reverted`,
  its state rather than a failed read; a revert without data or one refusing the call itself counts as a
  failed read. `qa prices` also fails a month in which a Balancer venue gives no quote and some quote failed
  other than by the pool's refusal (a venue's rows may be too few for the 5% gate), and `balancer-sources`
  stops if a venue answers for none of its candidates and no pool refused.
- `qa prices`: market-price coverage counts only the hours in which an asset is material ($25m or more
  supplied at the last midnight): 99% of them, or all but 24 (decided 12 Oct 2026). The tables add the
  hours priced through a wrapped reference, and Balancer's quotes by venue and month.
- Binance's DAIUSDT is dropped from `config/prices.yaml`: there was no file for any month of the window.
- A month whose only change is in the pools kept is updated in place (R11 and its Balancer table): rows of
  pools no longer kept are removed and only the pools added are read, provided the month's sources key,
  rebuilt from the pools in its rows, matches its manifest; otherwise it is read in full. The first search
  with the corrected rule of 0.3.1 keeps 171 pools instead of 176 (five added, ten dropped), which would
  have meant reading all 37 months again. The dry runs report the months to update, the months to read in
  full and the pool-months to read.
- The test world is shared by the price tests (`tests/price_world.py`) and has Balancer v2 and v3 pools,
  including mixed decimals, a pool registered mid-window, a paused pool and a wrapper that fails for three
  hours. 96 offline tests.

## 0.3.1, 12 Oct 2026

The first full `qa prices` failed on three checks; two were real faults, found and fixed here.

- Pool choice: 0.3.0 valued a pool's reference side at the median price of the asset's pools against that
  reference; where a pool was the only one against its reference, that was its own price, so a pool that
  had died at the bottom of Uniswap's price range looked deeper than any other and set the price (weETH at
  8 × 10^-36 dollars after 21 April 2026, tETH at 7 × 10^41, FXS, and BTC.b from two empty Curve pools).
  The choice now happens in `prices_usd`, not in R11: a pool may set a price only if it holds both of its
  tokens (each side at least 0.01% of its value at its own price) and at least $10,000; among those, the
  one that held the most in dollars 24 hours earlier sets it. Pools drained by sellers still qualify, so
  rsETH's fire-sale price after April 2026 is kept. Checked on six months of the real R11: weETH's worst
  hour against Aave's oracle went from 8,861% (log) to 0.97%, tETH's to 3.3%, BTC.b's to 0.6%.
- R11 holds only reads now: `onchain-prices` rewrites the months written by 0.3.0 without their `value_asset`
  and `chosen` columns, with no new reads, and no longer reads a day before each month. Discovery values
  pools the same way; `price-sources --dry-run` reports whether that would change the pools kept, and how
  many R11 months would be read again, without writing anything.
- Exchange outages: Coinbase published nothing for about five hours on 25 October 2025 and six and a half on
  8 May 2026. A conversion rate (USDT or BTC into dollars) is now carried over a gap of up to 12 hours, and
  the gap check passes an hour in which no product of a venue has a price, for up to 24 hours (listed in
  the report); a longer silence fails, as data never downloaded.
- `qa prices`: the gate on gross errors compares each material asset's market price with its other market
  quotes (10%) and with the oracle by a factor of two; distances from the oracle of 10% or more are
  reported, not gated, since oracles lag depegs (rsETH) and some go stale (GNO, MKR). The report gains a
  table of the pools that set each asset's price, and of venue outages.
- Found, not yet fixed: ezETH's and osETH's liquidity, and by the summer of 2026 rsETH's, left the venues
  searched (docs/decisions.md, Open questions).
- 81 offline tests.

## 0.3.0, 11 Oct 2026

Chunk 5: prices. Written and tested offline; not yet run against the chain or the exchanges.

- R10 (`ch1runs cex-prices`): Binance's monthly 1-minute files for 23 spot pairs, each checked against
  its published SHA-256 (times in milliseconds to 2024 and microseconds from 2025, stored as
  milliseconds; identical repeated minutes kept once, conflicting ones refused; a month without a file
  recorded as such and asked for again for 15 days), and Coinbase's 60-second candles for four products.
- Price sources (`ch1runs price-sources`): every asset the lending registries name, with its sources from
  the new `config/prices.yaml` (63 assets); Uniswap v3 and Curve pools found on-chain against each
  asset's reference tokens, one candidate per pool, asset and reference, kept if they ever held 5% of the
  deepest candidate's two-sided value; Pendle markets found from each PT's first recipients; every
  aggregator of nine core Chainlink feeds, each proxy's description checked. Sources are dated by their
  first block with code.
- R11 (`ch1runs onchain-prices`): every hour at B(T), pool prices (Uniswap v3 `slot0`, Curve `get_dy`)
  with both balances, exchange rates (13 getters on tokens, 5 of Aave's ratio adapters) and Pendle PT
  prices from each market's implied rate. Each asset's DEX price that hour is the pool with the most
  two-sided value 24 hours earlier, among those with a price. A read returned without data is sent again
  on its own; one that reverted is taken to revert again for about a day before it is sent alone again;
  an hour that failed as a whole is read again up to three times. Aave's adapters are read on the source
  the oracle named the hour before, so a second round runs only where it changed.
- `ch1runs chainlink-logs`: every `AnswerUpdated` of those feeds (R11_chainlink_answers).
- `qa prices`: gaps in the dollar-conversion series, and a dollar price for ETH, WBTC, USDC and USDT at
  every hour; Binance against Coinbase; every asset with $25m supplied configured, priced and close to
  the protocols' oracle (Aave, SparkLend, then Compound v3); failed reads in R11; Chainlink answers. Named
  stress episodes (`config/episodes.yaml`) are left out of the agreement checks.
- `ch1runs smoke` adds five probes: Binance files (and a 404 for a month without one), Coinbase candles
  (all 60 minutes of an hour), the Uniswap v3 factory, the Curve MetaRegistry and a Chainlink feed.
- `make chunk5`. Deviations from the design are in docs/decisions.md (pool state instead of swap logs,
  the pool choice, the feeds kept, prices from September 2023, the price checks' thresholds).
- 77 offline tests.

## 0.2.4, 11 Oct 2026

- Compound v3: a price the chain refuses is recorded as such rather than as a gap. The first `qa comet`
  failed on 323 collateral rows, all wUSDM in the USDT market from 7 to 22 August 2025: the market's
  `getPrice` failed at every hour (but 24) until governance replaced wUSDM's price feed and retired it as
  collateral, with 4.5 × 10^-7 wUSDM supplied. A price that reverts is now named `ap:reverted` (collateral)
  or `bp:reverted` (base asset) in `failed_reads`, with a null price. A price read that fails without data
  is first sent once on its own, outside Multicall3, which tells a revert from a request that did not
  complete for one call instead of three re-reads of the hour. Each month's manifest lists the reverted
  reads (`reverted_reads`) with what the revert said.
- `qa comet` fails only on reads that did not complete, names their months with the command that rebuilds
  them, and lists reverted prices in a table. Two checks now say "completed" instead of "succeeded".
- RPC client: an `eth_call` that reverted is recognised before anything else in the error is read, since a
  revert reason is the contract's own text ("try again", for instance, would have looked like a rate limit).
- To apply: `ch1runs comet-state --start-month 2025-08 --end-month 2025-08 --force` (the only month with
  such rows), then `ch1runs qa comet` and `ch1runs qa sky`. No other file changes.
- 58 offline tests.

## 0.2.3, 11 Oct 2026

- RPC client: on Infura, batches of reads at old blocks (the savings-rate checks back to August 2022) came
  back with 50 answers for 50 calls but under ids that matched none of the calls, while batches for later
  blocks matched. Ids returned as text are now matched; after two batch answers in a row that match
  nothing, the command sends its calls one by one, so no call is paid for twice. The warning names the ids
  the endpoint returned.
- Logs no longer show request URLs: the HTTP library printed each one at INFO level, API key included.
  If you ran 0.2.2 or earlier with a key in `ETH_RPC_URL`, regenerate the key.
- The batch probe in `smoke` also checks that answers carry the ids sent.
- 55 offline tests.

## 0.2.2, 11 Oct 2026

- RPC client: a call that the endpoint leaves out of a batch answer twice is now asked for on its own,
  and the warning names what the endpoint returned instead. In the first chunk 4 run, `sky-rates` stopped
  with "missing item in batch response" while reading the block times of the savings-rate changes: the
  same batch was sent nine times and the same item was missing each time. Request ids now start at 1,
  since some proxies treat an id of 0 as absent. No data change; rerun `make chunk4`, which skips
  everything already built.
- 52 offline tests.

## 0.2.1, 10 Oct 2026

- Chunk 1 check: after the Merge an hour now fails only with fewer than half its 300 slots filled, and
  hours below 80% are listed instead. The first full run of `qa hours` flagged four hours with 206 to
  229 blocks: 17:00 and 18:00 UTC on 12 May 2023 (Ethereum lost finality) and 03:00 and 04:00 UTC on
  4 December 2025 (a client bug after the Fusaka upgrade). The hour index was right; the bound of 80%
  was too tight for real network incidents. No data change.
- 51 offline tests.

## 0.2.0, 10 Oct 2026

Chunk 4 of 12: Compound v3 and Sky (design tables R6 to R9), tested offline, not yet run against
Ethereum.

- Hour index: now starts on 1 August 2022 (`extraction.comet_history_start`), because Compound v3 USDC
  launched before the Merge. Proof-of-work hours are found by a forward search from the previous hour,
  and their check allows 150 to 450 blocks an hour. Run `make chunk1` once: it adds the five months of
  2022 and skips the rest. Aave and SparkLend logs still start on 1 January 2023, so no existing file
  changes.
- Compound v3 (`comet-registry`, `comet-logs`, `comet-decode`, `comet-state`): the USDC, WETH, USDT,
  wstETH and USDS markets; their events (R06_comet_logs) and configuration changes from the shared
  configurator and from upgrades (R06_comet_config_logs); hourly state for all markets in one file a
  month (R07_comet_hourly_state), with collateral totals, prices and listing parameters
  (R07_comet_collateral_hourly). `qa comet` checks three identities that hold exactly on-chain.
- Sky (`sky-rates`, `sky-state`): every change of the Dai and USDS savings rates, checked against the
  contracts (R08_sky_rate_changes); hourly savings rates (R09_sky_hourly), the D3Ms that supply SparkLend
  DAI and Aave Prime USDS and the Spark Liquidity Layer's allocator (R09_d3m_hourly), and the aToken
  balances of those holders wherever R03 shows them (R09_liquidity_layer_balances). `qa sky` matches
  every hourly rate change to a logged one.
- Log fetcher: optional topic filters, checked against what the endpoint returns.
- History before the Merge: errors that say it was dropped (EIP-4444) get their own message;
  `comet-logs` reads pre-Merge blocks again until two answers agree, and stops if a pre-Merge market's
  deployment block comes back without logs; R08 is cross-checked against the rates read at every midnight
  since August 2022. `smoke` adds two probes: topic filters, and blocks and logs from August 2022.
- Reads that do not complete are told apart from contract reverts (a revert carries data); R07 reads such
  hours again, keeps rows whose reads failed, and its checks cover every read and every collateral row.
  The Compound v3 registry stops on any failed read rather than write an incomplete collateral list.
- `qa all` runs the chunk 4 checks once chunk 4 has data; `make chunk4` runs the whole chunk.
- 50 offline tests (a simulated Compound v3 market, Sky's contracts and a chain that crosses the Merge
  were added, with endpoints that drop requests or old history).

## 0.1.3, 10 Oct 2026

- Chunk 3: an hour in which a core read failed (reserve data, normalised income or debt, supplies,
  aToken balance) is read again, up to three times, before the month is written. In the first full run,
  one request failed part-way at 13:00 on 28 Jul 2025 and left ten Aave Core reserves without data
  for that hour; `qa state` caught it. Rebuild that month with `--force`.
- Documented a known gap: SparkLend DAI has no rate curve from Oct 2023 to Jan 2024, because its rate
  strategy then had no standard curve (see docs/decisions.md).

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
