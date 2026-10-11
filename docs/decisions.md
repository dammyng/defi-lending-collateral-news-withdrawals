# Decisions: where the code differs from, or adds to, the design

*Experimental design v2* (revision of 5 October 2026) is the source of truth. Writing chunks 1 to 4 led to
the choices below. None changes a hypothesis, an estimating equation or a variable definition. Those that
change what the design says about data collection should be entered in its deviations log before the
design is registered (gate G0); the first table is written in the log's own columns for that purpose.

## For the design's deviations log

| Date | Section | Change | Reason |
| --- | --- | --- | --- |
| 7 Oct 2026 | Data collection, part 1: R1 | R1 stores the last block before each hourly boundary instead of one row per block; base fee is not stored | Places every block in its hour exactly (hour = block time rounded down) for about 170,000 header calls instead of about 10 million; gas variables were dropped from the design |
| 7 Oct 2026 | Data collection, sources | Logs and contract state are pulled by the project's own Python extractor, not cryo | One tested environment with no Rust toolchain; a manifest per file; log ranges that adapt to each provider; Multicall3 reads that survive version changes; unknown events counted rather than lost |
| 7 Oct 2026 | Data collection, part 1: R2 to R4 | Event logs start on 1 January 2023, not 1 October 2023; R5 still starts on 1 October 2023 | Wallet balances (D1, D2) must be rebuilt from each market's first listing, and Aave Core listed its first reserves on 27 January 2023 |
| 7 Oct 2026 | Data collection, part 1: R5 | Two rounds of Multicall3 reads per market and hour, in bundles of up to 150 reads: about 5 to 7 calls an hour for Aave Core, about 250,000 to 300,000 in all, not 26,000 a market | Oracle prices and rate curves can only be read once round one has named the oracle and each reserve's strategy; Aave Core has about 60 reserves |
| 7 Oct 2026 | Data collection, part 1: R4 | The caller type (vote, steward, risk oracle) is added in chunk 6 from transaction senders (R13) and the governance list (R18), joined on the transaction hash | A log does not record who sent its transaction |
| 10 Oct 2026 | Data collection, part 1: R1 and R6 | Compound v3 logs and the hour index start on 1 August 2022, before the Merge; Aave and SparkLend logs keep 1 January 2023, and hourly state 1 October 2023 | Base-asset positions (D1, D2) must be rebuilt from each market's launch, and Compound v3 USDC launched on 26 August 2022 |
| 10 Oct 2026 | Data collection, part 1: R6 | Configuration changes come from the shared configurator, filtered by market, and from the market's upgrades, in a second table with R4's layout; `SetConfiguration` gives one row per changed field | One row per parameter change, as for Aave; a configuration takes effect only when the market is upgraded, so upgrades are kept with it |
| 10 Oct 2026 | Data collection, part 1: R7 | R7 adds the base asset held by each market (its spare cash), the rate curve and the base price every hour, and a second table with each collateral's total, price and listing parameters | Spare cash is the design's moderator; the curve gives kink and slope2 for D6; collateral totals reconcile D2 and give exposure shares (D4) |
| 10 Oct 2026 | Data collection, part 1: R8 | DSR changes come from the Pot's anonymous LogNote records, and every change in R8 is checked against the contract at its block | The Pot predates named events; LogNote is what it emits |
| 10 Oct 2026 | Data collection, part 1: R9 | R9 also covers the D3M that supplies USDS to Aave Prime, the Liquidity Layer's aToken balances in any Aave-family market (not only SparkLend), and the savings rates every hour | The intermediated share (secondary heterogeneity) is needed in every pool; hourly rates check R8 |

## Further choices (no change to the design)

**Finalised blocks only.** Nothing beyond the endpoint's `finalized` head is read, so a chain
reorganisation cannot change a stored row. The cost is a lag of about 15 minutes behind the chain tip,
irrelevant for a historical window.

**Exact integers.** Amounts, rates and indexes are stored as decimal strings, never floats. Analysis
code converts them deliberately (see the data dictionary).

**Addresses from the chain.** Only each market's `PoolAddressesProvider`, pool, configurator and
current oracle are configured, and the pool and configurator are verified on-chain. Reserves, tokens,
rate strategies and oracles are discovered from events, each valid from the block it appeared. A market
not yet deployed by the end of a window is skipped, so short trial windows work.

