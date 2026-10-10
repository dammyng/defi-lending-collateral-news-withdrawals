# Decisions: where the code differs from, or adds to, the design

*Experimental design v2* (revision of 5 October 2026) is the source of truth. Writing chunks 1 to 3 led to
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

**Hourly grid only.** The design's 5-minute timing check needs withdrawals placed in 5-minute bars.
Chunk 9 will either build a 5-minute index for the months that contain shock hours
(`ch1runs hours --grid-minutes 5`, whole months, since each run replaces a month's file) or read the
timestamps of blocks that contain withdrawals; both cost far less than a 5-minute grid over 45 months.

**Rate limit counted in calls.** `RPC_MAX_RPS` counts every call inside a JSON-RPC batch, because hosted
providers meter calls, not HTTP requests.

**Blinding.** The checks in chunks 1 to 3 never relate withdrawals to shocks, and the trial run uses the
pilot window. Nothing here looks at confirmatory outcomes.

## Known gaps in the data

* **SparkLend DAI rate curve, 1 Oct 2023 to 29 Jan 2024** (2,895 hours in R05). Spark's DAI rate
  strategy in that period tracked the Sky savings rate and had no kink, and it exposes none of the
  standard curve functions, so `rate_interface` and the four `*_ray` columns are null. Spark DAI is a
  design placebo and its rate is not used by the primary test; if needed, it can be rebuilt from the
  savings rate and D3M data of chunk 4.

## Open questions

* **Data deposit size.** Raw logs dominate the volume (an estimate of 10 to 20 GB for chunks 1 to 3).
  OSF Storage allows 5 GB for a private project and 50 GB for a public one; depositing the R-tables
  without `source/` (which the code rebuilds) may fit, otherwise the data go to a data repository linked
  from OSF. To decide after the full run, when the sizes are known.
* **Licence for the data.** CC BY 4.0 is suggested for the deposited data and documentation; to confirm
  with the supervisors and the university's research data policy.
