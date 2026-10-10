# Data dictionary (chunks 1 to 3)

Every table built by version 0.1.3, with its path, grain, key and columns. Paths are relative to the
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
| Market keys | `aave_core`, `aave_prime`, `sparklend` (from `config/markets.yaml`). |
| Missing values | Null. In R05 a read that failed is null and named in `failed_reads`. |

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

## Manifests

Every `x.parquet` has `x.parquet.json`:

| Field | Description |
| --- | --- |
| `table`, `path` | Table name and path relative to the data folder |
| `rows`, `columns`, `schema`, `bytes` | Size and layout of the file |
| `sha256` | SHA-256 of the Parquet file |
| `created_utc` | When it was written |
| `code` | Package version, git commit, whether the working tree had uncommitted changes, Python, platform and pyarrow versions |
| `params` | What was asked for: block range, months, boundaries, counts of unknown or failed logs, and, for files read from the endpoint (R01, raw and registry logs, registry, R05), its scheme and host |
| `inputs` | Files read, each with its SHA-256 at the time: for example R02 to R04 list the month's raw logs, the month's R01 file and the address registry |

A file whose manifest is missing, or whose `params` do not match the request, is rebuilt.
`ch1runs checksums` hashes every Parquet file again, stops if any differs from its manifest, and writes
`CHECKSUMS.sha256` in the data folder (`--without-source` leaves out `source/`).

## QA reports

`reports/qa/chunk1_hour_index.md|json`, `chunk2_logs.md|json`, `chunk3_state.md|json`: checks with pass
or fail and summary tables. `reports/qa/decode/<market>/<month>.json`: unknown topics and decoding errors
by contract and topic.
