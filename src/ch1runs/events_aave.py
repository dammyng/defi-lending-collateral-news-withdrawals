"""Event declarations for the Aave v3 family (Aave Core, Aave Prime, SparkLend).

Copied from the protocol interfaces and kept as Solidity text. The union of
versions is listed because the window spans several upgrades:

* aave/aave-v3-core (v3.0.x): contracts/interfaces/IPool.sol, IPoolConfigurator.sol,
  IScaledBalanceToken.sol, IAToken.sol, IStableDebtToken.sol, IPoolAddressesProvider.sol
* aave-dao/aave-v3-origin tag v3.3.0 and main (v3.1 onwards):
  src/contracts/interfaces/IPool.sol, IPoolConfigurator.sol, IDefaultInterestRateStrategyV2.sol,
  IAaveOracle.sol

Read on 7 Oct 2026. An enum parameter (DataTypes.InterestRateMode) is ABI-encoded
as uint8. Logs whose topic matches none of these are kept in source/ and
counted by `ch1runs qa logs`, so an omission shows up instead of vanishing.
"""

from __future__ import annotations

from ch1runs.abi import EventRegistry

POOL = [
    "MintUnbacked(address indexed reserve, address user, address indexed onBehalfOf, uint256 amount, uint16 indexed referralCode)",
    "BackUnbacked(address indexed reserve, address indexed backer, uint256 amount, uint256 fee)",
    "Supply(address indexed reserve, address user, address indexed onBehalfOf, uint256 amount, uint16 indexed referralCode)",
    "Withdraw(address indexed reserve, address indexed user, address indexed to, uint256 amount)",
    "Borrow(address indexed reserve, address user, address indexed onBehalfOf, uint256 amount, DataTypes.InterestRateMode interestRateMode, uint256 borrowRate, uint16 indexed referralCode)",
    "Repay(address indexed reserve, address indexed user, address indexed repayer, uint256 amount, bool useATokens)",
    "SwapBorrowRateMode(address indexed reserve, address indexed user, DataTypes.InterestRateMode interestRateMode)",
    "IsolationModeTotalDebtUpdated(address indexed asset, uint256 totalDebt)",
    "UserEModeSet(address indexed user, uint8 categoryId)",
    "ReserveUsedAsCollateralEnabled(address indexed reserve, address indexed user)",
    "ReserveUsedAsCollateralDisabled(address indexed reserve, address indexed user)",
    "RebalanceStableBorrowRate(address indexed reserve, address indexed user)",
    "FlashLoan(address indexed target, address initiator, address indexed asset, uint256 amount, DataTypes.InterestRateMode interestRateMode, uint256 premium, uint16 indexed referralCode)",
    "LiquidationCall(address indexed collateralAsset, address indexed debtAsset, address indexed user, uint256 debtToCover, uint256 liquidatedCollateralAmount, address liquidator, bool receiveAToken)",
    "ReserveDataUpdated(address indexed reserve, uint256 liquidityRate, uint256 stableBorrowRate, uint256 variableBorrowRate, uint256 liquidityIndex, uint256 variableBorrowIndex)",
    "MintedToTreasury(address indexed reserve, uint256 amountMinted)",
    "DeficitCreated(address indexed user, address indexed debtAsset, uint256 amountCreated)",
    "DeficitCovered(address indexed reserve, address caller, uint256 amountCovered)",
    "PositionManagerApproved(address indexed user, address indexed positionManager)",
    "PositionManagerRevoked(address indexed user, address indexed positionManager)",
]

