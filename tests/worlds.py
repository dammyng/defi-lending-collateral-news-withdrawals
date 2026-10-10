"""Simulated worlds for the offline tests: an Aave market (chunks 2 and 3), a Compound v3 market and
Sky's contracts (chunk 4). Each answers the logs and contract reads the pipeline makes.

The Aave market has two reserves: 'USDC' (old-style rate strategy, later moved to the v3.1
strategy) and 'WETH' (v3.1 strategy). The Compound v3 market lends USDC against two collateral
assets, the second listed during the window. Sky has one savings-rate change each for the Pot and
sUSDS, two live vault types and one not yet onboarded.
"""

from eth_abi import encode

from ch1runs.abi import COMET_ASSET_CONFIG, COMET_CONFIGURATION, parse_event, selector
from ch1runs.events_aave import ROLES
from ch1runs.events_comet import ROLES as COMET_ROLES
from ch1runs.reserveconfig import encode_reserve_configuration
from ch1runs.sky import POT_FILE_TOPIC, SUSDS_FILE, bytes32, topic_bytes32
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, Revert, raw_log, utc, word

U, W = "0x" + "a0" * 20, "0x" + "c0" * 20
AU, DU, AW, DW = ("0x" + x * 20 for x in ("a1", "a2", "c1", "c2"))
S1, S2 = "0x" + "51" * 20, "0x" + "52" * 20
SU = "0x" + "a3" * 20  # USDC's stable debt token (WETH has none)
UNKNOWN = "0x" + "99" * 32
RAY = 10**27


def spec(role, name):
    return next(parse_event(d) for d in ROLES[role] if d.startswith(name + "("))


def topic(addr_or_int):
    return "0x" + word(addr_or_int)


