# Decisions: where the code differs from, or adds to, the design

*Experimental design v2* (revision of 5 October 2026) is the source of truth. Writing chunks 1 to 9 led to the
choices below. None of those in the first table changes a
hypothesis, an estimating equation or a variable definition. Those that change what the design says about data
collection should be entered in its deviations log before the design is registered (gate G0); the first table
is written in the log's own columns for that purpose. The second table, decided on 24 and 25 October 2026
before and while the derived tables of chunk 9 were built, does change variable definitions and, in its fifth
row, the model: it is for the deviations log too, and for the supervisors to confirm before gate G2.

On 26 October 2026 it was decided that nothing is registered or published while the work is under way: the
design's gates are internal milestones, recorded by git tags and the data's checksums, and one replication package
goes to OSF at the end. The deviations log keeps its role as the dated record of every change; with no
registration made at the time, it is the record a reader has of what was decided before the results were seen.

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
| 11 Oct 2026 | Data collection, part 1: R11 | DEX prices are read from pool state at B(T) every hour (Uniswap v3 `slot0`, the marginal price; Curve `get_dy` for a small amount), not computed from swap logs; PT prices likewise come from each Pendle market's implied rate after its last swap, read with `eth_call` | A price at every boundary, also in hours without a swap, at the same block as every other state variable, for a few bundles of reads an hour instead of every swap in every pool. Depegs within an hour are timed in chunk 9 from 5-minute reads of the shock hours |
| 11 Oct 2026 | Data collection, part 1: R11 | Each asset's DEX price comes from one pool each hour: among the pools that hold both of their tokens (each side at least 0.01% of the pool's value at its own price) and at least $10,000, the one that held the most, in dollars, 24 hours earlier (amended 12 Oct 2026, 0.3.1). Pools are found on-chain (Uniswap v3 factory, Curve MetaRegistry and, from 0.3.2, Balancer's two Vaults; from 0.3.3, Uniswap v4's PoolManager) against each asset's reference tokens and kept if they ever held 5% of the deepest pool's value | The design names no pool. A rule fixed in advance and ranked on the day before cannot follow the shock: a pool that sellers drain, or that liquidity providers leave, during a run stays the price source for that day. A pool emptied on one side, or left at the edge of its price range, quotes a price no trade could get, and a dust pool's price goes stale |
| 11 Oct 2026 | Data collection, part 1: R11 | Exchange rates are read for every rate-bearing asset in the markets (13 tokens through their own getter, 5 through Aave's ratio adapters), not only wstETH, weETH, rsETH and sUSDe; Chainlink answers are kept for nine core feeds (ETH, BTC, USDC, USDT, DAI, LINK and stETH in dollars; stETH in ether; WBTC in bitcoin) | Every staking and yield token that backs debt needs its fundamental value. The protocols' own oracle prices are already in R5 and R7 every hour; the feeds kept date the reference prices |
| 11 Oct 2026 | Data collection, part 1: R10, R11 | Prices start on 1 September 2023, a month before the hourly state | D5's 24-hour windows need prices before the first hour of R5 |
| 15 Oct 2026 | Data collection, part 1: R11 | Balancer v2 and v3 pools are added as DEX price sources, in a table of their own (R11's Balancer table), and compete with the Uniswap v3 and Curve pools under the rule above. Pools are found from the Vaults' registration events and priced with Balancer's own swap queries at B(T); a reference token held through an ERC-4626 wrapper (Aave's waEthWETH) counts at the wrapper's exchange rate | Staking tokens with $100m to $1bn supplied (osETH for most of the window, ezETH from May to November 2025, rsETH from July 2026) had no eligible Uniswap or Curve pool, and Balancer, where they had large pools, was not searched. A separate table leaves the 37 months of R11 as they were read |
| 16 Oct 2026 | Data collection, part 1: R11 | Uniswap v4 pools without a hook are added as DEX price sources, in a table of their own (R11's Uniswap v4 table), under the same rule. The price is the pool's marginal price; its depths are what its liquidity positions hold at that price, rebuilt from its `ModifyLiquidity` events with Uniswap's integer maths and checked every hour against its in-range liquidity; native ether counts as the reference WETH or ETH | With Balancer read, ezETH (from 3 November 2025) and rsETH (from late June 2026) still lacked a market price for thousands of material hours, and by 2026 their largest pools were on v4. v4 holds all pools' tokens in one contract, so a pool's balances cannot be read; its positions give the same quantity as a v3 pool's balances, less uncollected fees |
| 16 Oct 2026 | Checks: prices | Hours declared without a market (`no_market` in `config/prices.yaml`: asset, days, reason) are not counted against the coverage gate where the data confirm them: no exchange configured, and every pool of the asset read in full, its reference priced, and under $10,000 or one-sided. A declared material hour the data cannot confirm fails a check of its own | Some assets had no market at all for months (ezETH after the Balancer v2 exploit drained its only eligible pool). The gate exists to catch data faults, and an hour with no market is a fact about the market to be handled in D5, not a fault; a declaration rather than an automatic exemption makes each such span a documented, checked claim, so a venue left unsearched cannot pass as no market unnoticed |
| 15 Oct 2026 | Checks: prices | Market-price coverage of assets with $25m or more supplied counts only the hours in which the asset is material ($25m or more supplied at the last midnight, all markets together): at least 99% of them, or all but 24 | A market price matters in the hours an asset carries weight in the panel; counting every hour failed assets for months in which they held a few million dollars (eBTC from July 2026) |
| 11 Oct 2026 | Checks: prices | "No gap over an hour" gates the two series that turn other exchange prices into dollars (Coinbase USDT-USD, Binance BTCUSDT), except during an outage of the whole venue of at most 24 hours, over which the conversion rate is carried (12 hours at most); ETH, WBTC, USDC and USDT must have a dollar price at every hour by any route; other pairs' gaps are reported. "Binance and Coinbase within 0.5%" must hold in 99.9% of the hours outside named episodes, each episode padded by 24 hours after its end. Added: every asset with $25m or more supplied must agree with its other market quotes (10%) and stay within a factor of two of the protocols' oracle; nearer distances from the oracle are reported, not gated (amended 12 Oct 2026) | Coinbase publishes no candle for a minute without trades, and had two outages in the window; a single bad print on one venue should show in the report without stopping the pipeline. Oracles lag depegs and some go stale, so the gate on data errors compares markets with each other, and the oracle only for gross errors |

| 16 Oct 2026 | Data collection, part 1: R13 | R13 holds every transaction in which a lending contract of the study (every address in the registries of chunks 2 and 4: pools, configurators, providers, oracles, rate strategies, aTokens, debt tokens, Compound v3 markets) emitted a log, or that was sent to one, so failed direct calls are in with status 0. Source: Google's BigQuery dataset, one query a month, with transactions BigQuery lacks read from the endpoint and 12 a month checked against it field by field. Columns added: block, time, transaction index, value, gas limit, fee caps, base fee, transaction type, the lending logs in it and their markets; "gas price" is the effective gas price | "A transaction touching a lending contract" made exact: logs give every successful one, the target the failed direct calls (failed calls through routers are in the traces, R14). The design names RPC receipts and BigQuery; about 4.3 million transactions are too many to read one by one from a rate-limited endpoint (some 9 million calls), so BigQuery is the source and the endpoint the check. The added columns cost little (about $1 over the window): the sender serves the attribution rules, the type R15 (type 4 marks EIP-7702 delegation), and the fee columns are the design's gas price with its parts. Aave and SparkLend count from January 2023, when their stored logs start (Aave Core's contracts were deployed in late December 2022, before any reserve was listed) |
| 16 Oct 2026 | Checks: coverage | The coverage check against BigQuery is made when R13 is built (chunk 6), not with D1, and log by log as well as by day: every lending log in BigQuery (or in a receipt read from the endpoint) must be in the stored logs, with no tolerance; daily counts must agree within 0.1%, as registered | The comparison uses the query R13 runs anyway, so it costs nothing more, and a missing withdrawal is an error however busy its day; checking before D1 is built means a month the endpoint read incompletely is fetched again before anything is derived from it |
| 22 Oct 2026 | Derived tables: D1 | D1 covers debt as well as supply: variable and stable debt tokens in the Aave-family markets (GHO's included), with channels for borrowing, repayment, liquidation, bad debt written off (`deficit`), rate swaps and GHO's discount. It adds the counterparty, the routed-via address for deposits too, the balance after the transaction, the transaction's sender and target (R13) and, for Compound v3, whether the index was exact. Built from R2, R3, R4 (the tokens' upgrades), R13 and R1; for Compound v3 from R6, R7, R13 and R1. R8, R12 and R14 are not needed for it | D2 holds scaled debt beside supply, D3's pure-supplier status needs debt, and D6 and D8 need borrowing; reconciling debt as well as supply checks the ledger twice over. The sender serves the attribution audit and R15. R8 (Sky's rates), R12 (transfers out of wallets) and R14 (failed attempts) describe what surrounds a balance change, not the change |
| 22 Oct 2026 | Derived tables: D1, attribution rules | The rules are applied to aTokens followed through any number of addresses within a transaction, first in first out: a withdrawal is the wallet's whose balance fell however many contracts the aTokens passed through (`routed_via` names the first); aTokens deposited for one address and passed on in the same transaction are the deposit of the wallet that ends with them; transfers through intermediaries are transfers between the two ends; a liquidation is never netted (the borrower's collateral leaves the borrower, and what the liquidator receives is the liquidator's). A liquidation's protocol fee, deficits covered and unbacked mints are channels of their own besides liquidation, repayment with aTokens and treasury mints | The design's rule names one gateway or router that burns what it receives. On the real data routes have two hops or more, and contracts (collateral swaps, vaults) supply for themselves and pass the aTokens on in the same transaction: Aave Prime's busiest router alone carried 2,912 routed withdrawals and 2,411 routed deposits. Following the tokens needs no list of routers (R15) and covers contracts not yet labelled |
| 22 Oct 2026 | Derived tables: D1 | How token amounts are rounded is decided for each implementation era of each token from the events, and every event is checked. From Aave v3.5 (7 August 2025, block 23,088,584 in Aave Core and Prime) the token events report differences of balances rounded down (aTokens) or up (debt), not the amounts the action implies. The ledger tests each era's events (a transfer's scaled amount against its amount; a Mint's or Burn's amount against the pool event's) and builds the months concerned again when a verdict changes; each event's `balanceIncrease` must equal the interest the ledger's own balance earned | An exact reconciliation needs the exact rule, and the design predates v3.5. No list of upgrades with their rounding exists to configure, and a misread era shows at once (2,294 mismatches in Aave Prime's first August 2025 build, before the verdict settled). An index of exactly one ray (a reserve nobody borrows from: Prime's ezETH and tETH) gives no evidence either way, so such a reserve takes its rounding from the other tokens of the same implementation |
| 22 Oct 2026 | Derived tables: D1 (GHO) | GHO's debt token in Aave Core is modelled as gho-core's GhoVariableDebtToken: the discount on accrued interest is burnt (channel `discount`), and from AIP 308 (1 September 2023, the token's first upgrade) a repayment of the whole debt burns the whole balance; before it, such a repayment burnt its amount plus the discount and could leave a unit. Aave Prime's GHO has its market's standard tokens | Found in the data: with the full-repayment rule from the start, seven balances fell below zero by one unit and GHO's debt total stayed up to six units below R05's at every hour from October 2023; with it from AIP 308 every hour reconciles exactly. The governance record agrees: a full repayment could leave dust, the GHO reserve was paused on 25 August 2023, and AIP 308 upgraded the token on 1 September |
| 22 Oct 2026 | Checks: supply reconciliation | The reconciliation covers variable debt as well as aToken supply, and is exact for the Aave family (no difference at any hour). For Compound v3 it holds within 10^-5 of the total supply base rather than to rounding | Compound v3 emits no index. The ledger replays Comet's accrual between R07's hourly reads, exact in about nine hours in ten; an account accrued without an event (reward claims) leaves an hour's indexes off by a few parts in 10^9. On the three markets launched after October 2023 the largest gap was 6 x 10^-9 |
| 22 Oct 2026 | Data collection, part 1: R7 | Compound v3's hourly state starts at the first market's launch, 1 August 2022 (`comet_state_start`), not 1 October 2023 | A supply principal depends on the index at every event since launch, and R7 is where the index comes from; the extra 14 months are about 20,000 Multicall3 calls |
| 22 Oct 2026 | Derived tables: D1 (Compound v3) | From 0.5.1 the replay of Comet's accrual switches, at an upgrade of the market within the hour (`Upgraded` in R6's configuration table), to the rate curve R7 reads at the hour's end, and an index after such an upgrade is marked exact only if the replay then ends on R7's index; in an hour with a single accrual, that accrual takes R7's own index. An absorption after which Comet emitted no Transfer is credited to the borrower with what R7's total supply base gained over the hour beyond the ledger's other events (with several in an hour, to the one whose seized collateral, at its liquidation factor from R7's collateral table, covered the debt) | An upgrade does not accrue, so the first accrual after it applies the new curve to all the time since the last one: on 9 May 2025 USDT's index after an upgrade that changed its curve was taken from the old curve, 9.3 x 10^-7 off but marked exact. Comet's first implementation (USDC, August and September 2022) emitted no Transfer for the supply an absorption left the borrower: four absorptions left $2.68 to $8.02 that the ledger missed. In the first full run (0.5.0) these left USDC's gap at up to 2.7 x 10^-6 and two balances below zero (an absorbed borrower withdrawing what the ledger had missed; an account after an upgrade); with the changes all five markets reconcile within 6 x 10^-10 at every hour from August 2022 |
| 22 Oct 2026 | Checks: supply reconciliation | For Compound v3, from 0.5.1: from one hour to the next, the gap between the summed principals and R7's total supply base may move by no more than the error the ledger declares for the events in between (`error_allowance` in D1_hourly_totals), and the gap must stay within 10^-6 of the total supply base (was 10^-5). Both were fixed before the first full run's USDC and WETH results were read | The tolerance of 10^-5 was more than 1,000 times the largest gap then seen (6 x 10^-9) and passed real faults: the two cases above, or any missed event under $5,000 on a market with $500m supplied. A check scaled by the declared error fails a missed or misread event of any size, and tests the error model that decides when a balance below zero is rounding; 10^-6 is a backstop against slow drift. The registered rule is "to rounding", which Compound v3, emitting no index, cannot meet exactly |
| 22 Oct 2026 | Checks: attribution | Added to the registered 100 random routed withdrawals: each of the ten routers that carried the most routed withdrawals is checked at least five times, counting the rows the random sample gave it (`reports/ledger/attribution_audit_routers.csv`); `qa ledger` passes the attribution checks when every row of both files says yes | The random sample estimates how often attribution is wrong (100 correct of 100 puts the rate below 3%, at 95% confidence), and gives each router about its share, so a contract that routes withdrawals its own way could carry a systematic error the sample barely touches. On the real data the ten busiest routers carry 71% of the 452,702 routed withdrawals, and the random sample gave the fifth to the tenth one to three rows each; the top-up adds 18 |
| 22 Oct 2026 | Data collection, part 1: R11 | A pool that charges more than 1% a swap sets no price, and does not count against a declared hour without a market (amending the rule of 11 October; 0.5.1) | Arbitrage moves a pool's price back towards the market only when the gap exceeds the pool's fee, so a dearer pool's price says little about the market. Of the 139 Uniswap v4 pools kept, 56 charge more than 1% (40 of them rsETH's, at up to 99.99%); one charging 40% would have priced rsETH at 0.77 ether at 22:00 UTC on 29 June 2026, 28% below its other pool and its exchange rate, in the hour the main pool's liquidity was withdrawn. Uniswap v3's tiers (at most 1%), Balancer's pools (none above 1%) and Curve's are unaffected |
| 22 Oct 2026 | Data collection, part 1: R19 | R19 holds Morpho Blue's liquidations as well as its borrows and repayments, with each event's change in the borrower's borrow shares (exact) beside the assets, and the markets' parameters from CreateMarket; at every month's end the contract's totals for every market and the positions of 25 of the month's borrowers (drawn by hash) are read, and `qa morpho` requires the events to match them exactly (0.6.0) | A liquidation also reduces a borrower's debt, and writes off bad debt; shares, unlike assets, change only through these three events, so positions are exact without an index, and the contract's own figures show any log the endpoint failed to return |
| 22 Oct 2026 | Data collection, part 1: R12 | The issuance part of R12 comes from the tokens' own events by `eth_getLogs` (USDC's Mint and Burn; USDT's Issue, Redeem and DestroyedBlackFunds), from 1 January 2023, with each token's total supply read at the first and last boundary of every month, and `qa issuance` requires mints less burns to equal its change exactly; DestroyedBlackFunds is kept as a kind of its own (0.6.0) | USDT's Issue and Redeem log no Transfer, so transfers from or to the zero address would miss them; Tether's removal of a blacklisted holder's balance lowers the supply but is a seizure, not a redemption, so D6 can decide whether net issuance counts it; the transfers out of withdrawers' wallets, R12's other part, follow |
| 23 Oct 2026 | Data collection, part 1: R18 | Governance comes from the governance contracts' own events, read over the whole hour index (0.6.1): Aave's Governance v2, Governance v3's core and Ethereum's payloads controller, Compound's GovernorBravo and the Compound Governor, Sky's pause (its anonymous LogNote: spells scheduled and cast) and Spark's StarGuard, with block times from the chain. BGD's governance cache is used only to check the event topics. Titles are fetched from IPFS through a public gateway (Aave), or taken from the description (Compound) or `description()` (spells, Spark payloads) | The events are what the cache mirrors, and give every step's time to the block on every protocol in one form; the cache covers Aave alone. A title is a label for reading, never a variable, so the one source off the chain is confined to it, and a gateway that fails leaves the title empty |
| 23 Oct 2026 | Data collection, part 1: R4 and R18 (caller type) | Every transaction that changed a market's configuration gets one caller type by rules applied in order: `vote` if a proposal, payload or spell was executed in it, whoever sent it; `deployer` for a contract creation; for a transaction sent to Safe's MultiSend, the targets of the calls it made; else its target, then its sender, matched against named accounts (`steward`, `risk_oracle`, `guardian`, `automation`, `deployer`), each with its source and a confidence (`documented` or `inferred`); `deployer` for a market's own admin contract (a Comet's proxy admin included) called directly within seven days of its first change; else `unknown`. `qa governance` requires every change of interest-rate parameters to have a known caller. Added to the design's three types: guardian, automation, deployer and unknown | Votes are often executed by keepers or anyone at all, so the sender cannot decide a vote. On the real data many changes are neither votes nor stewards: Spark's cap automator (about 1,000 transactions), its ALM relayer (342), Chainlink keepers running fixed rules, guardians' freezes and the set-up at each launch. Folding them into the design's three types would credit stewards or votes with changes neither made, and H4 needs to know who set each rate |
| 23 Oct 2026 | Data collection, part 1: R18 (incidents) | The incidents are coded by a rule written before outcomes are examined: an exploit, oracle failure, depeg, custodial loss or trading-venue failure outside the studied markets' own governance, named in the design's stress episodes, whose trigger a source or the chain times to the minute. Each has its start, its first transaction on Ethereum where there is one (checked on chain to be within an hour of the start), at least two sources and the studied markets directly exposed (from R05 and R07). Market-wide sell-offs with no single trigger, behaviour in the studied markets themselves, and the WBTC custody change (no time of day found) stay as episodes only. The list is frozen with data v2.0 | The design asks for each incident's first transaction and two sources but gives no rule for what counts as one. A rule fixed in advance keeps incidents from being chosen by their effects; a trigger time lets D9 align blocks to the minute; a first transaction outside Ethereum cannot be checked here and is named in the note instead |
| 23 Oct 2026 | Data collection, part 1: R15 | Code over time is read by a deployless eth_call (0.6.2): a 69-byte constructor, sent with no `to`, returns each address's EXTCODEHASH and the first 32 bytes of its code, 380 addresses a call (or 1,000 with a state override, where the endpoint refuses calls without `to`). It reads every wallet at each month start from the month of its first event to the one after its last. Changes are located to the day by the day starts of the month, and, where the wallet had events that day, to the event by a binary search over them. The method is checked against eth_getCode before use and on a sample in `qa labels` | The design's eth_getCode over time would take one call per wallet and point: some 1.6 million at month starts alone, far more for daily precision. Located this way, a label is right at every event of the wallet, also where its code changed that day. BigQuery's accounts tables cannot serve: `accounts` holds the current code only, and `accounts_state` leaves out internal transactions, which is how factories deploy most contract wallets |
| 23 Oct 2026 | Data collection, part 1: R15 | Kinds come from the code itself and from what each contract answers: the EIP-7702 designator; Safe's VERSION() and getThreshold(), with masterCopy() against Safe's published singletons; Maker's DSProxyFactory `isProxy` and Instadapp's InstaList `accountID`, the registries those factories write to; entryPoint() against the EntryPoints; ERC-4626's asset() and totalAssets(). The design's factory and delegation events are not read. Treasuries are the recipients of a market's treasury mints (D1); D3M and Liquidity Layer come from the configuration; exchanges only from hand checks. Contracts of no named kind are labelled `contract` | Factory events would miss wallets made by other factories (forks of Safe's, or accounts deployed outside an EntryPoint), and EIP-7702 delegations emit no event at all; a wallet's own answers name it however it was made. A label from interfaces alone (ERC-4626, a Safe on another singleton) is marked `inferred`. Exchanges' deposit addresses cannot be recognised from code (open question, chunk 9) |
| 23 Oct 2026 | Data collection, part 1: R18 (titles) | From 0.6.4 Aave's proposal texts are read as raw IPFS blocks and kept only when their SHA-256 is the proposal's on-chain `ipfsHash` (or, from a gateway that sends the file, when the file's one-block encoding has it), from trustless-gateway.link, Pinata's public gateway and 4EVERLAND's in turn, paced and in parallel | On the first run the eight texts read through ipfs.io in 51 minutes all failed. The IPFS Foundation now limits backend requests to ipfs.io and dweb.link and points clients that check what they get to trustless-gateway.link, which shares their servers and limits, so listing all three adds nothing; Aave's tooling pins each text on Pinata. Checking the hash makes every gateway interchangeable and the titles reproducible from the chain alone. The encoding was checked on IPFS's own examples and on Aave v3 proposal 300, whose text as BGD's governance cache holds it, put back in its front matter, gives the CID of its on-chain hash |
| 23 Oct 2026 | Data collection, part 1: R18 (titles) | From 0.6.5 a gateway's 429 is honoured in full (Retry-After) and halves its pace; a gateway not reached five times in a row, or asking for more than 15 minutes, is left out of the run; an IPFS node of one's own is listed first | On the first 0.6.4 run trustless-gateway.link could not be reached from the network used, and Pinata's public gateway refused requests after about 250 texts; with its rests capped at a minute and the pace kept, it went on refusing. The public gateways are meant for light use, and a node of one's own fetches the texts from the network without asking any of them; the hash check makes the source irrelevant to the result |
| 25 Oct 2026 | Data collection, part 1: R12 (transfers) | R12's transfers come from BigQuery's `token_transfers`, for the ledger's withdrawals (D1) from `state_start`, each timed by its block (R13): the withdrawn token out of the owner's wallet within the hour after the withdrawal (both ends included); when the funds were paid to another address, that address's transfers of them later in the same transaction; and, for each address the funds reached, its transfers of the token within a day of its first two receipts of the month, unless more than five owners' funds reached it that month (a hub, not searched) or it is one of the study's lending contracts. A window returns at most 100 transfers per withdrawal (10 for a forward window) and is marked when cut short. Each month is scanned twice, eight columns each time; the transaction hash is not read. Ether is not followed (0.6.9) | The design names the withdrawers' wallets; D1's attribution makes a routed withdrawal its owner's, and the receiver's own transaction shows where a router sent the funds. The second hop is the decision of 24 October (second table, row 2): a deposit address serves one customer, so an address many owners' funds reach is a pool, a router or an exchange's own wallet, and searching it would add only other users' flows. The caps bound what busy wallets (bots, exchanges) return without hiding that they were cut. Two scans a month at eight columns (835 GiB in all on the run of 25 October) fit within a free TiB; the hash would add about a third. Ether moves are in `traces`, the dataset's largest table: in D1 a third of WETH withdrawals by count, about 9% by amount, were paid to the five contracts that received the most WETH for other owners (WETH gateways among them), so the WETH pools' destinations are partly unobserved, which D6 reports |
| 25 Oct 2026 | Derived tables: D1 (Compound v3 debt) | Compound v3 borrow positions are rebuilt from the events, account by account, in a table beside D1 (D1_comet_debt): a Withdraw borrowed what it did not take from supply; a Supply repaid what it did not add to supply (all of the debt, if a supply Transfer follows); an AbsorbDebt wiped the borrower's debt; a transfer of base whose two sides differ moved debt. Each change is principal at the hour's replayed borrow index (or R07's). A transfer that repays its receiver's debt, or makes its sender borrow, with no Transfer on that side is kept as an amount no account holds, per market, so that the principals still add up to R07's total borrow base at every hour (0.7.0) | The pure-supplier status (A4) needs every wallet's debt, and a Comet borrower's debt shows in no event of its own; reading every account from the endpoint at every hour is out of reach. A table beside D1 leaves D1, and R15 built on it, as they were. On the run of 25 October the totals agree with R07 within 3.8 × 10^-6 at every hour (the largest gaps in the USDC Comet's first days); the amounts no account holds come to −2.86 million USDC of principal (11 transfers on 1 August 2023, most likely repaying two borrowers that never supplied in any of the eight markets) and under $300 in each other Comet |
| 25 Oct 2026 | Derived tables: D2 | Beside the ledger's balances (scaled supply, scaled variable debt, stable debt's principal; Compound v3 supply and debt principals), D2 holds each Aave-family position's collateral flag and the owner's e-mode category, from R02 (ReserveUsedAsCollateralEnabled and Disabled, UserEModeSet), and each Compound v3 collateral balance, from R06's collateral events. Its stretches are cut at month ends, a stretch carried into a month keeping where it began (0.7.0) | The design lists the collateral flag and e-mode in D2, and the ledger does not hold them; Compound v3 collateral is a position of the design's universe (R15 labels its holders). Months cut at their ends are read, checked and rebuilt one at a time, as the ledger's are |