CONFIGURATOR = [
    "ReserveInitialized(address indexed asset, address indexed aToken, address stableDebtToken, address variableDebtToken, address interestRateStrategyAddress)",
    "ReserveBorrowing(address indexed asset, bool enabled)",
    "ReserveFlashLoaning(address indexed asset, bool enabled)",
    "PendingLtvChanged(address indexed asset, uint256 ltv)",
    "CollateralConfigurationChanged(address indexed asset, uint256 ltv, uint256 liquidationThreshold, uint256 liquidationBonus)",
    "ReserveStableRateBorrowing(address indexed asset, bool enabled)",
    "ReserveActive(address indexed asset, bool active)",
    "ReserveFrozen(address indexed asset, bool frozen)",
    "ReservePaused(address indexed asset, bool paused)",
    "ReserveDropped(address indexed asset)",
    "ReserveFactorChanged(address indexed asset, uint256 oldReserveFactor, uint256 newReserveFactor)",
    "BorrowCapChanged(address indexed asset, uint256 oldBorrowCap, uint256 newBorrowCap)",
    "SupplyCapChanged(address indexed asset, uint256 oldSupplyCap, uint256 newSupplyCap)",
    "LiquidationProtocolFeeChanged(address indexed asset, uint256 oldFee, uint256 newFee)",
    "LiquidationGracePeriodChanged(address indexed asset, uint40 gracePeriodUntil)",
    "LiquidationGracePeriodDisabled(address indexed asset)",
    "UnbackedMintCapChanged(address indexed asset, uint256 oldUnbackedMintCap, uint256 newUnbackedMintCap)",
    "EModeAssetCategoryChanged(address indexed asset, uint8 oldCategoryId, uint8 newCategoryId)",
    "AssetCollateralInEModeChanged(address indexed asset, uint8 categoryId, bool collateral)",
    "AssetBorrowableInEModeChanged(address indexed asset, uint8 categoryId, bool borrowable)",
    "AssetLtvzeroInEModeChanged(address indexed asset, uint8 categoryId, bool ltvzero)",
    "EModeCategoryAdded(uint8 indexed categoryId, uint256 ltv, uint256 liquidationThreshold, uint256 liquidationBonus, address oracle, string label)",
    "EModeCategoryIsolationChanged(uint8 indexed categoryId, bool isolated)",
    "ReserveInterestRateStrategyChanged(address indexed asset, address oldStrategy, address newStrategy)",
    "ReserveInterestRateDataChanged(address indexed asset, address indexed strategy, bytes data)",
    "ATokenUpgraded(address indexed asset, address indexed proxy, address indexed implementation)",
    "StableDebtTokenUpgraded(address indexed asset, address indexed proxy, address indexed implementation)",
    "VariableDebtTokenUpgraded(address indexed asset, address indexed proxy, address indexed implementation)",
    "DebtCeilingChanged(address indexed asset, uint256 oldDebtCeiling, uint256 newDebtCeiling)",
    "SiloedBorrowingChanged(address indexed asset, bool oldState, bool newState)",
    "BridgeProtocolFeeUpdated(uint256 oldBridgeProtocolFee, uint256 newBridgeProtocolFee)",
    "FlashloanPremiumTotalUpdated(uint128 oldFlashloanPremiumTotal, uint128 newFlashloanPremiumTotal)",
    "FlashloanPremiumToProtocolUpdated(uint128 oldFlashloanPremiumToProtocol, uint128 newFlashloanPremiumToProtocol)",
    "BorrowableInIsolationChanged(address asset, bool borrowable)",
]

PROVIDER = [
    "MarketIdSet(string indexed oldMarketId, string indexed newMarketId)",
    "PoolUpdated(address indexed oldAddress, address indexed newAddress)",
    "PoolConfiguratorUpdated(address indexed oldAddress, address indexed newAddress)",
    "PriceOracleUpdated(address indexed oldAddress, address indexed newAddress)",
    "ACLManagerUpdated(address indexed oldAddress, address indexed newAddress)",
    "ACLAdminUpdated(address indexed oldAddress, address indexed newAddress)",
    "PriceOracleSentinelUpdated(address indexed oldAddress, address indexed newAddress)",
    "PoolDataProviderUpdated(address indexed oldAddress, address indexed newAddress)",
    "ProxyCreated(bytes32 indexed id, address indexed proxyAddress, address indexed implementationAddress)",
    "AddressSet(bytes32 indexed id, address indexed oldAddress, address indexed newAddress)",
    "AddressSetAsProxy(bytes32 indexed id, address indexed proxyAddress, address oldImplementationAddress, address indexed newImplementationAddress)",
    "OwnershipTransferred(address indexed previousOwner, address indexed newOwner)",
]

ORACLE = [
    "BaseCurrencySet(address indexed baseCurrency, uint256 baseCurrencyUnit)",
    "AssetSourceUpdated(address indexed asset, address indexed source)",
    "FallbackOracleUpdated(address indexed fallbackOracle)",
]