def make_aave_world(settings):
    m = settings.markets["aave_core"]
    chain = FakeChain(utc(2023, 9, 27), days=8)
    c = FakeClient(chain)
    deploy = chain.first + 100
    for a in (m.pool_addresses_provider, m.pool, m.pool_configurator, m.oracle):
        c.code_from[a] = deploy

    def blk(day, hour):
        target = to_unix(utc(2023, *day, hour))
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= target)

    # --- configurator: two listings and one strategy change
    ri = spec("configurator", "ReserveInitialized")
    sc = spec("configurator", "ReserveInterestRateStrategyChanged")
    logs = [
        raw_log(deploy + 10, 0, m.pool_configurator, [ri.topic0, topic(U), topic(AU)],
                "0x" + word(SU) + word(DU) + word(S1)),
        raw_log(deploy + 11, 0, m.pool_configurator, [ri.topic0, topic(W), topic(AW)],
                "0x" + word("0x" + "00" * 20) + word(DW) + word(S2)),
    ]
    change_block = blk((9, 30), 12)
    logs.append(raw_log(change_block, 3, m.pool_configurator, [sc.topic0, topic(U)], "0x" + word(S1) + word(S2)))
    # --- pool, token and rate events in the window
    sup, wd, rdu = spec("pool", "Supply"), spec("pool", "Withdraw"), spec("pool", "ReserveDataUpdated")
    mint, burn = spec("atoken", "Mint"), spec("atoken", "Burn")
    rate = spec("rate_strategy", "RateDataUpdate")
    user = "0x" + "e1" * 20
    b1, b2 = blk((9, 29), 5), blk((10, 1), 7)
    logs += [
        raw_log(b1, 1, m.pool, [sup.topic0, topic(U), topic(user), topic(0)], "0x" + word(user) + word(5_000_000)),
        raw_log(b1, 2, AU, [mint.topic0, topic(user), topic(user)], "0x" + word(5_000_000) + word(0) + word(RAY)),
        raw_log(b1, 3, m.pool, [rdu.topic0, topic(U)], "0x" + "".join(word(x) for x in (3 * 10**25, 0, 5 * 10**25, RAY, RAY))),
        raw_log(b2, 1, m.pool, [wd.topic0, topic(U), topic(user), topic(user)], "0x" + word(2_000_000)),
        raw_log(b2, 2, AU, [burn.topic0, topic(user), topic(user)], "0x" + word(2_000_000) + word(10) + word(RAY)),
        raw_log(b2, 4, S2, [rate.topic0, topic(W)], "0x" + "".join(word(x) for x in (9000, 0, 270, 8000))),
        raw_log(b2, 5, m.pool, [UNKNOWN], "0x"),
    ]
    c.logs = logs

    # --- contract reads
    def ret(types, values):
        return lambda args, block: encode(types, values)

    def address_ret(a):
        return ret(["address"], [a])

    reg = c.register
    reg(m.pool_addresses_provider, selector("getPool()"), address_ret(m.pool))
    reg(m.pool_addresses_provider, selector("getPoolConfigurator()"), address_ret(m.pool_configurator))
    reg(m.pool_addresses_provider, selector("getPriceOracle()"), address_ret(m.oracle))
    reserves = {U: (AU, DU, 6, 10**8), W: (AW, DW, 18, 2500 * 10**8)}
    config = {a: encode_reserve_configuration(ltv_bps=7500, liquidation_threshold_bps=7800,
                                              liquidation_bonus_bps=10450, decimals=d, is_active=True,
                                              borrowing_enabled=True) for a, (_x, _y, d, _p) in reserves.items()}

    def get_reserve_data(args, block):
        a = "0x" + args[12:32].hex()
        strategy = S2 if (a == W or block >= change_block) else S1
        at, dt_, _d, _p = reserves[a]
        return encode(["(uint256,uint128,uint128,uint128,uint128,uint128,uint40,uint16,address,address,address,address,uint128,uint128,uint128)"],
                      [(config[a], RAY, 3 * 10**25, RAY, 5 * 10**25, 0, 1_696_000_000, 0, at,
                        SU if a == U else "0x" + "00" * 20, dt_, strategy, 0, 0, 0)])

    reg(m.pool, selector("getReserveData(address)"), get_reserve_data)
    reg(m.pool, selector("getReserveNormalizedIncome(address)"), lambda a, b: encode(["uint256"], [RAY + 10**22]))
    reg(m.pool, selector("getReserveNormalizedVariableDebt(address)"), lambda a, b: encode(["uint256"], [RAY + 2 * 10**22]))

    def virtual(args, block):
        if "0x" + args[12:32].hex() == W:
            raise ValueError("not in this version")
        return encode(["uint128"], [1_000_000])

    reg(m.pool, selector("getVirtualUnderlyingBalance(address)"), virtual)
    for a, (at, dtk, d, _p) in reserves.items():
        reg(at, selector("scaledTotalSupply()"), ret(["uint256"], [10 * 10**d]))
        reg(dtk, selector("scaledTotalSupply()"), ret(["uint256"], [8 * 10**d]))
        reg(a, selector("balanceOf(address)"), ret(["uint256"], [2 * 10**d]))
        reg(a, selector("symbol()"), ret(["string"], ["USDC" if a == U else "WETH"]))
        reg(a, selector("decimals()"), ret(["uint8"], [d]))
        reg(at, selector("symbol()"), ret(["string"], ["aUSDC" if a == U else "aWETH"]))
        reg(at, selector("decimals()"), ret(["uint8"], [d]))
    reg(SU, selector("totalSupply()"), ret(["uint256"], [10**6]))
    prices = {a: p for a, (_x, _y, _d, p) in reserves.items()}
    reg(m.oracle, selector("BASE_CURRENCY_UNIT()"), ret(["uint256"], [10**8]))
    reg(m.oracle, selector("getAssetPrice(address)"), lambda args, b: encode(["uint256"], [prices["0x" + args[12:32].hex()]]))
    reg(S2, selector("getInterestRateData(address)"),
        ret(["(uint256,uint256,uint256,uint256)"], [(9 * 10**26, 0, 27 * 10**24, 8 * 10**26)]))
    for sig, value in (("OPTIMAL_USAGE_RATIO()", 92 * 10**25), ("getBaseVariableBorrowRate()", 0),
                       ("getVariableRateSlope1()", 4 * 10**25), ("getVariableRateSlope2()", 6 * 10**26)):
        reg(S1, selector(sig), ret(["uint256"], [value]))
    return c, deploy, change_block




# ---------------------------------------------------------------------------- Compound v3

