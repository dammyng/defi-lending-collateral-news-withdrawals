"""Data pipeline for Chapter 1: liquidity buffers and run incentives in decentralised lending.

The package rebuilds every input from public data. Chunks 1 to 5 cover the
hour index (R01), the lending event logs (R02 to R04) and the hourly contract
state (R05) for Aave v3 Core, Aave v3 Prime and SparkLend; Compound v3 (R06,
R07) and Sky's savings rates, vaults and balances (R08, R09); and exchange and
on-chain prices (R10, R11). Chunk 6 adds transaction metadata (R13) from
Google's public BigQuery dataset, checked against the logs read from the chain,
Morpho Blue's borrows (R19), USDC and USDT issuance (part of R12), governance
actions with the incident list (R18), wallet labels (R15), and the transfers
of withdrawn funds out of withdrawers' wallets (the rest of R12, from
BigQuery). Chunk 7 builds the ledger of balance changes (D1), and chunk 8 the
Compound v3 debt beside it, the position spells (D2) and the wallet status with
the pure-supplier status (D3). Chunks 9 and 10 build the pool x hour panel (D4
to D6) and freeze the data (G1); chunk 11's analysis starts in
`ch1runs.analysis`, the code the notebooks in notebooks/ share.
"""

__version__ = "0.30.0"
