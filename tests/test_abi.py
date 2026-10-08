from ch1runs.abi import decode_log, encode_call, parse_event
from ch1runs.events_aave import REGISTRY, ROLES

# Topic hashes of well-known events, as published on Etherscan and in Dune's decoded tables.
KNOWN_TOPICS = {
    "Transfer(address indexed from, address indexed to, uint256 value)":
        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
    "Supply(address indexed reserve, address user, address indexed onBehalfOf, uint256 amount, uint16 indexed referralCode)":
        "0x2b627736bca15cd5381dcf80b0bf11fd197d01a037c52b927a881a10fb73ba61",
    "Withdraw(address indexed reserve, address indexed user, address indexed to, uint256 amount)":
        "0x3115d1449a7b732c986cba18244e897a450f61e1bb8d589cd2e69e6c8924f9f7",
    "Borrow(address indexed reserve, address user, address indexed onBehalfOf, uint256 amount, DataTypes.InterestRateMode interestRateMode, uint256 borrowRate, uint16 indexed referralCode)":
        "0xb3d084820fb1a9decffb176436bd02558d15fac9b0ddfed8c465bc7359d7dce0",
    "Repay(address indexed reserve, address indexed user, address indexed repayer, uint256 amount, bool useATokens)":
        "0xa534c8dbe71f871f9f3530e97a74601fea17b426cae02e1c5aee42c96c784051",
    "LiquidationCall(address indexed collateralAsset, address indexed debtAsset, address indexed user, uint256 debtToCover, uint256 liquidatedCollateralAmount, address liquidator, bool receiveAToken)":
        "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286",
    "ReserveDataUpdated(address indexed reserve, uint256 liquidityRate, uint256 stableBorrowRate, uint256 variableBorrowRate, uint256 liquidityIndex, uint256 variableBorrowIndex)":
        "0x804c9b842b2748a22bb64b345453a3de7ca54a6ca45ce00d415894979e22897a",
    "Upgraded(address indexed implementation)":
        "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b",
}


def test_known_topic_hashes():
    for decl, topic in KNOWN_TOPICS.items():
        assert parse_event(decl).topic0 == topic, decl


def test_enum_is_uint8():
    spec = parse_event(next(d for d in ROLES["pool"] if d.startswith("Borrow(")))
    assert spec.signature == "Borrow(address,address,address,uint256,uint8,uint256,uint16)"


def test_every_declaration_parses_and_roles_have_no_ambiguous_topics():
    for role in REGISTRY.roles():
        seen = {}
        for spec in REGISTRY.specs(role):
            key = (spec.topic0, len(spec.indexed))
            assert key not in seen, (role, spec.signature, seen.get(key))
            seen[key] = spec.signature


def test_decode_supply_round_trip():
    spec = parse_event(next(d for d in ROLES["pool"] if d.startswith("Supply(")))
    reserve, user, obo = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "33" * 20
    topics = [spec.topic0, "0x" + reserve[2:].rjust(64, "0"), "0x" + obo[2:].rjust(64, "0"), "0x" + f"{7:064x}"]
    data = "0x" + user[2:].rjust(64, "0") + f"{10**30:064x}"
    v = decode_log(spec, topics + [None] * 0, data)
    assert v == {"reserve": reserve, "onBehalfOf": obo, "referralCode": 7, "user": user, "amount": 10**30}


def test_decode_dynamic_event():
    decl = next(d for d in ROLES["configurator"] if d.startswith("EModeCategoryAdded("))
    spec = parse_event(decl)
    from eth_abi import encode

    data = "0x" + encode(["uint256", "uint256", "uint256", "address", "string"],
                         [9300, 9500, 10100, "0x" + "44" * 20, "ETH correlated"]).hex()
    v = decode_log(spec, [spec.topic0, "0x" + f"{1:064x}"], data)
    assert v["categoryId"] == 1 and v["label"] == "ETH correlated" and v["oracle"] == "0x" + "44" * 20


def test_encode_call_selector():
    assert encode_call("getReserveData(address)", "0x" + "00" * 20).hex()[:8] == "35ea6a75"