ZERO = "0x" + "00" * 20
CW, CB = "0x" + "c7" * 20, "0x" + "b7" * 20               # collateral: a WETH-like asset, and one listed later
F0, F1, F2 = ("0x" + x * 20 for x in ("f0", "f1", "f2"))   # price feeds: base, CW, CB
IMPL, IMPL2 = "0x" + "1d" * 20, "0x" + "2d" * 20
GOV, GUARDIAN, EXT = ("0x" + x * 20 for x in ("6a", "6b", "6c"))
OTHER_COMET = "0x" + "0c" * 20
USER, LIQUIDATOR = "0x" + "e1" * 20, "0x" + "e9" * 20
ASSET_INFO = "(uint8,address,address,uint64,uint64,uint64,uint64,uint128)"
TOTALS_BASIC = "(uint64,uint64,uint64,uint64,uint104,uint104,uint40,uint8)"
RATES = {"supplyKink": 9 * 10**17, "supplyPerSecondInterestRateBase": 0,
         "supplyPerSecondInterestRateSlopeLow": 1_000_000_000, "supplyPerSecondInterestRateSlopeHigh": 30_000_000_000,
         "borrowKink": 9 * 10**17, "borrowPerSecondInterestRateBase": 300_000_000,
         "borrowPerSecondInterestRateSlopeLow": 1_500_000_000, "borrowPerSecondInterestRateSlopeHigh": 40_000_000_000}
TSB, TBB, RESERVES = 1_000_000 * 10**6, 800_000 * 10**6, 5_000 * 10**6


def comet_spec(role, name):
    return next(parse_event(d) for d in COMET_ROLES[role] if d.startswith(name + "("))


def comet_rate(u, side):
    kink, base = RATES[f"{side}Kink"], RATES[f"{side}PerSecondInterestRateBase"]
    low, high = RATES[f"{side}PerSecondInterestRateSlopeLow"], RATES[f"{side}PerSecondInterestRateSlopeHigh"]
    s = 10**18
    return base + low * u // s if u <= kink else base + low * kink // s + high * (u - kink) // s


def comet_state(block, deploy, pause_block):
    e = block - deploy
    bsi, bbi = 10**15 + e * 10**6, 10**15 + e * 2 * 10**6
    ts, tbw = TSB * bsi // 10**15, TBB * bbi // 10**15
    return {"bsi": bsi, "bbi": bbi, "ts": ts, "tbw": tbw, "u": tbw * 10**18 // ts,
            "flags": 0b100 if block >= pause_block else 0, "bal": ts - tbw + RESERVES}