## Decisions on the derived tables and the model (24 to 28 October 2026)

Taken before D4 to D6 were built and before any outcome was examined, on the facts of the stored tables given
in each row. Rows 1, 4 and 5 change a variable definition or the model, so they are deviations from the design;
row 5 is to be confirmed with the supervisors before gate G2. Rows 6 to 16 were decided on 25 October, after D3
was built: rows 6, 8, 9 and 10 change who counts as a pure supplier or add an outcome, so they are deviations to
log (row 6 by 0.07% of supply, logged without a separate confirmation); row 16 adds episodes by the design's own
rule that oracle incidents enter the episode list; the others settle what the design leaves open. Rows 17 to 30
were decided later on 25 October, while D4 to D6 were built and checked and before any shock was set against an
outcome: rows 18 and 22 refine a variable's definition, rows 27, 28 and 30 change the pool list or add a check
(deviations to log, as is row 29, which applies the design's own rule), and the others settle what the design
leaves open or implement it.

| Date | Section | Change | Reason |
| --- | --- | --- | --- |
| 24 Oct 2026 | Derived tables: D6 (the buffer) | The liquidity buffer is spare cash over supply in every market: available liquidity ÷ total supply in Aave Core, Aave Prime and SparkLend (equal to one minus utilisation there), and the base token balance ÷ total supply in Compound v3. Robustness: one minus utilisation, set to zero where it would be negative | Compound v3 lends out its reserves, so its utilisation exceeds 100% in 2 (USDT) to 94 (wstETH) hours per market, among the tightest of all: the WETH Comet stood at 100.4% at 18:00 UTC on 18 April 2026, with 729 WETH of cash, 1.3% of supply (R07). One minus utilisation turns negative there and ranks those hours by an amount that means nothing; spare cash is what a withdrawer can take, and stays defined. It changes nothing for the Aave markets |
| 24 Oct 2026 | Derived tables: D6 (where withdrawn funds go) | An exchange is recognised among the destinations of withdrawn funds by the wallets the exchange itself publishes (its proof-of-reserves lists), and an exchange's deposit address by its forwarding what it receives to such a wallet; the forwarding rule is checked by hand on a sample. A destination not recognised is reported as unidentified, not as held. Fallback, if it cannot be built in time: two classes, another lending venue or elsewhere | Deposit addresses are ordinary accounts, which R15 cannot tell from any other. Lists the exchanges publish are authoritative and can be cited; third-party label sets are often copied from Etherscan, whose terms forbid redistribution. Exchanges that publish no list (Coinbase among them) stay unidentified. R12 needs one more hop of transfers, from the deposit addresses |
| 24 Oct 2026 | Derived tables: D6 (paused hours) | A pool-hour in which withdrawals were paused at any moment is left out of the estimation; the hours before a pause stay in; freezes, which stop new supply and borrowing but not withdrawals, are not left out. Robustness: the affected pools left out of the whole episode | Withdrawals are zero by force in paused hours. In the window only Compound paused withdrawals (R06, R18): the USDC, USDS and USDT Comets from 19:57 UTC on 4 November 2025 to 6 November (USDC, USDS) and 7 November (USDT); the USDC Comet from 19:07 UTC on 18 April 2026 to 25 April, and the WETH and wstETH Comets to 01:07 UTC on 5 May. Aave paused only its rsETH reserve, a collateral asset, from 23 April 2026 |
| 24 Oct 2026 | Derived tables: D5 (hours without a market price) | Where an asset has no market price in an hour, a pool-hour's shock measures (S1, S2) are missing if assets without a market price make up more than 5% of the pool's exposure that hour, and are computed over the priced assets otherwise. Robustness: Aave's oracle for the asset without a market price, as the design does for PTs | ezETH has no market price in 5,292 material hours, 3 November 2025 to 22 August 2026, which span four named episodes; rsETH in 202 hours from June to September 2026 (`qa prices`). Their oracles follow the issuer's exchange rate, which hardly moves: taken for a market price, they would record no shock where the shock is not observed, and bias the estimates towards none |
| 24 Oct 2026 | Derived tables: D6 (uncovered losses); the model | A pool's uncovered loss as a share of its supply enters the model as a covariate fixed in advance: Aave's reserve deficit (R05's `deficit`, from DeficitCreated and DeficitCovered) and Compound's reserves below zero (R07). Robustness: the pool-hours with an uncovered loss above 0.5% of supply left out and analysed separately. To be confirmed with the supervisors before G2 | Aave Core's WETH reserve recorded a deficit of 52,964 WETH, about 2.6% of its supply, at 18:00 UTC on 6 May 2026 (the rsETH positions liquidated after the governance vote of that day), still uncovered on 30 September 2026, the end of the window (no DeficitCovered for WETH since; R02, R05). Compound's WETH and wstETH Comets held reserves of −11,041 WETH and −3,883 wstETH for two hours on 9 May 2026, when the attacker's positions were absorbed with rsETH valued at nil, and were made good by 03:00 UTC; the USDT Comet's reserves fell to −$7.6m, 3.9% of its supply, on 6 November 2025. A loss left uncovered gives the first to withdraw an advantage, the run incentive the study is about, from a solvency source and through hours the design counts as normal (Aave's WETH, its largest pool, for nearly five months) |
| 25 Oct 2026 | Derived tables: D3 (pure suppliers, A4) | A wallet owes when its debt across the eight markets (Aave-family variable and stable debt, Compound v3 base debt), valued in dollars at the markets' oracle prices at the end of each transaction that changes it, is $1 or more; under $1 counts as none. Otherwise A4 as written: a pure supplier owed nothing at the hour's start nor at the end of any transaction in the 24 hours before (`pure`). Morpho Blue debt (R19) is a flag beside it (`morpho_debt_24h`), not part of it. The design's check (zero debt on all three protocols in 50 pure-supplier hours, by `eth_call`) becomes: under $1.50 at the hour and 12 and 24 hours before, and at least $0.50 in hours with debt, on 100 hours in all. Robustness: the status without the floor (`pure_strict`, added to D3 with chunk 9); 30 days for 24 hours (`debt_30d`). A minor deviation, logged without a separate confirmation (decided 25 October) | Repayments leave units of debt behind. At the end of September 2026, 1,731 of the 43,545 Aave-family suppliers above $1 that D3 calls pure owed something under $1, with 0.07% of the $34.0bn supplied; counted as borrowers, they would class as levered wallets that had repaid. Pure suppliers held 25.8% of supply then; 412 of them (0.34% of supply) had owed in the past 30 days, and 220 (0.07%) held Morpho Blue debt |
| 25 Oct 2026 | Derived tables: D3 (tenure) | A wallet's tenure counts from its first supply in any of the eight markets (aTokens of the Aave-family markets, Compound v3 base supply; collateral is not supply), from each market's launch (`first_supply_utc`); lending in Aave v2 or Compound v2 before is not read | One wallet, one tenure across the markets it can move between; the eight markets' histories are complete from launch, and the earlier versions are outside the study's universe |
| 25 Oct 2026 | Derived tables: D3, D6 (Sky's accounts) | Sky's accounts (its direct deposit module and the Spark Liquidity Layer: R15's `d3m` and `liquidity_layer`) are left out of the pure suppliers and of the outcome, and kept as a series of their own (D6's backstops, for the secondary analyses). The pure suppliers' balance, count, top-10 balances and coverage shortfall (H1-S) leave them out too | At the end of September 2026 Sky held $2.13bn in SparkLend, 24% of the pure suppliers' $8.8bn (39% in December 2023, 15% in December 2024, 9% in December 2025); without Sky, 6% of SparkLend's supply was pure (2% to 13% at those dates). Its supply and withdrawals are allocations decided by Sky's governance and automation, not depositors running, and its balance alone would set SparkLend's top-10 pure balances |
| 25 Oct 2026 | Derived tables: D3, D6 (treasuries, vaults, contracts) | The markets' treasuries (R15's `treasury`) are left out of the pure suppliers and of the outcome. Pooled vaults (`vault`) and contracts of no named kind (`contract`) stay in, measured by D6's intermediated share, with a robustness check that leaves both out | A treasury's balance is the market's fee income ($30m among the pure suppliers at the end of September 2026), not a deposit. A vault holds its own depositors' money ($0.36bn pure, $2.52bn levered), so a run passes through it; a curator's reallocation can look like one, hence the check |
| 25 Oct 2026 | Derived tables: D6 (levered wallets); outcomes | D6 carries outflows apart for pure suppliers, levered wallets (debt of $1 or more in the 24 hours before), Sky's accounts and treasuries. The primary outcome stays the pure suppliers', as the design has it; levered wallets' withdrawals, net of the repayments the same wallet makes in the same transaction, become a pre-registered secondary outcome | Wallets that borrow held 74% of the Aave-family supply at the end of September 2026 ($25.2bn); their withdrawals often unwind a loop (repay and withdraw in one transaction), a mechanism other than a run. Carrying the groups in the panel keeps the choice in the registered analysis, not in the data build |
| 25 Oct 2026 | Derived tables: D4 | Each borrower's debt in a pool is backed by the borrower's collateral in proportion to its value times its liquidation threshold (the design's rule; so each collateral is split across the borrower's debts in proportion to their values), counting only what counts in the health factor (D2's `collateral_on`, at the threshold that applies: the e-mode category's where the category counts the asset, else the reserve's; in Compound v3, the account's collateral at its liquidation collateral factor, against the market's one base asset); a pool's exposure to an asset is the share of its debt so backed, the design's "share of the pool's debt backed by each collateral". Positions as at 00:00 UTC each day (B(T) of the day's first hour), valued at the protocols' oracle prices then (R05, R07), and held for the day. (Corrected on 25 October: the first record of this row said "in proportion to its value", leaving out the design's threshold) | No collateral counts twice, and each borrower's split adds up to its debt. The oracle values collateral as the protocol does, including assets without a market price in some hours; a snapshot at the day's start cannot look ahead into the day |
| 25 Oct 2026 | Derived tables: D6 (destinations: counting) | Each transfer in R12 is counted once, against the earliest withdrawal whose window holds it | Windows overlap where a wallet withdraws often: one wallet gave 1.69 million of May 2026's 1.84 million rows, from 86,231 distinct transfers |
| 25 Oct 2026 | Derived tables: D6 (exchanges' wallets) | The exchanges recognised are every large exchange that publishes a list of its wallets (its proof-of-reserves addresses), each list stored with its source and the date it was read; Coinbase publishes none. The rule that recognises a deposit address by its forwarding to such a wallet (row 2) is checked by hand on 50 forwards | Completes row 2: a list the exchange publishes can be cited and kept; exchanges without one stay unidentified |
| 25 Oct 2026 | Derived tables: D6 (ether after a withdrawal) | Ether paid out by WETH gateways and Compound's bulker is reported as unobserved, not followed | About 9% of WETH withdrawn by value, a third by count, went through such contracts (D1); destinations are a secondary outcome, and following ether would need BigQuery's `transactions` (a few hundred GiB) or `traces` |
| 25 Oct 2026 | Derived tables: D5, D9 (the 5-minute timing) | The design's 5-minute check times each withdrawal by its block (R13's block timestamps) and each adverse move by the 5-minute bar of exchange prices (R10's minutes); no 5-minute hour index is built | Exact and free; a 5-minute index would cost calls and add nothing |
| 25 Oct 2026 | Stress episodes (oracle divergence) | By the design's rule that oracle incidents enter the episode list: a material collateral asset (in hours with $25m or more supplied, as the price checks count it) whose market price (D5) stays 5% or more below its oracle (R05) for six hours or more in a row opens an episode, from the first such hour's day to the last's, runs less than 24 hours apart joined. A run within a named episode's days (padded by 24 hours) is absorbed into it; a run outside them becomes an episode of its own, dropped in turn like the others. Set before D5 is built and before any outcome is examined, and applied to every asset over the window | rsETH's market price stayed about 20% below its oracle from 21 to 24 April 2026, about 10% to 28 April and about 6% to 1 May, after the exploit episode of 18 and 19 April; whether that counts was to be settled by a rule, not read off the listing (open questions). A gap below the oracle lets borrowers borrow against collateral valued above its market, and one wider than the liquidation bonus makes liquidations lose money, so bad debt can build up |
| 25 Oct 2026 | Shocks (S2's line) | S2 is the design's: the share of the pool's debt pushed within 5% of liquidation (a health factor falling below 1.05) in the hour, entries, not net of debt leaving. Debt pushed into liquidation (below 1) and underwater are robustness checks; S2 at the oracles' prices is the design's check | Into liquidation was chosen first, on the first build's counts: the band was crossed by more than 10% of a large pool's debt (over $50m) in 534 pool-hours of ether and bitcoin pools against 33 of stablecoin pools; into liquidation, 92 against 9. Those counts came from the errors corrected in row 22; after them the band is crossed in 61 against 28 and liquidation in 13 against 6, so the reason went and the design's band was restored the same day (no deviation) |
| 25 Oct 2026 | Outcomes (the cohort) | The outflow follows the wallets in a group at the start of hour t: each wallet's withdrawals in hours t + 1 to t + h count up to its balance then, over the group's balance then. The outflow without the cap is stored too | A wallet that deposits after t and withdraws again would otherwise count money that was not at risk at t, and the share could pass one. A refinement, logged |
| 25 Oct 2026 | Outcomes (share withdrawing) | The share of the group's wallets holding $1 or more at t that withdraw at least half their balance within 24 hours | The design names the outcome, not its threshold |
| 25 Oct 2026 | Outcomes (net flow) | Deposits less withdrawals in hours t + 1 to t + 24 by the wallets in the group at the start of each flow's hour (new depositors count), over the group's balance at t | Net flow is the pool's net movement, new money included; the group is taken at each flow, as a wallet's status can change within the window |
| 25 Oct 2026 | Blinding | The shocks (D6_shocks) and the outcomes (D6_outcomes) are tables of their own; only the analysis loader joins them, shifting S1 by the secret number of days until G2, and no check reads both | Puts the design's blinding into the files themselves |
| 25 Oct 2026 | Shocks (S2's computation; a correction) | The day's positions are valued at market prices at 00:00 (D5; the protocol's oracle where an asset has none) and moved by market returns, an hour without one moving by the oracle's; a borrower's debt enters a zone at most once a day. First built at the oracles' prices at 00:00, with an unpriced asset standing still in dollars and every re-entry counted | Found on the trial build of 25 October, before any outcome was examined. Where an exchange-rate oracle held an asset above its market (rsETH after 19 April 2026), the gap went back to zero at each midnight and the same debt was pushed into liquidation again: 18.5% of Aave Core's WETH debt on 20 April, from a 2% move. ezETH, without a market price from November 2025, stood still in dollars while ether moved, so its loops looked pushed into liquidation whenever ether rose (about 20% of Core's wstETH debt on dozens of days). A thin pool's price that jumped for an hour and fell back pushed 16% of Core's WETH debt in again on 26 April. Moving unpriced assets by their oracle is row 4's robustness rule |
| 25 Oct 2026 | Shocks (unpriced assets) | S1 and S2 are also stored with each asset without a market return moved by its oracle's (`s1_fill`, `s2_fill`): row 4's robustness check | ezETH's declared gap (3 November 2025 to 22 August 2026) leaves S1 missing in 22% of Aave Core's wstETH pool-hours and 17% of Compound v3 WETH's, the rsETH exploit of April 2026 included |
| 25 Oct 2026 | Sample (the pool list) | Every Aave-family reserve with borrowing on and something supplied at some hour from `state_start`, and the five Compound v3 base assets, have rows in the panel. D6_pools classes each by the design's frozen rules, measured before it enters (the pilot, or the first 90 days after listing), the median number of non-intermediated suppliers included; Sky's pools are used only with 200 or more, as the design says | Measuring the supplier count before entry, like the rest, keeps the list frozen at registration. SparkLend DAI had 8 and USDS none (30 and 5 in the confirmatory window), so the design placebo cannot be used. Where the rules and the design's sample table differ is settled in rows 27 to 30 |
| 25 Oct 2026 | Shocks (the 5-minute bar) | The bar of the hour's most adverse exposure-weighted 5-minute move is kept only where the bars account for at least half of the hour's adverse move (`timed_share`) | A staking token priced against ether moves with ether within the hour, so its move against ether is not timed: in Aave Core's WETH pool at 01:00 on 19 April 2026 the bars caught 0.002% of a 10.6% move |
| 25 Oct 2026 | Moderators and controls (details) | Levered wallets' withdrawals are netted against repayments in the same market only (shared out pro rata by dollar value across the pools a wallet withdraws from); hours of cover divide spare cash by the median hourly withdrawal of all wallets over the 90 days before; Compound v3's kink and slope2 are its supply curve's; the hour's savings-rate change is the SSR's where it exists, else the DSR's | Settles what the design leaves open: the repayment a withdrawal funds is in the market it came from; cover is about cash against all withdrawals; Compound v3 suppliers earn on the supply curve; the SSR replaced the DSR as Sky's savings rate |
| 25 Oct 2026 | Sample (borrowing on) | Borrowing counts as on in an hour where the flag is on and the borrow cap, if any, allows at least $1m of borrowing at the hour's price | Aave leaves the flag on, with a cap of one token, for assets it treats as collateral only. LBTC's cap allowed under $0.1m when it was measured, so it is out; rsETH's (about $6.5m, 60% of its measured hours) and FBTC's (about $11m) allowed real borrowing, so they stay, against the design's table, which calls rsETH collateral-only |
| 25 Oct 2026 | Sample (the frozen rules govern) | The pools are those the design's frozen rules give on the rebuilt data, measured before each enters, not the design's sample table, which was drawn from the old database: Compound v3 USDT ($47.4m in its first 90 days), SparkLend USDC and USDT ($0.6m and $0.1m in the pilot) and osETH ($4.1m) do not qualify; RLUSD is a low-utilisation pool; Aave Prime WETH and USDS and SparkLend PYUSD are lending pools; rsETH, FBTC and Aave Prime's wstETH are low-utilisation pools. 12 lending and 15 low-utilisation pools | The rules are what the design registers (pools classified on data from before they enter, the list frozen at registration); its table was a feasibility check. The differences go to the deviations log |
| 25 Oct 2026 | Sample (the design placebo) | Sky's pools (SparkLend DAI and USDS) are not used: the design's minimum of 200 non-intermediated suppliers is not met (8 and none before entry). H1-P rests on the low-utilisation pools | The design's own rule. Sky's deposit module and the Liquidity Layer supplied nearly all of both |
| 25 Oct 2026 | Robustness (pools with few suppliers) | A robustness check leaves out the pools with fewer than 100 non-intermediated suppliers before entry (D6_pools' `fewer_than_100_suppliers`): of the lending pools Aave Core USDS (22) and USDe (16), Aave Prime USDS and SparkLend PYUSD (none); of the low-utilisation pools all but Aave Core's WBTC, LINK and wstETH | Where a handful of wallets are the pure suppliers, the outflow share is their choices, not a crowd's. The check leaves H1-P three pools, so it says little about H1-P |
| 26 Oct 2026 | Outcomes (round trips) | A withdrawal counts only net of what the same wallet deposits back in the same pool in the same transaction, and a deposit net of what it withdraws again in it: in every outcome, in the hour's flows and in the hours of cover. What is netted is kept apart (D6_state's `withdrawn_round_trips`) and checked against D1 (`qa panel`). Rules 3 of D6_state and D6_outcomes (0.9.0) | In the pilot window, $172.8bn of the $173.3bn withdrawn from Aave Core's DAI pool was deposited back in the same transaction (flash loans run through the pool by a few bots), as was 71% of Core's WETH withdrawals. The cap on each wallet's outflow kept most of it out of the capped outcome, but not a looping wallet's own balance: at most 2.9% of DAI's and 1.6% of WETH's pure one-hour outflow over the window, yet more than half the hour's outflow in 19 and 18 hours; the uncapped 24-hour outflow of Core's pure DAI suppliers reached 540% of their balance (November 2023). A wallet that puts back in one transaction what it took has not withdrawn, and bots' activity can rise with price moves, so the hours they touch could be shock hours. Netting within the transaction is exact; loops across transactions of one block are left in (in the pilot they touched the pure suppliers' outflow no more than these) |
| 26 Oct 2026 | Secondary outcome (where withdrawn funds go: classes) | The design's three classes (another lending venue, an exchange, held) and three more: swapped (DEX pools and aggregators), unidentified, and unobserved (ether paid out by gateways and Compound's bulker, 25 October). Savings products (sDAI, sUSDS) count as another lending venue. The forwarding rule for exchanges' deposit addresses (24 October) is checked by hand on 50 addresses. Built on withdrawals net of round trips | In the pilot window, pure suppliers kept 23% of the USDC and 20% of the USDT they withdrew in their wallets for the hour; the rest went to 2,147 and 1,515 addresses, among them DEX pools and aggregators (Uniswap's pools, CoW Protocol, ParaSwap) as well as lending venues. A swap is neither a move to another venue for yield nor to an exchange; filed as unidentified it would hide a clear signal. A savings rate pays yield as a lending venue does |
| 26 Oct 2026 | Outcomes (the 5-minute timing) | The check of 25 October (row on the 5-minute timing) is built as D6_outcomes' `outflow_24h_from_bar`: for each of the hour's twelve 5-minute bars, the withdrawals from that bar to the end of hour t + 24, each wallet's net of round trips and up to its balance at the start of hour t, over the group's balance then. A withdrawal is placed by its block's time (R13); one whose block R13 lacks (none in the trial month) goes in bar 0 | Twelve values let the analysis take the bar of the hour's largest adverse move (D6_shocks' `adverse_bar`) without the outcomes reading the shocks; the cap keeps the check comparable with the 24-hour outflow |
| 26 Oct 2026 | Derived tables: D6 (destinations: following and counting, refining 25 October) | A withdrawal's funds are where it paid them. Paid to the owner, they are followed through the owner's transfers in the hour. Paid to another address, they are followed first through that address's transfers later in the transaction: what it sent the owner is followed through the owner's transfers after it, what it kept is classed by its address, and when it sent nothing on, the withdrawal is classed by it (WETH from a gateway, or from the contract it was routed through when that is nothing recognised: unobserved). Each transfer counts once (25 October): withdrawals take from the transfers their windows hold in the chain's order, the earliest first, each up to its amount, and what a transfer carries beyond goes to the next; the month before is read, so that its withdrawals take their own transfers first | Taken literally, the rule of 25 October gives a whole transfer to the earliest withdrawal, which keeps only up to its own amount: a wallet that withdraws twice in an hour and sends both on at once would show the second as held. The owner's transfers after a withdrawal paid to a router are of other funds unless the router sent them back, so counting them would class funds that never reached the owner |
| 26 Oct 2026 | Derived tables: D6 (exchanges' wallets: the lists read) | The exchanges' wallets are read from DefiLlama's CEX adapters (the DefiLlama-Adapters repository, which tracks the wallets exchanges publish; read statically from its files, 83 exchanges on 26 October) and, for the two whose adapters fetch their lists when run, from Binance's and Bybit's own proof-of-reserves files; each file is kept with its SHA-256 and the time it was saved. Exchanges whose adapters fetch their list from elsewhere (Bitstamp) or that publish none (Coinbase) stay unidentified | Completes 25 October's row: one public, citable source covers most exchanges that publish their wallets, and the two largest lists come from the exchanges themselves. The lists are recent: a wallet an exchange retired before it was listed is missing, so `qa destinations` reports the classes by year |
| 26 Oct 2026 | Derived tables: D6 (destinations: what a contract is) | Lending venues, vaults and DEX pools are recognised by what each contract that received withdrawn funds answers when asked once at the extraction's last block (ERC-4626, aToken, cToken, Comet, Uniswap-type, Curve and DODO interfaces), with the study's own markets from the registries; routers, aggregators, settlement contracts, Morpho Blue and the WETH gateways, which no answer reveals, are named in `config/destinations.yaml`, each with the page it was checked against; `qa destinations` lists the unrecognised contracts that received the most | Answers cover the long tail of pools and vaults without a label set, which could not be redistributed; the short list is checkable line by line |
| 26 Oct 2026 | Derived tables: D6 (deposit addresses: the hand check's pass rule) | The forwarding rule passes its hand check if at least 45 of the 50 sampled deposit addresses (90%) behave as deposit addresses (tools/hand_checks/README.md); otherwise the rule is tightened and a new sample drawn before G1 | Fixed before the check is made. Passing bounds the share of true deposit addresses above 80% (one-sided 95%, Clopper-Pearson); a rule right for 95% of addresses passes 96% of the time, one right for 90% only 62%, so in effect it asks for about 95%. Exchanges are one class of a secondary outcome |
| 26 Oct 2026 | Secondary outcome (where withdrawn funds go: back into the same pool, 2a) | A seventh class, `same_pool`: what a wallet puts back within the hour into the pool it withdrew from, in later transactions. `lending` now means another venue, as the design says (another of the study's pools among them) (0.10.2) | In the run of 26 October, 34% of what Aave Core's withdrawals sent to lending venues within the hour went back into the same pool (39% across the Aave-family markets in the trial before the probes); counted as another venue, it would have read as funds moved where they were not |
| 26 Oct 2026 | Secondary outcome (where withdrawn funds go: recognisable contracts, 3a) | Converters at par (Spark's USDS–USDC PSM wrapper, Sky's DAI–USDS converter) and redemption queues (Lido's, Kelp's) count as `swap`: exchanged for another asset. MEV bots, bridges, Sky's own contracts and flash lenders are named in `config/destinations.yaml` (`named:`) and stay `unidentified`, counted by kind in each month's manifest; so is collateral posted to the study's Comets (a token sent to a Comet that is not its base asset is not lent) (0.10.2) | No new classes beyond the seventh: a bridge or a bot is neither another venue, nor an exchange, nor held, but counted apart its share is no longer opaque. Of the 30 contracts not recognised that received the most in the run ($98.6bn), these covered $75bn |
| 26 Oct 2026 | Secondary outcome (ether after a withdrawal, 1a, reopening 25 October) | Ether paid out for withdrawn WETH (Aave's gateways, Compound's bulker) is followed: the owner's own transactions that send ether within the hour after the withdrawal (BigQuery's `transactions`, with `receipts` for their status), first in, first out as for tokens. Ether a contract owner moves is in no transaction of its own and stays unobserved; that the gateway paid the owner is checked from the endpoint on a sample. Scanned after 1 November, when the free allowance is fresh (0.11.0) | 37% of the WETH withdrawn net of round trips, and 67% of pure suppliers', was paid out as ether: without it the WETH pools' destinations would be mostly unobserved. About 6 GiB a month, 210 GiB in all |
| 26 Oct 2026 | Sample (MEV bots: a falsification test, (a)) | The confirmatory sample stays the pure suppliers. A falsification test is added for G2: β without the wallets linked to the MEV bots named in `config/destinations.yaml` (D6's group `pure_no_bots`, 0.12.0), beside `pure_direct`, which drops the vaults and contracts among them. Linked: the bots, the accounts that sent the transactions creating them, and funders, whose withdrawal was paid to a named bot or who sent the withdrawn token (or ether) to one in the block of the withdrawal (R12; D6_bot_links). A funder leaves the group only in the months in which it is known as one from another month, so that no wallet leaves it because of where that month's withdrawals went. Complementarity predicts that β survives; parked arbitrage capital, that it falls | Bots park idle capital where yields are high, at high utilisation, and pull it when prices move to fund arbitrage or liquidations: that composition alone gives β > 0 with nobody reacting to scarcity. H1-P does not separate it, nor probably H1-S (bots are large balances); H4 and the destinations test do. Leaving the bots' wallets out of the primary sample would select on an outcome, where withdrawals went. In the run of 26 October 1,641 wallets sent withdrawn funds to the nine named bots, 1,448 of them to one that also fills 1inch Fusion orders, most once or twice: makers swapping, not funders. The 103 wallets that paid a bot in the block of their withdrawal carried 98.8% of the dollars (80 contracts, 18 plain accounts, 5 vaults; pure in 76% of their wallet-hours). The month rule leaves 6.7% of those dollars in the group (32 funders seen in one month only); none of the bots' creators ever supplied |
| 26 Oct 2026 | Blinding (the secret shift, (b)) | Until G2 every column of D6_shocks is moved forward by one secret whole number of days, drawn once uniformly among 30 to 153, for all pools together, circularly within the analysis window (`ch1runs blind`, or notebook 02; `ch1runs.analysis.blinding`). The number and a random salt are kept in `<data>/blinding/s1_shift.json` (readable by its owner only), outside the repository; the SHA-256 of the salt and the number goes into `docs/blinding_fingerprint.txt`, committed and e-mailed to the supervisors the day it is drawn. The blinded loader (`ch1runs.analysis.panel.load_panel`) stops if the file no longer matches the fingerprint, and unblinds only once the repository has the tag of the registered code, `code-g2` | The design blinds S1 until the analysis code is registered. Moving every shock column together keeps their joint shape (S1 with S2, each with its lags) and their size and clustering, so the code is written and checked on realistic data while no shock sits beside the withdrawals after it. At least 30 days, so that no episode, which lasts days, overlaps its own withdrawals; at most 153, so that the pilot's 183 days, wrapped round, stay 30 days or more from the true alignment. The fingerprint shows at unblinding that the number was not drawn again; it cannot stop the file being opened, or the blinded shocks being compared with D6_shocks read on their own, which rest on the author's word |
| 26 Oct 2026 | Outcomes (robustness: what is put back within a day, (b)) | A robustness outcome, beside the primary one, which is unchanged, and to be registered with the analysis code at G2: `outflow_24h_kept_out` (D6_outcomes, 0.15.0), the 24-hour outflow without what each wallet puts back. Each withdrawal counts net of the deposits the same wallet makes into the same pool after it, in its hour or the 24 hours after (each deposit goes to the wallet's earliest withdrawals from the pool still open, first in first out, once; both net of same-transaction round trips), each wallet's counted up to its balance at the start of hour t; its window runs to t + 48. The lagged outflows among the controls stay the primary's, since the kept-out outflow at t - 25 would use deposits made after t. D6_outcomes is rebuilt (data v2.1); D6_state, D6_pools and every other table are unchanged | Looking at the frozen data (notebook 01, section 9) showed that much of what is withdrawn comes back within a day. Of all wallets' withdrawals over the confirmatory window, 62% came back within 24 hours in Aave Core USDC, 63% in Core WETH, 64% in Core USDS and 46% in Core USDT. In Core USDC one plain wallet, a pure supplier, withdrew $33bn from December 2025, 30% of the pool's withdrawals over the window, almost always at 23:00 UTC, and put 99% of it back within 24 hours. Over October 2023 to September 2026 the pure suppliers' mean 24-hour outflow in Core USDC is 2.90% of their balance, of which 1.12% stays out (`qa panel`). A withdrawal put back within a day is not a run: counting it adds noise to the outcome, inflates the smallest effect of interest (10% of the mean daily outflow), and the pilot, which ends before December 2025, understates that noise. Decided while S1 is blinded, before any shock was set against an outcome |
| 27 Oct 2026 | Analyses added for the paper (supplier types; exploratory) | Equation (1) is also estimated for two parts of the pure suppliers, as an exploratory split with no prediction: those who hold directly (`pure_direct`) and managed suppliers, vaults and other contracts (the pure less the direct). The managed part's outflow is exact, since the capped outflow is a sum over wallets: (outflow_pure × balance_pure − outflow_direct × balance_direct) ÷ (balance_pure − balance_direct); it is used in pool-hours where the managed balance is $1m or more. The two β and their difference are reported with the primary errors, for both outcomes | The paper follows the fund-fragility literature (Chen, Goldstein and Jiang 2010; Goldstein, Jiang and Ng 2017; Morris, Shim and Shin 2017), in which who holds a fund changes how strongly outflows respond: large, institutional holders may internalise the cost of their exit, while managers who fear redemptions may leave early. The two pull opposite ways, hence no prediction. Managed suppliers hold 6% to 18% of the pure balance of the main lending pools over the confirmatory window (D6_state). Decided before the split was estimated |
| 27 Oct 2026 | Analyses added for the paper (allocators' cash hoarding; exploratory) | The analogue of Morris, Shim and Shin (2017) for discretionary allocators: ERC-4626 vaults holding a position in a study pool (R15 type `vault`, without wrappers whose only asset is one aToken), day by day. For each: its own depositors' redemptions R and deposits (the vault's ERC-4626 Withdraw and Deposit events), its withdrawals from the study's pools W (D1, net of same-transaction round trips) and its idle cash C (its balance of the underlying at each day's end). A pecking order pays redemptions from cash first, so C falls with R; hoarding withdraws more from the pools than redemptions require, so W rises more than one for one with R and C rises. The prediction taken from the model: hoarding is stronger when the pools the allocator holds are fuller (its exposure-weighted utilisation at the day's start), where being stuck costs more. The Spark Liquidity Layer, a single allocator with no ERC-4626 depositors, is described apart. New data, in chunk 12: the vaults' ERC-4626 events and their daily balances of the underlying | No academic work has tested a DeFi version of cash hoarding (the literature survey of 17 October). On data v2.1, 297 labelled vaults withdrew $9.1bn from the lending pools over the confirmatory window, 2.2% of all withdrawals (76 of them $1m or more), and the Spark Liquidity Layer $4.5bn: enough for a section of the paper, not for its main claim. Decided before any vault's own flows or cash were read |
| 27 Oct 2026 | Inference (randomisation inference: the shifts) | Randomisation inference moves S1 and its 24-hour sum (`s1`, `s1_prev24`), for all pools together, by every whole number of days that puts them 30 days or more from their true alignment on either side, circularly within the window: D − 59 shifts in a window of D days, 854 in the confirmatory window (124 in the pilot), in place of 1,000 drawn at random. Each pool's utilisation, S2, the depeg, the outcomes and the other controls stay where they are; the terms with utilisation are recomputed, and each shifted panel goes through the whole estimation, the rule for the pool-hours kept included. The statistic is β's t with the primary Driscoll–Kraay errors, two-sided: p = (1 + the number of shifts with \|t\| at least the actual one's) ÷ (1 + the number of shifts). While S1 is blinded the same rule leaves out the 30 days either side of the truth, the module using the secret itself and returning the statistics sorted, so that neither their number nor their order depends on it (`ch1runs.analysis.randomisation`; notebook 03, part 3) | A window of D days has only D − 1 distinct whole-day shifts (912 in the confirmatory window), so the design's 1,000 cannot be had; all of them give exactly the distribution that random draws would approximate. The 30 days are needed while S1 is blinded, or the shifts would include the true alignment and show the result; they are kept after unblinding so that the test run is the one rehearsed on the pilot. The cost is small: in a simulation with shocks in episodes of about three days and persistent outflows (`tools/simulations/shift_buffer.py`), a test at 5% rejected 5.0% of the time with no effect in a 913-day window (4.9% with every shift) and had the same power; in the pilot's 183 days, 5.3% (4.9%), and at 1%, 1.2% (0.5%). Only S1 moves, as the design says: the null is about S1, and S2 stays beside what it explains. To confirm with the supervisors before G2, with the alternative of every shift once S1 is unblinded |
| 27 Oct 2026 | Inference (power simulation: the realised regressors, sealed) | The power simulation uses the realised S1 and utilisation of the confirmatory window, as the design says, read inside `ch1runs.analysis.power.Simulation` from D6_state (utilisation, net issuance, the freeze, pause and governance flags) and D6_shocks (S1, S2, S1's 24-hour sum, the depeg) only, never D6_outcomes; the notebook sees only the simulation's draws and summaries. The simulated regression is equation (1) without the terms that are outcomes (the 24-hour and 7-day lagged outflows, the group's log balance), with the hour and pool-month fixed effects, the rule for the pool-hours kept and Driscoll–Kraay errors (48 hours) against the confirmatory window's fixed-b critical value (1.971). The noise is the pilot's residuals from equation (1), laid down a week at a time: pools with a pilot history share each week's draw; pools without take the residuals of a pilot pool of their kind (stablecoin or WETH) from weeks drawn for them alone. 1,000 draws, which give power at every β, the effect entering linearly (`ch1runs.analysis.estimation`, `power`; notebook 03, part 4). Decided with the author | The design's "realised paths" need S1 at its true alignment beside utilisation, which the blinded panel does not give. No outcome is read beside them, which is what the blinding protects, and keeping the regressors inside the module keeps the true alignment out of the notebook. The lagged outflows and the balance are outcomes and cannot be simulated without reading them; the noise is what is left after them in the pilot. A week keeps the noise's dependence whole (it fades within about a day); pools the pilot lacked must borrow, and weeks of their own keep them from being copies of another pool |
| 27 Oct 2026 | Inference (power: three sensitivities) | Beside the registered power, from the pilot's noise, three sensitivities that change neither it nor the widening rule: each pool's noise rescaled to the spread of its own outcome in the confirmatory window, read with no shock at all (`load_panel(..., shocks=False)`; the outcome on the fixed effects and the controls that are not shocks); the noise three times as large in the 1% of pool-hours with the largest S1, an assumption; and the robustness outcome with its own smallest effect of interest and pilot noise. Decided with the author | The pilot predates USDS, USDe and the Prime pools, and the Core USDC wallet that withdraws $33bn a year. On data v2.1 the confirmatory window's outcome is noisier than the pilot's in every pool but the two WETH pools (Core USDT 3.5% against 1.9%; the USDS and USDe pools 5.0% to 6.5%, against the 1.5% to 1.9% of the pilot pools they borrow from). The worst hours are where β leans hardest, and their noise cannot be measured before G2 without setting shocks beside outcomes |
| 27 Oct 2026 | Blinding (a flaw, closed; the number drawn again) | The blinded panel moves each pool's shocks within the hours in which it has them, every column with its hour; an hour without one of them keeps no shock, so the gaps stay where the data have them, whatever the number (`ch1runs.analysis.panel.blind_shocks`, 0.17.1); S1's 24-hour sum and the 24-hour volatility are computed again from the moved S1. A new number needs a reason, written beside the fingerprint it replaces (`blinding.draw(redraw=...)`, `ch1runs blind --redraw`). The number drawn on 26 October was replaced at 13:42 UTC on 27 October 2026 (fingerprint 9f224c48..., commit 678c9ff, beside the one it replaces); the first secret is kept, unopened, in `<data>/blinding/archive/`, so that its fingerprint can be checked too | A gap in the shocks moved with the shift, and its new place gave the number away: S1's 24-hour sum is empty in the data's first hour, and the blinded panel showed where that empty cell had gone. A check of the pilot's dropped rows, run by the assistant writing the code with the author on 27 October to answer the author's question, printed its date: the assistant saw the number, the author did not, and nothing had been estimated with the true alignment. In the confirmatory window the flaw would have been plainer: a pool listed during the window had no shock for exactly the shift's length after its listing, so a count of hours per pool would have shown it. The fix was checked on the data with the old number, as booleans only: in the pilot and the confirmatory window the blinded panel's empty cells are exactly the data's gaps. Two of S1's variants (with the shares of seven days before, and with the oracles' returns) have gaps of their own, 3,043 pool-hours in all, most of them before the pools enter or in the pilot's first week; those hours lose their shocks in the blinded panel only. A circular shift still leaves one seam, where the window's end meets its start; finding it would take a search that the rules forbid. The number was drawn again so that nobody knows it |
| 27 Oct 2026 | Blinding (how near a moved shock may come to its own hour) | No moved shock comes nearer its own hour than 21 days (`blinding.CLEAR_DAYS`, 0.17.2): the blinded panel refuses a pool with shocks in fewer than 174 days of the window (153 + 21), and randomisation inference refuses a blinded panel in which a pool lacks S1 in more than 9 days of it (30 − 21). Neither rule depends on the number, so a refusal says nothing about it. No pool of the classes lending and low utilisation is refused in the pilot or the confirmatory window, and the pilot's randomisation runs as before; five pools of the class neither are refused in the pilot and two in the confirmatory window, which no analysis reads | Since 0.17.1 the days are counted in the hours in which a pool has its shocks, so a pool with gaps wraps round fewer hours than the window has. In the pilot, whose first week has no shocks, that is 176 days rather than 183: the shocks that wrap round lie 23 days or more from their own hours, not 30, when the number is above 146, and the same holds in the pilot's randomisation inference (a simulation over every number and shift, 27 October). A pool with shocks in fewer than 153 days could wrap round to any distance, none included; and where a blinded pool lacks S1 for weeks (listed during the window, or a long gap), some shift of the randomisation would put part of its S1 back within hours of its own. Neither had happened: the only blinded randomisation is the pilot's, and the pools so short are of the class neither. The pilot's 23 days are accepted: an outcome spans 24 hours, and an episode days. Found by the assistant on checking the fix of 0.17.1 |
| 27 Oct 2026 | Sample (A5: hours above 99% utilisation) | The registered sample leaves out the pool-hours with utilisation above 99% (`estimation.sample`, 0.18.0), and a robustness check keeps them (`keep_full`); the power simulation's sample follows. In the pilot this removes one hour (Core DAI's); some 637 of the lending pools' hours in the confirmatory window are above 99%, 216 of them Core WETH's | The design's A5: at 100% utilisation nobody can withdraw, so the outcome is capped there and β biased down; its test reads "drop hours above 99%". The code had only flagged them (`u_above_99`, 0.14.0). Decided with the author |
| 27 Oct 2026 | Inference (H1-P: the bound of equivalence) | H1-P's response at the low-utilisation pools' mean utilisation, φ + β × Ū, is shown equivalent to zero when its 90% interval (each one-sided test at 5%, fixed-b critical value) lies inside ± the smallest effect of interest, 0.00174, read as a response to a 1% adverse move; it is significantly positive, the design's override, when its 95% interval lies above zero (`confirmatory.h1p`, 0.18.0) | The design's "two one-sided tests at the smallest effect of interest" leaves the bound's units open: the smallest effect is per 1% move per 10 points of utilisation, the response per 1% move. One registered number then serves both tests. The alternatives were 10% of the low-utilisation pools' own pilot mean outflow (0.00145) and β's smallest effect at their mean utilisation (0.00085). Decided with the author |
| 27 Oct 2026 | Inference (the decision rule's open cases) | The rule is applied in order (`confirmatory.decide`, 0.18.0): the override first (H1-P's response significantly positive, or the pre-shock placebo significant: Not supported); then β's 95% interval below the smallest effect of interest: "Support, below the smallest effect of interest" if it also lies above zero, randomisation agrees and H1-P is equivalent to zero, otherwise Precise null; then β's interval above zero: Support if randomisation agrees and H1-P is equivalent, otherwise Inconclusive, naming what failed; otherwise Inconclusive | The design's table leaves three cases open: β significant by fixed-b but not by randomisation; H1-P neither equivalent to zero nor significantly positive; and β significant with its whole interval below the smallest effect of interest, where Support and Precise null both apply. Decided with the author |
| 27 Oct 2026 | Estimation (a regressor with no variation) | A regressor with nothing left once the fixed effects are out (a covariate constant within every pool-month; the depeg and net issuance in pools that have none) is left out of the regression and named (`Fit.dropped`; estimation.py and power.py, 0.18.0), so that the estimator does not stop with a singular matrix | The rule the open question on the uncovered-loss covariate asked for (below); the low-utilisation pools need it too. Terms listed first are kept, so β's own term is never the one left out unless it has no variation itself, and then the test stops |
| 27 Oct 2026 | Falsification (the placebo of collateral elsewhere) | The design's "returns of collateral that does not back the pool's loans" are measured on the collateral of the pool's market that backs less than 1% of its debt (D4's share; the pool's own asset left out), each weighted by what it backs in the market's other pools that day, and moved against the pool's asset as in S1 (D5's market returns; unpriced assets unmoved up to 5% of the weight): S_else = 100 × max(0, −Σ v Δlog(P_k / P_j)). It is 0 where not defined, so that it has no gap of its own, and it joins the shocks before the blinding moves them (`elsewhere.py`, `load_panel(..., elsewhere=True)`, 0.19.0). The test adds S_else and S_else × U to equation (1) and reads the product | As written the set is nearly empty: in Aave Core the collateral that backs none of USDC's or USDT's loans is 0.2% of the market's collateral in the confirmatory window, and nil in the pilot. A gap of its own would move with the shocks and show the number (0.17.1). Decided with the author |
| 27 Oct 2026 | Falsification (the other tests' specifications) | The code's reading of the design's table (`falsification.py`, 0.19.0), each test equation (1) on the pool-hours with every variable, read against the fixed-b critical value of its own sample, none read by the decision rule. Good news adds the favourable move F and F × U and reads F × U. Utilisation 30 days earlier adds U30 (720 hours before, D6_state) and S1 × U30 and reads S1 × U30. Yield-chasing adds the rate gap to the other two protocols (D6_state's `rate_gap`, in points a year) and, in the stablecoin pools, the gap from the better of Sky's savings rates (SSR, DSR) to the pool's supply rate, each also × S1, and reads β beside β without them on the same pool-hours. The groups estimate β for `pure_no_bots` and `pure_direct`. The destinations estimate equation (1) once for each class of D6_destinations, the group's withdrawals over hours t + 1 to t + 24 to it as a share of its balance at t, with exchange and held together as "out of lending" (the design's words) | The design's table names each test and what each reading predicts, not its terms. To be confirmed by the author before G2 (the three open questions they raised were answered on 28 October, below). In the pilot the bots' wallets hold 0.01% of the pure balance of Aave Core's lending pools, so that test can show nothing there; in the confirmatory window they hold 3.0% of Aave v3's |
| 28 Oct 2026 | Falsification (collateral elsewhere, read on WETH) | The placebo test is read on the pools whose asset is not a dollar stablecoin, WETH's (Core WETH in the pilot; Core and Prime WETH in the confirmatory window): the placebo and its product with U enter there only, and are 0 in the stablecoin pools, which stay in the sample (`falsification.collateral_elsewhere`, 0.19.0). The test with every pool's placebo is reported beside it | In the stablecoin pools the placebo moves with S1 (correlation 0.61 to 0.84 in the pilot; 0.30 in WETH): half or more of their baskets is other stablecoins, and the rest moves with ether, as their own collateral does, so there it cannot tell market-wide stress from S1. A sample of WETH alone cannot carry equation (1): under hour fixed effects one pool leaves no regressor with variation (none of the twelve in the pilot), and two leave only the difference between them. With one pool in the pilot the interval is wide (S_else × U from −0.021 to 0.025, blinded). The WETH reading was decided with the author; keeping the stablecoin pools in the sample, for the hour effects, is the code's |
| 28 Oct 2026 | Falsification (yield-chasing: a check with the outside rates) | The registered test stays: the rate gaps and their products with S1. Beside it, a check enters the outside rates themselves, in points a year: the same asset's best supply rate in the other two protocols (D6_state's `rival_supply_rate`) and, in the stablecoin pools, the better of Sky's savings rates, each also × S1, the pool's own rate left to β (`falsification.yield_chasing_outside`, 0.19.0). The check is the one read for yield-chasing: if β survives it, yield-chasing through the rivals' and Sky's rates does not explain β, whatever the gaps show, and a fall with the gaps alone is read as the pool's own rate repeating S1 × U; if β falls with the outside rates too, yield-chasing explains it | Each gap holds the pool's own supply rate, which rises with utilisation along the rate curve: within pool-months utilisation and its square explain 7% to 45% of the rival gap in the pilot and 42% to 60% of the Sky gap, against 1% to 2% of the outside rates in the stablecoin pools and 14% in WETH. The outside rates are outside options, not exogenous ones (the rivals' rates move with the same demand to borrow, as WETH's 14% shows), so the check rules out the channel the design names, not yield-chasing through yields the study does not see. Decided with the author; reading the two together was the code's proposal, accepted by the author the same day |
| 28 Oct 2026 | Falsification (destinations: what leaves lending) | Out of lending is exchange and held (kept in the wallet for the hour), the design's words; another lending venue is the rival's. The statistic is β out of lending less β to another lending venue, the β of y_exchange + y_held − y_lending: complementarity predicts it positive, the rival negative (`falsification.destinations`, 0.19.0). Swaps, the unidentified, the same pool and the unobserved are reported, not read | In the pilot 42% of the withdrawals went to unidentified addresses and 18% were swapped, which neither reading claims, so the test turns on the other two fifths. It leans towards complementarity: held is what was not sent on within the hour, so a deposit at another venue later counts as held, and the unidentified include bridges, through which funds can be lent on another chain. Exchange alone, the least ambiguous class, is reported beside it. The destinations' total is not y (wallets counted by their group in each hour, uncapped: 2.28% of balance a day against y's 1.74%). Decided with the author; the single statistic was the code's proposal, accepted by the author the same day |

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

**Hourly grid only.** The design's 5-minute timing check needs withdrawals placed in 5-minute bars: they are
timed by their blocks' timestamps (R13), so no 5-minute index is built (decided on 25 October, second table).

**Rate limit counted in calls.** `RPC_MAX_RPS` counts every call inside a JSON-RPC batch, because hosted
providers meter calls, not HTTP requests.

**Blinding.** The checks in chunks 1 to 5 never relate withdrawals to shocks, and the trial run uses the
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
again only for the second kind, so a deterministic revert never costs repeated reads. R11 goes one step
further (chunk 5): a read that reverted without data, once settled on its own, is taken to revert again
for about a day (7,200 blocks), so a drained pool or a retired feed costs one call a day rather than one
an hour, at the price of missing up to a day of a pool that comes back.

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

**Prices: what a pool's size means (chunk 5).** A pool's two-sided value is its balance of the asset plus
its balance of the reference token at the pool's own price, and counts only while the pool holds both
tokens (each side at least 0.01% of the whole); it is ranked in dollars, at the reference token's dollar
price. A Curve metapool holds the base pool's LP token rather than the reference, so its asset side counts
twice. For Uniswap v3 the balances include liquidity outside the current range: the value measures a
pool's size, which is all the ranking needs, not its depth at the current price.

**Prices: the pool choice was wrong in 0.3.0 (found 12 Oct 2026).** 0.3.0 valued a pool's reference side at
the median price of the asset's pools against that reference. Where a pool was the only one against its
reference, the median was its own price, so a pool that had died at the bottom of Uniswap's price range
(10^-39 of the true price) looked like the deepest pool there was: weETH's pool against wstETH held 2 weETH
and 0.002 wstETH and counted as 7 × 10^35 weETH. The first full `qa prices` found weETH priced at 8 × 10^-36
dollars after 21 April 2026, tETH at 7 × 10^41, FXS at 7 × 10^-36 and BTC.b from two empty Curve pools. In
0.3.1 the choice moved from R11 to `prices_usd`, with the two tests above (both tokens held, $10,000 at
least); the reads in R11 were right and are kept. The same valuation also shaped which pools discovery
kept, so `price-sources --dry-run` reports whether the corrected rule would keep other pools.

**Prices: a month is updated, not read again, when only its pools change (0.3.2).** The first search with the
corrected rule (with 0.3.2's configuration) keeps 171 pools instead of 176: five added (three eBTC pools on
Curve, two of sUSDe) and ten dropped, from as early as 2023, so every month of R11 would have been read again
for a change in a few pools. Each pool's reads are independent of the others', so a month can instead drop
the rows of pools no longer kept and read only the pools added. This is done only when everything else the
month read is unchanged, which its manifest's sources key shows once rebuilt from the pools in its rows; the
updated month then holds what a fresh read would (the same rows; their order may differ). The same holds for
R11's Balancer table.

**Prices: exchange outages.** Coinbase published no candle for any product from about 16:00 to 21:00 UTC on
25 October 2025 and from 01:16 to 07:50 UTC on 8 May 2026; neither gap lines up with the 300-minute pages
the candles are requested in, so they are the venue's, not the download's. Prices that need USDT-USD
carry its last value over such a gap (12 hours at most).

**Prices: Curve quotes include the fee.** `get_dy` returns what a trade would receive after the pool's fee,
typically 0.01% to 0.04% in stablecoin and ether pools, so a Curve price sits below the mid price by about
that much; Uniswap's `slot0` is the mid price. Both are far inside the checks' 1% tolerance. A metapool is
read with `get_dy_underlying`, which prices the asset against a token of the base pool.

**Prices: exchange rates are not market prices.** A staking token's market price is its DEX price; its
exchange rate (on the token, or the ratio in Aave's price adapter) is its fundamental value, kept for the
discount and never used in its place. Only a yield token with a configured underlying (sUSDe, sDAI and the
like) falls back to rate × the underlying's price when it has no pool. Aave's adapter ratios are in the
adapter's own base (ether-like for most; R11 leaves `ref_key` null for them).

**Prices: venues searched.** Uniswap v3, the pools in Curve's MetaRegistry, from 0.3.2 every Balancer v2 and
v3 pool, and from 0.3.3 every Uniswap v4 pool without a hook. Uniswap v4 pools with a hook, Fluid, Maverick,
Ekubo and other venues are not searched, so an asset whose liquidity sits only there has no DEX price; `qa
prices` fails if an asset lacks a market price in more than 1% (and more than 24) of the hours in which the
oracle prices it and $25m or more of it is supplied, unless the hours are declared without a market and the
data confirm it (below; see Open questions for what D5 does in such hours).

**Prices: Balancer's quotes (0.3.2).** Balancer has many pool types (weighted, stable, composable, boosted,
and others with their own maths), so its pools are priced with its own swap simulation rather than from
balances: what the same small amount as for Curve buys. Like `get_dy`, the quote is net of the swap fee,
which is recorded (for v3 the static fee; a pool with a dynamic-fee hook may charge another). v2's
BalancerQueries runs the swap inside a call that the Vault reverts, so nothing of it remains. v3's Router
runs it through the Vault's `quote`, which only answers in a static call (it checks that `tx.origin` is
the zero address; every `eth_call` is now sent from it, as most clients do by default) and does not revert:
the simulated swap stays in the Vault's storage for the rest of the call. An hour's balances, fees and
wrapper rates are therefore read before its quotes. A later quote on the same pool (a pool of three tokens
gives several candidates) sees an earlier one's swap: negligible in a deep pool, a few per cent in one near
the $10,000 floor, which rarely sets a price since the deepest pool does. The v3 Router used is
the first one (December 2024): it exists from the first v3 pools, its successor (March 2025) changed nothing
in the queries, and Balancer describes it as still safe to use.

**Prices: a quote a Balancer pool refuses (0.3.2).** A quote that reverts with the pool's own error (paused,
not initialised, an amount beyond the pool's limits) is recorded as `price:reverted`: the pool's state, not
a failed read, like Compound's reverted prices. A revert without data, or one refusing the call itself
(`NotStaticCall`, queries switched off), counts as a failed read. A venue's rows can be too few a share of a
month's for the 5% gate to notice that all its quotes fail, so `qa prices` also fails a month in which a
venue gives no quote and some quote failed other than by the pool's own refusal, and `balancer-sources`
stops if a venue answers for none of its candidates and no pool refused.

**Prices: a reference held through a wrapper (0.3.2).** Balancer v3's boosted pools hold Aave's static
aTokens (waEthWETH, waEthUSDC) rather than the tokens themselves. A pool of osETH and waEthWETH prices osETH
in waEthWETH, which is turned into WETH at the wrapper's exchange rate (`convertToAssets`). That assumes the
wrapper can be redeemed for WETH, which fails when Aave's WETH reserve is fully used: in February 2026
(`weth_utilisation_2026_02`, 99.85%) waEthWETH could only be redeemed as WETH was repaid or supplied, and
any discount it traded at is not observed, so a price set through it then overstates the asset's price in
WETH by that discount. Such hours are counted in the report's table of DEX price sources and can be
flagged in D5; the study's own assets that are ERC-4626 vaults (sUSDe, sDAI, pufETH) are never treated as
wrappers, since their market price, not their redemption value, is what is measured.

**Prices: the Balancer v2 exploit (3 November 2025).** Composable stable pools on Balancer v2 were drained
that day; many were paused. A drained pool that still held both tokens and $10,000 could set its asset's
price for up to a day, since pools are ranked on the day before. The hours fall inside the named episode
`stream_elixir_2025_11`, which the agreement checks leave out, so the report's list of hours furthest from
the oracle is where such prices would show.

**Prices: Uniswap v4's depths (0.3.3).** The PoolManager keeps the tokens of every v4 pool in one balance, so
a pool's holdings have to be rebuilt. A pool's liquidity in each price range is the sum of its
`ModifyLiquidity` events (every change of liquidity emits one), and what a range holds at the pool's price
follows from Uniswap's formulas: token 0 above the price, token 1 below it, both within it. The amounts are
computed with Uniswap's own integer maths (TickMath's sqrt prices and SqrtPriceMath's amounts, ported exactly
and rounded down, as the pool would pay a position out), so they are what the positions could withdraw:
a v3 pool's balance less its uncollected fees, which are not liquidity and are small. Two simpler measures
were rejected. Virtual reserves, the in-range liquidity valued as if it spread over every price, need no
events but overstate a concentrated pool many times over (a range of ±1% around the price holds about 1/200
of its virtual reserves), so v4 pools would rank above v3 pools holding far more. A band of ticks around the
price, read from the pool's tick bitmap every hour, would cost hundreds of reads a pool an hour and measure
something else. Because the ranges around the current tick must add up exactly to the liquidity the pool
reports (`getLiquidity`), a missing event for a range around the price shows at once: the search stops if it
happens at a sampled block, and an hourly read whose positions do not add up keeps its price but has no depths
(`positions`). A missing event for a range away from the price would not show there, so the search also reads,
at the end of the index, every word of each pool's tick bitmap and the liquidity of each initialised tick, and
stops unless they match the rebuilt positions exactly. And `uniswap-v4-prices` refuses a month that ends after
the last block whose events are stored (an index extended without searching again).

**Prices: Uniswap v4 pools with a hook are left out (0.3.3).** A hook is a contract the pool calls around swaps
and changes of liquidity. With the right permissions it can take or add tokens in a swap, change the fee, or
hold the pool's liquidity elsewhere and bring it in only for a trade, so a hooked pool's holdings need not be
its positions, and its price may follow rules of the hook's. Hooked pools of an asset and its reference are
counted by asset in `uniswap-v4-sources`' summary and manifest, so if an asset's liquidity turns out to sit
in hooked pools it shows there. Both v4 pools that prompted the venue (ezETH/ETH, fee 0.65%, and rsETH/ETH,
fee 0.05%) have no hook: their ids are the hashes of hookless keys.

**Prices: ether in v4 (0.3.3).** v4 pools hold native ether rather than WETH, and an asset's references in
`config/prices.yaml` name WETH (and, for staking tokens, ETH for Curve's native-ether pools). In v4, ether in
either form counts as whichever of the two the asset lists; the candidate names what the pool holds (ETH,
which `prices_usd` prices as WETH, redeemable one for one). Without this, a BTC wrapper or a governance token
priced against WETH would miss every v4 ether pool. A pool that holds native ether on the asset's side (ETH
against USDC) is not a candidate for WETH, which is priced on exchanges.

**Prices: hours declared without a market (0.3.3).** An asset can have no market price for months because
no venue has a pool of $10,000 holding both of its tokens: ezETH after the Balancer v2 exploit of 3 November
2025, which left its only eligible pool, Balancer's ezETH/WETH, below $10,000 (the largest ezETH pool on
Uniswap v3, Curve or Balancer then held $2,500 to $5,600). Such hours are a fact about the market, for D5 to
handle, not a fault in the data, which is what the coverage gate is for. They are declared in
`config/prices.yaml` (`no_market`: the asset, whole days and the reason) and taken out of the gate only
where the data confirm them, hour by hour: no exchange price is configured for the asset, and every pool of
it read that hour was read in full, had a dollar price for its reference, and held less than $10,000 or only
one of its tokens. A declared material hour that cannot be confirmed fails a check of its own; a declared
hour in which a pool did qualify is simply priced. Judging every pool every hour needs every pool read: the
keep rule samples once a quarter, so a pool under 5% of the asset's deepest at each sample is never read,
though it might hold $10,000 between samples. Every pool found for a declared asset is therefore kept,
whatever its share (that adds a few pools to the hourly reads), and an hour is confirmed only if the asset has
no route to a price other than its pools (an exchange, a rate times its underlying, a peg, a Pendle market),
every pool found for it is kept, and each kept pool that existed was read that hour (a month read before the
pool was kept is not). A pool whose read failed counts as not judged unless one of its sides is known to be
empty. Uniswap v4 pools with a hook are not read; the report gives their number for each declared asset.
Confirmed hours also leave the base of the coverage gate, so its 1% allowance applies to the hours expected to
have a price. A declaration, rather than exempting every such hour automatically, keeps each span a stated
claim that can be checked: with v4 unsearched, rsETH's hours from June 2026 would have looked like hours
without a market too. ezETH was first declared to 23 April 2026, when Uniswap v4's ezETH/ETH pool was
initialised (block 24,940,179), leaving it to the run to show whether that pool, or rsETH's, held $10,000
from then on. The run with v4 (17 October 2026) showed that neither always did: ezETH's pool set no price
until 13:00 UTC on 22 August 2026, and rsETH's only pool of size, emptied of ether by sellers, left it 202
hours without a price between 28 June and 23 September 2026 (98.8% of its material hours priced, against
the gate's 99%). Both are declared accordingly (Known gaps, below), each span ending on the last day the
data show without a market.

**Prices: a price at the boundary.** The exchange price at T is the close of the minute that ends at T, or
of the latest minute in the hour before T, never a later one; on-chain prices are read at B(T), like all
state. Named stress episodes (`config/episodes.yaml`, 14 from April 2024 to April 2026) only leave hours
out of the agreement checks: no price is changed or dropped because of them.

**BigQuery: what a query costs.** Google's dataset is partitioned by month and not clustered, so a query
pays for every column it names over every month it touches, however few rows it keeps; one careless query
over the whole of `transactions` would scan tens of TiB. Every query is therefore dry-run first (free) and
refused above 200 GiB; a command adds up its estimates and stops above $40 before running anything; each
job carries `maximum_bytes_billed`, so BigQuery fails it rather than bill more; and every job is logged
(`reports/bigquery/jobs.jsonl`). The R13 query reads each table once (the month's logs of the lending
contracts are joined to all of the month's transactions in one pass), and never the logs' topics, the
costliest column. Answers are stored as returned, so R13 can be rebuilt, and checked again, without paying
twice; a job is logged as soon as it finishes, and if its rows fail to download the next run fetches them
from the finished job (BigQuery keeps them for about a day) rather than running it again. Whole numbers come
back as text and must be written as whole numbers: a decimal point or an exponent, the mark of a column of a
type that rounds, stops the build, and `bq-probe` checks the columns' types before anything is billed.

**R13 and the shared Compound v3 configurator.** The configurator emits events about every Compound v3
market. Chunk 4 keeps those about the study's markets by their first indexed argument, but the R13 query
cannot see topics without reading the costliest column, so it returns all of the configurator's logs. For
each transaction in which BigQuery has a configurator log that the stored logs lack (a few a month), the
receipt is read from the endpoint and its topics decide: an event about one of the study's markets is a log
chunk 4 missed, and fails `qa tx`; any other belongs to another market and is dropped, with any transaction
left without a lending log.

**R13: why not HyperSync or the endpoint alone.** Envio's HyperSync serves the same fields free, and was
considered; BigQuery is what the design names, is documented and citable, keeps every answer's provenance in
a job record, and covers the traces R14 needs later. The endpoint alone would need some 9 million calls.
The cost (an estimated $10 to $25 for R13) buys a second, independent copy of every lending log: the
comparison with the logs read from the endpoint is the design's coverage check.

**D1: stable debt.** Aave's stable debt tokens (stable borrowing ended with v3.2) keep a principal, not a
scaled balance: each Mint's amount (the borrowing plus the interest accrued since) adds to it, each Burn's
takes from it, and no index applies. R03 holds the amount in `amount` for these tokens. Their hourly totals
are not reconciled, since R05 reads no scaled total for them.

**D1: how a rounding verdict is reached.** For each token and implementation era: a transfer whose two
roundings differ counts for half up or v3.5; a Mint's or Burn's amount equal to the pool event's counts for
half up only after eight such matches with nothing else (v3.5 leaves a difference about half the time), and
one within v3.5's window of two units counts for v3.5. Both rules seen in one era stop the build: an upgrade
is probably missing from R04. An era with no evidence takes the verdict of another era with the same
implementation, else that of most tokens of its type upgraded in the same block (one governance payload), else
the token's previous era's, else that of most of the market's tokens of its type at the era's start. The verdicts are kept in `D1_token_eras.parquet`, so a second build starts from them.

**D1: monthly checkpoints.** `D1_state` holds every balance at the end of each month and each month records a
chain over its inputs and every earlier month's, so a changed input (a month of R03 decoded again, a verdict
changed) rebuilds that month and every later one, and nothing else. The checkpoints follow from D1 and need
not be deposited.

**D1: Compound v3 balances that left.** A withdrawal takes an account's whole principal only when its amount
is the present value of the ledger's balance to the unit and 10^-8: wallets often leave the interest accrued
since their interface read the balance (about 2 x 10^-8 a block at 5% a year), which a looser test would take
away, as the first build on real data showed (a vault left 0.25 USDT, withdrawn a day later). Each account
carries how far its balance may be off, from the index's possible error at its events (10^-8 where the index
is exact, the hour's growth where it is not, since the index only grows); a balance below zero by no more
than that is set to zero in a `rounding` row, and beyond it is a problem that fails `qa ledger`. From 0.5.1 each
hourly total also carries how far the hour's events may have moved it (`error_allowance`), and `qa ledger`
holds each hourly move in the gap to R07 to it: the same error model, tested against the contract's totals.

**D1: the hand audit.** `ch1runs ledger-audit` draws the 100 routed withdrawals by the SHA-256 of a fixed seed
with each row's transaction, log and part, so the draw can be repeated and does not depend on the order of
the files; the sample is written once, and a file being checked is never replaced. `qa ledger` passes the
check only when all 100 rows say yes and every row is still in the ledger. The top-up by router (0.5.1) takes,
for each of the ten routers that carried the most routed withdrawals, the rows with the smallest hashes that
are not in the random sample, until five of that router's are checked; it has a file of its own, written once,
and is drawn beside a random sample written before it existed.

**D2: what a row is.** A row starts at the end of a transaction that changes anything in the position (an
amount, the collateral flag, the e-mode category, which applies to all of the owner's positions in the market),
and a position emptied in a transaction has no row after it; an Aave reserve still flagged as collateral at a
zero balance is kept in D2_state, not in the rows (the pool clears the flag when a whole balance goes, but its
test compares amounts after rounding: 19 such positions in the three markets at the end of September 2026). The balance after a transaction is D1's `balance_after_tx`, which any of the transaction's rows
gives. Comet's first implementation (the USDC market, 2022) kept absorbed collateral as the market's own until
sold, and its `buyCollateral` emitted WithdrawCollateral from the market: those legs are the market's, not an
account's, and are left out of D2 (on the run of 25 October the market still held 1.5 × 10^-10 WETH of it,
which `qa positions` allows for).

**D3: when debt is valued.** At the end of each transaction that changes a wallet's debt in any market, every
debt position of the wallet is valued at the start of that hour (R05's and R07's reads at B(T)), and the total
decides whether the wallet owes. Between transactions the value is not renewed, so a debt just under $1 that
interest or a price lifts above it counts as none until the wallet's next change, and the reverse: only debts
within cents of the floor can be affected. Debt in a reserve listed within the hour is valued at R05's first
read of it. The two months before `state_start` are read without being reported, so that the 30-day window
starts full; their debt is valued at R05's first hour.

**D3: the design's "borrowed in the last 24 hours or 30 days".** D3's `debt_24h` and `debt_30d` say whether the
wallet owed $1 or more at any transaction's end in the window. Any borrowing in the window leaves debt at the end
of its transaction, so the two flags hold the design's columns; a loan taken and repaid in one transaction (a
flash loan) leaves none, and A4 does not count it.

**D3: which hours a wallet has.** The hours in which it holds anything in the eight markets at the hour's start
or at the end of one of the hour's transactions, so that a wallet that enters and leaves within an hour still
has that hour's status, and a wallet that holds nothing is not in D3 (the window flags of a wallet that comes
back still count what it owed before it left). A Morpho Blue borrower that holds nothing in the eight markets
is not in D3.

**Chunk 8's checks against the endpoint.** `qa positions` reads, at month ends, 30 Aave-family wallets (scaled
balances of every reserve listed, collateral and borrowing flags, e-mode) and 20 Compound v3 accounts
(`userBasic`'s principal, within a millionth, and `userCollateral`), chosen by hash among the positions D2_state
holds; and, for the design's check of the pure-supplier status, 100 wallet-hours drawn by hash from D3's runs:
15 pure, 15 pure after owing in the past 30 days, 20 pure while holding debt under $1 at a month's start, and 50
with debt. The pure ones must owe under $1.50 at the hour's start, 12 hours before and 24 hours before
(`getUserAccountData` in the three Aave-family markets, `borrowBalanceOf` in the five Comets, valued as D3
values them); those with debt at least $0.50. The margins allow for interest and prices that moved since D3
last valued the debt. The design asked for 50 hours; drawing four kinds tests the floor and the window too.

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

* **ezETH's market price, 3 November 2025 to 22 August 2026** (declared in `config/prices.yaml`). No pool of
  ezETH on the venues searched held $10,000 on both sides after the Balancer v2 exploit (above), but for one
  hour that evening, until Uniswap v4's ezETH/ETH pool began to set the price at 13:00 UTC on 22 August 2026;
  no exchange the study reads lists ezETH. The hours have Aave's oracle price and its exchange rate, not a
  market price. Only the hours to 11 June 2026 count for the coverage gate; after that ezETH was not among
  the material assets.
* **rsETH's market price, 201 material hours between 28 June and 23 September 2026** (declared in
  `config/prices.yaml`: 28 to 29 June, 12 August, 20 August, 31 August to 14 September, 23 September;
  confirmed by `qa prices` on 17 October 2026, with every pool found for rsETH read). From 28 June the only
  rsETH pool holding more than 1 ETH among those kept before the declaration was Uniswap v4's rsETH/ETH pool
  (0.05% fee, about 16 to 26 ETH), which set every rsETH price from then on. In almost all of these hours it
  held only rsETH (sellers had taken its ether), and no pool holding both tokens held $10,000 (at most
  $5,869). In these hours the venues the study reads offered no two-sided market in rsETH, and in most of
  them no bid at all: a fact about rsETH's market, for D5 to handle (chunk 9).

* **Compound v3 debt no event attributes** (D1_comet_debt, 0.7.0). 127 transfers of base on the five Comets,
  August 2022 to September 2026, repaid a receiver's debt or made a sender borrow without a Transfer of supply
  on that side, so no event names that account. Their amounts are kept per market (`unattributed`), the totals
  stay right, and each account's debt is right again once it repays in full or is absorbed. What remains on
  30 September 2026: −2.86 million USDC of principal in the USDC Comet, from 11 transfers on 1 August 2023,
  which match the debts of two borrowers (0x62e6…3a62 and 0x9ab2…69c7, $1.95 million and $0.91 million of
  principal) that have not changed since; neither ever supplied in any of the eight markets, so D3 calls them
  borrowers wrongly, but no supplier's status depends on it. Under $300 remains in each of the other Comets.
  Reading their `userBasic` (`qa positions` does for a sample) would settle it.

* **What ezETH's missing price does to the shocks** (D6_shocks, 0.8.0). Under row 4 of the 24 October table S1
  and S2 are missing where unpriced assets make up more than 5% of a pool's exposure: ezETH backed 20% to 64% of
  the debt of Compound v3 WETH, and 11% to 55% of Aave Core's wstETH debt, between November 2025 and June 2026,
  so their S1 is missing in 17% and 22% of their hours, the rsETH exploit of April 2026 included (Aave Prime's
  wstETH 18%, Compound v3 wstETH 11%). `s1_fill` and `s2_fill` (row 23 of that table) cover them.
* **Thin pools set S2 in ether pools** (D4, D6_shocks). Staking tokens without an exchange are priced by DEX pools
  (D5), and Aave's e-mode loops sit close to liquidation (65% to 78% of Core's WETH debt within 5% of it in April
  2026), so a thin pool's move counts: rsETH's price fell 5.5% for three hours on 2 May 2026 and pushed 24% of
  Core's WETH debt into liquidation at market prices (`s2_liq`); at the oracles' prices, nothing. Such hours are listed by
  `qa exposure` (S2's lines); the oracle version (`s2_oracle`) is the check.
* **SparkLend DAI holds DAI beyond its accounts** (D6's spare cash). The aToken's DAI balance exceeds supply less
  borrows (at the indexes of the last update, with the treasury's share) by $0.07m in October 2023, rising to
  $0.30m by December 2023 and $0.35m by September 2026: tokens in the pool that suppliers can withdraw (SparkLend
  has no virtual balance for DAI), so spare cash is the token balance, as the design's check reads it. Aave Prime
  USDS holds about 300 USDS more, Aave Core LUSD about 292 LUSD less, both steady. `qa panel` lists them.
* **One index update without a log** (R02 against R05). In the sample months of `qa panel`, R05's stored indexes
  equal those of the last ReserveDataUpdated log before every hour but one: Aave Core WETH at 05:00 on 28 April
  2026, where the indexes moved on after the last log with the rates unchanged, a call that updates the state
  without the event. Nothing in D1 to D6 depends on the logs' indexes.

## Open questions

* **S2's line, and where the frozen pool rules and the design's sample table differ.** Answered on 25 October
  2026: S2 is the design's band (second table, row 17), and the frozen rules govern the pool list (rows 27 to 30).
* **Rebuilding R13 without a Google Cloud account.** Anyone can rebuild the other tables with an archive
  endpoint alone; R13 needs a Google Cloud project (and pays beyond the free tier). The stored answers and
  R13 itself will be deposited, so the analysis is reproducible from them; a rebuild from the endpoint alone
  would need some 9 million calls and is not written. To revisit if a reviewer asks.
* **R14 from BigQuery (chunk 11).** Failed withdrawals through routers (R14) need `traces`, a large table: to be
  dry-run, with the same guards, before choosing. (R12's transfers, the other half of this question, come from
  `token_transfers`: 25 October, first table.)
* **Ether after a withdrawal (R12).** Answered on 26 October 2026 (1a): the owners' own payments of ether within
  the hour are followed, from BigQuery's `transactions` after 1 November (second table). First answered on 25
  October: reported as unobserved. Following
  it would need BigQuery's `transactions` (an owner's own payments; about the size of a month's token transfers
  again) or `traces` (contracts' payments too; far more). **Reopened on 26 October (before G1):** the answer
  rested on "about 9% of WETH withdrawn by value", which counted gross withdrawals; flash loans are most of
  those. Net of round trips, the trial of 0.10.0 on the Mac's data (Aave Core, Prime and SparkLend, October 2023
  to September 2026) finds 37% of the $150bn of WETH withdrawn paid out as ether, and 67% of pure suppliers'
  WETH (one wallet took 266,000 WETH out through Aave's gateway in November 2023 alone): 8.6% of all $649bn
  withdrawn. To decide: keep it unobserved and report WETH's destinations apart, or follow the owners' own
  payments of ether within the hour (`transactions`, one more scan a month).
* **Recognisable contracts that fit none of the six classes (D6_destinations).** Answered on 26 October 2026 (3a;
  second table). Of the 30 contracts
  not recognised that received the most in the run of 26 October ($98.6bn), the venues and swap contracts are
  named in `config/destinations.yaml` (0.10.1). The rest are recognisable but are none of the classes as defined:
  converters at par (Spark's USDS–USDC PSM wrapper, Sky's DAI–USDS converter; $5.7bn), redemption queues (Lido's,
  Kelp's; $4bn), bridges (USDT0's adapter, Ethena's USDe bridge, Plasma's USD vault; $4.1bn), MEV bots (six
  labelled so on Etherscan and three unlabelled contracts that look like bots: payments from block builders, or
  a labelled bot's creator; $45.6bn), Sky's AllocatorBuffer ($11.5bn, nearly all from SparkLend's USDS pool) and
  flash lenders repaid in position unwinds ($2.4bn). To decide: converters and redemptions as
  swaps (exchanged for another asset), the rest named and counted apart within `unidentified`; or classes of
  their own; or left unidentified.
* **Trading bots among the pure suppliers (before G2).** Answered on 26 October 2026 ((a); second table: a
  falsification test without the bots' wallets, the sample unchanged). The 1,631 wallets that sent withdrawn
  funds to those MEV bots are pure suppliers in 48% of their wallet-hours; most are contracts (R15's
  `contract`), some are bots themselves. A bot withdraws when an arbitrage opens, which is when prices move: its withdrawals could look like
  runs in shock hours. `pure_direct` leaves out contracts and so most of them; whether the confirmatory sample
  should leave out wallets that fund MEV bots, or label bots in R15, is to be decided before G2.
* **Back into the same pool (D6_destinations).** Answered on 26 October 2026 (2a; second table). The same trial finds 39% of the $63bn sent to lending venues
  within the hour went back into the pool it was withdrawn from (in later transactions: same-transaction round
  trips are netted out already). It is counted as `lending`, and apart in each month's manifest. To decide
  before G1: a class of its own, so that `lending` means another venue as the design says, or a column beside
  `lending` for the analysis to subtract.

* **Oracle parameters outside R4 and R6 (H4, H5).** Aave's risk oracle also sets the parameters of price
  adapters (CAPO's snapshot ratio and growth cap) through BGD's AgentHub. These are not reserve
  configuration events, so R18's action table does not see them; the wstETH incident of 10 March 2026 was
  one. The adapters' own events could be added to R18 cheaply. To decide whether H4's or H5's analysis needs
  them.
* **The reason for fixed-b critical values (before G2).** The design gives "the variation comes from about a dozen
  episodes". With the realised regressors of the confirmatory window, β's precision spreads over about 219 effective
  days of 913 (the top 20 days give 22%; notebook 03, section 20), and at a 48-hour bandwidth the correction is
  small (1.971 against 1.96). To reword the reason in the design before registering; the critical values cost
  little and can stay.
* **The bandwidth (before G2).** The design sets 48 hours; Lazarus, Lewis, Stock and Watson (2018) recommend a
  longer one with fixed-b critical values (about 85 hours in the pilot and 190 in the confirmatory window), or the
  equal-weighted cosine estimator. On the blinded pilot, since the number was drawn again, β's standard error is
  still rising at 48 hours (0.00166, and 0.00183 at a week; notebook 03, section 8), where with the first number it
  had levelled off at 48 to 72 hours: the curve moves with where the shocks sit, so its median over the
  randomisation's shifts would be the steadier guide. To decide with the reason for fixed-b critical values.
* **H1-P's power (before G2).** Support needs H1-P's equivalence. With the pilot's noise, the two one-sided
  tests at ±0.00174 succeed on the confirmatory window 80% of the time if the low-utilisation pools' response is
  exactly zero (58% at ±0.00145, 1% at ±0.00087; the narrowest bound reached four times in five is 0.00175), and less
  often if the confirmatory window is noisier than the pilot, as it is for the lending pools, or the response small
  but not zero. Core LINK carries 38% of the response's precision and Core RLUSD 18%, its noise borrowed from pools
  of other kinds (notebook 04, section 7; 1,000 draws, 27 October 2026, `power.Simulation`: no outcome beside a
  shock). So the test can end in Support at most about four times in five even if H1 is true. Options: accept it and
  say so; widen the bound; add SparkLend's low-utilisation pools to H1-P; or let H1-P count only through its
  override. The sensitivity notebook 03 ran for the lending pools, each pool's noise at its own spread in the
  confirmatory window, would read the low-utilisation pools' confirmatory outcomes with no shock, so it waits for
  the author's agreement.
* **The pre-shock placebo's specification (before G2).** The code's reading of the design (`confirmatory.placebo`,
  0.18.0): equation (1) with its outcome-based terms taken 25 hours earlier, so that the outcome is the outflow over
  hours t − 24 to t − 1 and the lagged outflows and the balance are those before that day; the shock terms at t,
  S1's own 24-hour sum among them ("lagged S and S × U controlled in both regressions"); utilisation at t, as in
  equation (1), although withdrawals in the placebo's window raise it (that mechanical link loads on utilisation's
  own coefficient, not on S1 × U, as long as S1 is not anticipated). To confirm, or to take utilisation at t − 25.
* **The placebo of collateral elsewhere moves with S1 (before G2).** Answered on 28 October 2026 (second table):
  the test is read on the WETH pools, with every pool's placebo beside it. In the pilot the placebo and S1
  correlate 0.61 to 0.84 in the stablecoin pools and 0.30 in WETH (notebook 04, section 10; the pair moves together
  under the blinding, so these are the data's): half or more of the stablecoin pools' baskets is other stablecoins
  (USDT, DAI, USDC, sDAI), whose moves against the pool's dollar are near nil, and the rest (cbETH, MKR, AAVE) moves
  with ether, as the pools' own collateral does. With every pool's placebo β's standard error rises by half; with
  WETH's alone it does not.
* **The rate gaps hold the pool's own rate (before G2).** Answered on 28 October 2026 (second table): the
  registered gaps stay, and a check with the outside rates themselves is the one read for yield-chasing. Each gap
  is an outside rate less the pool's supply rate, which rises with utilisation along the rate curve: within
  pool-months, utilisation and its square explain 7% to 45% of the rival gap's variation in the pilot and 42% to
  60% of the Sky gap's, against 1% to 14% of the outside rates' (notebook 04, section 11).
* **What the destinations can show (before G2).** Answered on 28 October 2026 (second table): out of lending is
  exchange and held, the statistic is out of lending less lending, and swaps and the unidentified are not read. In
  the pilot 42% of the withdrawals went to unidentified addresses and 18% were swapped into another asset. The
  destinations' total is not y: it counts each withdrawal by its wallet's group in its own hour, so wallets that
  join after t count, and it is uncapped (2.28% of balance a day against y's 1.74%).
* **What moves the USDS pools' utilisation, and which sample is primary (before G2).** With the realised regressors,
  Core USDS and Prime USDS carry 65% of β's precision (46% and 19%): their utilisation moves far more than the other
  pools'. To look at what moves it (Sky's allocations, perhaps) and whether β is also to be reported without them;
  without them the power at the smallest effect of interest stays 99% (minimum detectable effect 0.53 times it, from
  the pilot's noise), and 81% (0.99 times) with each pool's noise at the spread of its own outcome in the
  confirmatory window. Both pools fall below the design's line of 100 suppliers of their own, with Core USDe (Prime
  USDS has a median of nine pure suppliers once it has entered). Without those three, power is 93% (0.83 times) from
  the pilot's noise and 87% (0.91 times) at the confirmatory spread, β's precision then spread over the five pools
  that remain (26% at most); the widened sample without its four such pools (Spark PYUSD too, which carries 63% of
  the precision once the USDS pools are out) gives 100% and 99% (0.55 and 0.64 times). The pools whose utilisation
  swings most are those with the fewest suppliers of their own. To decide which sample is primary and which a
  registered robustness check (500 draws each, 27 October 2026, on the pilot's noise as it is since
  the number was drawn again and with the hours above 99% left out, 0.18.0; `power.Simulation`: no outcome beside a
  shock).
* **The scope of A6's exclusion (before G2).** The design's A6 excludes freezes, pauses and cap changes, each "from
  its start to 24 hours after it ends". The panel (`excluded`, 0.14.0) leaves out the 24 hours after any change to
  the pool's configuration that R18 records, by any caller: interest-rate curves (some 460 of the 601 actions on
  Aave v3's lending pools in the confirmatory window touch one), LTVs and liquidation parameters, the risk oracle's
  automatic updates (230, 194 of them on Prime WETH) and the rest. Over the confirmatory window it removes 8.8% of
  those pools' hours, against 2.4% under A6 as written, and 26% of Prime WETH's, against 0.9%. The decision of 24
  October on paused hours (above) says, besides, that freezes are not left out, which A6 and the panel both do (a
  difference of under 0.2% of the hours). For the wider rule: a change to the rate curve can move rates and
  utilisation within hours. Against it: risk stewards and the risk oracle act when markets move, so the hours they
  remove may be those after the shocks; how much of β's precision the wider rule removes can be measured without
  outcomes, inside `power.Simulation`. To decide which rule is primary and which a robustness check, and to correct
  the row of 24 October.
* **The uncovered-loss covariate in equation (1) (before G2).** Decided on 24 October (row 5, to be confirmed with
  the supervisors) but not yet among equation (1)'s terms (`estimation.EQ1`). It is zero in every pilot hour (the
  first deficit in an Aave v3 lending pool is recorded on 26 February 2025), so with it the estimator stops on the
  pilot with a singular matrix (tried on 27 October): the registered code needs a rule for a term with no variation
  (left out, and said so), tested on synthetic data. The rule is in the code since 0.18.0 (above); whether the
  covariate joins equation (1) is still to be confirmed with the supervisors. In the confirmatory window it is
  dust (at most 0.003% of
  supply) in every Aave v3 lending pool but Core WETH, where it is about 2.6% to 2.8% from 18:00 UTC on 6 May 2026
  to the end; nearly constant within each pool-month, it is mostly absorbed by the pool-month fixed effects. The
  robustness check of the same row, which leaves out the pool-hours above 0.5% (Core WETH's 3,533, from 6 May), says
  more than the covariate can.
* **Aave's WETH deficit after the window (before G2).** The deficit of 52,964 WETH that Aave Core recorded on
  6 May 2026 is uncovered on 30 September (above, 24 October, row 5). Whether and when it was covered after
  the window (by Umbrella, the treasury or a restitution) is to be read on Aave's governance forum: it bears on
  the prospective run and on how the hours after 6 May are read. (Answered on 24 October: the rsETH positions on
  Compound v3, 26,000 rsETH in the WETH Comet and 9,000 in the wstETH Comet against 11,962.6 WETH and 3,905.8
  wstETH borrowed on 18 April 2026, were absorbed on 9 May with rsETH valued at nil, and the Comets' reserves
  were made good within two hours.)
* **Naming the unnamed contracts (chunk 8).** R15 labels as `contract` every contract of no kind it names: protocols,
  routers, strategies and wallets of other makes (Argent, Summer.fi's DPM accounts, Gearbox's credit accounts,
  among others). `qa labels` lists those with the most events, and the minimal proxies among them by
  implementation. Which to name, and by what source, belongs with the hand checks of the 500 largest
  suppliers (chunk 8), since they carry most of the balances.
* **Compound v3 borrow positions (chunk 8).** Answered on 25 October 2026: rebuilt from the events in
  D1_comet_debt (first table), the transfers that name no account kept apart (known gaps), and checked by
  `qa positions` against `userBasic` for a sample of accounts.

* **Data deposit size.** Raw logs dominate the volume (an estimate of 10 to 20 GB for chunks 1 to 3).
  OSF Storage allows 5 GB for a private project and 50 GB for a public one; depositing the R-tables
  without `source/` (which the code rebuilds) may fit, otherwise the data go to a data repository linked
  from OSF. To decide after the full run, when the sizes are known.
* **Staking tokens whose liquidity left the venues searched (chunk 5).** By 2026 the Uniswap v3 and Curve
  pools found for ezETH and osETH hold a few thousand dollars at most, and rsETH's last deep pool (against
  wstETH) emptied in the summer. Balancer was added in 0.3.2 as a separate table (decided 12 Oct 2026); its
  run covered osETH and eBTC but left ezETH (from 3 November 2025) and rsETH (from late June 2026) without a
  market price in material hours, so Uniswap v4 was added the same way in 0.3.3. What remains is declared
  without a market where the data confirm it (ezETH until its v4 pool began to set the price on 22 August
  2026, and five stretches of rsETH's from 28 June 2026), and D5's treatment applies (decided on 24 October
  2026: row 4 of the table of that date).
* **rsETH's discount after the exploit, and the episode's dates (before G2).** The design's episode of 18 and
  19 April 2026 (`rseth_exploit_2026_04`) dates the run on Aave: WETH's spare cash fell from $689m to $1.5m in
  two hours, Core's by $4bn in 29. rsETH's market price stayed below its oracle well after that: about 20%
  below from 21 to 24 April, about 10% to 28 April (all 161 hours 10% or more apart outside named episodes
  fall between 21 and 28 April), about 6% to 1 May, and within 1% from 2 May, with dips past 5% until 10 May
  and past 2% until 14 May (from the data of 17 October 2026). `qa prices` lists such hours; it does not gate
  them. Whether the discount becomes a stress episode of its own (20 April to 1 May, say), and for what (the
  robustness check that drops each episode in turn, D9's episode blocks for H5, D5's hours in which the oracle
  sits far above the market), is a design decision to take before G2, by a rule stated in the design rather
  than read off this listing. Answered on 25 October 2026 by the rule in the second table (oracle divergence),
  applied when D5 is built (chunk 9); until then `config/episodes.yaml` keeps the design's dates.
* **Exchange prices in the deposit (R10).** Answered on 26 October 2026 (the author's decision, (c)): everything
  is deposited, R10 included, at the end of the work (in about 18 months), as the university allows. The
  exchanges' own terms, read on 26 October, ask more: Binance Vision licenses its data under CC BY-NC-SA 4.0,
  with terms that bar hosting the datasets themselves and ask that derived works carry the attribution and the
  same licence ([terms](https://data.binance.vision/Binance_Vision-Terms_of_Use.pdf)); Coinbase's market-data
  terms allow personal and research use and require its prior written consent to redistribute or display the
  data or work derived from it ([terms](https://www.coinbase.com/legal/market_data)). Both are to be read again
  at the deposit, and Coinbase asked for its consent then. The code rebuilds R10 from the sources, and the
  manifests record each Binance file's SHA-256.
* **Hours of cover where most hours have no withdrawal (before G2).** The design's hours of cover divide spare cash
  by the median hourly withdrawal of the 90 days before. Where fewer than half of those hours have a withdrawal the
  median is zero and the variable is empty: in November 2023 (the trial), in every hour of 23 of Aave Core's 25
  pools, all but USDC and WETH (DAI and USDT among them). Over the confirmatory window, after each pool enters, it
  is empty in every hour of Core DAI, Prime USDS, Comet WETH and Spark PYUSD, and in 53% to 92% of the hours of Core
  USDS, Core USDe, Prime WETH, Comet USDC and Spark WETH; only Core USDC, Core USDT and Core WETH have it throughout
  (D6_state, 27 October). The mean hourly withdrawal, or the median of the hours with one, would define it
  everywhere; to decide before the moderators are used (G2).
* **Licence for the data.** CC BY 4.0 is suggested for the deposited data and documentation; to confirm
  with the supervisors and the university's research data policy. Binance's data come under CC BY-NC-SA 4.0,
  whose share-alike terms would reach the tables built from them (exchange prices, above).