**What R5 adds.** Besides the design's list (indexes, rates, scaled supply and debt, spare cash, oracle
price), R05 keeps the whole configuration bitmap and its decoded flags and caps (needed for the freeze
and pause exclusions), stable debt up to v3.1, the deficit from v3.3, the oracle address, the rate curve
read from the strategy every hour (both before and after v3.1, so the kink and slope2 never depend on
whether a rate event was logged), and a list of failed reads.

**Units as emitted.** R04 keeps parameters in the units the contracts emit, so RateDataUpdate's curve is
in basis points while R05 reports the same curve in ray. The data dictionary lists the units by
parameter.

**GHO's token events are decoded** although GHO is excluded from the sample: its debt token is part of
Aave Core and emits frequent discount events, which would otherwise swell the unknown-topic count that
gates chunk 2.

**Network incidents in the hour index.** R01 counts the blocks in every hour, and after the Merge each
missing block is a missed slot. A few hours lost about 30% of their slots: 17:00 and 18:00 UTC on 12 May
2023 (loss of finality) and 03:00 and 04:00 UTC on 4 December 2025 (a client bug after the Fusaka
upgrade). The data are right; the check that flagged them now fails only below half the slots and lists
the rest. The share of slots filled, from R01, could serve as an exclusion or control in D6, since
transactions are harder to land in such hours.

**Hourly grid only.** The design's 5-minute timing check needs withdrawals placed in 5-minute bars.
Chunk 9 will either build a 5-minute index for the months that contain shock hours
(`ch1runs hours --grid-minutes 5`, whole months, since each run replaces a month's file) or read the
timestamps of blocks that contain withdrawals; both cost far less than a 5-minute grid over 45 months.

**Rate limit counted in calls.** `RPC_MAX_RPS` counts every call inside a JSON-RPC batch, because hosted
providers meter calls, not HTTP requests.

**Blinding.** The checks in chunks 1 to 4 never relate withdrawals to shocks, and the trial run uses the
pilot window. Nothing here looks at confirmatory outcomes.

**History before the Merge (chunk 4).** Since 2025 some endpoints drop blocks and receipts from before the
Merge (history expiry, EIP-4444), and a load-balanced endpoint may mix servers that kept them with servers
that did not, so a request can come back as an empty list rather than an error. The hour index, Compound
v3 USDC and the savings rates need August and September 2022. Four guards: `make smoke` probes block
15,400,000; an error that names pruned or expired history stops the run with a message; `comet-logs` reads
blocks before the Merge again until two answers agree, and stops if a pre-Merge market's deployment block
(where its proxy logs `Upgraded` and `AdminChanged`) comes back without logs; and R08 is cross-checked
against the rates read at every midnight since August 2022, so a missing rate change shows. The final
backstop is chunk 7's supply reconciliation: positions opened in 2022 and missed would leave balances
that do not add up to the market's total supply.

**One Compound v3 file per month.** R07 reads every market in the same Multicall3 bundles, which takes
about a third of the calls that reading market by market would. The cost is that adding a market to the
config rebuilds the months already read; collateral listed later does not, since it has no rows in
earlier months.

**Dropped reads and reverts are told apart.** A Multicall3 sub-call that fails with return data is the
contract's answer (Compound's `getAssetInfoByAddress` reverts with `BadAsset` for collateral not yet
listed); one that fails or answers without data is a request that did not complete. R07 reads the hour
again only for the second kind, so a deterministic revert never costs repeated reads.

**A price the chain refuses is an answer, not a gap (0.2.4).** Comet's `getPrice` calls the asset's price
feed and reverts when the feed reverts or reports a price of zero or less, so a feed that stops answering
on-chain leaves the market itself without a price. Up to 0.2.3 such hours were recorded like reads that
did not complete, and `qa comet` failed on them. Now a price that reverts with data is recorded at once
as `ap:reverted` (collateral) or `bp:reverted` (base asset); one that fails without data (a revert
without data looks, inside Multicall3, like a request that did not complete) is first sent once on its
own: an "execution reverted" answer settles it the same way, a value fills the row, and only a read that
fails on its own too has its hour read again. The check counts only reads that did not complete; reverted
prices are listed in the report with the hours and the collateral supplied, and the month's manifest
records what each revert said. Only price reads are treated this way: the other reads are the market's
own storage, where a revert would signal a fault that the checks should catch.