def make_comet_world(settings, client=None):
    """Compound v3 USDC on a fake chain (or on `client`'s chain). Returns (client, info)."""
    c = client or FakeClient(FakeChain(utc(2023, 9, 27), days=8))
    chain = c.chain
    cfg = settings.comets["comet_usdc"]
    comet, base, conf = cfg.comet, cfg.base_token, cfg.configurator

    def blk(day, hour):
        target = to_unix(utc(2023, *day, hour))
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= target)

    deploy = blk((9, 29), 0) + 150  # about 00:30 on 29 September, inside the test windows
    c.code_from[comet] = deploy

    add_block, pause_block = blk((9, 30), 6), blk((10, 1), 9)
    b1, b2 = blk((9, 29), 4), blk((9, 30), 15)

    def t(a):
        return "0x" + word(a)

    cw_cfg = (CW, F1, 18, 8 * 10**17, 85 * 10**16, 93 * 10**16, 100_000 * 10**18)
    cb_cfg = (CB, F2, 8, 7 * 10**17, 75 * 10**16, 90 * 10**16, 1_000 * 10**8)
    infos = {CW: (0, CW, F1, 10**18, *cw_cfg[3:]), CB: (1, CB, F2, 10**8, *cb_cfg[3:])}
    zero_conf = (ZERO,) * 5 + (0,) * 15 + ([],)
    new_conf = (GOV, GUARDIAN, base, F0, EXT, 9 * 10**17, 31_536_000_000_000_000, 945_000_000_000_000_000, 0,
                9 * 10**17, 47_304_000_000_000_000, 1_261_440_000_000_000_000, 9_460_800_000_000_000, 6 * 10**17,
                10**15, 0, 0, 10**12, 100 * 10**6, 5_000_000 * 10**6, [cw_cfg])
    s = {n: comet_spec("comet", n) for n in ("Upgraded", "AdminChanged", "Supply", "Transfer", "Withdraw",
                                             "SupplyCollateral", "AbsorbDebt", "AbsorbCollateral", "BuyCollateral",
                                             "PauseAction", "WithdrawReserves", "Approval")}
    k = {n: comet_spec("configurator", n) for n in ("SetConfiguration", "AddAsset", "UpdateAssetSupplyCap",
                                                    "SetBorrowKink")}
    gov_moved = parse_event("GovernorTransferred(address indexed oldGovernor, address indexed newGovernor)")
    c.logs += [
        raw_log(deploy, 0, comet, [s["Upgraded"].topic0, t(IMPL)], "0x"),
        raw_log(deploy, 1, comet, [s["AdminChanged"].topic0], "0x" + word(ZERO) + word(GOV)),
        raw_log(deploy + 5, 0, conf, [k["SetConfiguration"].topic0, t(comet)],
                "0x" + encode([COMET_CONFIGURATION] * 2, [zero_conf, new_conf]).hex()),
        raw_log(b1, 0, comet, [s["Supply"].topic0, t(USER), t(USER)], "0x" + word(5_000 * 10**6)),
        raw_log(b1, 1, comet, [s["Transfer"].topic0, t(ZERO), t(USER)], "0x" + word(4_999 * 10**6)),
        raw_log(b1, 2, comet, [s["SupplyCollateral"].topic0, t(USER), t(USER), t(CW)], "0x" + word(2 * 10**18)),
        raw_log(add_block, 0, conf, [k["AddAsset"].topic0, t(comet)], "0x" + encode([COMET_ASSET_CONFIG], [cb_cfg]).hex()),
        raw_log(add_block, 1, conf, [k["UpdateAssetSupplyCap"].topic0, t(comet), t(CW)],
                "0x" + word(100_000 * 10**18) + word(150_000 * 10**18)),
        raw_log(add_block, 2, conf, [k["SetBorrowKink"].topic0, t(comet)], "0x" + word(9 * 10**17) + word(92 * 10**16)),
        raw_log(add_block, 3, conf, [k["SetBorrowKink"].topic0, t(OTHER_COMET)], "0x" + word(1) + word(2)),
        raw_log(add_block, 4, conf, [gov_moved.topic0, t(GOV), t(LIQUIDATOR)], "0x"),
        raw_log(add_block, 5, comet, [s["Upgraded"].topic0, t(IMPL2)], "0x"),
        raw_log(b2, 0, comet, [s["Withdraw"].topic0, t(USER), t(USER)], "0x" + word(1_000 * 10**6)),
        raw_log(b2, 1, comet, [s["Transfer"].topic0, t(USER), t(ZERO)], "0x" + word(1_000 * 10**6)),
        raw_log(b2, 2, comet, [s["AbsorbDebt"].topic0, t(LIQUIDATOR), t(USER)], "0x" + word(700 * 10**6) + word(700 * 10**8)),
        raw_log(b2, 3, comet, [s["AbsorbCollateral"].topic0, t(LIQUIDATOR), t(USER), t(CW)],
                "0x" + word(10**18) + word(2_500 * 10**8)),
        raw_log(b2, 4, comet, [s["BuyCollateral"].topic0, t(LIQUIDATOR), t(CW)], "0x" + word(2_400 * 10**6) + word(10**18)),
        raw_log(pause_block, 0, comet, [s["PauseAction"].topic0],
                "0x" + word(False) + word(False) + word(True) + word(False) + word(False)),
        raw_log(pause_block, 1, comet, [s["WithdrawReserves"].topic0, t(GOV)], "0x" + word(100 * 10**6)),
        raw_log(pause_block, 2, comet, [s["Approval"].topic0, t(USER), t(LIQUIDATOR)], "0x" + word(2**256 - 1)),
        raw_log(pause_block, 3, comet, [UNKNOWN], "0x"),
    ]

    def ret(types, values):
        return lambda args, block: encode(types, values)

    def arg_address(args):
        return "0x" + args[12:32].hex()

    def st(block):
        return comet_state(block, deploy, pause_block)

    def info_by_address(args, block):
        asset = arg_address(args)
        if asset == CB and block < add_block:
            raise Revert(selector("BadAsset()"))
        return encode([ASSET_INFO], [infos[asset]])

    def totals_collateral(args, block):
        asset = arg_address(args)
        amount = 1_000 * 10**18 if asset == CW else (5 * 10**8 if block >= add_block else 0)
        return encode(["uint128", "uint128"], [amount, 0])

    reg = c.register
    reg(comet, selector("baseToken()"), ret(["address"], [base]))
    reg(comet, selector("numAssets()"), ret(["uint8"], [2]))
    reg(comet, selector("getAssetInfo(uint8)"),
        lambda a, b: encode([ASSET_INFO], [infos[(CW, CB)[int.from_bytes(a[:32], "big")]]]))
    reg(comet, selector("symbol()"), ret(["string"], ["cUSDCv3"]))
    reg(comet, selector("baseScale()"), ret(["uint256"], [10**6]))
    reg(comet, selector("totalsBasic()"), lambda a, b: encode(
        [TOTALS_BASIC], [(st(b)["bsi"], st(b)["bbi"], 10**15, 10**15, TSB, TBB, chain.timestamp(b), st(b)["flags"])]))
    reg(comet, selector("totalSupply()"), lambda a, b: encode(["uint256"], [st(b)["ts"]]))
    reg(comet, selector("totalBorrow()"), lambda a, b: encode(["uint256"], [st(b)["tbw"]]))
    reg(comet, selector("getUtilization()"), lambda a, b: encode(["uint256"], [st(b)["u"]]))
    reg(comet, selector("getReserves()"), ret(["int256"], [RESERVES]))
    reg(comet, selector("targetReserves()"), ret(["uint256"], [5_000_000 * 10**6]))
    reg(comet, selector("baseTokenPriceFeed()"), ret(["address"], [F0]))
    for name, value in RATES.items():
        reg(comet, selector(name + "()"), ret(["uint256"], [value]))
    reg(comet, selector("getSupplyRate(uint256)"),
        lambda a, b: encode(["uint64"], [comet_rate(int.from_bytes(a[:32], "big"), "supply")]))
    reg(comet, selector("getBorrowRate(uint256)"),
        lambda a, b: encode(["uint64"], [comet_rate(int.from_bytes(a[:32], "big"), "borrow")]))
    prices = {F0: 10**8, F1: 2_500 * 10**8, F2: 60_000 * 10**8}
    reg(comet, selector("getPrice(address)"), lambda a, b: encode(["uint256"], [prices[arg_address(a)]]))
    reg(comet, selector("getAssetInfoByAddress(address)"), info_by_address)
    reg(comet, selector("totalsCollateral(address)"), totals_collateral)
    reg(base, selector("balanceOf(address)"), lambda a, b: encode(["uint256"], [st(b)["bal"]]))
    for token, sym, dec in ((base, "USDC", 6), (CW, "WETH", 18), (CB, "WBTC", 8)):
        reg(token, selector("symbol()"), ret(["string"], [sym]))
        reg(token, selector("decimals()"), ret(["uint8"], [dec]))
    return c, {"comet": comet, "configurator": conf, "deploy": deploy, "add_block": add_block,
               "pause_block": pause_block, "b1": b1, "b2": b2}


