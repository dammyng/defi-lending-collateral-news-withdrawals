"""The simulated world of chunk 5's tests: two days in January 2024 on a fake chain, with Uniswap v3 and v4, Curve
and Balancer v2 and v3 pools, rate getters, Aave's adapter, a Pendle market and a Chainlink feed (all at their real
addresses), plus exchange minutes and oracle prices written straight into R10 and R05. (Uniswap v4 came later; the
tests put it in January 2024 too.)"""

import dataclasses
import datetime as dt
import math

import pyarrow as pa
from eth_abi import decode as abi_decode
from eth_abi import encode
from eth_utils import keccak

from ch1runs.abi import selector
from ch1runs.prices_balancer import (
    POOL_REGISTERED,
    POOL_REGISTERED_DATA,
    TOKENS_REGISTERED,
    build_balancer_month,
    build_balancer_sources,
)
from ch1runs.prices_cex import R10
from ch1runs.prices_cex import _table as r10_table
from ch1runs.prices_onchain import (
    ANSWER_UPDATED,
    NATIVE,
    TRANSFER_TOPIC,
    build_chainlink_month,
    build_onchain_month,
    build_price_sources,
)
from ch1runs.prices_uniswap_v4 import (
    INITIALIZE,
    MODIFY_LIQUIDITY,
    build_uniswap_v4_month,
    build_uniswap_v4_sources,
    sqrt_price_at_tick,
)
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, Revert, raw_log, utc, word

WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
WBTC = "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599"
USDE = "0x4c9edd5852cd905f086c759e8383e09bff1e68b3"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
USDT = "0xdac17f958d2ee523a2206206994597c13d831ec7"
LUSD = "0x5f98805a4e8be255a32880fdec7f6728c6568ba0"
WSTETH = "0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0"
RSETH = "0xa1290d69c65a6fe4df752f95823fae25cb99e5a7"
CBBTC = "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf"
PT = "0x9f56094c450763769ba0ea9fe2876070c0fd5f77"  # PT-sUSDE-25SEP2025
FACTORY = "0x1f98431c8ad98523631ae4a59f267346ea31f984"
METAREG = "0xf98b45fa17de75fb1ad0e7afd971b0ca00e379fc"
AAVE_ORACLE = "0x54586be62e3c3580375ae3723c145253060ca0c2"
ETH_USD = "0x5f4ec3df9cbd43714fe2740f5e3616155c5b8419"
UNI_WST, UNI_WST_DUST, CURVE_WST, UNI_CB, UNI_STABLE, CURVE_META, UNI_FLIP = ("0x" + x * 20 for x in
                                                                              ("a1", "a2", "a3", "a4", "a5", "a6", "a7"))
MIN_SQRT_RATIO = 4295128739  # Uniswap v3's lowest price
ADAPTER, SY, YT, MARKET, ROUTER, LP = ("0x" + x * 20 for x in ("b1", "b2", "b3", "b4", "b5", "b6"))
AGG1, AGG2 = "0x" + "c1" * 20, "0x" + "c2" * 20
EXPIRY = to_unix(utc(2024, 9, 25))
LN_RATE = 10 * 10**16  # ln(1 + implied rate) = 0.10
ZERO = "0x" + "00" * 20
# token balances held by the pools, in token units ("ETH" is native ether)
BALANCES = {(WETH, UNI_WST): 20_000, (WSTETH, UNI_WST): 15_000, (WETH, UNI_WST_DUST): 10, (WSTETH, UNI_WST_DUST): 5,
            ("ETH", CURVE_WST): 50_000, (WSTETH, CURVE_WST): 30_000, (WBTC, UNI_CB): 300, (CBBTC, UNI_CB): 250,
            (USDC, UNI_STABLE): 40_000_000, (USDT, UNI_STABLE): 35_000_000, (LUSD, CURVE_META): 5_000_000}
# Balancer, at its real addresses; pools, Aave's WETH and USDC wrappers and an unrelated token at made-up ones
BAL_V2_VAULT = "0xba12222222228d8ba445958a75a0704d566bf2c8"
BAL_QUERIES = "0xe39b5e3b6d74016b2f6a9673d7d7493b6df549d5"
BAL_V3_VAULT = "0xba1333333333a1ba1108e8412f11850a5c319ba9"
BAL_V3_ROUTER = "0x5c6fb490bdfd3246eb0bb062c168decaf4bd9fdd"
BAL2_RS, BAL2_DUST, BAL2_OTHER, BAL3_RS, BAL3_WST, WAWETH, XYZ, V3_FACTORY = (
    "0x" + x * 20 for x in ("d1", "d2", "d3", "d4", "d5", "d6", "d7", "d8"))