RATE_STRATEGY = [
    "RateDataUpdate(address indexed reserve, uint256 optimalUsageRatio, uint256 baseVariableBorrowRate, uint256 variableRateSlope1, uint256 variableRateSlope2)",
]

# aTokens and variable debt tokens (IScaledBalanceToken, IAToken, ICreditDelegationToken, IERC20).
SCALED_TOKEN = [
    "Transfer(address indexed from, address indexed to, uint256 value)",
    "Approval(address indexed owner, address indexed spender, uint256 value)",
    "Mint(address indexed caller, address indexed onBehalfOf, uint256 value, uint256 balanceIncrease, uint256 index)",
    "Burn(address indexed from, address indexed target, uint256 value, uint256 balanceIncrease, uint256 index)",
    "BalanceTransfer(address indexed from, address indexed to, uint256 value, uint256 index)",
    "Initialized(address indexed underlyingAsset, address indexed pool, address treasury, address incentivesController, uint8 aTokenDecimals, string aTokenName, string aTokenSymbol, bytes params)",
    "Initialized(address indexed underlyingAsset, address indexed pool, address incentivesController, uint8 debtTokenDecimals, string debtTokenName, string debtTokenSymbol, bytes params)",
    "BorrowAllowanceDelegated(address indexed fromUser, address indexed toUser, address indexed asset, uint256 amount)",
]

# GHO's own aToken and variable debt token on Aave Core (aave/gho-core, main branch:
# IGhoAToken.sol, IGhoVariableDebtToken.sol, IGhoFacilitator.sol; read on 7 Oct 2026).
GHO_TOKEN = [
    "VariableDebtTokenSet(address indexed variableDebtToken)",
    "ATokenSet(address indexed aToken)",
    "DiscountRateStrategyUpdated(address indexed oldDiscountRateStrategy, address indexed newDiscountRateStrategy)",
    "DiscountTokenUpdated(address indexed oldDiscountToken, address indexed newDiscountToken)",
    "DiscountPercentUpdated(address indexed user, uint256 oldDiscountPercent, uint256 indexed newDiscountPercent)",
    "FeesDistributedToTreasury(address indexed ghoTreasury, address indexed asset, uint256 amount)",
    "GhoTreasuryUpdated(address indexed oldGhoTreasury, address indexed newGhoTreasury)",
]

# Stable debt tokens (v3.0 to v3.1; removed in v3.2).
STABLE_DEBT_TOKEN = [
    "Transfer(address indexed from, address indexed to, uint256 value)",
    "Approval(address indexed owner, address indexed spender, uint256 value)",
    "Mint(address indexed user, address indexed onBehalfOf, uint256 amount, uint256 currentBalance, uint256 balanceIncrease, uint256 newRate, uint256 avgStableRate, uint256 newTotalSupply)",
    "Burn(address indexed from, uint256 amount, uint256 currentBalance, uint256 balanceIncrease, uint256 avgStableRate, uint256 newTotalSupply)",
    "Initialized(address indexed underlyingAsset, address indexed pool, address incentivesController, uint8 debtTokenDecimals, string debtTokenName, string debtTokenSymbol, bytes params)",
    "BorrowAllowanceDelegated(address indexed fromUser, address indexed toUser, address indexed asset, uint256 amount)",
]

# Emitted by upgradeable proxies of every role (EIP-1967, OpenZeppelin Initializable).
PROXY = [
    "Upgraded(address indexed implementation)",
    "AdminChanged(address previousAdmin, address newAdmin)",
    "Initialized(uint8 version)",
    "Initialized(uint64 version)",
]

ROLES = {
    "pool": POOL + PROXY,
    "configurator": CONFIGURATOR + PROXY,
    "provider": PROVIDER,
    "oracle": ORACLE,
    "rate_strategy": RATE_STRATEGY + PROXY,
    "atoken": SCALED_TOKEN + GHO_TOKEN + PROXY,
    "vdebt": SCALED_TOKEN + GHO_TOKEN + PROXY,
    "sdebt": STABLE_DEBT_TOKEN + PROXY,
}

# Which R-table each role's events go to.
TOKEN_ROLES = {"atoken", "vdebt", "sdebt"}
CONFIG_ROLES = {"configurator", "provider", "oracle", "rate_strategy"}

REGISTRY = EventRegistry(ROLES)