# ---------------------------------------------------------------------------- Sky

DSR_5, DSR_8 = 1000000001547125957863212448, 1000000002440418608258400030  # 5% and 8% a year
SSR_65, SSR_7 = 1000000001996917783620820123, 1000000002145441671308778766  # about 6.5% and 7% a year
CALLER = "0x" + "be" * 20
PLAN = "0x" + "9a" * 20
SKY_ILKS = {"DIRECT-SPARK-DAI": (600_000_000 * 10**18, RAY, 0, 1_000_000_000 * 10**45, 0),
            "ALLOCATOR-SPARK-A": (2_000_000_000 * 10**18, 105 * 10**25, 0, 5_000_000_000 * 10**45, 0)}


def add_alm_supply(settings, client, block):
    """The Spark Liquidity Layer's proxy receives aUSDC (a mint: Transfer from the zero address)."""
    alm = settings.sky.holders["alm_proxy"]
    tr = spec("atoken", "Transfer")
    client.logs.append(raw_log(block, 30, AU, [tr.topic0, topic(ZERO), topic(alm)], "0x" + word(3_000_000 * 10**6)))
    client.register(AU, selector("balanceOf(address)"), lambda a, b: encode(
        ["uint256"], [3_000_000 * 10**6 if "0x" + a[12:32].hex() == alm and b >= block else 0]))
    return alm