BAL2_STABLE, BAL2_CBW, BAL3_USD, WAUSDC = ("0x" + x * 20 for x in ("e2", "e3", "e4", "e5"))
WRAPPER_RATES = {WAWETH: 1.02, WAUSDC: 1.1}  # WETH per waEthWETH, USDC per waEthUSDC
# v2 pools by id: the pool's address, then its specialisation and a nonce; the composable pool lists its own token
V2_TOKENS = {BAL2_RS: [BAL2_RS, RSETH, WETH], BAL2_DUST: [RSETH, WETH], BAL2_OTHER: [USDC, XYZ],
             BAL2_STABLE: [LUSD, USDC, USDT], BAL2_CBW: [CBBTC, WSTETH]}
V3_TOKENS = {BAL3_RS: [RSETH, WAWETH], BAL3_WST: [WSTETH, WETH], BAL3_USD: [USDT, WAUSDC]}
BAL_BALANCES = {(BAL2_RS, RSETH): 8_000, (BAL2_RS, WETH): 9_000, (BAL2_DUST, RSETH): 0.5, (BAL2_DUST, WETH): 0.6,
                (BAL2_OTHER, USDC): 1_000, (BAL2_OTHER, XYZ): 1_000, (BAL2_STABLE, LUSD): 2_000_000,
                (BAL2_STABLE, USDC): 1_000_000, (BAL2_STABLE, USDT): 1_000_000, (BAL2_CBW, CBBTC): 10,
                (BAL2_CBW, WSTETH): 100, (BAL3_RS, RSETH): 3_000, (BAL3_RS, WAWETH): 2_900, (BAL3_WST, WSTETH): 5_000,
                (BAL3_WST, WETH): 5_850, (BAL3_USD, USDT): 3_000_000, (BAL3_USD, WAUSDC): 2_800_000}
# what one unit of a token buys of another in each pool, in token units
BAL_QUOTES = {(BAL2_RS, RSETH, WETH): 1.035, (BAL2_DUST, RSETH, WETH): 1.03, (BAL2_STABLE, LUSD, USDC): 0.998,
              (BAL2_STABLE, LUSD, USDT): 0.998, (BAL2_STABLE, USDC, USDT): 1.0001, (BAL2_STABLE, USDT, USDC): 0.9999,
              (BAL3_RS, RSETH, WAWETH): 1.036 / 1.02, (BAL3_WST, WSTETH, WETH): 1.1695,
              (BAL3_USD, USDT, WAUSDC): 1.0002 / 1.1}
BAL_FEES = {BAL2_RS: 4 * 10**14, BAL2_DUST: 3 * 10**15, BAL2_OTHER: 10**16, BAL2_STABLE: 10**14,
            BAL2_CBW: 3 * 10**15, BAL3_RS: 10**14, BAL3_WST: 5 * 10**13, BAL3_USD: 2 * 10**13}
DECIMALS = {WSTETH: 18, RSETH: 18, CBBTC: 8, WETH: 18, WBTC: 8, PT: 18, USDC: 6, USDT: 6, LUSD: 18, "ETH": 18,
            WAWETH: 18, XYZ: 18, WAUSDC: 6}
# Uniswap v4, at its real addresses; a hook at a made-up one whose last bits allow beforeSwap only
V4_MANAGER = "0x000000000004444c5dc75cb358380d2e3de08a90"
V4_STATE_VIEW = "0x7ffe42c4a5deea5b0fec41c94c136cf115597227"
V4_HOOK = "0x" + "f0" * 19 + "80"


def v4_id(currency0: str, currency1: str, fee: int, spacing: int, hooks: str = "0x" + "00" * 20) -> str:
    """A v4 pool's id: the hash of its key, as the PoolManager computes it."""
    return "0x" + keccak(encode(["address", "address", "uint24", "int24", "address"],
                                [currency0, currency1, fee, spacing, hooks])).hex()


