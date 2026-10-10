"""Data pipeline for Chapter 1: liquidity buffers and run incentives in decentralised lending.

The package rebuilds every input from public Ethereum data. Chunks 1 to 4 cover
the hour index (R01), the lending event logs (R02 to R04) and the hourly
contract state (R05) for Aave v3 Core, Aave v3 Prime and SparkLend, and
Compound v3 (R06, R07) and Sky's savings rates, vaults and balances (R08, R09).
"""

__version__ = "0.2.0"