def add_sky_world(settings, client, dsr_block, ssr_block):
    """Pot and sUSDS with one rate change each; the Vat, AutoLine and D3M hub; the urns' ilk() getters."""
    sky, chain, reg = settings.sky, client.chain, client.register
    susds_from = chain.first + 50

    def ret(types, values):
        return lambda args, block: encode(types, values)

    def susds(fn):
        return lambda a, b: encode(["uint256"], [fn(b)]) if b >= susds_from else b""  # no code yet: empty answer

    def name(args):
        return args[:32].rstrip(b"\0").decode()

    reg(sky.pot, selector("dsr()"), lambda a, b: encode(["uint256"], [DSR_5 if b < dsr_block else DSR_8]))
    reg(sky.pot, selector("chi()"), lambda a, b: encode(["uint256"], [11 * 10**26 + b]))
    reg(sky.pot, selector("rho()"), lambda a, b: encode(["uint256"], [chain.timestamp(b)]))
    reg(sky.susds, selector("ssr()"), susds(lambda b: SSR_65 if b < ssr_block else SSR_7))
    reg(sky.susds, selector("chi()"), susds(lambda b: 105 * 10**25))
    reg(sky.susds, selector("rho()"), susds(chain.timestamp))
    urns = {i.ilk: i.urn for i in sky.ilks}

    def urn(args, block):
        ilk, who = name(args), "0x" + args[44:64].hex()
        art = SKY_ILKS.get(ilk, (0,))[0] if who == urns.get(ilk) else 0
        return encode(["uint256", "uint256"], [0, art])

    reg(sky.vat, selector("ilks(bytes32)"),
        lambda a, b: encode(["uint256"] * 5, list(SKY_ILKS.get(name(a), (0,) * 5))))
    reg(sky.vat, selector("urns(bytes32,address)"), urn)
    reg(sky.auto_line, selector("ilks(bytes32)"), lambda a, b: encode(
        ["uint256"] * 5, [2_000_000_000 * 10**45, 100_000_000 * 10**45, 86400, 0, 0] if name(a) in SKY_ILKS
        else [0] * 5))
    reg(sky.d3m_hub, selector("ilks(bytes32)"), lambda a, b: encode(
        ["address", "address", "uint256", "uint256", "uint256"], [urns.get(name(a), ZERO), PLAN, 0, 0, 0]))
    for i in sky.ilks:
        reg(i.urn, selector("ilk()"), ret(["bytes32"], [bytes32(i.ilk)]))

    note = "0x" + word(0x20) + word(224) + "00" * 224  # LogNote's payload (the call data); not used
    drip = "0x" + selector("drip()").hex() + "00" * 28
    vow = "0x" + selector("file(bytes32,address)").hex() + "00" * 28
    client.logs += [
        raw_log(dsr_block, 7, sky.pot, [drip, "0x" + word(CALLER), "0x" + "00" * 32, "0x" + "00" * 32], note),
        raw_log(dsr_block, 8, sky.pot, [POT_FILE_TOPIC, "0x" + word(CALLER), topic_bytes32("dsr"), "0x" + word(DSR_8)],
                note),
        raw_log(dsr_block, 9, sky.pot, [vow, "0x" + word(CALLER), topic_bytes32("vow"), "0x" + word(CALLER)], note),
        raw_log(ssr_block, 7, sky.susds, [SUSDS_FILE.topic0, topic_bytes32("ssr")], "0x" + word(SSR_7)),
    ]