ETH0 = "0x" + "00" * 20  # native ether in v4
V4_RS = v4_id(ETH0, RSETH, 500, 10)               # rsETH against native ether: kept
V4_RS_EMPTY = v4_id(ETH0, RSETH, 3000, 60)        # initialised, never funded
V4_RS_HOOKED = v4_id(ETH0, RSETH, 500, 10, V4_HOOK)  # a hook: left out
V4_CB = v4_id(ETH0, CBBTC, 3000, 60)              # cbBTC lists WETH, not ETH: native ether stands for it; small
V4_WST = v4_id(WSTETH, WETH, 100, 10)             # against the WETH token, from noon on 1 January: kept
V4_USDC = v4_id(ETH0, USDC, 500, 10)              # two tokens of the study, but USDC is not priced against ether
V4_XYZ = v4_id(ETH0, XYZ, 3000, 60)               # a token outside the study: never fetched
# key (currency0, currency1, fee, spacing, hooks) and price (currency1 per currency0, in token units)
V4_KEYS = {V4_RS: (ETH0, RSETH, 500, 10, ETH0, 1 / 1.037), V4_RS_EMPTY: (ETH0, RSETH, 3000, 60, ETH0, 1 / 1.04),
           V4_RS_HOOKED: (ETH0, RSETH, 500, 10, V4_HOOK, 1 / 1.037), V4_CB: (ETH0, CBBTC, 3000, 60, ETH0, 1 / 21),
           V4_WST: (WSTETH, WETH, 100, 10, ETH0, 1.1695), V4_USDC: (ETH0, USDC, 500, 10, ETH0, 2000.0),
           V4_XYZ: (ETH0, XYZ, 3000, 60, ETH0, 0.5)}


def pool_id(pool: str, nonce: int) -> str:
    return pool + "0000" + f"{nonce:020x}"


def sqrt_x96(price_raw: float) -> int:
    return int(math.sqrt(price_raw) * 2**96)


def tick_at(sqrt_price: int) -> int:
    """The largest tick whose sqrt price is at most `sqrt_price` (TickMath.getTickAtSqrtPrice)."""
    t = math.floor(math.log((sqrt_price / 2**96) ** 2) / math.log(1.0001))
    while sqrt_price_at_tick(t + 1) <= sqrt_price:
        t += 1
    while sqrt_price_at_tick(t) > sqrt_price:
        t -= 1
    return t


def v4_sqrt_price(pool: str) -> int:
    c0, c1, _fee, _spacing, _hooks, price = V4_KEYS[pool]
    return sqrt_x96(price * 10 ** DECIMALS.get(c1, 18) / 10 ** DECIMALS.get(c0, 18))


def _arg(args: bytes, i: int) -> str:
    return "0x" + args[32 * i + 12 : 32 * (i + 1)].hex()


