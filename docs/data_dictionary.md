# Data dictionary (chunks 1 to 7)

Every table built by version 0.6.9, with its path, grain, key and columns. Paths are relative to the
data folder (`CH1RUNS_DATA_DIR`, default `./data`). Each Parquet file has a manifest beside it, described
at the end.

## Conventions

| Item | Rule |
| --- | --- |
| Integers from contracts | Small ones (codes, ids, flags' numeric fields) are integer columns. Amounts, rates and indexes are exact decimal strings (`string` columns), because uint256 values do not fit 64-bit types. Cast with care: DuckDB's `HUGEINT` holds up to about 1.7 × 10^38, enough for amounts, rates and indexes but not for "unlimited" approvals (2^256 − 1) or R05's `configuration` bitmap from v3.1 (use its decoded columns); Python's `int` holds any value. |
| Addresses, hashes, topics, data | Lower-case hex with `0x`. Addresses are 20 bytes; hashes and topics 32 bytes. |
| Booleans in string columns | `true` or `false` (only in R04's `old_value` and `new_value`). |
| Times | `timestamp[s, UTC]` columns, or `*_unix` and `*_timestamp` integers in seconds since 1970-01-01 UTC. |
| Token amounts | The token's smallest unit. Divide by `10^decimals` (from `registry/reserves.parquet`) for whole tokens. |
| Ray | 10^27 = 1. Indexes are ray multipliers (1.0 at listing); rates are annual rates in ray (5% = 5 × 10^25). |
| Basis points (bps) | 10,000 = 100%. |
| Compound v3 scales | Indexes: 10^15 = 1. Rates (per second), kinks and collateral factors: 10^18 = 100%. Prices: 8 decimals, in the market's unit of account: US dollars in the USDC, USDT and USDS markets, the base asset itself (priced at 1) in the WETH and wstETH markets. A per-second rate × 31,536,000 is the yearly rate Compound displays. |
| Sky units | wad = 10^18 (DAI and USDS amounts), ray = 10^27 (rates and accumulators), rad = 10^45 (the Vat's ceilings; R09 reports them in wad). Savings rates are per second, in ray: 5% a year is about 1.000000001547 × 10^27. |
| Market keys | `aave_core`, `aave_prime`, `sparklend`; `comet_usdc`, `comet_weth`, `comet_usdt`, `comet_wsteth`, `comet_usds` (from `config/markets.yaml`). |
| Prices (chunk 5) | Floats (`float64`): exchange prices have at most eight decimals and on-chain prices are ratios, and none is ever summed. R11 keeps the integer each price came from in `raw`, as a decimal string. |
| Wei amounts in R13 | `decimal(38, 0)` columns (value sent, fees per gas): exact, and numeric in DuckDB, pandas and Arrow. All fit, since no amount of ether exceeds 10^27 wei. |
| Balances and indexes in D1 | `decimal(38, 0)` too: scaled balances, principals and indexes are integers far below 10^38 (a ray index is about 10^27, and no token's supply reaches 10^11 whole tokens of 18 decimals). |
| Missing values | Null. In R05, R07, R09 and R11 a read that failed is null and named in `failed_reads` (or `failed`). |

Column names follow the protocols' own names where they exist (for example `normalized_income`), so
they keep Aave's American spelling.

## R01: hour index

`raw/R01_hour_blocks/month=YYYY-MM/part-0.parquet` · one row per hourly boundary T · key
`boundary_unix` · built by chunk 1.

| Column | Type | Description |
| --- | --- | --- |
| `boundary_utc` | timestamp[s, UTC] | The boundary T (the start of an hour) |
| `boundary_unix` | int64 | T in seconds |
| `last_block_before` | int64 | B(T): the last block with timestamp < T. State "at hour T" is the state after this block |
| `last_block_timestamp` | int64 | Timestamp of B(T); always < T |
| `first_block_at_or_after` | int64 | B(T) + 1, the first block of the hour starting at T |
| `first_block_timestamp` | int64 | Timestamp of B(T) + 1; always ≥ T |
| `blocks_since_previous_boundary` | int64 | B(T) − B(T − 1 hour): blocks in the hour ending at T; null for the first boundary built |

A block b lies in the hour starting at T_k when B(T_k) < b ≤ B(T_k+1). Each month's file also holds the
next month's first boundary, so one row repeats at every month edge; drop duplicates on `boundary_unix`
(the `HourIndex` class does this). A 5-minute grid, built only on request, goes to
`raw/R01_hour_blocks_5min/` with the same columns.

## Raw logs

`source/logs/market=<market>/month=YYYY-MM/part-0.parquet` (chunk 2) and
`source/registry_logs/market=<market>/part-0.parquet` (provider and configurator logs since deployment,
used by the registry) · one row per log, as the endpoint returned it, except that block number,
transaction index and log index are integers and hex is lower-cased · key (`block_number`, `log_index`).

| Column | Type | Description |
| --- | --- | --- |
| `block_number` | int64 | Block of the log |
| `block_hash` | string | Hash of that block (null if the endpoint omitted it) |
| `transaction_hash` | string | Transaction that emitted the log |
| `transaction_index` | int32 | Position of the transaction in the block |
| `log_index` | int32 | Position of the log in the block |
| `address` | string | Contract that emitted the log |
| `topic0` to `topic3` | string | Topics; `topic0` is the event signature hash; null where the log has fewer topics |
| `data` | string | Non-indexed arguments, ABI-encoded |

## Registry

Built by `ch1runs registry` (chunk 2) from each market's `PoolAddressesProvider`.

### `registry/market_addresses.parquet`

One row per contract address of a market · key (`market`, `address`).

| Column | Type | Description |
| --- | --- | --- |
| `market` | string | Market key |
| `role` | string | `provider`, `pool`, `configurator`, `oracle`, `rate_strategy`, `atoken`, `vdebt` (variable debt token) or `sdebt` (stable debt token) |
| `address` | string | Contract address (a proxy, where the contract is upgradeable) |
| `reserve` | string | Underlying asset, for token roles; null otherwise |
| `valid_from_block` | int64 | First block from which the address is included in log queries |
| `source` | string | How it was found: `config` (in `config/markets.yaml`), `event:<name>` (from that event) or `call:getReserveData` (a strategy no event announced) |

### `registry/reserves.parquet`

One row per reserve ever listed · key (`market`, `reserve`).

| Column | Type | Description |
| --- | --- | --- |
| `market` | string | Market key |
| `reserve` | string | Underlying asset address |
| `symbol`, `decimals` | string, int32 | The asset's ERC-20 symbol and decimals, read at the end of the window |
| `a_token`, `a_token_symbol` | string | The aToken and its symbol |
| `variable_debt_token` | string | Variable debt token |
| `stable_debt_token` | string | Stable debt token; the zero address when the reserve was listed without one |
| `initial_rate_strategy` | string | Rate strategy named at listing |
| `listed_block`, `listed_tx` | int64, string | Block and transaction of `ReserveInitialized` |
| `dropped_block` | int64 | Block of `ReserveDropped`; null if never dropped |

## Columns shared by R02, R03 and R04

| Column | Type | Description |
| --- | --- | --- |
| `market` | string | Market key |
| `block_number` | int64 | Block of the log |
| `hour_utc` | timestamp[s, UTC] | Start of the hour containing the block, from R01 |
| `transaction_hash`, `transaction_index`, `log_index` | string, int32, int32 | As in the raw logs. Within a market, (`block_number`, `log_index`) is the key of R02 and R03; R04 adds `parameter` |
| `contract` | string | Emitting contract |
| `event` | string | Event name |
| `args_json` | string | Every decoded argument, as JSON with integers as strings; nothing an event says is lost by the column layout |

Files: `raw/R02_lending_pool_logs/`, `raw/R03_lending_token_logs/` and `raw/R04_lending_config_logs/`,
each partitioned by `market=` and `month=`.

## R02: pool events

One row per pool event. Columns are the event's arguments in snake case; a column an event does not have
is null.

| Column | Type | Unit | Events and meaning |
| --- | --- | --- | --- |
| `reserve` | string | address | The reserve concerned: Supply, Withdraw, Borrow, Repay, ReserveDataUpdated, collateral on and off, MintedToTreasury, FlashLoan (its `asset`), IsolationModeTotalDebtUpdated (its `asset`), DeficitCreated (its `debtAsset`), DeficitCovered, MintUnbacked, BackUnbacked, SwapBorrowRateMode, RebalanceStableBorrowRate. Null for LiquidationCall (see `collateral_asset`, `debt_asset`) and user-level events |
| `user` | string | address | Supply: who called. Withdraw: whose aTokens are burnt. Borrow: who called and receives the funds. Repay: whose debt is repaid. LiquidationCall: the borrower liquidated. DeficitCreated: the borrower whose debt became deficit. Collateral, e-mode and position-manager events: the user |
| `on_behalf_of` | string | address | Supply: who receives the aTokens. Borrow: who carries the debt. MintUnbacked |
| `to_address` | string | address | Withdraw: who receives the underlying |
| `repayer` | string | address | Repay: who paid |
| `amount` | string | token units | Supply, Withdraw, Borrow, Repay, FlashLoan, MintUnbacked, BackUnbacked |
| `interest_rate_mode` | int16 | code | 1 stable, 2 variable; FlashLoan: 0 when repaid in the same transaction |
| `borrow_rate` | string | ray | Borrow: rate at the time of borrowing |
| `referral_code` | int32 | | Supply, Borrow, FlashLoan, MintUnbacked |
| `use_a_tokens` | bool | | Repay: repaid by burning aTokens rather than with the underlying |
| `liquidity_rate`, `stable_borrow_rate`, `variable_borrow_rate` | string | ray | ReserveDataUpdated: rates after the action |
| `liquidity_index`, `variable_borrow_index` | string | ray | ReserveDataUpdated: indexes after the action |
| `collateral_asset`, `debt_asset` | string | address | LiquidationCall; `debt_asset` also in DeficitCreated |
| `debt_to_cover` | string | debt token units | LiquidationCall: debt repaid by the liquidator |
| `liquidated_collateral_amount` | string | collateral token units | LiquidationCall: collateral seized |
| `liquidator` | string | address | LiquidationCall |
| `receive_a_token` | bool | | LiquidationCall: liquidator took aTokens instead of the underlying |
| `category_id` | int16 | | UserEModeSet: the user's new e-mode category (0 = none) |
| `target`, `initiator` | string | address | FlashLoan: receiving contract and caller |
| `premium` | string | token units | FlashLoan fee |
| `amount_minted` | string | token units | MintedToTreasury: aTokens minted to the treasury |
| `total_debt` | string | 2 decimals | IsolationModeTotalDebtUpdated: debt against an isolated collateral, in the debt ceiling's unit (US dollars with 2 decimals) |
| `amount_created` | string | token units | DeficitCreated: bad debt recorded (v3.3 on) |
| `amount_covered`, `caller` | string | token units, address | DeficitCovered (v3.3 on) |
| `backer`, `fee` | string | address, token units | BackUnbacked (portal feature) |
| `position_manager` | string | address | PositionManagerApproved, PositionManagerRevoked |

UserEModeSet, the collateral switches, SwapBorrowRateMode and RebalanceStableBorrowRate (stable rates,
up to v3.1) have no amount.

## R03: aToken and debt-token events

One row per event of an aToken (`atoken`), variable debt token (`vdebt`) or stable debt token (`sdebt`),
except their `Initialized` and proxy events (Upgraded, AdminChanged), which go to R04.

| Column | Type | Unit | Events and meaning |
| --- | --- | --- | --- |
| `token_type` | string | | `atoken`, `vdebt` or `sdebt` (from the registry) |
| `reserve` | string | address | The token's underlying asset (from the registry) |
| `from_address`, `to_address` | string | address | Transfer and BalanceTransfer; Burn has `from_address` only. The Transfer row that accompanies a mint has `from_address` = zero address, and one that accompanies a burn `to_address` = zero address; Mint rows themselves have no `from_address` |
| `caller`, `on_behalf_of` | string | address | Mint (aToken and variable debt token) |
| `target` | string | address | Burn: who receives the underlying (aToken); zero address for debt tokens |
| `owner`, `spender` | string | address | Approval |
| `user` | string | address | Stable debt Mint; GHO's DiscountPercentUpdated |
| `value` | string | token units, except BalanceTransfer (scaled units) | Transfer, Mint, Burn, Approval, BalanceTransfer |
| `balance_increase` | string | token units | Mint and Burn: interest accrued to the account since its last update |
| `index` | string | ray | Mint, Burn, BalanceTransfer: liquidity index (aToken) or variable borrow index (debt token) used |
| `amount`, `current_balance`, `new_rate`, `avg_stable_rate`, `new_total_supply` | string | token units; rates in ray | Stable debt Mint and Burn; `amount` also in BorrowAllowanceDelegated and GHO's FeesDistributedToTreasury |
| `from_user`, `to_user` | string | address | BorrowAllowanceDelegated (credit delegation) |

Read Mint and Burn with care when rebuilding balances (chunk 7). In Aave v3 they report **net** amounts:
a deposit of x emits Mint with `value` = x + `balance_increase`; a withdrawal of x emits Burn with
`value` = x − `balance_increase`, or, when the accrued interest exceeds x, a Mint with `value` =
`balance_increase` − x. Transfers of aTokens can also emit a Mint for each side's accrued interest
(`value` = `balance_increase`), which is not a deposit. Gross amounts come from R02 (Supply, Withdraw, Borrow, Repay); scaled
balances come from `value` ÷ `index`, or directly from BalanceTransfer, whose `value` is already scaled.

Token initialisation events (`Initialized`) go to R04, one row per argument, with `contract_role` =
`atoken`, `vdebt` or `sdebt`. GHO's discount and treasury events stay in R03: apart from `user` and
`amount`, their arguments are in `args_json` only.

## R04: configuration, oracle, rate and upgrade events

Long format: one row per changed parameter. An event with an old and a new value of the same field gives
one row with both; an event with several fields gives one row per field; an event with no fields
(ReserveDropped, LiquidationGracePeriodDisabled) gives one row with `parameter` null.

| Column | Type | Description |
| --- | --- | --- |
| `contract_role` | string | `configurator`, `provider`, `oracle` or `rate_strategy`; or, for proxy and initialisation events (Upgraded, AdminChanged, Initialized), the role of the contract that emitted them, for example `atoken` |
| `asset` | string | The reserve concerned (the event's `asset` or `reserve`); null for market-wide events |
| `category_id` | int16 | E-mode category, where the event has one |
| `parameter` | string | Field changed, in snake case, for example `supply_cap`, `ltv`, `frozen`, `variable_rate_slope2`, `implementation` |
| `old_value`, `new_value` | string | Values as emitted: integers exact, booleans `true`/`false`, addresses, bytes as hex. `old_value` is null when the event gives only the new value |

Units as emitted by the contracts:

| Parameters | Unit |
| --- | --- |
| `ltv`, `liquidation_threshold`, `reserve_factor`, `fee` (liquidation protocol fee), `bridge_protocol_fee`, `flashloan_premium_total`, `flashloan_premium_to_protocol` | bps |
| `liquidation_bonus` | bps, as 10,000 plus the bonus (10,500 = 5%) |
| `supply_cap`, `borrow_cap`, `unbacked_mint_cap` | whole tokens; 0 = no cap |
| `debt_ceiling` | US dollars with 2 decimals; 0 = not isolated |
| RateDataUpdate: `optimal_usage_ratio`, `base_variable_borrow_rate`, `variable_rate_slope1`, `variable_rate_slope2` | **bps** (R05 reports the same curve in ray) |
| ReserveInterestRateDataChanged: `data` | the ABI-encoded rate data, in bps; its decoded values are in the RateDataUpdate row of the same transaction |
| `grace_period_until` | unix seconds |
| `base_currency_unit` (BaseCurrencySet) | the oracle's unit, for example 10^8 for US dollars with 8 decimals |
| `enabled`, `active`, `frozen`, `paused`, `collateral`, `borrowable`, `ltvzero`, `isolated`, `state` | booleans |

The design's caller type (governance vote, steward or risk oracle) is not in R04: it needs the sender of
each transaction (R13, chunk 6) and is joined on `transaction_hash`.

## R05: hourly contract state

`raw/R05_lending_hourly_state/market=<market>/month=YYYY-MM/part-0.parquet` · one row per reserve listed
and not dropped, per boundary T from 1 October 2023 · key (`market`, `snapshot_utc`, `reserve`) · built by
chunk 3. Every value is read at block B(T), so it describes the reserve at the start of hour T.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `reserve`, `symbol` | string | | Market key, underlying asset, its symbol |
| `snapshot_utc` | timestamp[s, UTC] | | The boundary T |
| `block_number` | int64 | | B(T) |
| `configuration` | string | | The raw configuration bitmap (decimal) |
| `ltv_bps`, `liquidation_threshold_bps`, `reserve_factor_bps`, `liquidation_protocol_fee_bps` | int64 | bps | Decoded from the bitmap |
| `liquidation_bonus_bps` | int64 | bps | 10,000 plus the bonus |
| `decimals` | int64 | | Token decimals, from the bitmap |
| `is_active`, `is_frozen`, `is_paused`, `borrowing_enabled`, `stable_borrowing_enabled`, `borrowable_in_isolation`, `siloed_borrowing`, `flashloan_enabled`, `virtual_accounting_enabled` | bool | | Flags from the bitmap (`virtual_accounting_enabled` from v3.1) |
| `supply_cap_tokens`, `borrow_cap_tokens`, `unbacked_mint_cap_tokens` | int64 | whole tokens | Caps; 0 = no cap |
| `debt_ceiling_cents` | int64 | US dollars × 100 | Isolation-mode debt ceiling |
| `emode_category_legacy` | int64 | | E-mode category stored in the bitmap (used up to v3.1) |
| `liquidity_index`, `variable_borrow_index` | string | ray | Indexes stored at the reserve's last update |
| `current_liquidity_rate`, `current_variable_borrow_rate`, `current_stable_borrow_rate` | string | ray | Current annual rates |
| `last_update_timestamp` | int64 | unix seconds | Time of the reserve's last state update |
| `reserve_id` | int32 | | The reserve's position in the pool |
| `a_token`, `stable_debt_token`, `variable_debt_token`, `interest_rate_strategy` | string | address | As stored in the pool at B(T) |
| `accrued_to_treasury` | string | scaled units | Reserve-factor income not yet minted to the treasury |
| `unbacked` | string | token units | aTokens minted without backing (portal) |
| `isolation_mode_total_debt` | string | US dollars × 100 | Debt against the reserve as isolated collateral |
| `normalized_income` | string | ray | Liquidity index brought forward to B(T) |
| `normalized_variable_debt` | string | ray | Variable borrow index brought forward to B(T) |
| `scaled_a_token_supply` | string | scaled units | Total supply in scaled units |
| `scaled_variable_debt_supply` | string | scaled units | Variable debt in scaled units |
| `stable_debt_supply` | string | token units | Stable debt outstanding (up to v3.1); null where the reserve has no stable debt token or the read fails |
| `underlying_balance_of_a_token` | string | token units | Underlying held by the aToken contract: the spare cash before v3.1 (includes tokens sent to it directly) |
| `virtual_underlying_balance` | string | token units | Spare cash as the pool counts it (virtual accounting, v3.1 on) |
| `deficit` | string | token units | Recorded bad debt (v3.3 on) |
| `oracle` | string | address | The provider's price oracle at B(T) |
| `price` | string | base currency units | Oracle price of one whole token |
| `base_currency_unit` | string | | The oracle's unit, for example 10^8 (US dollars with 8 decimals) |
| `rate_interface` | string | | `v2` (`getInterestRateData`, v3.1 strategies), `v1` (older getters) or null |
| `optimal_usage_ratio_ray`, `base_variable_borrow_rate_ray`, `variable_rate_slope1_ray`, `variable_rate_slope2_ray` | string | ray | The variable-rate curve: kink, base rate and the two slopes |
| `failed_reads` | string | | Comma-separated reads that failed: `rd` getReserveData, `ni`/`nd` normalised income/debt, `virt` virtual balance, `def` deficit, `as`/`ds` scaled supplies, `sd` stable debt, `cash` aToken balance, `oracle` (no oracle, so no prices that hour), `unit` base currency unit, `price`; and, only when neither rate interface answered, `ir2` (getInterestRateData) and `ir1opt`, `ir1base`, `ir1s1`, `ir1s2` (the older getters). Null when every read succeeded |

Common derived quantities, all in token units (with `ni` = `normalized_income` and `nd` =
`normalized_variable_debt`):

* supply = `scaled_a_token_supply` × `ni` ÷ 10^27
* variable debt = `scaled_variable_debt_supply` × `nd` ÷ 10^27; total debt adds `stable_debt_supply`
* utilisation = total debt ÷ supply (Aave's own rate model divides by spare cash plus debt; the two
  differ slightly, through treasury income not yet minted, unbacked supply and tokens sent directly to
  the aToken)
* spare cash = `virtual_underlying_balance` from v3.1, otherwise `underlying_balance_of_a_token`
* value in base currency = amount ÷ 10^decimals × `price` ÷ `base_currency_unit`

## Compound v3 registry

Built by `ch1runs comet-registry` (chunk 4) at the last block of the hour index.

### `registry/comet_markets.parquet`

One row per Compound v3 market with code by the end of the window · key `market`.

| Column | Type | Description |
| --- | --- | --- |
| `market`, `label`, `design_role` | string | From `config/markets.yaml` |
| `comet` | string | The market's address (a proxy) |
| `symbol` | string | The market's own symbol, for example `cUSDCv3` |
| `configurator` | string | The configurator all markets share |
| `base_token`, `base_symbol`, `base_decimals` | string, string, int32 | The asset lent |
| `base_scale` | string | 10^`base_decimals` |
| `deploy_block` | int64 | First block with code at `comet` |
| `end_block` | int64 | Last block the registry covers; later steps stop rather than go beyond it |

### `registry/comet_assets.parquet`

One row per collateral asset listed at the end of the window · key (`market`, `asset`).

| Column | Type | Description |
| --- | --- | --- |
| `market`, `offset` | string, int32 | Market key; the asset's position in the market |
| `asset`, `symbol`, `decimals` | string, string, int32 | The collateral token |
| `price_feed` | string | Its price feed at the end of the window |
| `scale` | string | 10^`decimals` |
| `borrow_collateral_factor`, `liquidate_collateral_factor`, `liquidation_factor` | string | 10^18 = 100% |
| `supply_cap` | string | Token units (smallest unit) |

## Raw Compound v3 logs

`source/comet_logs/market=<market>/month=YYYY-MM/part-0.parquet` · the columns of the raw logs above ·
every log of the market's contract, plus the configurator's logs whose first indexed argument
(`cometProxy`) is the market.

## R06: Compound v3 events

Two tables, partitioned by `market=` and `month=`, with the columns shared by R02 to R04 (`market`,
`block_number`, `hour_utc`, `transaction_hash`, `transaction_index`, `log_index`, `contract`, `event`,
`args_json`).

### `raw/R06_comet_logs/`

One row per market event · key (`market`, `block_number`, `log_index`).

| Column | Type | Unit | Events and meaning |
| --- | --- | --- | --- |
| `from_address` | string | address | Supply, SupplyCollateral: who pays (`from`). Withdraw, WithdrawCollateral: whose balance falls (`src`). Transfer, TransferCollateral: the sender |
| `to_address` | string | address | Supply, SupplyCollateral: whose balance rises (`dst`). Withdraw, WithdrawCollateral, WithdrawReserves: who receives the tokens. Transfer, TransferCollateral: the receiver |
| `asset` | string | address | Collateral events, AbsorbCollateral, BuyCollateral |
| `amount` | string | token units | Supply, Withdraw, Transfer (base asset); SupplyCollateral, WithdrawCollateral, TransferCollateral; WithdrawReserves; Approval (the allowance) |
| `absorber`, `borrower` | string | address | AbsorbDebt, AbsorbCollateral: a liquidation, in which the protocol takes over the borrower's collateral and debt |
| `base_paid_out` | string | base units | AbsorbDebt: the debt written off against the collateral |
| `collateral_absorbed` | string | collateral units | AbsorbCollateral |
| `usd_value` | string | price units × 10^8 | AbsorbDebt, AbsorbCollateral: value in the market's unit of account (US dollars only in the stablecoin markets, despite the name) |
| `buyer`, `base_amount`, `collateral_amount` | string | address, base units, collateral units | BuyCollateral: the protocol sells absorbed collateral |
| `owner`, `spender` | string | address | Approval |
| `supply_paused`, `transfer_paused`, `withdraw_paused`, `absorb_paused`, `buy_paused` | bool | | PauseAction: the new state of each pause |

Base-asset amounts are present values at the time of the event. Supply and Withdraw report what moved in
or out; the base Transfer events record **supply balances only**. A Transfer from the zero address
accompanies the part of a supply that adds to a supply balance (the rest repays debt), and one to the zero
address the part of a withdrawal that draws on a supply balance (the rest is a new borrow). A transfer
between two accounts appears as both: a Transfer from the sender to the zero address and one from the
zero address to the receiver, each for the supply part only; the part that borrows from the sender or
repays the receiver's debt emits no event. So supply positions, which the design builds from Supply,
Withdraw and Transfer (chunk 7), can be rebuilt from R06, but borrow positions cannot always be: chunks 7
and 8 read `userBasic` where they need them (see docs/decisions.md).

### `raw/R06_comet_config_logs/`

Long format, as R04: one row per changed parameter · key (`market`, `block_number`, `log_index`,
`asset`, `parameter`).

| Column | Type | Description |
| --- | --- | --- |
| `contract_role` | string | `configurator`, or `comet` for the market's proxy events (Upgraded, AdminChanged, Initialized) |
| `asset` | string | The collateral asset, for asset-level changes; null otherwise |
| `parameter` | string | The Solidity name in snake case. `Set<Name>` and `UpdateAsset<Name>` events: that name (`borrow_kink`, `supply_cap`). `SetConfiguration`: each field of the configuration that changed, and each changed field of each collateral asset (with `asset`). `AddAsset`: each field of the new asset. `UpdateAsset`: each changed field. `CometDeployed`: `new_comet` (a new implementation, applied by the next `Upgraded`). `Upgraded`: `implementation`. `AdminChanged`: `admin` |
| `old_value`, `new_value` | string | As emitted; `old_value` is null when the event gives only the new value |

Units: kinks, collateral factors, the liquidation factor and the store-front price factor 10^18 = 100%;
interest-rate parameters **per year** in configurator events, 10^18 = 100% (R07 reads them per second);
`supply_cap` in collateral units; `target_reserves`, `base_borrow_min` and `base_min_for_rewards` in base
units. Configurator events record what governance set; the market uses it from the next `Upgraded`,
usually in the same transaction.

## R07: Compound v3 hourly state

Both tables hold every market in one file per month, from 1 October 2023; a market appears from the first
boundary with B(T) at or after its deployment. Values are read at block B(T).

### `raw/R07_comet_hourly_state/month=YYYY-MM/part-0.parquet`

One row per market and boundary T · key (`market`, `snapshot_utc`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `comet`, `base_token` | string | | Market key, its address, the asset lent |
| `snapshot_utc`, `block_number` | timestamp[s, UTC], int64 | | The boundary T and B(T) |
| `base_supply_index`, `base_borrow_index` | string | 10^15 = 1 | Indexes stored at the last accrual (`totalsBasic`) |
| `tracking_supply_index`, `tracking_borrow_index` | string | | Reward tracking indexes |
| `total_supply_base`, `total_borrow_base` | string | principal | Totals in principal (present value ÷ index) |
| `last_accrual_time` | int64 | unix seconds | Last accrual |
| `pause_flags` | int32 | bits | Supply 0, transfer 1, withdraw 2, absorb 3, buy 4; decoded in the five `*_paused` booleans |
| `total_supply`, `total_borrow` | string | base units | Present values, accrued to the time of B(T) |
| `utilization` | string | 10^18 = 100% | `getUtilization()`: borrows ÷ supply at the stored indexes; the rates use it |
| `supply_rate`, `borrow_rate` | string | per second, 10^18 = 100% | `getSupplyRate` and `getBorrowRate` at `utilization` |
| `reserves` | string | base units, signed | `getReserves()`: base held − supply + borrows |
| `base_balance` | string | base units | Base asset held by the market: the spare cash available to withdrawals and borrows |
| `target_reserves` | string | base units | Reserves above which the protocol stops selling collateral |
| `supply_kink`, `borrow_kink` | string | 10^18 = 100% | Kinks of the two rate curves |
| `supply_per_second_interest_rate_base`, `…_slope_low`, `…_slope_high`, and the same for `borrow_` | string | per second, 10^18 = 100% | The two rate curves |
| `base_price_feed`, `base_price` | string, string | price units × 10^8 | Price of the base asset (10^8 where the base asset is the unit of account) |
| `num_assets` | int32 | | Collateral assets listed |
| `failed_reads` | string | | Reads without a value: `tb` totalsBasic, `ts`/`tbw` total supply/borrow, `u` utilisation, `res` reserves, `bal` base held, `tr` target reserves, `feed` price feed, `n` number of assets, a rate-curve getter by column name, `sr`/`br` rates, `bp` base price. A read that did not complete is read again (up to three times) before it is left here, and `qa comet` fails on it. `bp:reverted`: the chain itself gave no base price at B(T) (`getPrice` reverted), so `base_price` is null; the month's manifest (`reverted_reads`) says what the revert said. Null when every read has a value |

### `raw/R07_comet_collateral_hourly/month=YYYY-MM/part-0.parquet`

One row per market, collateral asset in the registry and boundary, when the asset is listed, has
collateral supplied, or a read about it did not complete (named in `failed_reads`) · key (`market`,
`snapshot_utc`, `asset`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `snapshot_utc`, `block_number` | | | As above |
| `asset`, `symbol` | string | | The collateral token |
| `listed` | bool | | The market lists the asset at B(T) (`getAssetInfoByAddress` answered; it reverts with `BadAsset` for an asset not listed); null if the read did not complete |
| `offset`, `price_feed`, `scale`, `borrow_collateral_factor`, `liquidate_collateral_factor`, `liquidation_factor`, `supply_cap` | | as in the registry | Listing parameters at B(T) |
| `total_supply_asset` | string | collateral units | Collateral supplied (`totalsCollateral`) |
| `price` | string | price units × 10^8 | The market's price for the asset, in its unit of account; null when the read failed or the chain gave none (`ap:reverted`) |
| `failed_reads` | string | | Reads without a value: `ai` listing, `tc` totals, `ap` price (did not complete, after three re-reads; `qa comet` fails on it). `ap:reverted`: `getPrice` reverted at B(T), because the price feed reverted or reported a price of zero or less: the market itself had no price for the asset that hour. One case in the window: wUSDM in the USDT market, August 2025 (docs/decisions.md, Known gaps). Null when every read has a value |

Derived quantities: base supply and debt = `total_supply`, `total_borrow`; spare cash = `base_balance`;
yearly rate = per-second rate × 31,536,000 ÷ 10^18.

## R08: Sky savings-rate changes

`raw/R08_sky_rate_changes/part-0.parquet` · one row per change of the Dai savings rate (DSR, Pot) or the
USDS savings rate (SSR, sUSDS) in the hour index · key (`block_number`, `log_index`). The logs it is built
from are in `source/sky_logs/contract=pot/` and `contract=susds/`: only the rate-setting calls, selected by
topic filter.

| Column | Type | Description |
| --- | --- | --- |
| `rate` | string | `dsr` or `ssr` |
| `contract` | string | The Pot or sUSDS |
| `block_number`, `hour_utc`, `block_time_utc` | int64, timestamp, timestamp | Block of the change, its hour (R01) and its time |
| `transaction_hash`, `log_index` | string, int32 | The call that changed the rate |
| `caller` | string | Pot: the address that called `file`: Sky's pause proxy (`MCD_PAUSE_PROXY`) when a governance spell set the rate, the rate setter (SP-BEAM) from 2025; null for sUSDS, whose event does not record it |
| `old_value`, `new_value` | string | Per-second rate in ray. `old_value` is the rate read at the block before (or the previous change in the same block) |
| `old_annual_rate`, `new_annual_rate` | float64 | (rate ÷ 10^27)^31,536,000 − 1 |
| `verified` | bool | The rate read from the contract at the block equals the block's last new value |

The manifest of R08 also records a cross-check: both rates read at every midnight of the hour index
(`daily_reads`) and every move between two days without a logged change in between
(`daily_moves_without_log`, empty when the logs are complete).

## R09: Sky positions, hourly

Three tables written together, `raw/<table>/month=YYYY-MM/part-0.parquet`, for every boundary T from
1 October 2023, read at block B(T).

### `raw/R09_sky_hourly/`

One row per boundary · key `snapshot_utc`.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `snapshot_utc`, `block_number` | | | T and B(T) |
| `dsr`, `ssr` | string | ray per second | Savings rates; `ssr` is null before sUSDS existed (September 2024) |
| `pot_chi`, `susds_chi` | string | ray | Accumulators at their last update: what one unit deposited at the start is worth |
| `pot_rho`, `susds_rho` | int64 | unix seconds | Their last update |
| `dsr_annual`, `ssr_annual` | float64 | | Yearly rates, compounded |
| `failed_reads` | string | | Reads that failed |

### `raw/R09_d3m_hourly/`

One row per boundary and vault type (ilk), once the ilk exists in the Vat · key (`snapshot_utc`, `ilk`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `ilk` | string | | `DIRECT-SPARK-DAI` (D3M: DAI supplied to SparkLend), `DIRECT-SPK-AAVE-LIDO-USDS` (D3M: USDS supplied to Aave Prime), `ALLOCATOR-SPARK-A` (allocator: USDS minted for the Spark Liquidity Layer) |
| `kind` | string | | `d3m` or `allocator` |
| `urn` | string | address | The vault holding the debt, from the config: the D3M pool or the allocator vault |
| `art` | string | wad | Normalised debt of the ilk |
| `rate` | string | ray | Accumulated stability fee |
| `debt` | string | wad | `art` × `rate` ÷ 10^27: DAI or USDS owed to Sky |
| `line` | string | wad | Debt ceiling in the Vat at B(T) |
| `urn_ink`, `urn_art` | string | wad | The configured urn's collateral and debt; `urn_art` equals `art` when the urn is right |
| `autoline_line`, `autoline_gap` | string | wad | The AutoLine's maximum ceiling, and the step by which it raises `line`; 0 when the ilk has no AutoLine |
| `autoline_ttl` | int64 | seconds | Minimum time between two raises |
| `hub_pool`, `hub_plan` | string | address | D3Ms only: the pool and plan the D3M hub uses; `hub_pool` should equal `urn` |
| `failed_reads` | string | | `vat`, `urn`, `auto`, `hub` |

### `raw/R09_liquidity_layer_balances/`

One row per boundary, holder and aToken, from the holder's first aToken Transfer in R03 · key
(`snapshot_utc`, `holder`, `a_token`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `holder`, `holder_label` | string | | The address and its label in `config/markets.yaml` (`d3m_spark_dai`, `alm_proxy`, ...) |
| `market`, `reserve`, `symbol`, `a_token` | string | | The lending market and reserve |
| `balance` | string | token units | `balanceOf(holder)` on the aToken at B(T), interest included |
| `first_transfer_block` | int64 | | Block of the holder's first aToken Transfer in R03 |
| `failed` | bool | | The read failed |

## R10: exchange prices

`raw/R10_cex_prices/venue=<binance|coinbase>/symbol=<pair>/month=YYYY-MM/part-0.parquet` · one row per
minute with a bar · key (`venue`, `symbol`, `open_time`) · built by chunk 5. A month with no Binance file
is an empty file whose manifest says `status: no file`.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `venue` | string | | `binance` or `coinbase` |
| `symbol` | string | | Binance pair (`ETHUSDT`) or Coinbase product (`ETH-USD`), as in `config/prices.yaml` |
| `open_time` | timestamp[ms, UTC] | | Start of the minute; the bar covers [`open_time`, `open_time` + 60 s) |
| `open`, `high`, `low`, `close` | float64 | quote asset per base asset | Prices in the minute (USDT, BTC or US dollars per unit, by pair) |
| `volume` | float64 | base asset | Traded in the minute (Binance writes minutes without trades with zero volume; Coinbase writes no row) |
| `quote_volume` | float64 | quote asset | Binance only; null for Coinbase |
| `trades` | int64 | | Number of trades; Binance only |

Manifest `params`: Binance `url`, `zip_sha256` (equal to the published checksum), `timestamp_unit` (`ms`
or `us`, as in the file), `rows`, `minutes_missing`, `repeated_dropped`, `status`, `checked_utc`;
Coinbase `requests`, `rows`, `minutes_missing` (minutes without trades), `checked_utc`.

## Price sources (registry)

Written by `ch1runs price-sources`; R11 reads only these. Manifest `params`: `start_block`, `end_block`,
the SHA-256 of `config/prices.yaml` and of the lending registries, and the sample hours used to keep pools.

### `registry/price_assets.parquet`

One row per asset named by a lending registry · key `asset`.

| Column | Type | Description |
| --- | --- | --- |
| `asset`, `key`, `symbol`, `decimals` | string, string, string, int32 | Token address; its key in `config/prices.yaml` (else its registry symbol); its on-chain symbol and decimals |
| `class` | string | `exchange`, `staking`, `btc_wrapper`, `stable`, `yield`, `pegged`, `other`, `pt` (a Pendle principal token), or null (not in the config: no market price) |
| `markets` | string | Comma-separated markets that list it (`aave_core`, `comet_usdc`, ...) |
| `refs`, `binance`, `coinbase`, `underlying`, `peg` | string | From the config: reference tokens for DEX pools, exchange pair and product, the asset a yield token accrues to, the asset a pegged token is redeemable for |
| `rate_mode`, `rate_call`, `rate_decimals` | string, string, int32 | `call` (a getter on the token, named in `rate_call`, whose answer has `rate_decimals` decimals) or `aave_adapter` (the ratio in Aave's price adapter) |
| `deploy_block` | int64 | For a rate getter: its first block with code, or the first block of the day before the first price hour if it existed then |

### `registry/price_pools.parquet`

One row per candidate: a pool quoting an asset against one reference token · key (`pool`, `asset`,
`ref_key`).

| Column | Type | Description |
| --- | --- | --- |
| `pool`, `venue` | string | Pool address; `uniswap_v3` or `curve` |
| `asset`, `asset_key`, `ref`, `ref_key` | string | The asset priced and the reference token (address and config key; native ether is `0xeeee…eeee`, key `ETH`) |
| `fee` | int32 | Uniswap v3 fee tier in hundredths of a basis point (100 = 0.01%); null for Curve |
| `i`, `j`, `underlying` | int32, int32, bool | Curve coin indices of the asset and the reference, and whether they are underlying coins of a metapool |
| `dy_call` | string | The Curve function that answered: `get_dy(int128,int128,uint256)`, `get_dy(uint256,uint256,uint256)` or `get_dy_underlying(int128,int128,uint256)` |
| `asset_decimals`, `ref_decimals` | int32 | Token decimals |
| `quote_amount` | string | Amount of the asset (smallest units) priced with `get_dy` |
| `deploy_block` | int64 | Its first block with code, or the first block of the day before the first price hour if it existed then |
| `max_share` | float64 | Largest share of its asset's deepest candidate's two-sided value at the sample hours (balance of the asset plus balance of the reference at the pool's own price; zero while the pool does not hold both tokens) |
| `kept` | bool | Read every hour: `max_share` at least `keep_share` (5%) and a price found |

### `registry/pendle_markets.parquet`

One row per principal token in the registries · key `pt`.

| Column | Type | Description |
| --- | --- | --- |
| `pt`, `pt_key` | string | The PT and its symbol |
| `market`, `sy` | string | Its Pendle market (null if none was found) and standardised-yield token |
| `asset`, `asset_key`, `asset_decimals` | string, string, int32 | The SY's asset, in which the market prices the PT (`assetInfo()`), and its key in the config (null if not configured: then the PT has no dollar price) |
| `expiry` | int64 | Unix seconds |
| `pt_deploy_block`, `deploy_block` | int64 | First block with code of the PT and of the market |
| `note` | string | Why a market is missing, or why a market found is not read (its SY's asset or expiry could not be read) |

### `registry/chainlink_aggregators.parquet`

One row per feed and phase · key (`feed`, `phase`).

| Column | Type | Description |
| --- | --- | --- |
| `feed`, `proxy`, `description`, `decimals` | string, string, string, int32 | Config key, proxy address, its `description()` (checked against the config) and `decimals()` |
| `phase`, `aggregator` | int32, string | Phase number and its aggregator (`phaseAggregators`) |

### `registry/balancer_pools.parquet` (0.3.2)

Written by `ch1runs balancer-sources`; R11's Balancer table reads only the kept rows. One row per candidate:
a Balancer pool holding an asset and one of its references · key (`pool`, `asset`, `ref_key`). Manifest
`params`: `start_block`, `end_block`, the SHA-256 of `config/prices.yaml` and of `price_pools.parquet`, the
sample hours, the contracts and their first blocks with code, the venues left out and why, the numbers of
v2 and v3 pools found, and the wrappers (wrapper → the reference it wraps).

| Column | Type | Description |
| --- | --- | --- |
| `pool`, `venue`, `pool_id` | string | Pool address; `balancer_v2` or `balancer_v3`; the v2 pool id (bytes32; null for v3) |
| `asset`, `asset_key`, `ref`, `ref_key` | string | The asset priced and the reference token (address and config key) |
| `ref_token`, `wrapper` | string | The token the pool holds for the reference: the reference itself, or an ERC-4626 wrapper of it (then also in `wrapper`), valued at its `convertToAssets` |
| `asset_decimals`, `ref_decimals`, `ref_token_decimals` | int32 | Token decimals |
| `quote_amount` | string | Amount of the asset (smallest units) in each quote: as for Curve |
| `pool_tokens` | string | Comma-separated tokens the pool registered (a composable pool's own token left out) |
| `registered_block`, `deploy_block` | int64 | The block of the pool's registration event; the first block it is read at (no earlier than the query contract) |
| `max_share`, `kept` | float64, bool | As in `price_pools.parquet`, against the deepest pool of the asset on any venue (Uniswap v3, Curve or Balancer) |

### `registry/uniswap_v4_pools.parquet` (0.3.3)

Written by `ch1runs uniswap-v4-sources`; R11's Uniswap v4 table reads only the kept rows. One row per
candidate: a Uniswap v4 pool without a hook holding an asset and one of its references (ether, native or
WETH, standing for the reference WETH or ETH) · key (`pool`, `asset`, `ref_key`). Manifest `params`:
`start_block`, `end_block`, the SHA-256 of `config/prices.yaml`, `price_pools.parquet` and
`balancer_pools.parquet`, the sample hours, the contracts and their first blocks with code, why the venue was
left out (no code by the end of the index; else null), the number of pools of the study's tokens found, the
candidates left out for their hook, by asset, and `search_reused_from` (from 0.4.1: when the pools and changes of
liquidity were taken from an earlier search over the same window, config and assets, the time of that search;
else null).

| Column | Type | Description |
| --- | --- | --- |
| `pool`, `venue` | string | The pool id (bytes32: the hash of the pool's key); `uniswap_v4` |
| `asset`, `asset_key`, `ref`, `ref_key` | string | The asset priced and the reference token (address and config key); for a pool of native ether, `ETH` and Curve's `0xeee…e`, priced as WETH |
| `currency0`, `currency1` | string | The pool's two currencies, in v4's order (native ether is address 0, so always `currency0`) |
| `fee`, `tick_spacing`, `hooks` | int32, int32, string | The pool's key: LP fee (millionths), tick spacing and hook (address 0: none) |
| `asset_decimals`, `ref_decimals` | int32 | Token decimals |
| `initialized_block`, `deploy_block` | int64 | The block of the pool's `Initialize` event; the first block it is read at (no earlier than StateView) |
| `liquidity_events` | int64 | Its `ModifyLiquidity` events up to the end of the index |
| `max_share`, `kept` | float64, bool | As in `price_pools.parquet`, against the deepest pool of the asset on any venue (Uniswap v3 and v4, Curve or Balancer); every pool of an asset with hours declared without a market is kept (0.3.3) |

### `source/uniswap_v4_logs/kind=…/month=YYYY-MM/part-0.parquet` (0.4.2)

The PoolManager's logs that `uniswap-v4-sources` read, as returned (the columns of `source/logs`): `kind=initialize`
holds the `Initialize` events of pools of the study's tokens, `kind=modify_liquidity` the `ModifyLiquidity` events
of the candidates' pools; one file a month of the hour index, and `month=before-index` for blocks before it, if
any. Kept so that a search stopped part way carries on where it stopped. Manifest `params`: `from_block`,
`to_block`, `address` (the PoolManager), `filters_sha256` (the eth_getLogs topic filters, each with its first
block), `kind`, `month`, `requests`, `rpc_host`.

### `registry/uniswap_v4_liquidity.parquet` (0.3.3)

Every change of liquidity (`ModifyLiquidity`) of the candidates' pools, up to the end of the index, from which
R11's Uniswap v4 table rebuilds each pool's positions at every hour · key (`pool`, `block_number`,
`log_index`). Manifest `params`: as `uniswap_v4_pools.parquet`.

| Column | Type | Description |
| --- | --- | --- |
| `pool` | string | The pool id |
| `block_number`, `log_index` | int64, int32 | Where the event is |
| `tick_lower`, `tick_upper` | int32 | The position's price range |
| `liquidity_delta` | string | Liquidity added (positive) or removed (negative), an int256 as text; zero for a poke that collects fees |

## R11: on-chain prices

### `raw/R11_onchain_prices/month=YYYY-MM/part-0.parquet`

One row per source and boundary, from 1 September 2023 · key (`snapshot_utc`, `kind`, `source`, `asset`,
`ref_key`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `snapshot_utc`, `block_number` | timestamp[s, UTC], int64 | | Boundary T and B(T) |
| `asset`, `asset_key` | string | | The asset priced (a PT for `pt` rows) |
| `kind` | string | | `pool` (a DEX price), `rate` (an exchange rate) or `pt` (a Pendle PT price) |
| `venue` | string | | `uniswap_v3`, `curve`; `token` (the token's own getter), `aave_adapter`; `pendle` |
| `source` | string | | Pool, token, adapter or market address |
| `ref`, `ref_key` | string | | Pools: the reference token. PT rows: the market's asset. Rates: null, and `ref_key` the underlying (`ETH` for staking tokens' own getters; null for adapters, whose ratio is in the adapter's base) |
| `fee` | int32 | | Uniswap v3 fee tier (100 = 0.01%) |
| `value` | float64 | | Pools: reference tokens per asset (Uniswap: marginal price; Curve: `get_dy` for `quote_amount`, after the pool's fee). Rates: underlying per token. PTs: market asset per PT. Null when the read failed or, for a PT, the market had no rate yet |
| `raw` | string | integer | What `value` came from: `sqrtPriceX96`, the `get_dy` output, the rate or ratio, or `lastLnImpliedRate` (10^18 = 1) |
| `depth_asset`, `depth_ref` | float64 | whole tokens | Pools: the pool's balance of the asset and of the reference token at B(T) (null for a metapool's reference side). Which pool sets an asset's price is decided from these and `value` in `prices_usd` (docs/pipeline.md, chunk 5) |
| `failed_reads` | string | | `price`, `asset_bal`, `ref_bal`, `rate`, `ratio` (an adapter's ratio), `pendle`: reads without a value after the retries, including reads the chain reverted (a drained pool's `get_dy`); null when all succeeded |

Manifest `params`: `first_boundary`, `last_boundary`, `n_boundaries`, `sources_sha256` (the sources read),
`rows`, `failed_rows`; for a month updated in place when only its pools changed (0.3.2), `updated` (the
sources key it was first read with, and the pools added and removed). Months written by 0.3.0 also had `value_asset` and `chosen` columns (a read-time
ranking of pools, wrong where a pool had died) and `context_hours`; 0.3.1 rewrites them without these,
with no new reads, and records `ranking_removed: 0.3.1`.

### `raw/R11_balancer_prices/month=YYYY-MM/part-0.parquet` (0.3.2)

R11's Balancer table: one row per kept Balancer candidate and boundary from its `deploy_block` · key
(`snapshot_utc`, `source`, `asset`, `ref_key`). R11's columns, read as follows, then two more.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `kind`, `venue`, `source` | string | | `pool`; `balancer_v2` or `balancer_v3`; the pool address |
| `ref`, `ref_key` | string | | The reference token (the wrapped token for a candidate held through a wrapper) |
| `fee` | int32 | millionths | The pool's swap fee (v2 `getSwapFeePercentage`, v3 `getStaticSwapFeePercentage`: a pool with a dynamic-fee hook may charge another), 400 = 0.04% |
| `value` | float64 | reference per asset | Balancer's quote for `quote_amount` of the asset (v2 `BalancerQueries.querySwap`, v3 the Router's `querySwapSingleTokenExactIn`), after the pool's fee, times `ref_rate` for a wrapper; null when there is no quote |
| `raw` | string | integer | The quote's amount out, in `ref_token`'s smallest units |
| `depth_asset`, `depth_ref` | float64 | whole tokens | The pool's balances of the asset and of `ref_token` (times `ref_rate`) at B(T), read before any quote |
| `failed_reads` | string | | `balances`, `fee`, `wrapper`, `price`: reads without a value after the retries; `price:reverted`: the pool refused the quote with an error of its own (paused, not initialised, beyond its limits), its state rather than a failed read |
| `ref_token` | string | | The token the pool holds for the reference |
| `ref_rate` | float64 | reference per wrapper token | The wrapper's `convertToAssets` for one whole token; null when the pool holds the reference itself |

Manifest `params`: as R11's, with `failed_rows` counting rows with a failed read and `reverted_rows` rows
whose quote the pool refused.

### `raw/R11_uniswap_v4_prices/month=YYYY-MM/part-0.parquet` (0.3.3)

R11's Uniswap v4 table: one row per kept v4 candidate and boundary from its `deploy_block` · key
(`snapshot_utc`, `source`, `asset`, `ref_key`). R11's columns, read as follows.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `kind`, `venue`, `source` | string | | `pool`; `uniswap_v4`; the pool id |
| `fee` | int32 | millionths | The LP fee from StateView's `getSlot0`, 500 = 0.05% |
| `value` | float64 | reference per asset | The pool's marginal price, from its `sqrtPriceX96`; null when `getSlot0` gave none |
| `raw` | string | integer | `sqrtPriceX96` |
| `depth_asset`, `depth_ref` | float64 | whole tokens | What the pool's positions hold at that price: each range's liquidity from the `ModifyLiquidity` events up to B(T), turned into tokens with Uniswap's TickMath and SqrtPriceMath (rounded down); uncollected fees left out. Null when the positions do not add up |
| `failed_reads` | string | | `price` (`getSlot0`), `liquidity` (`getLiquidity`; the depths then stand unchecked), `positions` (the ranges around the current tick do not add up to the pool's in-range liquidity: events missing; no depths) |

Manifest `params`: as R11's (`failed_rows`); `sources_sha256` covers the pools' changes of liquidity up to
the month's last boundary.

### `raw/R11_chainlink_answers/feed=<key>/month=YYYY-MM/part-0.parquet`

One row per `AnswerUpdated` log of the feed's aggregators · key (`block_number`, `log_index`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `feed`, `aggregator` | string | | Config key and the aggregator that emitted the log |
| `block_number`, `hour_utc` | int64, timestamp[s, UTC] | | Block and the hour that contains it |
| `transaction_hash`, `log_index` | string, int32 | | Log identity |
| `round_id` | string | | Aggregator round |
| `answer` | string | integer | The answer as emitted (signed) |
| `answer_value` | float64 | quote per base | `answer` ÷ 10^`decimals` (dollars for the USD feeds) |
| `updated_at` | int64 | unix seconds | The round's timestamp |

## R12: USDC and USDT issuance (chunk 6, 0.6.0)

The issuance part of R12, for the net-issuance control in the stablecoin pools. The logs it is built from
are in `source/stablecoin_logs/month=YYYY-MM/` (the raw-log layout above): only the issuance events of
the two contracts in `config/sources.yaml`, selected by topic filter, from `extraction.history_start` on.

### `raw/R12_stablecoin_supply/month=YYYY-MM/part-0.parquet`

One row per event that changes a token's total supply · key (`block_number`, `log_index`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `token`, `contract` | string | | `USDC` or `USDT`, and its contract |
| `block_number`, `hour_utc` | int64, timestamp | | Block of the event and its hour (R01) |
| `transaction_hash`, `transaction_index`, `log_index` | string, int32, int32 | | |
| `event` | string | | USDC: `Mint`, `Burn`; USDT: `Issue`, `Redeem`, `DestroyedBlackFunds` |
| `kind` | string | | `mint` (Mint, Issue), `burn` (Burn, Redeem) or `destroyed` (DestroyedBlackFunds: a blacklisted holder's balance removed by Tether) |
| `amount` | string | token units (6 decimals) | Tokens created or removed |
| `account` | string | | USDC Mint: the address credited; USDC Burn: the burner, whose balance fell; DestroyedBlackFunds: the blacklisted holder. Null for Issue and Redeem, which credit and debit USDT's owner and name no account |
| `minter` | string | | USDC Mint: the minter that called it |
| `args_json` | string | | The event's decoded arguments, integers as strings |

Net issuance over a period is the sum of `amount` for `mint` less the sum for `burn` (and, if wanted, less
`destroyed`, which is a seizure rather than a redemption).

### `raw/R12_stablecoin_total_supply/month=YYYY-MM/part-0.parquet`

Each token's `totalSupply()` read at the month's first and last boundaries (four rows a month) · key
(`token`, `block_number`). Columns: `token`, `contract`, `snapshot_utc` (the boundary T), `block_number`
(B(T)), `total_supply` (string, token units; null if the read failed), `read_ok` (bool). `qa issuance`
checks that between the two reads the change equals the month's mints less its burns and destroyed funds.

## R12: transfers out of withdrawers' wallets (chunk 6, 0.6.9)

The rest of R12: for each withdrawal of the ledger (D1, channel `withdrawal`) from `state_start`, the withdrawn
token's transfers out of the owner's wallet within the hour after it (`owner`), and, when the funds were paid
to another address, that address's transfers of them later in the same transaction (`receiver`); and, for the
addresses the funds reached, their transfers of the token within a day (`forward`). How the windows are drawn,
cut and merged is set out at the head of `src/ch1runs/transfers.py`. Every table is filed by the month of
the transfers it holds: a window that runs into the next month has a part in each. Amounts are in the
token's smallest units. Transaction hashes of the transfers are not read (a transfer is known by its block
and log index).

### `source/bigquery_transfers/hop=1|2/month=YYYY-MM/part-0.parquet`

BigQuery's answer to one scan, as returned · key (`window_id`, `n`). Columns: `window_id` (the window's place
in the scan's list, rebuilt from D1 and R13, and for hop 2 from hop 1's answers), `n` (1, 2, … in the
chain's order; one more than the window's cap means it was cut short), `block_number`, `block_timestamp`,
`transaction_index`, `log_index`, `token`, `from_address`, `to_address`, `quantity` (text). Manifest `params`:
the month, the hop, the dataset, the column names used (`columns`), the SHA-256 of the SQL and of the windows
(`plan_sha256`), the number of windows, the job (or `recovered`), its estimate, its cost at list price and the
size of its parameters.

### `raw/R12_withdrawal_windows/month=YYYY-MM/part-0.parquet`

One row per withdrawal and month searched · key (`market`, `transaction_hash`, `log_index`, `part`) within the
month. A withdrawal in the last hour of a month has a row in each of the two months.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `block_number`, `transaction_hash`, `log_index`, `part` | string, int64, string, int32, int16 | | The D1 row of the withdrawal (`log_index`: the token event it is anchored to) |
| `owner`, `receiver`, `routed_via` | string | | The wallet whose balance fell, the address paid the underlying (Withdraw's `to`), and the contract it was routed through (D1) |
| `token` | string | | The withdrawn asset (the reserve's underlying; Compound v3: the base token) |
| `withdrawal_time`, `time_exact` | timestamp[s, UTC], bool | | The block's time (R13); `time_exact` false where R13 lacks the transaction, timed from the end of its hour |
| `window_end` | timestamp[s, UTC] | | An hour after `withdrawal_time` (included) |
| `searched_from`, `searched_to` | timestamp[s, UTC] | | The part of the window searched in this month's scan |
| `owner_transfers`, `owner_capped` | int32, bool | | Transfers of the token out of the owner in this part; capped: the window was cut short in it, so later ones may be missing |
| `receiver_transfers`, `receiver_capped` | int32, bool | | When the receiver is not the owner (in the withdrawal's own month): the receiver's transfers of the token later in the same transaction; null otherwise |
| `beyond_extraction` | bool | | The window runs past the extraction's end, which it is searched up to |

### `raw/R12_withdrawal_transfers/month=YYYY-MM/part-0.parquet`

One row per withdrawal and transfer in its window · key (`market`, `withdrawal_transaction_hash`,
`withdrawal_log_index`, `withdrawal_part`, `kind`, `block_number`, `log_index`). A transfer within the hour of
two withdrawals of the same owner and token appears once for each.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `withdrawal_block`, `withdrawal_transaction_hash`, `withdrawal_log_index`, `withdrawal_part` | | | The withdrawal (as in the windows table) |
| `owner`, `token` | string | | |
| `kind` | string | | `owner` (out of the owner's wallet within the hour) or `receiver` (out of the address paid, in the same transaction) |
| `block_number`, `block_timestamp`, `transaction_index`, `log_index` | int64, timestamp[s, UTC], int32, int32 | | The transfer |
| `from_address`, `to_address` | string | | Sender (the owner, or the receiver) and recipient |
| `amount` | decimal(38, 0) | token units | Null if it would not fit (none of the lent assets comes near) |
| `seconds_after` | int32 | s | After the withdrawal's block; null where `time_exact` is false |

### `raw/R12_forward_windows/month=YYYY-MM/part-0.parquet`

One row per receipt searched for forwards, and one per hub not searched · key (`candidate`, `token`,
`receipt_block`, `receipt_log_index`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `candidate`, `token` | string | | The address the withdrawn funds reached, and the token |
| `receipt_block`, `receipt_log_index`, `receipt_time` | int64, int32, timestamp[s, UTC] | | The transfer that brought them (for `direct`, the withdrawal's own row) |
| `receipt_kind`, `receipt_from` | string | | `owner`, `receiver` (from those windows) or `direct` (the withdrawal paid it), and the sender |
| `owners` | list<string> | | Whose withdrawn funds these were |
| `carried` | bool | | The receipt was in the previous month; this is its window's part in this month |
| `searched`, `reason` | bool, string | | `searched`, or `hub: funds of N owners, M receipts` (more than five owners in the month: not searched) |
| `window_end` | timestamp[s, UTC] | | A day after the receipt (included) |
| `forwards`, `capped` | int32, bool | | Transfers on found in this part (at most 10), and whether the window was cut short; null for hubs |
| `beyond_extraction` | bool | | The window runs past the extraction's end |

An address is searched after its first two receipts in a month only; the study's lending contracts and the
zero address never.

### `raw/R12_forward_transfers/month=YYYY-MM/part-0.parquet`

One row per forward found · key (`candidate`, `token`, `receipt_block`, `receipt_log_index`, `block_number`,
`log_index`). Columns: `candidate`, `token`, `receipt_block`, `receipt_log_index` (the window), the transfer's
`block_number`, `block_timestamp`, `transaction_index`, `log_index`, `to_address`, `amount` (decimal(38, 0))
and `seconds_after` (after the receipt).

The four tables' manifests share `params`: the month, `rules`, the SHA-256 of the answers they are built from
(`answers_sha256`: this month's two and the previous month's first) and of the D1 and R13 files of this month
and the previous (`inputs_sha256`), and counts: withdrawals (and those from the previous month), windows of
each kind, withdrawals with a transfer, windows cut short, withdrawals not timed by R13, transfers, forward
windows (and those carried), hubs, forwards.

## R13: transaction metadata (chunk 6, 0.4.0)

### `source/bigquery_tx_meta/month=YYYY-MM/part-0.parquet`

BigQuery's answer to the month's R13 query, as returned (the SQL is `SQL` in `src/ch1runs/tx_meta.py`) · one
row per transaction · key `transaction_hash`. Columns as the query names them: `block_number`,
`transaction_hash`, `transaction_index`, `from_address`, `to_address`, `selector`, `block_timestamp`
(timestamp[us, UTC]); `value`, `gas`, `max_fee_per_gas`, `max_priority_fee_per_gas`, `transaction_type`,
`status`, `gas_used`, `effective_gas_price`, `base_fee_per_gas` as text (whole numbers, so that no type
rounds them); `in_transactions` and `in_receipts` (bool: BigQuery had the transaction's row, its receipt);
`lending_logs` (list of `log_index`, `address`: every log of a lending contract in it, the shared Compound
v3 configurator's about any market included); `copies` (int64: rows the joins gave the transaction before
one was kept; more than one means the dataset holds it twice, and R13 reads it from the endpoint).

`job.json` sits beside a month's answer only while a job that ran has not had its rows stored (the download
failed, or the run was stopped): the next `tx-meta` fetches that job's rows instead of querying again.

Manifest `params`: `month`, `dataset`, `sql_sha256`, `first_block`, `last_block`, `log_addresses_sha256`,
`call_addresses_sha256`, `n_log_addresses`, `estimate_bytes` (the dry run), `job` (`job_id`, `location`,
`bytes_processed`, `bytes_billed`, `cache_hit`, `started_utc`, `ended_utc`, `slot_ms`),
`usd_at_list_price`, and `recovered` (true when the rows were fetched from a job that had run before).

### `raw/R13_tx_meta/month=YYYY-MM/part-0.parquet`

One row per transaction in which a lending contract of the study emitted a log, or that was sent to one ·
key `transaction_hash` · sorted by block and transaction index.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `block_number`, `block_timestamp` | int64, timestamp[s, UTC] | | The block and its time |
| `transaction_index` | int32 | | Position in the block |
| `transaction_hash` | string | | |
| `from_address` | string | | The sender: the account that signed it (for an ERC-4337 account, the bundler; for a relayed call, the relayer) |
| `to_address` | string | | The account called; null for a contract creation |
| `selector` | string | | First four bytes of the input: the function called on `to_address`; null if the input is shorter |
| `value_wei` | decimal(38, 0) | wei | Ether sent with it |
| `gas_limit`, `gas_used` | int64 | gas | |
| `max_fee_per_gas`, `max_priority_fee_per_gas` | decimal(38, 0) | wei per gas | Fee caps (transaction type 2 on); null for types 0 and 1 |
| `effective_gas_price` | decimal(38, 0) | wei per gas | Price paid per unit of gas (the design's gas price): the base fee plus the tip |
| `base_fee_per_gas` | decimal(38, 0) | wei per gas | The block's base fee; the tip is `effective_gas_price` − `base_fee_per_gas` |
| `status` | int8 | | 1 succeeded, 0 failed (reverted; it then emitted no logs) |
| `transaction_type` | int8 | | 0 legacy, 1 access list, 2 EIP-1559, 3 blob, 4 set code (EIP-7702) |
| `lending_logs` | list of struct (`log_index` int32, `address` string) | | The lending contracts' logs in it, from BigQuery, the stored logs and the receipts read from the endpoint together; the configurator's events about Compound v3 markets outside the study left out. A log missing from the stored logs fails `qa tx`; one missing from BigQuery counts against its 0.1% a day. Empty for a call that emitted none |
| `markets` | list of string | | Market keys of those logs and of `to_address` |
| `source` | string | | `bigquery`; `rpc` for a transaction read from the endpoint because BigQuery lacked it, its receipt, its block or a field R13 needs, or held it twice (`copies` above 1) |

Join to R02, R03, R04 and R06 on `transaction_hash` (and to a log on `block_number` and `log_index`).

Manifest `params`: `month`, `first_block`, `last_block`, `query_sha256` (the stored answer's SHA-256),
`stored_logs_sha256`, `rules`, `sample`; and what the build found: `transactions`, `from_bigquery`,
`from_endpoint`, `failed`, `without_lending_logs`, `other_markets_configurator` (transactions dropped),
`configurator_receipts_read` (transactions whose configurator logs were classified by their receipt's
topics), `logs_stored`, `logs_bigquery`, `missing_in_bigquery` and `missing_in_stored_logs` (each a `count`
and the `first` 20: block, log index, transaction, address), `days`, `days_beyond_tolerance` (more than 0.1%
apart), `day_differences`, `sample_pool` and `sampled` (the transactions compared field by field with the
endpoint) and `rpc_host`.

## R14: withdrawals that failed (chunk 11, 0.23.0)

Built by `ch1runs failed-withdrawals` (after D6_state and D6_pools; BigQuery's `traces`, `transactions` and
`receipts`, no endpoint) for the months of the extraction window in which some lending or low-utilisation pool
passed 95% utilisation in an hour, the design's rule. A call is kept when it was made, at any depth, to the Pool of
an Aave-family market with `withdraw(address,uint256,address)` or to a Compound v3 market with `withdraw`,
`withdrawTo` or `withdrawFrom`, and failed, or its transaction did.

### `source/bigquery_failed/month=YYYY-MM/part-0.parquet`

BigQuery's answer to the month's query, as returned (the SQL is `SQL` in `src/ch1runs/failed.py`, with the names it
reads in `traces` taken from the table's metadata) · one row per call · columns `block_number`, `block_timestamp`,
`transaction_hash`, `transaction_index`, `trace_address` (the call's place in its transaction, as JSON), `caller`,
`target`, `input`, `error`, `output` (with `--revert-data`; else empty), `sender`, `tx_target`, `status`.

`job.json` sits beside a month's answer only while a job that ran has not had its rows stored: the next run fetches
that job's rows instead of querying again.

Manifest `params`: `query_key` (`month`, `dataset`, `revert_data`, `sql_sha256`, `start`, `stop`, `targets`,
`selectors`), `job`, `estimate_bytes`, `usd_at_list_price` and `recovered`.

### `raw/R14_failed_withdrawals/month=YYYY-MM/part-0.parquet`

One row per failed call · key `transaction_hash`, `trace_address` · sorted by block, transaction and place.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market` | string | | The market of the pool called |
| `block_number`, `block_timestamp` | int64, timestamp[s, UTC] | | |
| `transaction_hash`, `transaction_index` | string, int32 | | |
| `trace_address`, `depth` | string, int16 | | The call's place in its transaction (a JSON list; `[]` for the transaction's own call) and its depth (-1 when unreadable) |
| `direct` | bool | | The call is the transaction's own, sent straight to the pool (R13 has it too) |
| `sender`, `tx_target` | string | | The transaction's sender, and the account it called (a router, a gateway, a bulker, a wallet contract, or the pool) |
| `caller`, `target` | string | | Who called the pool, and the pool |
| `function` | string | | `withdraw`, `withdrawTo`, `withdrawFrom`; `unknown` for a withdrawal's selector sent to the other protocol's pool |
| `asset`, `amount` | string, string | token units | The asset and the amount asked for (a uint256, as text) |
| `withdraw_all` | bool | | The amount is the largest uint256, Aave's "all of it" |
| `owner`, `receiver` | string | | Whose balance the call draws on (the caller; for `withdrawFrom`, its source) and who would be paid |
| `base_asset` | bool | | The asset is the market's base token (on Compound v3; else the call withdraws collateral); always true on Aave |
| `call_failed`, `tx_failed` | bool | | The call failed (the trace's error); its transaction failed (receipt status 0), which undoes a call that went through |
| `error` | string | | BigQuery's error text for the call |
| `revert_data`, `reason` | string, string | | With `--revert-data`, for a call that failed: its revert data, and their reason: `Error(string)`'s text (the Aave-family Pool's codes, on Aave's markets until July 2025 and on SparkLend still: "26" INVALID_AMOUNT, "32" NOT_ENOUGH_AVAILABLE_USER_BALANCE, "35" HEALTH_FACTOR_LOWER_THAN_LIQUIDATION_THRESHOLD, "57" LTV_VALIDATION_FAILED), `Panic(uint256)`'s code ("Panic(0x11)": a checked subtraction below zero), a known custom error's signature (`ERRORS` in failed.py), else the selector; null for a call that went through in a transaction that failed (rules 2, 0.23.2) |
| `malformed` | bool | | The input or the place could not be read in full |

Manifest `params`: `month`, `rules`, `answer_sha256`, `revert_data`, and what the build found: `calls`, `direct`,
`through_contracts`, `call_failed`, `only_the_transaction_failed`, `malformed`, `failed_with_revert_data` (from
rules 2), `by_market`.

## R15: wallet labels (chunk 6, 0.6.2)

Built by `ch1runs labels` for every wallet that held a position in the studied markets: each owner in the
ledger (D1) and each account whose Compound v3 position an R06 event moves (Supply's `dst`, Withdraw's `src`, both
ends of Transfer and TransferCollateral, SupplyCollateral's `dst`, WithdrawCollateral's `src`, the absorbed
borrower). Code is read with a deployless eth_call, which returns each address's EXTCODEHASH and the first 32 bytes
of its code (docs/pipeline.md). A code hash is `0x00…00` for an address with no account, and the hash of empty code
(`0xc5d2…a470`) for an account without code; both mean no code.

### `raw/R15_universe/part-0.parquet`

One row per wallet · key `address`. Columns: `address`, `first_block` and `last_block` (its first and last event
in D1 or R06), `events` (int64: rows in D1 and R06), `markets` (list), `treasury_of` (list of the markets whose
treasury mints it received, D1's channel `treasury_mint`).

### `raw/R15_code_probes/month=YYYY-MM/part-0.parquet`

The code at the month's start T, at B(T), for every wallet whose span covers it (from the month of its first event
to the month after its last) · key (`address`). Columns: `address`, `block_number`, `code_hash`, `first_word` (both
null if the read failed). Manifest `params`: `block`, `boundary_utc`, `addresses`, `addresses_sha256`, `failed`,
`mode` (`create` or `override`), `rpc_host`.

### `raw/R15_code_changes/month=YYYY-MM/part-0.parquet`

Each change of code found between the month's start and the next month's · key (`address`, `first_new_block`).
No code is one value: EXTCODEHASH 0 (no account) and keccak256("") (an account without code) are not a change.
A change undone within the same month (a delegation set and revoked, say) is not seen, since the month starts
agree.

| Column | Type | Description |
| --- | --- | --- |
| `address` | string | |
| `last_old_block`, `first_new_block` | int64 | The last block read with the old code and the first read with the new one: the change lies in between (post-state of each block) |
| `old_hash`, `old_word`, `new_hash`, `new_word` | string | The code before and after |
| `precision` | string | `day`: located by the day starts of the month; `event`: further, between two of the wallet's events that day |
| `events_that_day` | int32 | The wallet's events between the two day starts |

Manifest `params`: `changed` (wallets whose code differed at the two month starts), `changes`, `failed`,
`probe_calls` (the run's count so far), `no_code` (the rule above, from 0.6.6); `rebuilt_from_rows` for a month
built before 0.6.6 and rebuilt from its own rows (the number it had).

### `raw/R15_interface_probes/part-0.parquet`

What each stretch of contract code answered, asked once at the last block it was read with that code (Multicall3) ·
key (`address`, `code_hash`). Columns: `address`, `code_hash`, `block_number`, `safe_version` (VERSION(), when it
is a Safe version), `safe_threshold` (getThreshold()), `master_copy` (masterCopy()), `entry_point`
(entryPoint()), `vault_asset` (asset(), when totalAssets() also answers), `is_dsproxy` (DSProxyFactory.isProxy),
`dsa_id` (InstaList.accountID; null when 0), `answers_json` (each call's success and return data).

### `raw/R15_probe_check/part-0.parquet`

Probes compared with eth_getCode: the 20 month-start probes with code and the 20 without whose SHA-256 of
address and block is smallest, and up to two changes a month (their first block with the new code). Columns:
`address`, `block_number`, `code_hash`, `first_word`, `get_code_hash`, `get_code_word` (from eth_getCode's code),
`agrees` (bool).

### `raw/R15_wallet_labels/part-0.parquet`

One row per wallet and stretch of time with one label · key (`address`, `interval`). A wallet's events lie
between its first row's `observed_from_block` and its last row's `valid_to_block`; the label at block b is the
row with `valid_from_block` ≤ b ≤ `valid_to_block` (`valid_from_block` null for the first row).

| Column | Type | Description |
| --- | --- | --- |
| `address`, `interval` | string, int32 | `interval` counts the wallet's stretches from 0 |
| `valid_from_block` | int64 | The first block the label can hold from: one after the last block read with the code before (null for the first stretch, held since before the first read) |
| `observed_from_block` | int64 | The first block read with this code |
| `valid_to_block`, `still_valid` | int64, bool | The last block of the stretch; for the last one, the last block read, with `still_valid` true |
| `valid_from_utc`, `valid_to_utc` | timestamp | The hours (R01) of those blocks |
| `from_precision` | string | `first_read`, `day` or `event` (R15_code_changes) |
| `is_contract` | bool | Code that is not an EIP-7702 designator |
| `type` | string | `plain` (no code), `eip7702_delegated`, `safe`, `erc4337_account`, `proxy_wallet` (DSProxy, Instadapp DSA), `vault` (ERC-4626), `treasury` (a market's treasury), `d3m`, `liquidity_layer`, `contract` (code of no kind named here), or a hand-checked type such as `exchange` |
| `detail` | string | For example `Safe 1.3.0 (singleton 0x…)`, `ERC-4337 account (EntryPoint v0.7)`, `DSProxy`, `ERC-4626 vault of 0x…`, `delegates to 0x…`, `minimal proxy of 0x…` |
| `code_hash`, `delegate`, `implementation` | string | The code hash; an EIP-7702 delegate; the implementation of an EIP-1167 minimal proxy |
| `source`, `confidence` | string | What named it, and `documented` (the chain, a protocol's registry or configuration), `inferred` (interfaces alone: ERC-4626 vaults, Safes on other singletons) or `manual` (config/labels.yaml) |

Precedence: a label in `config/labels.yaml`, then D3M and Liquidity Layer (config/markets.yaml), then treasury,
then the code's own: designator, Safe, DSProxy, Instadapp DSA, ERC-4337 account, vault, other contract. A
treasury or configured account keeps its code's description in `detail`.

## R18: governance actions and incidents (chunk 6, 0.6.1)

Built by `ch1runs governance` from the governance contracts in `config/governance.yaml`, whose logs are read
with topic filters over the whole hour index, and from the configuration changes already in R04 and R06.

### `source/governance_logs/contract=<key>/part-0.parquet`

The logs of one governance contract, as returned (the raw-log layout above). Keys: `aave_v2_governance`,
`aave_v3_governance`, `aave_v3_payloads_controller`, `compound_governor_bravo`, `compound_governor`,
`sky_pause`, `spark_starguard`. The manifest records `from_block`, `to_block`, `address`, `topics`,
`requests` and `rpc_host`.

### `source/governance_titles.parquet`

The titles that the events do not carry, each fetched once · key `key`. Columns: `key`
(`ipfs:<digest>` for an Aave proposal, whose text is on IPFS; `description:<address>` for a Sky spell or a
Spark payload, from its `description()`), `title` (at most 300 characters, white space collapsed), `status`
(`ok`, `no title`, `no description`, or `failed: <what each gateway answered>`), `fetched_utc`. An Aave title
is kept only from bytes whose SHA-256 is the proposal's `ipfs_hash`: the raw IPFS block, or the file whose
one-block encoding (as `ipfs add` makes it) has that digest; the manifest's `gateways` lists the gateways
used. `--retry-titles` fetches the failed ones again; `--no-titles` skips the step.

### `source/governance_batches.parquet`

The calls inside each configuration change's transaction that was sent to a batching contract
(`config/governance.yaml`, `batchers`), read once from the transaction's input · key `transaction_hash`.
Columns: `transaction_hash`, `batcher`, `status` (`ok`, `not found`, or `not a multiSend`), `calls_json` (the
calls in order: `operation`, 0 a call and 1 a delegatecall; `to`; `value`; `selector`).

### `raw/R18_governance_events/part-0.parquet`

One row per governance event · key (`block_number`, `log_index`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `protocol` | string | | `aave`, `compound`, `sky` or `spark` |
| `contract_key`, `contract` | string | | The contract's key in `config/governance.yaml` and its address |
| `block_number`, `block_time_utc` | int64, timestamp | | The block and its time (from the endpoint) |
| `transaction_hash`, `transaction_index`, `log_index` | string, int32, int32 | | |
| `event` | string | | As the interface names it: for example `ProposalCreated`, `ProposalQueued`, `ProposalExecuted`, `PayloadSent`, `PayloadExecuted`; for the Sky pause, the function its LogNote records (`plot`, `exec`, `drop`); for StarGuard `Plot`, `Exec`, `Drop` |
| `item_kind`, `item_id` | string | | What the event is about: `proposal` (its id), `payload` (Aave's payload id on Ethereum), `spell` (the spell's address) or `star_payload` (the Spark payload's address) |
| `creator` | string | | Who created the proposal or payload |
| `ipfs_hash` | string | | Aave's proposal text: a SHA-256 digest, whose IPFS address is CIDv0 (base58 of 0x1220 and the digest) |
| `eta_utc` | timestamp | | The earliest execution time: Aave v2's and Compound's when queued, a spell's when scheduled (`plot`) |
| `deadline_utc` | timestamp | | StarGuard: the latest time a plotted payload may run |
| `chain_id`, `payload_id`, `payloads_controller` | int64, string, string | | Aave v3 `PayloadSent`: where the proposal sent each payload |
| `spell_action` | string | | Sky: the address the spell runs (its `action`) |
| `title` | string | | Compound: the first line of the proposal's description |
| `args_json` | string | | The event's decoded arguments, integers as strings |

### `raw/R18_proposals/part-0.parquet`

One row per proposal, payload or spell · key (`governor`, `kind`, `id`) · sorted by creation time.

| Column | Type | Description |
| --- | --- | --- |
| `protocol`, `governor`, `kind`, `id` | string | As `protocol`, `contract_key`, `item_kind` and `item_id` above |
| `title` | string | Aave: from IPFS (an Ethereum payload takes its proposal's); Compound: from the description; Sky and Spark: from `description()` |
| `creator` | string | |
| `created_utc`, `queued_utc`, `eta_utc`, `deadline_utc`, `executed_utc`, `cancelled_utc`, `failed_utc` | timestamp | The block time of each step. For a spell, `queued_utc` is its `plot` and `eta_utc` the earliest time it could be cast |
| `created_tx`, `executed_tx`, `executed_block` | string, string, int64 | |
| `linked` | list of string | An Aave proposal's payloads (`payload <chain>:<controller>:<id>`: a v3 proposal's from PayloadSent, a v2 proposal's from the `forwardPayloadForExecution` calls it was created with, under Governance v2.5, November 2023 to January 2024); an Ethereum payload's proposals (`proposal <id>` for v3, `v2 proposal <id>` for v2): those that sent it, or, if none names it, the one proposal executed in the transaction that queued it |
| `markets_changed`, `reserves_changed`, `config_changes` | list of string, list of string, int32 | What changed in the transaction that executed it (from `R18_config_actions`); reserves as `<market>:<asset>` |
| `ipfs_hash`, `spell_action` | string | |

### `raw/R18_config_actions/part-0.parquet`

One row per transaction that changed a lending market's configuration · key `transaction_hash`. The
changes are R04's rows (Aave Core, Aave Prime, SparkLend), `R06_comet_config_logs` and Compound v3's
`PauseAction` events (R06).

| Column | Type | Description |
| --- | --- | --- |
| `block_number`, `block_time_utc`, `hour_utc` | int64, timestamp, timestamp | |
| `transaction_hash` | string | |
| `markets`, `reserves` | list of string | Markets and `<market>:<asset>` reserves whose configuration changed |
| `events`, `parameters`, `changes` | list of string, list of string, int32 | The events, R04's and R06's parameter names, and the number of rows |
| `rate_change` | bool | A change of interest-rate parameters: a rate-strategy event (`RateDataUpdate`, `ReserveInterestRateStrategyChanged`, `ReserveInterestRateDataChanged`) or a parameter whose name contains `interest_rate` or ends in `_kink` |
| `tx_from`, `tx_to`, `selector` | string | From R13 |
| `caller_type` | string | `vote`, `steward`, `risk_oracle`, `guardian`, `automation`, `deployer` or `unknown` (the rules are in docs/pipeline.md) |
| `actor` | string | The actor's label in `config/governance.yaml`; for a vote, the decision (`<contract> <kind> <id>`); for a deployer found by the launch rule, the sender |
| `governance_contract`, `governance_kind`, `governance_id` | string | The decision executed in the transaction, if any |
| `evidence` | string | Why the caller type was given |
| `inner_targets` | list of string | For a transaction sent to a batching contract (Safe's MultiSend), the targets of the calls it made |

### `raw/R18_incidents/part-0.parquet`

One row per incident in `config/incidents.yaml` · key `key` · sorted by start. Columns: `key`, `title`,
`start_utc`, `first_tx`, `first_tx_block` and `first_tx_time_utc` (read from the endpoint; null when the
incident has no Ethereum transaction or the endpoint does not know it), `markets`, `assets`, `episode`,
`sources` (list of `publisher`, `title`, `date`, `url`; `date` is null when the page shows none), `note`.

## R19: Morpho Blue borrows (chunk 6, 0.6.0)

For the pure-supplier check: a wallet with Morpho Blue debt is not a pure supplier in the design's check
(A4). The logs are in `source/morpho_logs/month=YYYY-MM/` (the raw-log layout above): Morpho Blue's
CreateMarket, Borrow, Repay and Liquidate events, selected by topic filter, from its deployment block on
(found by searching `eth_getCode` unless set in `config/sources.yaml`; the manifests record it as
`start_block`). A borrower's debt in a market is its borrow shares, and these events are all that moves
them, so the sum of `borrow_shares_change` up to a block is the borrower's position then, exactly.

### `raw/R19_morpho_borrows/month=YYYY-MM/part-0.parquet`

One row per Borrow, Repay or Liquidate · key (`block_number`, `log_index`).

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `block_number`, `hour_utc` | int64, timestamp | | Block of the event and its hour (R01) |
| `transaction_hash`, `transaction_index`, `log_index` | string, int32, int32 | | |
| `event` | string | | `Borrow`, `Repay` or `Liquidate` |
| `market_id` | string | | The market's id (bytes32): see `R19_morpho_markets` |
| `borrower` | string | | Whose debt moved: `onBehalf` for Borrow and Repay, `borrower` for Liquidate |
| `caller` | string | | The account that called Morpho Blue (a bundler, a vault or the borrower) |
| `receiver` | string | | Borrow: who received the loan tokens |
| `assets` | string | loan-token units | Borrow, Repay: the assets lent or repaid; Liquidate: the debt repaid |
| `shares` | string | borrow shares | Borrow, Repay: the shares minted or burnt; Liquidate: the repaid shares |
| `seized_assets` | string | collateral-token units | Liquidate: collateral seized |
| `bad_debt_assets`, `bad_debt_shares` | string | loan-token units, shares | Liquidate: debt written off when the borrower's collateral ran out |
| `borrow_shares_change` | string | borrow shares | Signed change in the borrower's borrow shares: `shares` for Borrow, −`shares` for Repay, −(repaid shares + bad-debt shares) for Liquidate |
| `args_json` | string | | The event's decoded arguments, integers as strings |

### `raw/R19_morpho_markets/month=YYYY-MM/part-0.parquet`

One row per market created in the month (CreateMarket) · key `market_id`. Columns: `market_id`,
`loan_token`, `collateral_token`, `oracle`, `irm` (the interest-rate model), `lltv` (string; the liquidation
LTV, 10^18 = 100%), `block_number`, `hour_utc`, `transaction_hash`, `log_index`.

### `raw/R19_morpho_reads/month=YYYY-MM/part-0.parquet`

What Morpho Blue reports at the month's last boundary T (at B(T)), for `qa morpho` · key (`kind`,
`market_id`, `borrower`). `kind` is `market` (one row for every market created by then, from
`market(id)`) or `position` (up to 25 (market, borrower) pairs active in the month, the same whoever
runs it: those whose SHA-256 of month, market and borrower is smallest; from `position(id, borrower)`).
Columns: `snapshot_utc`, `block_number`, `kind`, `market_id`, `borrower` (position rows); market rows:
`total_supply_assets`, `total_supply_shares`, `total_borrow_assets`, `total_borrow_shares`, `last_update`
(int64, seconds), `fee`; position rows: `supply_shares`, `borrow_shares`, `collateral`; `read_ok` (bool). The
amounts are strings; the assets are as of the market's last accrual (`last_update`).

## R20: the allocators' flows and idle cash (chunk 12, 0.31.0)

For the paper's cash-hoarding analysis (decided on 27 October 2026, docs/decisions.md): ERC-4626 vaults that hold a
position in a study pool, their own depositors' flows and their idle cash. Built by `ch1runs vault-flows`
(`allocators.py`) from R15, D1 and the endpoint; checked by `ch1runs qa allocators`.

### `raw/R20_vaults.parquet`

One row per vault · key `address`. R15's wallets of type `vault` (asset() and totalAssets() answer), with their
asset from R15's probe, that have a balance change in a study pool in D1. Columns: `address`, `asset`,
`asset_decimals` (decimals(), read once at the hour index's last block), `detail` (R15's), `first_event_block`,
`first_event_utc`, `last_event_block`, `last_event_utc`, `events` (D1 rows), `pools` (the study pools touched) and
`reads_from_utc` (the first day of its cash reads: 31 days before its first event, or the start of the hourly
state).

### `source/vault_logs/month=YYYY-MM/part-0.parquet`

Their ERC-4626 Deposit and Withdraw logs, as returned (the raw-log layout; filtered on the two topics).

### `raw/R20_vault_flows/month=YYYY-MM/part-0.parquet`

One row per event · key (`transaction_hash`, `log_index`). Columns: `vault`, `block_number`, `hour_utc`,
`transaction_hash`, `log_index`, `event` (Deposit, Withdraw), `kind` (`deposit`, `redemption`), `assets` and
`shares` (exact integers as text, in the asset's and the vault's units), `sender`, `owner`, `receiver` (the last for
a redemption).

### `raw/R20_vault_cash/month=YYYY-MM/part-0.parquet`

One row per vault and day · key (`vault`, `day_utc`). The vault's idle cash, its balance of its own asset (`cash`),
and its `total_assets`, at the end of the day: at the last block before 00:00 UTC of the next day (`snapshot_utc`,
`block_number`); `cash_ok` and `total_ok` say whether each read succeeded. From its `reads_from_utc` to the end of
the data.

Which vaults are wrappers whose only asset is one aToken, left out of the analysis by the decision, is the
analysis's to say from these tables, not the build's.

## D1: ledger of balance changes (chunk 7, 0.5.0)

### `derived/D1_ledger/market=<market>/month=YYYY-MM/part-0.parquet`

One row per change in one wallet's balance from one token event, after the design's attribution rules · key
`transaction_hash`, `log_index`, `part` · sorted by block and log index. For Aave Core, Aave Prime and
SparkLend: every aToken, variable debt token and stable debt token from its reserve's listing; for the five
Compound v3 markets: base-asset supply (a Compound v3 borrower's debt shows in no event of its own; it is
rebuilt beside D1, in D1_comet_debt, chunk 8). How each change is measured is set out at the head of `src/ch1runs/ledger.py` and
`src/ch1runs/ledger_comet.py`.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market` | string | | Market key |
| `block_number`, `hour_utc` | int64, timestamp[s, UTC] | | Block of the token event the row is anchored to, and the hour that contains it |
| `transaction_hash`, `transaction_index` | string, int32 | | The transaction |
| `log_index` | int32 | | The token event the row is anchored to: for aTokens followed through an intermediary, the event at which they left the owner (or, for a deposit passed on, the transfer that brought them to the final holder) |
| `part` | int16 | | 0, 1, … for several rows anchored to the same event (a transfer's two ends, a routed burn split between owners) |
| `reserve` | string | | The reserve's underlying asset; Compound v3: the base token |
| `token_type` | string | | `atoken`, `vdebt` (variable debt), `sdebt` (stable debt); `base` for Compound v3 supply |
| `owner` | string | | The wallet whose balance changed |
| `channel` | string | | What changed it (table below) |
| `scaled_change` | decimal(38, 0) | scaled units | Signed change in the owner's scaled balance: the quantity that sums to the token's scaled total supply (R05). Tokens = scaled × `index` ÷ 10^27. Stable debt: the change in the stored principal, in token units. Compound v3: the change in the supply principal (tokens = principal × `index` ÷ 10^15) |
| `index` | decimal(38, 0) | ray; 10^15 for Compound v3 | The event's index: the liquidity index for aTokens, the variable borrow index for variable debt; null for stable debt. Compound v3: the base supply index |
| `index_exact` | bool | | Aave: always true (the event carries its index). Compound v3: true where the hour's accrual was replayed to R07's next index, and at an hour's first and last accrual (R07's index, to 10^-8; the first only if no upgrade of the market came before it, unless the replay ended on R07's index); false where the index was estimated |
| `balance_after_tx` | decimal(38, 0) | scaled units | The owner's scaled balance after the whole transaction (Compound v3: the supply principal, zero when the account is a borrower) |
| `counterparty` | string | | deposit: the address that supplied the underlying (Supply's `user`); withdrawal: the receiver of the underlying (Withdraw's `to`); transfer: the other end; liquidation: the liquidator on the borrower's rows, the borrower on the liquidator's (Compound v3: the absorber); liquidation_fee: the receiver (the treasury) on the borrower's row; borrow: the address that received the asset (Borrow's `user`); repay: the payer (Repay's `repayer`). Null where none applies |
| `routed_via` | string | | The first address the aTokens passed through on their way, or the contract that burnt them, when that is not the owner; null otherwise |
| `event` | string | | The token event: `Mint`, `Burn` or `BalanceTransfer` (Aave), `Transfer` (Compound v3); `AbsorbDebt` for the supply an absorption left a borrower when Comet's first implementation (USDC, August and September 2022) emitted no Transfer for it, taken from R07's totals (0.5.1) |
| `tx_from`, `tx_to` | string | | The transaction's sender and the account it called, from R13 |

| `channel` | Tokens | Meaning |
| --- | --- | --- |
| `deposit` | atoken, base | Supply (Compound v3: a Supply of base, or a repayment beyond the debt) |
| `withdrawal` | atoken, base | Withdraw |
| `transfer` | atoken, base | A transfer between wallets outside a liquidation, reported end to end |
| `liquidation` | atoken, vdebt, sdebt, base | The borrower's collateral burnt, or moved to a liquidator who takes aTokens; the debt repaid in a LiquidationCall; Compound v3: the supply an AbsorbDebt left the borrower |
| `liquidation_fee` | atoken | The liquidation's protocol fee, moved from the borrower to the treasury |
| `repay_with_atokens` | atoken | aTokens burnt to repay debt (Repay with `use_a_tokens`) |
| `treasury_mint` | atoken | MintedToTreasury: the reserve factor's share of interest |
| `unbacked_mint` | atoken | MintUnbacked (a portal's bridge) |
| `deficit_cover` | atoken | aTokens burnt by the Umbrella to cover a deficit (DeficitCovered, v3.3 on) |
| `borrow`, `repay` | vdebt, sdebt | Borrow, Repay |
| `deficit` | vdebt, sdebt | Debt written off as bad debt in a liquidation (DeficitCreated, v3.3 on) |
| `rate_swap`, `rebalance` | vdebt, sdebt | SwapBorrowRateMode, RebalanceStableBorrowRate |
| `discount` | vdebt | GHO (Aave Core): accrued interest written off by the discount on stkAAVE holders' debt |
| `rounding` | base | Compound v3: a principal left below zero by no more than the account's `uncertainty` (D1_state: the index's possible error at its events, and Comet's rounding), set back to zero |
| `unmatched` | atoken, vdebt | A Mint or Burn that no pool event explains; `qa ledger` fails if there is any |

Attribution within a transaction. aTokens that pass through an address are followed from the wallet whose
balance fell to where they end, first in first out. A contract that receives aTokens and withdraws them in
the same transaction (a gateway, a router, a vault) passes the withdrawal back to the wallet they came from,
with `routed_via` naming the contract; aTokens deposited for one address and passed on in the same
transaction are the deposit of the wallet that ends with them (`routed_via`: the address they were minted
to); transfers through intermediaries are transfers between the two ends. A liquidation is never netted: the
borrower's collateral leaves the borrower, and what the liquidator receives is the liquidator's. Compound v3
has no such routing (a Comet transfer moves principal between the two accounts named).

Manifest `params`: `market`, `month`, `chain` (SHA-256 over the previous month's chain, the inputs' SHA-256s
and the rounding of every implementation era in force in the month: a change anywhere upstream rebuilds the
month and every later one), `rules`, `first_block`, `last_block`, `transactions`, `rows`, `channels` (rows by
token type and channel), `stats` (counts of each problem, and of routed rows by channel), `problems` (the
first 20 of each kind: `balance_increase_mismatch`, `unmatched`, `negative_balance`, `no_scaled_balance_fits`,
`transfer_fits_neither_rounding`, `amount_outside_rounding`; Compound v3: `no_index`, `negative_balance`,
`absorb_supply_unknown`), `routers` (the 25 addresses the most routed rows passed through) and `evidence`
(Aave: the rounding tests by token and era). Compound v3's `stats` also count `events_exact_index`,
`events_interpolated_index`, `whole_balance_left`, `rounding_corrections` and `rounding_correction_units`; the
hours by how their index was found: `hours_replayed_exactly` (Comet's accrual replayed from R07's state and rate
curve, ending on R07's next index), `hours_replayed_scaled` (replayed, then scaled to meet it),
`hours_replayed_unchecked` (no next read to check it against), `hours_utilisation_rate` and
`hours_utilisation_slope` (the rate following utilisation without the curve) and `hours_constant_rate`;
`hours_with_upgrade` (the market upgraded within the hour: the replay takes R07's closing curve from the
upgrade on); `absorb_supply_from_totals` (absorptions without a Transfer whose supply was taken from R07's
totals); and `principal_not_exact_at_index` (amounts no integer principal gives at the index found: a measure
of its error). Compound v3's months are chained over R06's configuration table and R07's collateral table as
well (0.5.1).

### `derived/D1_hourly_totals/market=<market>/month=YYYY-MM/part-0.parquet`

The ledger's totals at each hourly boundary, for the reconciliation · key `snapshot_utc`, `token`.

| Column | Type | Description |
| --- | --- | --- |
| `snapshot_utc`, `block_number` | timestamp[s, UTC], int64 | Boundary T and B(T): totals after that block, as R05 and R07 read |
| `reserve`, `token`, `token_type` | string | The reserve and token (Compound v3: the base token, the Comet, `base`) |
| `scaled_total` | decimal(38, 0) | Sum of the wallets' scaled balances (Compound v3: of the supply principals) |
| `error_allowance` | decimal(38, 0) | Compound v3 only (0.5.1): principal units by which the events since the row before may have moved `scaled_total` from the contract's: for each event, the index's possible error on its change (10^-8 where the index is exact, the hour's growth where not) plus one unit of rounding; for a whole exit, the error the balance carried and what the contract may have left; for a `rounding` row, its amount. `qa ledger` checks that the gap to R07's total supply base moves by no more than this from one hour to the next |

Every aToken and variable debt token from its listing; stable debt tokens are left out (R05 reads no scaled
total for them). The Aave-family files have no `error_allowance` (their totals must equal R05's exactly).

### `derived/D1_state/market=<market>/month=YYYY-MM/part-0.parquet`

Every wallet's balance at the end of the month · key `token`, `owner`. A working file: the next month's
build starts from it, and everything in it follows from D1.

| Column | Type | Description |
| --- | --- | --- |
| `token`, `owner` | string | Token (Compound v3: the Comet) and wallet |
| `scaled` | decimal(38, 0) | Scaled balance (stable debt: principal; Compound v3: supply principal) |
| `last_index` | decimal(38, 0) | Index at the wallet's last change (Aave v3.5 rebuilds balances from it); 0 for stable debt, null for Compound v3 |
| `uncertainty` | decimal(38, 0) | Compound v3 only: principal units the balance may be off by, from the indexes not known exactly at the account's events since it last held nothing |

Compound v3's manifest `params` also hold `pending_error_allowance`: the `error_allowance` of the month's
events after its last hourly row, which the next month's first row takes up (0.5.1).

### `derived/D1_token_eras.parquet`

One row per Aave-family token and implementation era: which rounding the ledger applied, and why.

| Column | Type | Description |
| --- | --- | --- |
| `market`, `token`, `token_type`, `reserve` | string | The token |
| `era` | int32 | 0 for the implementation the token was listed with, then 1, 2, … for each `Upgraded` event in R04 |
| `from_block`, `from_log_index` | int64, int32 | Where the era starts (null for era 0) |
| `implementation` | string | The implementation's address (null for era 0, whose address no event gives) |
| `rounding` | string | `half_up` (to v3.4) or `v3.5` |
| `decided_by` | string | `evidence`: the era's own events decided it; `inherited`: they showed nothing either way (a reserve nobody borrows from, whose index stays at one, never does), so it took another era's with the same implementation, else that of the tokens of its type upgraded in the same block, else the token's previous era's, else that of most of the market's tokens of its type |
| `evidence` | string | JSON counts of the tests: `pair_half`, `pair_ceil`, `pair_neither` (a transfer's scaled amount against its token amount), `exact`, `window`, `outside` (a Mint's or Burn's amount against the pool event's) |

## D1_comet_debt: Compound v3 debt (chunk 8, 0.7.0)

### `derived/D1_comet_debt/market=<market>/month=YYYY-MM/part-0.parquet`

One row per change in one account's base debt · the columns of D1 (above), with `token_type` `base_debt`,
`scaled_change` the change in the debt's principal (positive for more debt; tokens = principal × `index` ÷
10^15, `index` the base borrow index) and `balance_after_tx` the debt principal after the whole transaction.
Built by `ch1runs ledger` from R06, R07, R13 and R01, for the five Comets from their launch, beside D1 so that
D1 and what was built on it (R15) stay as they were. How each change is read is set out at the head of
`src/ch1runs/comet_debt.py`.

| `channel` | Meaning |
| --- | --- |
| `borrow` | A Withdraw's amount beyond the supply it burnt; a transfer that took the sender below zero |
| `repay` | A Supply's amount that minted no supply (if a Transfer of supply follows, the debt was repaid in full first) |
| `liquidation` | An AbsorbDebt: the borrower's debt wiped |
| `transfer` | A transfer of base whose two sides differ: the sender borrowed, or the receiver repaid, the difference |
| `rounding` | A debt left within its possible error after a repayment, set to zero |

`counterparty`: the receiver of the borrowed base (Withdraw's `to`), the payer (Supply's `from`), the absorber.
Manifest `params`: as D1's, with `debtors_at_end`, `unattributed` (below) and `stats` (rows by channel, changes
at an exact or an interpolated index, hours whose borrow index was replayed, exactly or within 10^-9 of R07's,
whole repayments that settled an unattributed amount, and problems such as `repaid_beyond_debt`).

### `derived/D1_comet_debt_state/market=<market>/month=YYYY-MM/part-0.parquet`

Every account's debt principal at the month's end · key `token` (the Comet), `owner` · columns `scaled` (the
principal) and `uncertainty` (principal units it may be off by). Manifest `params.unattributed`: the principal
of borrowing and repayment no event attributes to an account, so far.

### `derived/D1_comet_debt_totals/market=<market>/month=YYYY-MM/part-0.parquet`

At every hour boundary: `snapshot_utc`, `block_number` (B(T)), `reserve` (base token), `token` (the Comet),
`token_type` (`base_debt`), `scaled_total` (the summed debt principals) and `unattributed`. `qa positions`
holds their sum to R07's `total_borrow_base` at every hour, within 10^-5.

Unattributed amounts. A transfer of base that repays its receiver's debt (or makes its sender borrow) without
a Transfer of supply on that side names no one for it. On the run of 25 October 2026 they came to −2.86
million USDC of principal in the USDC Comet (11 transfers on 1 August 2023, most likely repaying the two
borrowers whose recorded debt has stood at that amount since, neither of which ever supplied in any of the
eight markets), and to under $300 in each of the other four.

## D2: position spells (chunk 8, 0.7.0)

### `derived/D2_position_spells/market=<market>/month=YYYY-MM/part-0.parquet`

One row per wallet, reserve and stretch of time over which nothing in the position changes · key `owner`,
`reserve`, `kind`, `valid_from_block`, `valid_from_tx`. A new row starts at the end of each transaction that
changes the position. Rows are cut at the month's ends: a stretch carried in from an earlier month starts at
the month's first block with `valid_from_tx` −1, and one that runs on past the month's end has null
`valid_to_block` and `valid_to_tx`. The position at the end of block b is the row with (`valid_from_block`,
`valid_from_tx`) at or before b's end and (`valid_to_block`, `valid_to_tx`) after it. A position with nothing
in it has no row.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `owner`, `reserve` | string | | The market, the wallet, and the reserve's underlying asset (Compound v3: the base token, or the collateral asset) |
| `kind` | string | | `reserve` (Aave Core, Aave Prime, SparkLend), `base` (Compound v3 base supply and debt), `collateral` (Compound v3 collateral) |
| `valid_from_block`, `valid_from_tx` | int64, int32 | | The block and transaction index after which the row holds (−1: from before the month's first transaction) |
| `valid_to_block`, `valid_to_tx` | int64, int32 | | The block and transaction after which it no longer holds; null if it runs past the month's end |
| `since_block`, `since_tx` | int64, int32 | | Where the stretch began, in this month or an earlier one |
| `supply` | decimal(38, 0) | scaled units; token units for collateral | Aave: the scaled aToken balance; Compound v3 base: the supply principal; collateral: the balance in the asset's units |
| `variable_debt` | decimal(38, 0) | scaled units | Aave: the scaled variable debt; Compound v3 base: the debt principal (D1_comet_debt); null for collateral |
| `stable_debt` | decimal(38, 0) | token units | Aave: the stable debt's principal; null for Compound v3 |
| `collateral_on` | bool | | Aave: the reserve is used as collateral (ReserveUsedAsCollateralEnabled and Disabled, R02); true for Compound v3 collateral, false for base |
| `emode` | int16 | | Aave: the owner's e-mode category in the market (UserEModeSet, R02; 0 for none); null for Compound v3 |

Built by `ch1runs positions` from D1 (balances after each transaction), R02 (collateral flags and e-mode) and,
for Compound v3, D1_comet_debt and R06 (SupplyCollateral, WithdrawCollateral, TransferCollateral,
AbsorbCollateral, which seizes the whole balance); Comet's first implementation also emitted
WithdrawCollateral from the market itself when it sold absorbed collateral, which is the market's own and is
left out. Manifest `params`: `chain` (as D1's), `rules`, `rows`, `rows_by_kind`, `open_at_end`, `carried_in`,
`stats` and `problems` (a log without a transaction index, collateral below zero, an absorption that seized
other than the balance).

### `derived/D2_state/market=<market>/month=YYYY-MM/part-0.parquet`

Every open position at the month's end, from which the next month starts · the columns of D2 from `owner` to
`emode` without the validity columns, `kind` also `emode` (one row per owner with an e-mode category, `reserve`
empty). An Aave reserve flagged as collateral at a zero balance is kept here, not in D2.

## D3: wallet status (chunk 8, 0.7.0)

### `derived/D3_wallet_status/month=YYYY-MM/part-0.parquet`

One row per wallet and run of hours with one status, from `extraction.state_start` · key `wallet`, `from_utc`
· sorted by wallet and time. A status describes the wallet at the start of hour T (the end of block B(T)). A
wallet has rows for the hours in which it holds a position in one of the eight markets (any D2 row) at the
hour's start or at the end of one of the hour's transactions. Rows are cut at the month's ends.

| Column | Type | Description |
| --- | --- | --- |
| `wallet` | string | The wallet (D2's owner) |
| `from_utc`, `to_utc` | timestamp[s, UTC] | The run's first hour, and the hour after its last |
| `has_debt` | bool | The wallet owes $1 or more across the eight markets at the hour's start |
| `debt_24h`, `debt_30d` | bool | It owed $1 or more at the hour's start or at the end of a transaction in the 24 hours (30 days) before |
| `pure` | bool | Not `debt_24h`: a pure supplier in the design's sense (A4), with the $1 floor |
| `pure_strict` | bool | No debt of any size at the hour's start or at the end of a transaction in the 24 hours before: the check without the $1 floor (0.8.0) |
| `morpho_debt_24h` | bool | It held borrow shares in a Morpho Blue market (R19) at some time in the 24 hours before the hour's start (A4's check; not part of `pure`) |
| `wallet_type` | string | R15's `type` at B(T) |
| `first_supply_utc` | timestamp[s, UTC] | The hour of its first supply in any of the eight markets (aTokens, Compound v3 base supply; collateral is not supply), from each market's launch; null before it |

Debt in dollars: Aave-family variable debt at R05's `normalized_variable_debt` and stable debt at its
principal, each at R05's `price` ÷ `base_currency_unit`; Compound v3 debt at R07's `base_borrow_index` and Aave
Core's price of the base token (else SparkLend's, else Aave Prime's, else one dollar for a stablecoin none
lists); all read at the start of the hour of the transaction, and valued at the end of each transaction that
changes the wallet's debt in any market. The two months before `state_start` are read too, unreported, their
debt valued at R05's first hour (R05 begins on `state_start`). Manifest `params`: `digest` (SHA-256 over every
input file's: D2 of every market, R05, R07, R19, R15 and the registries; D3 is rebuilt whole when any
changes), `rules`, `dust_usd`, `window_hours`, `long_window_days`, `lead_in_months`, `price_sources`,
`stablecoins`, `rows`, `wallets`, `wallet_hours`, `pure_wallet_hours`, `pure_strict_wallet_hours` (0.8.0, rules 2),
`debt_wallet_hours`,
`morpho_wallet_hours`, `unlabelled_wallets`, `stats` and `problems`.

## D4: exposure shares and debt near liquidation (chunk 9, 0.8.0)

Every day at 00:00 UTC (the end of block B(T) for the day's first hour T) each borrower's positions in a market
are read from D2 and valued at the protocol's oracle prices (R05; Compound v3: R07 in dollars through Aave
Core's price of the base token, else SparkLend's, else Aave Prime's). A borrower's collateral is what counts in
its health factor: Aave-family reserves it uses as collateral, at the liquidation threshold that applies (the
e-mode category's where the category counts the asset, from the bitmap of v3.2 on or the asset's own legacy
category before; else the reserve's), and every Compound v3 collateral at its liquidation factor. Each
borrower's debt in a pool is split across its collateral in proportion to value × threshold; debt with no
collateral that counts is backed by nothing (`collateral` empty).

### `derived/D4_exposure_daily/market=<market>/month=YYYY-MM/part-0.parquet`

One row per pool (the debt asset), collateral and day · key `reserve`, `collateral`, `day`.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `reserve`, `collateral` | string | | The market, the pool's asset and the collateral asset (empty: debt backed by nothing) |
| `day`, `snapshot_utc` | date32, timestamp[s, UTC] | | The day and its 00:00 |
| `pool_debt_usd` | float64 | dollars | The pool's debt at the snapshot (Aave: variable debt at R05's normalised index plus stable debt; Compound v3: the accounts' principals at R07's borrow index) |
| `backed_usd` | float64 | dollars | The part of it this collateral backs |
| `share` | float64 | share | `backed_usd` ÷ `pool_debt_usd`: the design's s_jk,d; sums to one per pool-day |
| `near_liquidation_usd` | float64 | dollars | The part held by borrowers within 5% of liquidation (health factor below 1.05) at oracle prices |
| `borrowers` | int64 | | Borrowers with debt in the pool backed by this collateral |

### `derived/D4_near_liquidation/market=<market>/month=YYYY-MM/part-0.parquet`

One row per pool and hour of the day · key `reserve`, `hour_utc`. The day's positions are held fixed and moved
from 00:00 by each asset's hourly log returns (D5), which give each borrower's health factor at every hour's
start. Columns come in two versions. The market version (no suffix) starts from market prices at 00:00 (D5's
`price_usd`; the protocol's oracle where an asset has none) and moves by market returns, an hour without one
moving by the oracle's (the design's robustness rule for assets without a market price). The oracle version
(`_oracle`) starts from the oracles' prices and moves by their returns, the design's check.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `reserve` | string | | The market and the pool's asset |
| `hour_utc`, `snapshot_utc` | timestamp[s, UTC] | | The hour, and the day's 00:00 whose positions it moves |
| `pool_debt_usd`, `borrowers` | float64, int64 | dollars | The pool's debt and borrowers at the snapshot |
| `zone`, `zone_oracle` | float64 | share | The pool's debt held by borrowers within 5% of liquidation (health factor below 1.05) at the hour's start |
| `zone_in`, `zone_in_oracle` | float64 | share | The debt that enters that zone in the hour for the first time since 00:00: a borrower whose price bounces out and back in counts once a day |
| `zone_out`, `zone_out_oracle` | float64 | share | The debt that leaves the zone in the hour |
| `liq`, `liq_in`, `liq_out` (and `_oracle`) | float64 | share | The same for debt open to liquidation (health factor below 1); `zone_in` is the base of S2 (the design's band), `liq_in` of its robustness check |
| `under`, `under_in`, `under_out` (and `_oracle`) | float64 | share | The same for debt whose collateral, at its value and no threshold, is worth less than it (underwater) |

Built by `ch1runs exposure` from D2 (this month's and the month before's), D5, R04 (the e-mode categories),
R05 and the reserve registry; Compound v3 from R07, its collateral table and the Comet registry. Interest over
the day is left out. Manifest `params` (both tables): `market`, `month`, `digest` (SHA-256 over the inputs and
the rules), `rules` (2 from 0.8.0), `near_hf`, `days`, `rows`, `hourly_rows`, `stats` (borrower-days, days
without D2 or state, positions without a price, reserve-days valued at the oracle for want of a market price).

## D5: asset returns and episodes (chunk 9, 0.8.0)

### `derived/D5_asset_hour_returns/month=YYYY-MM/part-0.parquet`

One row per asset of the price universe (registry/price_assets.parquet) and hour t = [T, T + 1 h), from the
first hour of the price window to the end of the extraction window · key `asset`, `hour_utc`.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `asset`, `key`, `class` | string | | The asset's address, its key in config/prices.yaml, and its class (`stable`, `staking`, ...) |
| `hour_utc` | timestamp[s, UTC] | | T, the hour's start |
| `price_usd`, `price_method` | float64, string | dollars | The market price at T and how it was set (`exchange`, `dex`, `pt`, `rate`, `peg`; null where none) |
| `log_return`, `adverse`, `favourable` | float64 | log | log P(T + 1 h) − log P(T), and max(0, −r) and max(0, r) |
| `oracle_usd`, `oracle_source` | float64, string | dollars | The lending protocols' oracle at B(T): Aave Core where it lists the asset, else Aave Prime, else SparkLend, else the first Compound v3 market listing it as collateral |
| `oracle_return`, `oracle_gap` | float64 | log | The oracle's log return over the hour; log(market ÷ oracle) at T |
| `path` | string | | The exchange series (`venue:symbol`) whose minutes trace the asset within the hour: its own pair, or through the route that priced it at T (a DEX pool's reference token, a PT's asset, the underlying or the peg) |
| `own_depeg` | float64 | log | \|log P(T)\| for dollar stablecoins (the design's control), null otherwise |
| `supplied_usd` | float64 | dollars | Supplied in all markets at the day's midnight (Aave-family supply and Compound v3 collateral, at oracle prices) |
| `material`, `collateral`, `below_oracle` | bool | | Listed by an oracle with $25m or more supplied; usable as collateral at B(T) somewhere (a threshold above zero, e-mode included; a Compound v3 liquidation factor above zero); material, collateral and priced at most 95% of the oracle |

### `derived/D5_five_minute/month=YYYY-MM/part-0.parquet`

One row per exchange series (`path`) and hour · `r5`: the twelve 5-minute log returns of the hour (list of
float64, NaN where a mark has no price; a mark's price is the close of the last minute ending by it within 5
minutes), and `adverse_bar` (int8): the bar of the hour's largest fall (0 = T to T + 5 min), null when
nothing fell.

### `derived/D5_episodes.parquet`

The named episodes of config/episodes.yaml and those the oracle-divergence rule adds (a material collateral
asset priced at most 95% of its oracle for six hours or more in a row; runs of different assets less than 24
hours apart joined; runs inside a named episode absorbed into it). One row per episode.

| Column | Type | Description |
| --- | --- | --- |
| `episode`, `source`, `label` | string | The key (`oracle_gap_<assets>_<YYYY_MM_DD>` for those the rule adds), `named` or `rule`, and a description |
| `first_day`, `last_day` | date32 | The episode's days |
| `start_utc`, `end_utc` | timestamp[s, UTC] | The span excluded from the main sample, the padding of episodes.yaml (`pad_hours`) included |
| `assets` | list of string | The assets whose runs make up an episode the rule adds |
| `first_flagged_utc`, `last_flagged_utc`, `flagged_hours` | timestamp, timestamp, int64 | Its first and last flagged hours and how many |
| `deepest_gap` | float64 | The lowest log(market ÷ oracle) among them |
| `absorbed` | string | For a named episode, the runs of six hours or more found inside it (asset, span, hours, deepest gap) |

Built by `ch1runs returns` from R10, R11 (Chainlink, DEX, Balancer and Uniswap v4 prices), R05, R07, R04 and
the price registries; each month from the files of the months it reads alone, with a day of lead-in.
Manifest `params`: `month`, `digest`, `rules`, `lead_seconds`, `bar_seconds`, `material_usd`, `gap_below`,
`oracle_markets`, `rows`, `hours`, `assets`, `paths` and `stats`; D5_episodes: `digest`, `rules`,
`gap_below`, `gap_hours`, `join_seconds`, `episodes` (a hash of episodes.yaml), `months`, `flagged_hours`,
`named`, `added_by_rule`, `named_with_absorbed_runs`.

## D6: the pool × hour panel (chunk 9, 0.8.0)

Pools: every Aave-family reserve with borrowing on and something supplied at some hour from `state_start`, and
the five Compound v3 base assets. Each market-month has rows for the pools with state (R05; Compound v3: R07)
in the month or its next week, one per hour t = [T, T + 1 h). The shocks and the outcomes are kept in tables of
their own and joined only by the analysis loader, which shifts S1 by the secret number of days until gate G2
(docs/decisions.md, 25 October 2026); no check reads both.

### `derived/D6_state/market=<market>/month=YYYY-MM/part-0.parquet`

One row per pool and hour · key `reserve`, `hour_utc`. State at the hour's start (B(T)); flows within the hour.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `reserve`, `symbol`, `hour_utc` | string, timestamp | | The pool and the hour |
| `supply`, `borrows` | float64 | tokens | Aave: scaled totals at R05's normalised indexes (plus stable debt); Compound v3: R07's total supply and borrow |
| `utilisation` | float64 | share | `borrows` ÷ `supply`, the moderator U (Compound v3 can exceed one: it lends its reserves) |
| `spare_cash` | float64 | tokens | The virtual balance from v3.1 (where virtual accounting is on), else the aToken's balance of the asset; Compound v3: the base token it holds |
| `buffer`, `buffer_floor` | float64 | share | `spare_cash` ÷ `supply` (decided 24 October, row 1), and max(0, 1 − U), its robustness |
| `price_usd`, `supply_usd`, `borrows_usd` | float64 | dollars | The oracle price a token and the totals in dollars |
| `supply_rate`, `borrow_rate` | float64 | a year | A year's simple rate at the hour's start |
| `kink`, `slope2` | float64 | share, a year | The rate curve's optimal utilisation and the slope above it (Compound v3: the supply curve's) |
| `rate_regime` | string | | Who set the rate curve last: R18's caller type of the latest action that changed it |
| `supply_cap`, `borrow_cap` | float64 | tokens | Caps (null: none) |
| `borrowing_enabled`, `frozen`, `paused` | bool | | Flags at the hour's start |
| `frozen_any`, `paused_any` | bool | | Frozen or paused at any moment of the hour (R05 and R07 at both ends, R04 and R06 events within) |
| `governance_action` | bool | | A governance action on the pool in the hour (R18) |
| `uncovered_loss_share` | float64 | share | Aave's deficit (Compound v3: reserves below zero) ÷ `supply` |
| `rival_supply_rate`, `rate_gap` | float64 | a year | The same asset's best supply rate in the two other protocols, and it less `supply_rate` |
| `ssr`, `dsr`, `savings_rate_change` | float64 | a year | Sky's savings rates (R09) and their change in the hour (R08; the SSR's where it exists) |
| `net_issuance_24h` | float64 | share | USDC and USDT: net issuance over the 24 hours before ÷ total supply (R12) |
| `pure_balance`, `pure_strict_balance`, `pure_direct_balance`, `pure_no_bots_balance` (0.12.0), `levered_balance`, `sky_balance`, `treasury_balance`, `all_balance` | float64 | tokens | Balances at the hour's start by group (below); `all_balance` equals `supply` |
| `pure_count`, `pure_direct_count`, `all_count` | int64 | | Wallets holding $1 or more |
| `pure_top10`, `coverage_shortfall` | float64 | tokens, share | The ten largest pure balances, and their sum ÷ `spare_cash` (H1-S) |
| `intermediated_share` | float64 | share | Vaults, other contracts, treasuries and Sky's accounts ÷ all supply |
| `hours_of_cover` | float64 | hours | `spare_cash` ÷ the median hourly withdrawal (net of round trips) of the 90 days before; empty where that median is zero. The design's definition: the analysis replaces it with the median day's withdrawals over 24 (`analysis.panel.hours_of_cover`, decided on 29 October 2026) |
| `unknown_status_wallets` | int64 | | Wallets holding a balance without a D3 status (expected zero) |
| `withdrawn`, `deposited`, `borrowed`, `repaid` | float64 | tokens | Amounts in the hour, all wallets; withdrawals and deposits net of same-transaction round trips (from rules 3, 0.9.0) |
| `withdrawn_round_trips` | float64 | tokens | What was withdrawn and deposited back by the same wallet in the same pool and transaction in the hour, left out of `withdrawn` and `deposited` |
| `liquidated_debt`, `liquidated_collateral`, `deficit_created` | float64 | tokens | Debt repaid and collateral seized in liquidations, deficits recorded (Compound v3: zeros for collateral) |
| `du_borrow`, `du_supply` | float64 | share | The change in utilisation over the hour from borrowing and from supply |
| `withdrawals`, `liquidations` | int64 | | Counts in the hour (withdrawals: those not wholly undone in their transaction) |

Groups, for each wallet at the hour's start (D3 and its R15 type): `sky` (Sky's direct deposit modules and the
Spark Liquidity Layer), `treasury`; of the rest, `pure` (no debt of $1 or more in the 24 hours before: A4),
`pure_strict` (no debt at all), `pure_direct` (pure, without vaults and other contracts), `pure_no_bots` (from
0.12.0: pure, without the wallets linked to the named MEV bots in D6_bot_links, below; a funder leaves the group
only in the months in which it is known as one from another month) and `levered`. Compound v3 balances are
principals at the index accrued to B(T) (total supply over its base), as `supply` is.

### `derived/D6_outcomes/market=<market>/month=YYYY-MM/part-0.parquet`

One row per pool, hour and group, for the wallets in the group at the start of hour t · key `reserve`,
`hour_utc`, `group`.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `group` | string | | `pure`, `pure_strict`, `pure_direct`, `pure_no_bots` (0.12.0), `levered`, `sky`, `treasury` |
| `balance`, `count` | float64, int64 | tokens | The group's balance and wallets ($1 or more) at the hour's start, as in D6_state |
| `outflow_1h`, `_6h`, `_12h`, `_24h`, `_48h`, `_72h`, `_168h` | float64 | share | (12 and 48 from 0.24.0) Their withdrawals in hours t + 1 to t + h, each net of what the same wallet deposits back in the same pool and transaction and counted up to its balance at the start of hour t, ÷ their balance then (levered wallets' also net of repayments the same wallet makes in the same transaction in the same market) |
| `outflow_24h_uncapped` | float64 | share | The 24-hour outflow without the cap |
| `outflow_24h_kept_out` | float64 | share | The robustness outcome of 26 October 2026, (b) (0.15.0): the 24-hour outflow without what each wallet puts back. Each withdrawal counts net of the deposits the same wallet makes into the same pool after it, in its hour or the 24 hours after (by block and log order within the hour; each deposit goes to the wallet's earliest withdrawals from the pool still open, first in first out, once; both net of same-transaction round trips), each wallet's counted up to its balance at the start of hour t, ÷ the group's balance then (levered wallets' also net of same-transaction repayments). At most `outflow_24h`; empty where the 48 hours after t run past the data's last hour |
| `outflow_24h_with_failed` | float64 | share | A5's outflow wanted (0.24.0; decided with the author on 29 October 2026): the 24-hour outflow with the withdrawals that failed for want of cash added, R14's calls to an Aave-family Pool that failed with `Panic(0x11)` (`failed.cash_failures`). Each wallet counts once in the window, at its largest attempt in hours t + 1 to t + 24, net of what it withdrew from the pool from the window's first attempt's hour to t + 24, up to its balance at the start of hour t (an attempt at "all of it" asks for the whole); a router's call counts for its transaction's sender when the router holds nothing in the pool and the sender does. Equal to `outflow_24h` on Compound v3 and in the months without R14 |
| `outflow_24h_with_failed_strict` | float64 | share | The same with only the attempts whose amount was above the pool's `spare_cash` at the start of their hour ("all of it" states none and is left out), netted like the other from the window's first attempt of either kind, so never above it (0.24.1) |
| `exit_share_24h` | float64 | share | The share of the group's wallets holding $1 or more that withdraw at least half their balance within 24 hours |
| `net_flow_24h` | float64 | share | Deposits less withdrawals in hours t + 1 to t + 24 by the wallets in the group at the start of each flow's hour, ÷ the group's balance at the start of hour t |
| `outflow_over_spare_24h` | float64 | share | The capped 24-hour withdrawals ÷ `spare_cash` at the start of hour t |
| `exits_by_borrowing_24h` | float64 | share | Aave-family pools, pure suppliers using the pool's asset as collateral: what they borrow in the market in hours t + 1 to t + 24, at most their balance, ÷ the pure balance |
| `outflow_24h_from_bar` | list<float64> (12) | share | The design's 5-minute timing check: element k counts the withdrawals from the k-th 5-minute bar of hour t (0 is :00 to :04) to the end of hour t + 24, each wallet's net of round trips and up to its balance at the start of hour t, ÷ the group's balance then; never rising with k, the last at least `outflow_24h`. A withdrawal is placed in its bar by its block's time (R13; bar 0 where R13 lacks the block). Empty where `outflow_24h` is. The analysis takes the bar of D6_shocks' `adverse_bar` |

A window that runs past the data's last hour is empty, as is an outflow where the group held nothing.

### `derived/D6_bot_links.parquet` (0.12.0)

The wallets linked to the MEV bots that `config/destinations.yaml` names (`named.bots`), for the falsification
test without them (decided 26 October 2026, (a); docs/decisions.md): the bots, the accounts that sent the
transactions creating them (each entry's `creator`, with its source), and funders, whose withdrawal was paid to a
named bot, or who sent the withdrawn token (or ether, for WETH paid out as ether) to one in the block of the
withdrawal (R12's windows, transfers and ether payments; a payment in a later block, as a maker of a 1inch Fusion
order pays the bot that fills it, does not count). Built from all of R12's months at once (`ch1runs bot-links`,
or first by `ch1runs panel` and `ch1runs destinations`) · one row per wallet, link and bot, and for a funder per
month · key `wallet`, `link`, `bot`, `month`.

| Column | Type | Description |
| --- | --- | --- |
| `wallet` | string | |
| `link` | string | `bot`, `creator` or `funder` |
| `bot` | string | The named bot |
| `month` | string | A funder's: the month of the withdrawals (empty for bots and creators) |
| `payments` | int64 | Withdrawals paid to the bot, and payments to it in the withdrawal's block, that month (0 for bots and creators) |
| `first_block` | int64 | The month's first such block |

Manifest `params`: `digest` (of R12's files and the bots with their creators), `rules`, `bots`, `creators`,
`funders`, `funders_in_one_month`, `r12_months`, `r12_month_count`, `payments_by_bot`.

### `derived/D6_shocks/market=<market>/month=YYYY-MM/part-0.parquet`

One row per pool and hour, as D6_state · key `reserve`, `hour_utc` · all in per cent.

| Column | Type | Description |
| --- | --- | --- |
| `s1` | float64 | 100 × max(0, −Σ_k s_jk,d × Δlog(P_k / P_j)): the hour's adverse move of the pool's collateral against its asset, weighted by the day's D4 shares, at market prices (D5). Missing where the pool's asset has no market return, where assets without one make up more than 5% of the exposure (decided 24 October, row 4; otherwise they count as unmoved) or where the market has no D4 shares that day |
| `favourable` | float64 | The mirror image, the design's placebo |
| `s1_oracle`, `s1_w7` | float64 | With the oracles' returns (the design's check); with the shares of seven days earlier (A1's check) |
| `s1_fill` | float64 | Each asset without a market return moved by its oracle's (the design's robustness check for them) |
| `s2` | float64 | The design's S2: the share of the pool's debt pushed within 5% of liquidation (health factor below 1.05) in the hour for the first time that day (D4's `zone_in`, market version); missing where `s1` is |
| `s2_liq`, `s2_underwater` | float64 | Pushed into liquidation (below 1), and underwater: robustness checks |
| `s2_oracle`, `s2_fill` | float64 | `zone_in_oracle` (the design's check); `zone_in` where `s1_fill` exists |
| `zone_share`, `liq_share` | float64 | The debt within 5% of liquidation, and open to it, at the hour's start |
| `s1_prev24`, `vol24` | float64 | S1 summed over the 24 hours before; the exposure-weighted realised volatility of the 24 hours to the end of hour t |
| `own_depeg` | float64 | 100 × D5's `own_depeg` of the pool's asset |
| `unpriced_share` | float64 | The exposure to assets without a market return in the hour (a share, not per cent) |
| `adverse_bar`, `adverse_bar_move` | int8, float64 | In an hour of adverse move, the 5-minute bar of the most adverse exposure-weighted move and that move (D5_five_minute); empty where the bars account for less than half the move |
| `timed_share` | float64 | The part of the hour's adverse move the bars account for (a staking token priced against ether moves with it within the hour: its move against ether is not timed) |

### `derived/D6_pools.parquet`

One row per pool · key `market`, `reserve`. The design's frozen rules, measured before the pool enters: in the
pilot for pools listed before it began, else in the first 90 days after listing.

| Column | Type | Description |
| --- | --- | --- |
| `market`, `reserve`, `symbol`, `role` | string | The pool; `primary` (Aave Core and Prime) or `replication` |
| `listed_utc`, `measure_from_utc`, `measure_to_utc`, `enters_utc` | timestamp[s, UTC] | Listing, the measurement window, and when it enters (the window's end, not before the confirmatory window) |
| `hours_measured`, `borrowing_on_share`, `mean_supply_usd`, `median_utilisation`, `p90_utilisation` | int64, float64 | What the window shows; borrowing counts as on in an hour where the flag is on and the borrow cap, if any, allows $1m or more of borrowing (0.8.1) |
| `non_intermediated_suppliers_median` | float64 | The median of `pure_direct_count` in the window |
| `fewer_than_100_suppliers` | bool | That median is below 100: left out of the primary sample since 29 October 2026 (`analysis.estimation.sample`, the analysis panel's `few_suppliers`), kept by the robustness check and by H1-P's override (0.8.1; 0.22.0) |
| `class` | string | `lending` (borrowing on, mean supply $50m or more, median utilisation 50% or more), `low utilisation` (the same supply, 90th-percentile utilisation below 30%), `design placebo` (SparkLend DAI and USDS, used only with 200 non-intermediated suppliers or more; `design placebo (too thin)` otherwise), `neither`, `not measured` |
| `design_names` | string | What the design's sample table names the pool, for comparison |

Built by `ch1runs panel` (D6_state, D6_outcomes and, for all markets and months, D6_pools) and `ch1runs
shocks` (D6_shocks) from D1, D1_comet_debt, D2 (the month and the one before: a month's first hour is the end of
the month before), D3, D4, D5, R04 to R09, R12, R13 (the blocks' times, from 0.9.0), R14 (the month and the next,
for the Aave-family markets' outcomes, from 0.24.0), R18, D6_bot_links (from 0.12.0; `ch1runs panel` builds it first) and the registries. Manifest `params`: D6_state and
D6_outcomes `market`, `month`, `digest`, `rules` (4 from 0.12.0: the group `pure_no_bots`; 3 from 0.9.0: round trips netted, the 5-minute timing; 2 from 0.8.0), `horizons`, `cover_hours`,
`count_floor_usd`, `exit_share`, `groups`, `pools`, `rows`, `outcome_rows`, `stats`; D6_outcomes also (0.15.0)
`outcome_rules` (7 from 0.24.1: A5's strict outflow netted from the first attempt of either kind; 6 from 0.24.0:
the horizons of 12 and 48 hours and A5's outflows; 5: `outflow_24h_kept_out`),
`outcome_horizons` and `a5` (0.24.0; `horizons` stays the state's: 1, 6, 24, 72 and 168), the stats `a5_*` (the
month's failed calls read, the strict ones, those counted for their sender and those of wallets with nothing in
the pool), `put_back_hours` (24) and `put_back` (by reserve: the tokens
withdrawn in the month's hours, net of round trips, and what of them was put back within 24 hours, which `qa panel`
recomputes from D1), its `digest` its own: from 0.15.0 a change to the outcomes' rules rebuilds D6_outcomes and
leaves D6_state as it is; D6_shocks `market`,
`month`, `digest`, `rules`, `unpriced_limit`, `timed_floor`, `rows`, `stats`; D6_pools `rules`,
`min_supply_usd`, `lending_median_utilisation`, `low_p90_utilisation`, `measure_days`,
`placebo_min_suppliers`, `robust_min_suppliers`, `min_borrow_cap_usd`, `pools`, `classes`. D6_shocks is at rules
3 from 0.8.1 (S2 the design's band).

## D6_destinations: where withdrawn funds go (chunk 10, 0.10.0)

The design's secondary outcome, "where withdrawn funds go within an hour (another lending venue, an exchange, or
held)", with the three classes added on 26 October 2026 (docs/decisions.md). Built by `ch1runs exchange-wallets`
(offline), `ch1runs destination-probes` (endpoint calls) and `ch1runs destinations` (offline), in that order;
checked by `ch1runs qa destinations`. An outcome table: nothing here reads a shock.

### `raw/R12_exchange_wallets.parquet`

One row per address and exchange (and list) · key `address`, `exchange`, `source`. The wallets exchanges publish as
their own, from the files in `<data>/reference/`: the DefiLlama-Adapters repository (its zip or a clone; the
Ethereum `owners` its CEX adapters list statically: `cex/index.js`, `cex/<name>.js` and the projects that use its
CEX helper), Binance's proof-of-reserves address list (`binance_por_address*.json`, network `ETH`) and Bybit's
monthly proof-of-reserves file (`bybit_por_<YYYYMM>.csv`, rows `<coin>-Ethereum`).

| Column | Type | Description |
| --- | --- | --- |
| `address` | string | Lowercase |
| `exchange` | string | The adapter's name (`okex`, `kraken`, `bitget`, …), or `binance`, `bybit` |
| `source` | string | The file in the repository (`DefiLlama-Adapters cex/index.js`), or the exchange's list |
| `file`, `file_sha256` | string | The file in `<data>/reference/` and its SHA-256 |

Manifest `params`: `rules`, `files` (name → SHA-256: the table is rebuilt when a file changes), `exchanges`,
`addresses`, `by_exchange`.

### `raw/R12_destination_probes.parquet`

One row per address that first received withdrawn funds (R12's transfers' recipients, and the addresses
withdrawals were paid to) · key `address`. Read once at the extraction's last block (B of the hour index's last
boundary); new addresses are read when R12 grows.

| Column | Type | Description |
| --- | --- | --- |
| `address`, `block` | string, int64 | |
| `code`, `code_hash` | string | `none`, `designator` (EIP-7702), `contract` or `failed` (R15's probe); EXTCODEHASH |
| `asset` | string | ERC-4626 `asset()`, where `totalAssets()` answers too: a vault of that token |
| `underlying`, `underlying_kind` | string | An aToken's `UNDERLYING_ASSET_ADDRESS()` (`atoken`), or a cToken's `underlying()` with `comptroller()` (`ctoken`) |
| `base_token` | string | A Comet's `baseToken()` |
| `token0`, `token1`, `factory` | string | A pool's two tokens and the factory that made it (Uniswap-type) |
| `pool_tokens` | list<string> | Curve's `coins(i)` (asked only of contracts that answered none of the above), or DODO's `_BASE_TOKEN_()` and `_QUOTE_TOKEN_()` |

Manifest `params`: `rules`, `block`, `mode` (the probe's), `rpc_host`, `probe_calls`, `addresses`, `code`
(counts), `vaults`, `markets`, `pools`.

### `raw/R12_ether_windows/month=YYYY-MM/part-0.parquet` (0.11.0)

R12's third scan (decided 26 October 2026, 1a; `ch1runs transfers --ether`, BigQuery's `transactions` with
`receipts`): one row per candidate and month searched. A candidate is a withdrawal of WETH paid to another address
that sent no WETH on in the transaction (R12_withdrawal_windows' `receiver_transfers` 0), so that its funds may
have been paid out as ether; the window is the owner's own transactions with value that succeeded, after the
withdrawal's transaction (block and index) and within the hour of its block's time · key `transaction_hash`,
`log_index`, `part`.

| Column | Type | Description |
| --- | --- | --- |
| `market`, `block_number`, `transaction_hash`, `transaction_index`, `log_index`, `part` | | The withdrawal (the transaction's index from R13; empty where R13 lacks it, and then the rest of its block is not searched) |
| `owner`, `receiver` | string | The owner (whose payments are searched) and the address the withdrawal paid (a gateway, the bulker, a router) |
| `withdrawal_time`, `time_exact`, `window_end`, `searched_from`, `searched_to` | timestamp[s, UTC], bool | As R12_withdrawal_windows |
| `carried` | bool | A withdrawal of the month before whose window runs into this month |
| `payments`, `capped` | int32, bool | The payments found in this month's scan, and whether the window was cut short (100 a withdrawal, 20,000 a merged window) |
| `beyond_extraction` | bool | The window runs past the extraction's end |

### `raw/R12_ether_payments/month=YYYY-MM/part-0.parquet` (0.11.0)

One row per payment and candidate, filed under the month of the payment · key `withdrawal_transaction_hash`,
`withdrawal_log_index`, `withdrawal_part`, `block_number`, `transaction_index`.

| Column | Type | Description |
| --- | --- | --- |
| `market`, `withdrawal_block`, `withdrawal_transaction_hash`, `withdrawal_log_index`, `withdrawal_part`, `owner` | | The withdrawal |
| `block_number`, `block_timestamp`, `transaction_index`, `to_address` | | The payment: a transaction the owner sent, that succeeded, with value. `to_address` is empty where the transaction created a contract (from 0.11.1; the answer does not carry the new contract's address) |
| `amount` | decimal128(38, 0) | Wei |
| `seconds_after` | int32 | After the withdrawal's block (empty where its time is not exact) |

Manifest `params` (both tables): `month`, `rules`, `plan_sha256`, `answer_sha256`, `candidates`, `carried`,
`windows`, `with_a_payment`, `capped`, `payments`, `index_unknown`, `amounts_too_large`, `contract_creations`
(0.11.1; months built before have none). The answers are stored in
`source/bigquery_transfers/hop=3/month=…/` with the query's key, as hops 1 and 2.

### `derived/D6_deposit_addresses.parquet`

One row per address and token · key `address`, `token`. The addresses that forwarded withdrawn funds to an
exchange's wallet within a day of receiving them (R12's forwards; decided 24 October 2026), not themselves an
exchange's wallet: that exchange's deposit addresses. Checked by hand on a sample of 50
(`reports/hand_checks/d6_deposit_addresses.csv`).

| Column | Type | Description |
| --- | --- | --- |
| `address`, `exchange`, `token` | string | |
| `forwards` | int64 | Its forwards of the token to exchanges' wallets |
| `first_block`, `wallet` | int64, string | The block of its first such forward, and the exchange's wallet it went to |

Manifest `params`: `digest` (of R12_exchange_wallets and R12's forwards), `rules`, `addresses`, `by_exchange`.

### `derived/D6_destinations/market=<market>/month=YYYY-MM/part-0.parquet`

One row per pool, hour and group with withdrawals in it (the withdrawer's group at the start of the withdrawal's
hour, as D6_outcomes' groups) · key `reserve`, `hour_utc`, `group` · tokens.

| Column | Type | Description |
| --- | --- | --- |
| `market`, `reserve`, `hour_utc`, `group` | string, timestamp[s, UTC] | |
| `withdrawn` | float64 | The group's withdrawals in the hour, net of same-transaction round trips (as D6_state) |
| `lending` | float64 | Sent within the hour to another lending venue or a savings rate: another pool of the study's markets (an aToken or a Comet of the token), an aToken, cToken or Comet of the token outside them, a vault of the token (ERC-4626), or a venue in `config/destinations.yaml` (Morpho Blue and its optimizers, Fluid's liquidity layer, Morpho's bundler adapter) |
| `same_pool` | float64 | Back into the pool it was withdrawn from, in a later transaction within the hour (0.10.2; decided 26 October, 2a: not another venue) |
| `exchange` | float64 | To an exchange's wallet (R12_exchange_wallets) or a deposit address of one (D6_deposit_addresses) |
| `swap` | float64 | Exchanged for another asset: a DEX pool of the token (`token0`/`token1` with a factory; Curve's or DODO's tokens), or a router, aggregator, executor, settlement contract, converter at par (Spark's USDS–USDC PSM, Sky's DAI–USDS converter) or redemption queue (Lido's, Kelp's) in `config/destinations.yaml` (converters and queues from 0.10.2, 3a) |
| `held` | float64 | Reached the owner's wallet and was not sent on within the hour |
| `unidentified` | float64 | To any other address, or kept by an address the withdrawal paid that is none of the above; the contracts `config/destinations.yaml` names as MEV bots, bridges, Sky's own or flash lenders among them, counted by kind in the manifest (0.10.2, 3a) |
| `unobserved` | float64 | WETH paid out as ether (a gateway in `config/destinations.yaml`, or the contract the withdrawal was routed through, recognised as nothing, that sent nothing on) where the ether cannot be followed: the owner is a contract, whose ether moves in no transaction of its own, or R12's ether scan has not reached the month; and withdrawals R12 did not follow. From 0.11.0 an account's ether (R15's `plain`, or an EIP-7702 delegated account) is followed through its own payments within the hour (R12_ether_payments) and classed as the tokens are: wrapped back into WETH is `held`, supplied through a gateway is `lending` (`same_pool` for the withdrawal's own market, the gateway's market being where it paid out most often) |
| `windows_cut_short` | float64 | The part of `withdrawn` whose window R12 cut short (its transfers beyond the cap are missing, so `held` is overstated there) |
| `withdrawals` | int64 | |

The classes (`lending`, `same_pool`, `exchange`, `swap`, `held`, `unidentified`, `unobserved`) add up to
`withdrawn`. Following a withdrawal (26 October 2026): paid to the owner, its funds are
followed through the owner's transfers in the hour; paid to another address, through that address's transfers
later in the transaction first (what it sent the owner is then followed through the owner's transfers after
that; what it kept is classed by its address; when it sent nothing on, the withdrawal is classed by it). Each
transfer counts once: withdrawals take from the transfers their windows hold in the chain's order, the earliest
first, each up to its amount; the month before is read so that its withdrawals take their own first.

Built from D1 and D1_comet_debt (the month and the one before), D3, R12's windows and transfers (the month, the
one before and the next), the three tables above, `config/destinations.yaml` and the registries. Manifest
`params`: `market`, `month`, `digest`, `rules`, `rows`; `stats` (withdrawals, and how each was followed:
`paid_to_the_owner`, `routed`, `paid_to_another_address`, `paid_as_ether_followed` (0.11.0), `paid_as_ether`,
`receiver_not_searched`, `without_window`); `month_stats` (`destinations_not_probed`, `transfers_read`,
`ether_payments_read`); by token: `ungrouped_tokens`
(withdrawals of wallets of unknown status, in no group), `lending`, `lending_to_study_markets`,
`tokens_paid_to_another_address`, `tokens_paid_as_ether` and the like; what is `unidentified`, by kind
(from 0.10.1): `unidentified_to_bots`, `_bridges`, `_sky`, `_flash_lenders` (named in the config, 0.10.2),
`_study_collateral` (a token sent to one of the study's contracts that is not its pool's: collateral posted to
a Comet), `_contracts` (with ether paid to create a contract, from 0.11.1, which `unidentified_contracts` does
not list: it has no address), `_accounts` (no code, or an EIP-7702 designator), `_zero_address` (burns) and
`_not_probed`. Rules 5 from 0.12.0 (rows for the group `pure_no_bots`), 4 from 0.11.0 (ether followed), 3 from 0.10.2 (`same_pool`; the named kinds), 2 from 0.10.1; `unidentified_contracts` (the 20 contracts not recognised that received the
most of each token, with the tokens).

## D7: the wallets' exit histories (chunk 12, 0.28.0)

H3's risk-set sample (equation (4)), for Aave v3's lending pools: D6_pools' class `lending` in `aave_core` and
`aave_prime`. Its rules were decided with the author on 30 October 2026 (docs/decisions.md, fourth table). A
decision hour t = [T, T + 1 h) is the hour whose shock S1 equation (4) reads. Its risk set is D6's pure group at the
start of hour t holding $1 or more in the pool, as D6_outcomes counts it, less the wallets sitting out an exit. A
wallet of the risk set exits at t when its withdrawals start in hour t + 1 and, over hours t + 1 to t + 24, reach
half its feasible exit, the smaller of its balance and the pool's spare cash at the start of hour t (withdrawals net
of same-transaction round trips, as D6's); it then sits out hours t + 1 to t + 24, so that one sequence of
withdrawals makes one exit. A window that runs past the data's last hour has no exit.

Every exit is kept, with 20 controls drawn without replacement from the non-exits of its pool-hour's risk set, in
address order, by a generator seeded with the SHA-256 of (market, pool, hour, the exit's wallet), or all of them
where fewer remain; a control weighs the pool-hour's non-exits at risk over the controls drawn there, so that each
pool-hour's weights add up to its risk set. Built by `ch1runs exit-histories` (`exits.py`) from D1 to D3, R05, R13,
D6_pools and D6_bot_links, month by month in order: a month reads D7's four months before it, for the sit-outs that
cross into it and the 90-day exits, and its digest names them, so a change to one leaves the months after it to be
rebuilt. Checked by `ch1runs qa exits`, and frozen by its own checksum file, `CHECKSUMS_D7.sha256`, and git tag,
`exits-v<n>`, beside data v2.2, whose `CHECKSUMS.sha256` does not list it.

### `derived/D7_exit_histories/market=<market>/month=YYYY-MM/part-0.parquet`

One row per exit or control · key `reserve`, `hour_utc`, `stratum`, `wallet`. Balances, spare cash and type at the
start of hour t; withdrawals net of same-transaction round trips.

| Column | Type | Unit | Description |
| --- | --- | --- | --- |
| `market`, `reserve`, `symbol`, `hour_utc` | string, timestamp | | The pool and the decision hour t |
| `stratum` | string | | An exit and its controls: the first 16 hexadecimal characters of the SHA-256 of (market, pool, hour, the exit's wallet) |
| `exit`, `wallet` | bool, string | | The stratum's exit (true) or one of its controls, and the wallet |
| `weight` | float64 | | 1 for an exit; for a control, the pool-hour's non-exits at risk over the controls drawn there |
| `pure_count`, `at_risk`, `exits_at_hour` | int64 | | D6's pure group holding $1 or more in the pool (D6_outcomes' count); that less the wallets sitting out an exit, the risk set; and the pool-hour's exits |
| `risk_balance` | float64 | tokens | The risk set's balance |
| `balance`, `balance_usd` | float64 | tokens, dollars | The wallet's balance, b, and that at R05's oracle price |
| `spare_cash`, `feasible` | float64 | tokens | The pool's spare cash (D6_state's), and the feasible exit: the smaller of `balance` and `spare_cash` |
| `withdrawn_first_hour` | float64 | tokens | Withdrawn in hour t + 1 |
| `withdrawn_24h_uncapped`, `withdrawn_24h` | float64 | tokens | Withdrawn in hours t + 1 to t + 24, and that capped at `balance`, as D6's outflow is |
| `share_feasible` | float64 | share | e, equation (4)'s outcome: `withdrawn_24h` ÷ `feasible`, at most 1 (at least 0.5 for an exit) |
| `share_balance`, `claim_over_spare` | float64 | share | `withdrawn_24h` ÷ `balance`, and `balance` ÷ `spare_cash` |
| `wallet_type` | string | | D3's type: `plain`, `safe`, `erc4337_account`, `eip7702_delegated`, `proxy_wallet`, `vault`, `exchange` or `contract` (the pure group holds no treasury or Sky account) |
| `tenure_hours` | float64 | hours | From the wallet's first supply in any of the eight markets (D3's `first_supply_utc`) to T |
| `exits_90d` | int64 | | The wallet's exits from the pool in the 90 days before t: D7's own, counted from its first month, October 2023, so complete from 29 December 2023 |
| `gas_usd` | float64 | dollars | The gas cost before the decision: R13's median effective gas price in hour t − 1 times 200,000 gas, at WETH's oracle price at the start of hour t (R05); empty in an hour without a transaction |

Each month's manifest records the rules (1), the pools, the build's counts (`stats`: the exits' candidates, the
exits, the rows) and the digest of its inputs and settings.

## The blinding (chunk 11, 0.14.0)

### `<data>/blinding/s1_shift.json`

The blinding's secret, written once by `ch1runs blind` or notebook 02 (`ch1runs.analysis.blinding.draw`), readable
by its owner only (mode 600). It is not a Parquet file, so `CHECKSUMS.sha256` does not list it. Keys:
`shift_days` (the whole number of days by which every column of D6_shocks is moved forward, circularly within
the analysis window, until G2; uniform among 30 to 153), `salt` (32 hexadecimal characters, random),
`drawn_utc` and `rule` (the rule in words). Nothing in the code prints it.

### `docs/blinding_fingerprint.txt` (in the repository)

Written with the secret, and committed the day it is drawn. First line: `sha256 <64 hexadecimal characters>`,
the SHA-256 of the text `ch1runs-blinding|<salt>|<shift_days>`; then `drawn <time>`, the rule, and how to check
it at unblinding. The blinded loader (`ch1runs.analysis.panel.load_panel`) stops when the secret no longer
matches it.

## Manifests

Every `x.parquet` has `x.parquet.json`:

| Field | Description |
| --- | --- |
| `table`, `path` | Table name and path relative to the data folder |
| `rows`, `columns`, `schema`, `bytes` | Size and layout of the file |
| `sha256` | SHA-256 of the Parquet file |
| `created_utc` | When it was written |
| `code` | Package version, git commit, whether the working tree had uncommitted changes, Python, platform and pyarrow versions |
| `params` | What was asked for: block range, months, boundaries, counts of unknown or failed logs, and, for files read from the endpoint (R01, raw and registry logs, the registries, R05, R07 to R09, R11 and its Balancer and Uniswap v4 tables, R12, R13, R15, R18, R19), its scheme and host; R10 records the URL it downloaded, BigQuery's answers the dataset, the query's SHA-256 and the job |
| `inputs` | Files read, each with its SHA-256 at the time: for example R02 to R04 list the month's raw logs, the month's R01 file and the address registry |

A file whose manifest is missing, or whose `params` do not match the request, is rebuilt.
`ch1runs checksums` hashes every Parquet file again, stops if any differs from its manifest, and writes
`CHECKSUMS.sha256` in the data folder (`--without-source` leaves out `source/`).
`ch1runs exit-histories --checksums` (0.28.0) writes D7's own, `CHECKSUMS_D7.sha256`, the same way, for D7's freeze
beside data v2.2, whose file it leaves as its tag records it; it does not write over a file that an `exits-v*` tag
records, unless `--force`.

## QA reports

`reports/qa/chunk1_hour_index.md|json`, `chunk2_logs.md|json`, `chunk3_state.md|json`,
`chunk4_comet.md|json`, `chunk4_sky.md|json`, `chunk5_prices.md|json`, `chunk6_tx_meta.md|json`,
`chunk6_morpho.md|json`, `chunk6_issuance.md|json` (0.6.0), `chunk6_governance.md|json` (0.6.1),
`chunk6_labels.md|json` (0.6.2), `chunk7_ledger.md|json`, `chunk8_positions.md|json` (0.7.0),
`chunk9_returns.md|json`, `chunk9_exposure.md|json`, `chunk9_panel.md|json` and `chunk9_shocks.md|json` (0.8.0),
`chunk10_destinations.md|json` (0.10.0), `chunk12_exits.md|json` (0.28.0), `chunk12_allocators.md|json`
(0.31.0): checks with pass or fail and summary
tables; the JSON records when it was written (`written_utc`, from 0.13.0). `reports/data_report.md|json` (0.13.0,
`ch1runs report`): the data
report for the freeze, built from the QA reports, the manifests, the hand checks and docs/decisions.md (the
design's eleven checks, the QA reports and whether each is current, the hand checks, the tables, the open
questions; `ready_to_freeze` and its `reasons`).
`reports/hand_checks/d4_largest_collateral.csv` (0.8.0): the largest collateral of the main pools on the design's
five dates, with empty `matches_dashboard` and `dashboard_and_date_read` for the hand check against public risk
dashboards. `reports/hand_checks/d6_deposit_addresses.csv` (0.10.0): 50 deposit addresses drawn with a fixed seed
(20261026) from D6_deposit_addresses, each with its exchange, token, forwards, first forward's block and hour,
the exchange's wallet and two Etherscan links, and empty `pattern`, `label_seen` and `checked` for the hand
check of the forwarding rule (tools/hand_checks/README.md). Both worksheets are written once and never
overwritten.
`reports/ledger/attribution_audit.csv` and `.md`: the 100 routed withdrawals drawn for the hand audit, with
the instructions; the checker fills in `correct` (`yes` or `no`) and `note`. Columns: `n`, `market`,
`reserve` (symbol), `hour_utc`, `block_number`, `transaction_hash`, `etherscan` (link), `owner`,
`routed_via`, `receiver_of_underlying`, `tx_from`, `atokens` (whole tokens, to six significant figures),
`correct`, `note`. `reports/ledger/attribution_audit_routers.csv` and `.md` (0.5.1): the routed withdrawals
added so that each of the ten routers that carried the most has at least five checked, counting the random
sample's; the same columns, with `router_rank` (1 for the busiest) and `router_withdrawals` (how many it
carried) after `n`.
`reports/bigquery/probe.md|json`: what `bq-probe` found (the dataset's tables and columns, a dry run, a tiny
query). `reports/bigquery/jobs.jsonl`: every BigQuery job run, one JSON line each (job id, bytes billed, cost
at list price).
`reports/qa/decode/<market>/<month>.json` and `reports/qa/decode_comet/<market>/<month>.json`: unknown
topics and decoding errors by contract and topic.