**Gap check for thin markets.** Chunk 2's rule (no 24 hours without a log once a market is busy) catches an
endpoint that answered an empty list, but only where a quiet day is implausible. For Compound v3 it gates
only markets with a log in at least 90% of their hours once busy (USDC, WETH and USDT are expected to
qualify); thinner ones, perhaps wstETH and USDS, are reported without failing the check.

**Holders found in R03.** An aToken balance can only become positive through a Transfer to the holder, so
R09 reads each configured holder's balance only in the reserves where R03 shows such a transfer, from its
block: a dozen reads an hour instead of several hundred. R09 therefore needs chunk 2's R03 for the same
months, and the manifest records the pairs read, so a month is rebuilt if R03 later shows a new one.

**Configured addresses are checked.** The Compound v3 registry stops if a market reports another base
token; `sky-state` stops if a configured D3M pool or allocator vault reports another ilk, and the checks
fail if the D3M hub names a pool other than the configured one at any hour (a replaced pool, to be added
to the config).

## Known gaps in the data

* **SparkLend DAI rate curve, 1 Oct 2023 to 29 Jan 2024** (2,895 hours in R05). Spark's DAI rate
  strategy in that period tracked the Sky savings rate and had no kink, and it exposes none of the
  standard curve functions, so `rate_interface` and the four `*_ray` columns are null. Spark DAI is a
  design placebo and its rate is not used by the primary test; if needed, it can be rebuilt from the
  savings rate and D3M data of chunk 4.
* **wUSDM price in Compound v3 USDT, 7 to 22 August 2025** (323 hours in R07's collateral table). The market
  could not price wUSDM at any hour from 23:00 UTC on 7 August to 09:00 UTC on 22 August, except for the 24
  hours from 19:00 on 14 August: a pattern that fits a feed refusing prices more than a day old and updated
  once in that fortnight. Between 09:00 and 10:00 on 22 August governance replaced the feed (with one that
  returns 1, that is 10^-8 dollars) and cut the borrow collateral factor and the supply cap to zero (block
  23,195,830, transaction 0xca4963222bc007daf920008f9f3ff3127c2fca21b4455ad021349bb97243c881), which retired
  wUSDM as collateral. Only 4.5 × 10^-7 wUSDM was supplied then (at most about 100,000 wUSDM, briefly, in
  December 2024), so nothing in the analysis depends on these hours. The feed reverted without revert data,
  so inside Multicall3 the reads looked like requests that had not completed; sent on their own, each came
  back "execution reverted". 0.2.4 records them as `ap:reverted` (listed in the manifest of `month=2025-08`
  and in the chunk 4 report).

## Open questions

* **Compound v3 utilisation above 100% (chunk 9).** Comet lends out its reserves, so borrows can exceed
  supply: R07 has utilisation above 100% in 2 (USDT) to 94 (wstETH) hours per market, and the reserves
  identity holds exactly in all of them. A buffer measured as one minus utilisation turns negative in
  exactly those hours, which are among the tightest; spare cash over supply (`base_balance` ÷
  `total_supply`) stays defined. To settle when D6 is built.
* **Exact Compound v3 principals and borrow positions (chunks 7 and 8).** Supply, Withdraw and Transfer
  report present values; a wallet's principal (its scaled balance) needs the supply index at the event's
  block, which no event carries. R07 gives the index each hour, and between accruals it grows by rate ×
  time, so chunk 7 can either replay the accruals event by event (each event accrues interest first) or
  approximate with the hourly index and reconcile against `userBasic` read at month ends. Borrow positions
  are harder: a base transfer that borrows from the sender or repays the receiver's debt emits no event,
  so the pure-supplier check (chunk 8) will read `userBasic` for the wallets it classifies. To decide when
  chunks 7 and 8 are written.

* **Data deposit size.** Raw logs dominate the volume (an estimate of 10 to 20 GB for chunks 1 to 3).
  OSF Storage allows 5 GB for a private project and 50 GB for a public one; depositing the R-tables
  without `source/` (which the code rebuilds) may fit, otherwise the data go to a data repository linked
  from OSF. To decide after the full run, when the sizes are known.
* **Licence for the data.** CC BY 4.0 is suggested for the deposited data and documentation; to confirm
  with the supervisors and the university's research data policy.