def make_world(settings, store, price_start: dt.date = dt.date(2024, 1, 1), flip: bool = False):
    """Two days in January 2024: wstETH on a Uniswap v3 pool (and a dust one) and a Curve pool against native
    ether; cbBTC against WBTC; one USDC/USDT pool that quotes each against the other; a LUSD metapool that
    quotes LUSD against the base pool's USDC and USDT; rsETH's rate from Aave's adapter; a Pendle market for
    one PT; the ETH / USD feed; and Balancer pools (`add_balancer`). With `flip`, a third wstETH/WETH pool, the
    deepest when the sources are sampled, that sits at Uniswap's lowest price with one side empty from 09:00 to
    19:00 on 1 January and holds about $4,000 from 19:00 to midnight."""
    # the study's own no-market declarations (config/prices.yaml) are left out: a test that needs one declares it
    prices = dataclasses.replace(settings.prices, start=price_start, no_market=(),
                                 chainlink=tuple(f for f in settings.prices.chainlink if f.key == "eth_usd"))
    s = dataclasses.replace(settings, markets={}, comets={}, history_start=dt.date(2024, 1, 1),
                            comet_history_start=None, state_start=dt.date(2024, 1, 1),
                            extraction_end=dt.date(2024, 1, 2), prices=prices)
    client = FakeClient(FakeChain(utc(2023, 12, 31), days=4))
    chain, reg = client.chain, client.register
    born = chain.first + 10
    for a in (UNI_WST, UNI_WST_DUST, CURVE_WST, UNI_CB, UNI_STABLE, CURVE_META, UNI_FLIP, WSTETH, PT, MARKET, SY):
        client.code_from[a] = born
    # registries: the lending markets that name these assets
    listed = [WSTETH, RSETH, CBBTC, PT, WETH, USDC, USDT, LUSD]
    symbols = ["wstETH", "rsETH", "cbBTC", "PT-sUSDE-25SEP2025", "WETH", "USDC", "USDT", "LUSD"]
    store.write(pa.table({"market": ["aave_core"] * len(listed), "reserve": listed, "symbol": symbols,
                          "decimals": pa.array([DECIMALS[a] for a in listed], pa.int32())}),
                store.file("registry", "reserves.parquet"), name="reserves")

    def ret(types, values):
        return lambda a, b: encode(types, values)

    def flip_state(block: int) -> str:
        hour = (chain.timestamp(block) - to_unix(utc(2024, 1, 1))) // 3600
        return "dead" if 9 <= hour < 19 else "small" if 19 <= hour < 24 else "deep"

    flip_balances = {"deep": {WSTETH: 100_000, WETH: 100_000}, "dead": {WSTETH: 100_000, WETH: 0.0001},
                     "small": {WSTETH: 1, WETH: 1}}

    def balance(token: str, holder: str, block: int) -> int:
        amount = flip_balances[flip_state(block)].get(token, 0) if flip and holder == UNI_FLIP else \
            BALANCES.get((token, holder), 0)
        return int(amount * 10**DECIMALS[token])

    for token, sym in ((WSTETH, "wstETH"), (RSETH, "rsETH"), (CBBTC, "cbBTC"), (WETH, "WETH"), (WBTC, "WBTC"),
                       (PT, "PT-sUSDE-25SEP2025"), (USDC, "USDC"), (USDT, "USDT"), (LUSD, "LUSD")):
        reg(token, selector("symbol()"), ret(["string"], [sym]))
        reg(token, selector("decimals()"), ret(["uint8"], [DECIMALS[token]]))
        reg(token, selector("balanceOf(address)"),
            lambda a, b, token=token: encode(["uint256"], [balance(token, _arg(a, 0), b)]))
    reg(s.rpc.multicall.address, selector("getEthBalance(address)"),
        lambda a, b: encode(["uint256"], [BALANCES.get(("ETH", _arg(a, 0)), 0) * 10**18]))
    pools = {(WSTETH, WETH, 100): UNI_WST, (WSTETH, WETH, 500): UNI_WST_DUST, (CBBTC, WBTC, 500): UNI_CB,
             (USDC, USDT, 100): UNI_STABLE}
    if flip:
        pools[(WSTETH, WETH, 3000)] = UNI_FLIP

    def get_pool(args, block):  # the factory answers for either order of the two tokens
        a, b, fee = _arg(args, 0), _arg(args, 1), int.from_bytes(args[64:96], "big")
        return encode(["address"], [pools.get((a, b, fee)) or pools.get((b, a, fee)) or ZERO])

    reg(FACTORY, selector("getPool(address,address,uint24)"), get_pool)
    slot0 = ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"]
    reg(UNI_WST, selector("slot0()"), ret(slot0, [sqrt_x96(1.17), 0, 0, 1, 1, 0, True]))
    reg(UNI_WST_DUST, selector("slot0()"), ret(slot0, [sqrt_x96(1.30), 0, 0, 1, 1, 0, True]))
    reg(UNI_CB, selector("slot0()"), ret(slot0, [sqrt_x96(1 / 0.999), 0, 0, 1, 1, 0, True]))  # WBTC is token0
    reg(UNI_STABLE, selector("slot0()"), ret(slot0, [sqrt_x96(0.9998), 0, 0, 1, 1, 0, True]))  # USDC is token0
    reg(UNI_FLIP, selector("slot0()"), lambda a, b: encode(slot0, [
        MIN_SQRT_RATIO + 1 if flip_state(b) == "dead" else sqrt_x96(1.168), 0, 0, 1, 1, 0, True]))

    curve = {(WSTETH, NATIVE): (CURVE_WST, (0, 1, False)), (LUSD, USDC): (CURVE_META, (0, 2, True)),
             (LUSD, USDT): (CURVE_META, (0, 3, True))}

    def find_pools(args, block):
        hit = curve.get((_arg(args, 0), _arg(args, 1)))
        return encode(["address[]"], [[hit[0]] if hit else []])

    def coin_indices(args, block):
        hit = curve.get((_arg(args, 1), _arg(args, 2)))
        return encode(["int128", "int128", "bool"], list(hit[1]))

    reg(METAREG, selector("find_pools_for_coins(address,address)"), find_pools)
    reg(METAREG, selector("get_coin_indices(address,address,address)"), coin_indices)
    reg(CURVE_WST, selector("get_dy(int128,int128,uint256)"),
        lambda a, b: encode(["uint256"], [int.from_bytes(a[64:96], "big") * 1169 // 1000]))
    reg(CURVE_META, selector("get_dy_underlying(int128,int128,uint256)"),  # LUSD (18) into USDC or USDT (6)
        lambda a, b: encode(["uint256"], [int.from_bytes(a[64:96], "big") * 997 // 1000 // 10**12]))
    reg(WSTETH, selector("stEthPerToken()"), ret(["uint256"], [1_150_000_000_000_000_000]))
    reg(AAVE_ORACLE, selector("getSourceOfAsset(address)"),
        lambda a, b: encode(["address"], [ADAPTER if _arg(a, 0) == RSETH else ZERO]))
    reg(ADAPTER, selector("getRatio()"), ret(["int256"], [1_040_000_000_000_000_000]))
    reg(ADAPTER, selector("RATIO_DECIMALS()"), ret(["uint8"], [18]))
    # Pendle: the PT, its SY and the market, which receives PT when liquidity is first added
    reg(PT, selector("SY()"), ret(["address"], [SY]))
    reg(PT, selector("expiry()"), ret(["uint256"], [EXPIRY]))
    reg(SY, selector("assetInfo()"), ret(["uint8", "address", "uint8"], [0, USDE, 18]))
    reg(MARKET, selector("readTokens()"), ret(["address", "address", "address"], [SY, PT, YT]))
    reg(MARKET, selector("_storage()"), ret(["int128", "int128", "uint96", "uint16", "uint16", "uint16"],
                                            [10**24, 10**24, LN_RATE, 0, 1, 1]))
    reg(ROUTER, selector("readTokens()"), lambda a, b: (_ for _ in ()).throw(RuntimeError("no such function")))

    def t(addr):
        return "0x" + word(addr)

    client.logs += [raw_log(born + 3, 0, PT, [TRANSFER_TOPIC, t(ZERO), t(LP)], "0x" + word(10**21)),
                    raw_log(born + 5, 0, PT, [TRANSFER_TOPIC, t(LP), t(ROUTER)], "0x" + word(10**20)),
                    raw_log(born + 6, 0, PT, [TRANSFER_TOPIC, t(ROUTER), t(MARKET)], "0x" + word(10**20))]
    # Chainlink ETH / USD: two phases; answers from the second aggregator
    reg(ETH_USD, selector("description()"), ret(["string"], ["ETH / USD"]))
    reg(ETH_USD, selector("decimals()"), ret(["uint8"], [8]))
    reg(ETH_USD, selector("phaseId()"), ret(["uint16"], [2]))
    reg(ETH_USD, selector("phaseAggregators(uint16)"),
        lambda a, b: encode(["address"], [AGG1 if int.from_bytes(a[:32], "big") == 1 else AGG2]))
    add_balancer(client, born)
    client.v4_changes = add_uniswap_v4(client, born)
    for code in (ETH_USD, FACTORY, METAREG, AAVE_ORACLE, BAL_V2_VAULT, BAL_QUERIES, BAL_V3_VAULT, BAL_V3_ROUTER):
        client.code_from[code] = chain.first
    build_hour_blocks(s, client, store)
    hidx = HourIndex.from_store(store)
    for k, boundary in enumerate(hidx.boundaries(hidx.first_unix, hidx.last_unix + 1)):
        b = hidx.block_before(boundary) - 3
        client.logs.append(raw_log(b, 1, AGG2, [ANSWER_UPDATED, "0x" + word(2000 * 10**8 + k), "0x" + word(1000 + k)],
                                   "0x" + word(chain.timestamp(b))))
    return s, client, hidx


def add_balancer(client, born: int) -> None:
    """Balancer. v2: a composable pool of rsETH and WETH (it lists its own token too), a dust pool of the same
    pair, a pool of LUSD, USDC and USDT (four candidates, 18 and 6 decimals), a pool of USDC and a token that is
    no reference, and one of cbBTC and wstETH, which answers asset() like a wrapper of WETH but is an asset in
    its own right. v3: a boosted pool of rsETH and Aave's waEthWETH (worth 1.02 WETH); a wstETH/WETH pool paused
    from 00:00 on 2 January; and a pool of USDT and waEthUSDC (6 decimals, worth 1.1 USDC) registered at 12:00
    on 1 January, whose wrapper reverts without data from 06:00 to 09:00 on 2 January. Every quote checks that it
    was asked as Balancer expects: an exact amount in, no user data, and (v3) the zero address as sender."""
    chain, reg = client.chain, client.register
    paused_from = to_unix(utc(2024, 1, 2))
    broken = (to_unix(utc(2024, 1, 2, 6)), to_unix(utc(2024, 1, 2, 9)))

    def out_amount(pool: str, t_in: str, t_out: str, amount: int) -> int:
        rate = BAL_QUOTES[(pool, t_in.lower(), t_out.lower())]
        return int(amount * rate * 10**DECIMALS[t_out.lower()] / 10**DECIMALS[t_in.lower()])

    def query_v2(args, block):
        (swap, funds) = abi_decode(["(bytes32,uint8,address,address,uint256,bytes)", "(address,bool,address,bool)"],
                                   args)
        pid, kind, asset_in, asset_out, amount, user_data = swap
        if kind != 0 or user_data or tuple(str(x).lower() for x in funds) != (ZERO, "false", ZERO, "false"):
            raise RuntimeError("not a GIVEN_IN query")
        return encode(["uint256"], [out_amount("0x" + pid[:20].hex(), asset_in, asset_out, amount)])

    def query_v3(args, block):
        pool, t_in, t_out, amount, sender, user_data = abi_decode(
            ["address", "address", "address", "uint256", "address", "bytes"], args)
        pool = pool.lower()
        if sender.lower() != ZERO or user_data:
            raise RuntimeError("a v3 query runs only for the zero sender")
        if pool == BAL3_WST and chain.timestamp(block) >= paused_from:
            raise Revert(selector("PoolPaused(address)") + encode(["address"], [pool]))
        return encode(["uint256"], [out_amount(pool, t_in, t_out, amount)])

    def raw_balances(pool: str, tokens: list[str]) -> list[int]:
        return [2**111 if t == pool else int(BAL_BALANCES[(pool, t)] * 10**DECIMALS[t]) for t in tokens]

    def v2_tokens(args, block):
        pool = "0x" + args[:20].hex()
        return encode(["address[]", "uint256[]", "uint256"], [V2_TOKENS[pool], raw_balances(pool, V2_TOKENS[pool]),
                                                              block - 5])

    def v3_info(args, block):
        pool = _arg(args, 0)
        tokens = V3_TOKENS[pool]
        info = [(1, "0x" + "e1" * 20, False) if t in WRAPPER_RATES else (0, ZERO, False) for t in tokens]
        return encode(["address[]", "(uint8,address,bool)[]", "uint256[]", "uint256[]"],
                      [tokens, info, raw_balances(pool, tokens), raw_balances(pool, tokens)])

    def convert(wrapper: str):
        def answer(args, block):
            if wrapper == WAUSDC and broken[0] <= chain.timestamp(block) < broken[1]:
                raise Revert(b"")
            shares = int.from_bytes(args[:32], "big")  # one whole share: 10^(the wrapper's decimals)
            return encode(["uint256"], [int(shares * WRAPPER_RATES[wrapper])])
        return answer

    reg(BAL_QUERIES, selector("querySwap((bytes32,uint8,address,address,uint256,bytes),(address,bool,address,bool))"),
        query_v2)
    reg(BAL_V3_ROUTER, selector("querySwapSingleTokenExactIn(address,address,address,uint256,address,bytes)"),
        query_v3)
    reg(BAL_V2_VAULT, selector("getPoolTokens(bytes32)"), v2_tokens)
    reg(BAL_V3_VAULT, selector("getPoolTokenInfo(address)"), v3_info)
    reg(BAL_V3_VAULT, selector("getStaticSwapFeePercentage(address)"),
        lambda a, b: encode(["uint256"], [BAL_FEES[_arg(a, 0)]]))
    for pool in V2_TOKENS:
        reg(pool, selector("getSwapFeePercentage()"), lambda a, b, pool=pool: encode(["uint256"], [BAL_FEES[pool]]))
    for wrapper, underlying in ((WAWETH, WETH), (WAUSDC, USDC), (WSTETH, WETH)):
        reg(wrapper, selector("asset()"), lambda a, b, u=underlying: encode(["address"], [u]))
    for wrapper in WRAPPER_RATES:
        reg(wrapper, selector("convertToAssets(uint256)"), convert(wrapper))
    for token, sym in ((WAWETH, "waEthWETH"), (WAUSDC, "waEthUSDC"), (XYZ, "XYZ")):
        reg(token, selector("symbol()"), lambda a, b, sym=sym: encode(["string"], [sym]))
        reg(token, selector("decimals()"), lambda a, b, token=token: encode(["uint8"], [DECIMALS[token]]))
    for k, pool in enumerate(V2_TOKENS):
        tokens = V2_TOKENS[pool]
        client.logs.append(raw_log(born + 20 + k, 0, BAL_V2_VAULT, [TOKENS_REGISTERED, pool_id(pool, k)],
                                   "0x" + encode(["address[]", "address[]"], [tokens, [ZERO] * len(tokens)]).hex()))
    noon = next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= to_unix(utc(2024, 1, 1, 12)))
    for k, pool in enumerate(V3_TOKENS):
        configs = [(t, 1 if t in WRAPPER_RATES else 0, "0x" + "e1" * 20 if t in WRAPPER_RATES else ZERO, False)
                   for t in V3_TOKENS[pool]]
        data = encode(POOL_REGISTERED_DATA, [configs, BAL_FEES[pool], 2**31, (ZERO, ZERO, ZERO),
                                             tuple([False] * 10 + [ZERO]), (False, False, False, False)])
        block = noon if pool == BAL3_USD else born + 30 + k
        client.logs.append(raw_log(block, 0, BAL_V3_VAULT, [POOL_REGISTERED, "0x" + word(pool), "0x" + word(V3_FACTORY)],
                                   "0x" + data.hex()))


def add_uniswap_v4(client, born: int) -> list[tuple[str, int, int, int, int]]:
    """Uniswap v4: the pools of V4_KEYS, and changes of liquidity (pool, block, lower tick, upper tick, delta). The
    rsETH pool gets four ranges (one around its price, one above, one below and a wide one) and a poke that changes
    nothing; half of the wide range is taken out at 12:00 on 2 January. The wstETH pool is initialised and funded
    at noon on 1 January. StateView answers from the same changes (in-range liquidity, tick bitmap and ticks), so
    rebuilt positions match the pools. Returns the changes, which a test may add to."""
    chain, reg = client.chain, client.register

    def block_at(t: int) -> int:
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= t)

    noon = block_at(to_unix(utc(2024, 1, 1, 12)))
    births = {V4_RS: born + 35, V4_RS_EMPTY: born + 36, V4_RS_HOOKED: born + 37, V4_CB: born + 38, V4_USDC: born + 39,
              V4_XYZ: born + 39, V4_WST: noon}
    cb = tick_at(v4_sqrt_price(V4_CB)) // 60 * 60
    changes = [(V4_RS, born + 40, -1000, 1000, 2 * 10**22), (V4_RS, born + 41, -400, -300, 5 * 10**21),
               (V4_RS, born + 42, 200, 400, 10**22), (V4_RS, born + 43, -2000, -1000, 10**22),
               (V4_RS, born + 44, -400, -300, 0), (V4_CB, born + 45, cb - 600, cb + 600, 15 * 10**15),
               (V4_RS_HOOKED, born + 46, -1000, 1000, 10**23), (V4_USDC, born + 47, -887270, 887270, 10**15),
               (V4_WST, noon + 1, 1000, 2000, 10**23),
               (V4_RS, block_at(to_unix(utc(2024, 1, 2, 12))), -1000, 1000, -(10**22))]
    index: dict[int, int] = {}

    def next_index(block: int) -> int:
        index[block] = index.get(block, -1) + 1
        return index[block]

    for pool, block in births.items():
        c0, c1, fee, spacing, hooks, _price = V4_KEYS[pool]
        sqrt_p = v4_sqrt_price(pool)
        client.logs.append(raw_log(block, next_index(block), V4_MANAGER, [INITIALIZE, pool, "0x" + word(c0), "0x" + word(c1)],
                                   "0x" + encode(["uint24", "int24", "address", "uint160", "int24"],
                                                 [fee, spacing, hooks, sqrt_p, tick_at(sqrt_p)]).hex()))
    for pool, block, lower, upper, delta in changes:
        client.logs.append(raw_log(block, next_index(block), V4_MANAGER,
                                   [MODIFY_LIQUIDITY, pool, "0x" + word("0x" + "b7" * 20)],
                                   "0x" + encode(["int24", "int24", "int256", "bytes32"],
                                                 [lower, upper, delta, b"\x00" * 32]).hex()))

    def slot0(args, block):
        pool = "0x" + args[:32].hex()
        if block < births[pool]:
            return encode(["uint160", "int24", "uint24", "uint24"], [0, 0, 0, 0])
        sqrt_p = v4_sqrt_price(pool)
        return encode(["uint160", "int24", "uint24", "uint24"], [sqrt_p, tick_at(sqrt_p), 0, V4_KEYS[pool][2]])

    def liquidity(args, block):
        pool = "0x" + args[:32].hex()
        tick = tick_at(v4_sqrt_price(pool))
        return encode(["uint128"], [sum(d for p, b, lo, hi, d in changes if p == pool and b <= block and lo <= tick < hi)])

    def ticks(pool: str, block: int) -> tuple[dict[int, int], dict[int, int]]:
        """liquidityGross (initialised ticks only) and liquidityNet, as the pool keeps them."""
        gross: dict[int, int] = {}
        net: dict[int, int] = {}
        for p, b, lo, hi, d in changes:
            if p == pool and b <= block and d:
                for t, sign in ((lo, 1), (hi, -1)):
                    gross[t] = gross.get(t, 0) + d
                    net[t] = net.get(t, 0) + sign * d
        return {t: g for t, g in gross.items() if g}, net

    def tick_bitmap(args, block):
        pool, word = "0x" + args[:32].hex(), int.from_bytes(args[32:64], "big", signed=True)
        spacing = V4_KEYS[pool][3]
        bits = sum(1 << ((t // spacing) & 0xFF) for t in ticks(pool, block)[0] if (t // spacing) >> 8 == word)
        return encode(["uint256"], [bits])

    def tick_liquidity(args, block):
        pool, tick = "0x" + args[:32].hex(), int.from_bytes(args[32:64], "big", signed=True)
        gross, net = ticks(pool, block)
        return encode(["uint128", "int128"], [gross.get(tick, 0), net.get(tick, 0) if tick in gross else 0])

    reg(V4_STATE_VIEW, selector("getSlot0(bytes32)"), slot0)
    reg(V4_STATE_VIEW, selector("getLiquidity(bytes32)"), liquidity)
    reg(V4_STATE_VIEW, selector("getTickBitmap(bytes32,int16)"), tick_bitmap)
    reg(V4_STATE_VIEW, selector("getTickLiquidity(bytes32,int24)"), tick_liquidity)
    for code in (V4_MANAGER, V4_STATE_VIEW):
        client.code_from[code] = chain.first
    return changes


def write_minutes(store, venue, symbol, start, stop, price, hole=None):
    times = [t for t in range(start, stop, 60) if not (hole and hole[0] <= t < hole[1])]
    store.write(r10_table({"venue": [venue] * len(times), "symbol": [symbol] * len(times),
                           "open_time": [t * 1000 for t in times], "open": [price(t) for t in times],
                           "high": [price(t) for t in times], "low": [price(t) for t in times],
                           "close": [price(t) for t in times], "volume": [1.0] * len(times),
                           "quote_volume": [None] * len(times), "trades": [None] * len(times)}),
                store.partition(R10, venue=venue, symbol=symbol, month="2024-01"), name="R10_cex_prices",
                params={"venue": venue, "symbol": symbol, "month": "2024-01", "status": "built"})


def write_oracle(store, hidx, prices):
    """Aave Core's oracle price, supply and liquidation threshold (80%) of each reserve at every boundary; a price or
    a supply may be a function of time."""
    times = hidx.boundaries(hidx.first_unix, hidx.last_unix + 1)
    rows = {"snapshot_utc": [], "reserve": [], "price": [], "base_currency_unit": [], "decimals": [],
            "scaled_a_token_supply": [], "normalized_income": [], "liquidation_threshold_bps": []}
    for t in times:
        for reserve, (usd, supply) in prices.items():
            rows["snapshot_utc"].append(t)
            rows["reserve"].append(reserve)
            rows["liquidation_threshold_bps"].append(8000)
            rows["price"].append(str(int((usd(t) if callable(usd) else usd) * 10**8)))
            rows["base_currency_unit"].append(str(10**8))
            rows["decimals"].append(18)
            rows["scaled_a_token_supply"].append(str(int((supply(t) if callable(supply) else supply) * 10**18)))
            rows["normalized_income"].append(str(10**27))
    tab = pa.table({**rows, "snapshot_utc": pa.array(rows["snapshot_utc"], pa.timestamp("s", tz="UTC")),
                    "decimals": pa.array(rows["decimals"], pa.int32()),
                    "liquidation_threshold_bps": pa.array(rows["liquidation_threshold_bps"], pa.int64())})
    store.write(tab, store.partition(R05, market="aave_core", month="2024-01"), name="R05")


def priced_world(settings, store, flip=False, balancer=True):
    s, client, hidx = make_world(settings, store, flip=flip)
    build_price_sources(s, client, store, hidx)
    build_onchain_month(s, client, store, hidx, "2024-01")
    if balancer:  # Uniswap v4's pools are kept against Balancer's too
        build_balancer_sources(s, client, store, hidx)
        build_balancer_month(s, client, store, hidx, "2024-01")
        build_uniswap_v4_sources(s, client, store, hidx)
        build_uniswap_v4_month(s, client, store, hidx, "2024-01")
    build_chainlink_month(s, client, store, hidx, "eth_usd", "2024-01")
    start, stop = hidx.first_unix - 3600, hidx.last_unix + 60
    for venue, symbol, p in (("binance", "ETHUSDT", 2001.0), ("coinbase", "ETH-USD", 2000.0),
                             ("binance", "BTCUSDT", 42_010.0), ("coinbase", "BTC-USD", 42_000.0),
                             ("binance", "USDCUSDT", 1.0), ("coinbase", "USDT-USD", 0.9995),
                             ("binance", "USDEUSDT", 1.0005), ("binance", "WBTCBTC", 0.9998)):
        write_minutes(store, venue, symbol, start, stop, lambda t, p=p: p)
    eth = 2001.0 * 0.9995
    write_oracle(store, hidx, {WSTETH: (eth * 1.15, 1_000_000), RSETH: (eth * 1.04, 10_000), WETH: (eth, 5_000_000),
                               CBBTC: (42_000.0, 1_000), PT: (0.95, 100_000_000)})
    return s, client, hidx
