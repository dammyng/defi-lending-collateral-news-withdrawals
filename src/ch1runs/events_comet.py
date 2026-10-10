"""Event declarations for Compound v3 (Comet), kept as Solidity text.

Copied from compound-finance/comet, main branch, read on 10 Oct 2026:

* contracts/CometMainInterface.sol: market events (base and collateral flows, liquidations,
  reserves, pauses);
* contracts/CometExtInterface.sol: Approval;
* contracts/Configurator.sol: configuration changes. Every one of them that concerns one market
  names it first (`address indexed cometProxy`), which is how the shared configurator's logs are
  filtered by market.

`AssetConfig` and `Configuration` are structs, written out as ABI tuples in `abi.TYPE_ALIASES`.
Each market is a TransparentUpgradeableProxy, so it also emits the EIP-1967 proxy events.
"""

from __future__ import annotations

from ch1runs.abi import EventRegistry
from ch1runs.events_aave import PROXY

COMET = [
    "Supply(address indexed from, address indexed dst, uint amount)",
    "Transfer(address indexed from, address indexed to, uint amount)",
    "Withdraw(address indexed src, address indexed to, uint amount)",
    "SupplyCollateral(address indexed from, address indexed dst, address indexed asset, uint amount)",
    "TransferCollateral(address indexed from, address indexed to, address indexed asset, uint amount)",
    "WithdrawCollateral(address indexed src, address indexed to, address indexed asset, uint amount)",
    "AbsorbDebt(address indexed absorber, address indexed borrower, uint basePaidOut, uint usdValue)",
    "AbsorbCollateral(address indexed absorber, address indexed borrower, address indexed asset, uint collateralAbsorbed, uint usdValue)",
    "BuyCollateral(address indexed buyer, address indexed asset, uint baseAmount, uint collateralAmount)",
    "PauseAction(bool supplyPaused, bool transferPaused, bool withdrawPaused, bool absorbPaused, bool buyPaused)",
    "WithdrawReserves(address indexed to, uint amount)",
    "Approval(address indexed owner, address indexed spender, uint256 amount)",
]

CONFIGURATOR = [
    "AddAsset(address indexed cometProxy, AssetConfig assetConfig)",
    "CometDeployed(address indexed cometProxy, address indexed newComet)",
    "SetFactory(address indexed cometProxy, address indexed oldFactory, address indexed newFactory)",
    "SetGovernor(address indexed cometProxy, address indexed oldGovernor, address indexed newGovernor)",
    "SetConfiguration(address indexed cometProxy, Configuration oldConfiguration, Configuration newConfiguration)",
    "SetPauseGuardian(address indexed cometProxy, address indexed oldPauseGuardian, address indexed newPauseGuardian)",
    "SetBaseTokenPriceFeed(address indexed cometProxy, address indexed oldBaseTokenPriceFeed, address indexed newBaseTokenPriceFeed)",
    "SetExtensionDelegate(address indexed cometProxy, address indexed oldExt, address indexed newExt)",
    "SetSupplyKink(address indexed cometProxy, uint64 oldKink, uint64 newKink)",
    "SetSupplyPerYearInterestRateSlopeLow(address indexed cometProxy, uint64 oldIRSlopeLow, uint64 newIRSlopeLow)",
    "SetSupplyPerYearInterestRateSlopeHigh(address indexed cometProxy, uint64 oldIRSlopeHigh, uint64 newIRSlopeHigh)",
    "SetSupplyPerYearInterestRateBase(address indexed cometProxy, uint64 oldIRBase, uint64 newIRBase)",
    "SetBorrowKink(address indexed cometProxy, uint64 oldKink, uint64 newKink)",
    "SetBorrowPerYearInterestRateSlopeLow(address indexed cometProxy, uint64 oldIRSlopeLow, uint64 newIRSlopeLow)",
    "SetBorrowPerYearInterestRateSlopeHigh(address indexed cometProxy, uint64 oldIRSlopeHigh, uint64 newIRSlopeHigh)",
    "SetBorrowPerYearInterestRateBase(address indexed cometProxy, uint64 oldIRBase, uint64 newIRBase)",
    "SetStoreFrontPriceFactor(address indexed cometProxy, uint64 oldStoreFrontPriceFactor, uint64 newStoreFrontPriceFactor)",
    "SetBaseTrackingSupplySpeed(address indexed cometProxy, uint64 oldBaseTrackingSupplySpeed, uint64 newBaseTrackingSupplySpeed)",
    "SetBaseTrackingBorrowSpeed(address indexed cometProxy, uint64 oldBaseTrackingBorrowSpeed, uint64 newBaseTrackingBorrowSpeed)",
    "SetBaseMinForRewards(address indexed cometProxy, uint104 oldBaseMinForRewards, uint104 newBaseMinForRewards)",
    "SetBaseBorrowMin(address indexed cometProxy, uint104 oldBaseBorrowMin, uint104 newBaseBorrowMin)",
    "SetTargetReserves(address indexed cometProxy, uint104 oldTargetReserves, uint104 newTargetReserves)",
    "UpdateAsset(address indexed cometProxy, AssetConfig oldAssetConfig, AssetConfig newAssetConfig)",
    "UpdateAssetPriceFeed(address indexed cometProxy, address indexed asset, address oldPriceFeed, address newPriceFeed)",
    "UpdateAssetBorrowCollateralFactor(address indexed cometProxy, address indexed asset, uint64 oldBorrowCF, uint64 newBorrowCF)",
    "UpdateAssetLiquidateCollateralFactor(address indexed cometProxy, address indexed asset, uint64 oldLiquidateCF, uint64 newLiquidateCF)",
    "UpdateAssetLiquidationFactor(address indexed cometProxy, address indexed asset, uint64 oldLiquidationFactor, uint64 newLiquidationFactor)",
    "UpdateAssetSupplyCap(address indexed cometProxy, address indexed asset, uint128 oldSupplyCap, uint128 newSupplyCap)",
]

ROLES = {
    "comet": COMET + PROXY,
    "configurator": CONFIGURATOR,
}

REGISTRY = EventRegistry(ROLES)

# Field names of the two structs, in ABI order (snake_case of the Solidity names).
ASSET_CONFIG_FIELDS = ("asset", "price_feed", "decimals", "borrow_collateral_factor", "liquidate_collateral_factor",
                       "liquidation_factor", "supply_cap")
CONFIGURATION_FIELDS = (
    "governor", "pause_guardian", "base_token", "base_token_price_feed", "extension_delegate",
    "supply_kink", "supply_per_year_interest_rate_slope_low", "supply_per_year_interest_rate_slope_high",
    "supply_per_year_interest_rate_base", "borrow_kink", "borrow_per_year_interest_rate_slope_low",
    "borrow_per_year_interest_rate_slope_high", "borrow_per_year_interest_rate_base", "store_front_price_factor",
    "tracking_index_scale", "base_tracking_supply_speed", "base_tracking_borrow_speed", "base_min_for_rewards",
    "base_borrow_min", "target_reserves", "asset_configs",
)
