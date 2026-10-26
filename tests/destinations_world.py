"""A small world for D6_destinations (chunk 10), on `panel_world` (Aave Core's USDC and WETH, October 2023), with
more withdrawals in D1, R12's windows, transfers and forwards written by hand, the exchanges' files in
<data>/reference/, and a chain that answers the destination probes (test_labels.LabelClient).

The withdrawals (net of round trips; panel_world's, and those added here), and where their funds go:

* W1, P1 600 USDC at X (paid to P1), sent on within the hour: 150 to Binance's wallet, 100 to DEP (a deposit
  address of Binance: it forwards to that wallet), 50 to Morpho Blue, 30 to an ERC-4626 vault of USDC, 15 to a
  cToken of USDC (lending: 95); 40 back to Aave Core's aUSDC (same_pool); 20 to a Uniswap-type pool, 10 to a Curve
  pool, 25 to CoW Protocol (swap: 55); 60 to a contract that answers nothing, 40 to a friend and 20 to an MEV bot
  the config names (unidentified: 120); 40 held;
* W2, L1 1,000 USDC at X + 1 h, paid to ROUTER, which sends 300 to the pool and 650 back to L1 and keeps 50; L1
  then sends 400 to Bybit's wallet and 100 to the friend (and, before the router paid it, 30 of its own funds to
  the friend, which do not count): swap 300, exchange 400, unidentified 150 (the friend 100, the router 50), held
  150;
* W3, P1 600 USDC at X + 5 h, paid to DEP2 (a deposit address of Bybit), which sent nothing on in the transaction:
  exchange 600 (P1's own transfer of 100 to the friend that hour does not count: the funds never reached P1);
* W4, P2 100 USDC at TM: 70 to the friend and 30 to the zero address (a burn), its window cut short;
* the round trip at RT (net nothing): its transfer of 2,000 to Binance's wallet counts for no withdrawal;
* W5 and W6, P2 50 and 70 USDC at X + 10 h (blocks 10 and 100 of the hour), then one transfer of 100 to
  Binance's wallet and 20 to the friend: W5 takes 50 of the 100, W6 the other 50 and the 20 (first in, first out);
* W9a and W9b, P1 80 USDC on 30 September at 23:29:48 and 60 on 1 October at 00:04:48: W9a's 80 went to the friend
  at 23:39:48, so the 60 sent to Binance's wallet at 00:09:48 are W9b's (the month before is read);
* W7, B 1 WETH at X + 20 h, paid to Aave's WETH gateway, which sent nothing on: paid out as ether to B, a plain
  account, which then pays 0.6 ether to Binance's wallet, wraps 0.2 back into WETH and supplies 0.1 through the
  gateway again (R12's third scan): exchange 0.6, same_pool 0.1 (the gateway's market is Aave Core), held 0.3;
* W8, B 0.5 WETH at X + 30 h, paid to ROUTER2 (the contract it was routed through), which sent nothing on: ether
  B kept for the hour, held 0.5;
* W10, V (a vault, a contract) 0.2 WETH at X + 40 h through the gateway: what a contract does with ether is no
  transaction of its own, so its payment of 0.2 to Binance's wallet in the scan is not followed: unobserved 0.2.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import zipfile
from decimal import Decimal

import panel_world as W
import pyarrow as pa
from comet_sim import addr
from eth_abi import decode as abi_decode
from eth_abi import encode
from eth_utils import to_checksum_address
from status_world import B, blk

from ch1runs.abi import selector
from ch1runs.ether import PAYMENTS_SCHEMA as ETHER_PAYMENTS_SCHEMA
from ch1runs.ether import R12_ETHER_PAYMENTS, R12_ETHER_WINDOWS
from ch1runs.ether import WINDOWS_SCHEMA as ETHER_WINDOWS_SCHEMA
from ch1runs.ledger import D1, D1_SCHEMA
from ch1runs.transfers import (
    FORWARDS_SCHEMA,
    R12_FORWARDS,
    R12_TRANSFERS,
    R12_WINDOWS,
    TRANSFERS_SCHEMA,
    WINDOWS_SCHEMA,
)
from ch1runs.util import month_key

HOUR, U6, U18 = W.HOUR, W.U6, W.U18
OCT, X, RT, TM = W.OCT, W.X, W.RT, W.TM
USDC, WETH = W.USDC, W.WETH
P1, P2, L1, Bw = W.P1, W.P2, W.L1, W.Bw

BIN_HOT, BYBIT_HOT, BYBIT_2 = addr("binance-hot"), addr("bybit-hot"), addr("bybit-2")
OKX_HOT, GATE, FLIP, BITGET, BITGET_PUSHED, HELPER = (addr(f"llama-{k}") for k in (
    "okx", "gate", "flipster", "bitget", "bitget-pushed", "helper"))
DEP, DEP2 = addr("deposit-1"), addr("deposit-2")
MORPHO = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"      # in config/destinations.yaml: lending
COW = "0x9008d19f58aabd9ed0d60971565aa8510560ab41"         # swap
GATEWAY = "0xd01607c3c5ecaba394d8be377a08590149325722"     # gateways
A_USDC = addr("a-USDC")                                    # panel_world's aUSDC
VAULT, UNIPOOL, CURVE, CTOKEN, MYSTERY, ROUTER, ROUTER2 = (addr(f"dest-{k}") for k in (
    "vault", "unipool", "curve", "ctoken", "mystery", "router", "router2"))
FRIEND, FACTORY, COMPTROLLER, DAI, USDT = (addr(f"dest-{k}") for k in ("friend", "factory", "comptroller", "dai",
                                                                     "usdt"))
ZERO = "0x" + "00" * 20
BOT = "0x000000000035b5e5ad9019092c665357240f594e"         # named in config/destinations.yaml: bots
CONTRACTS = (VAULT, UNIPOOL, CURVE, CTOKEN, MYSTERY, ROUTER, ROUTER2, COW, MORPHO, GATEWAY, A_USDC)
SEP_LAST = OCT - HOUR


def _t(seconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(seconds, dt.UTC)


def _at(t: int, j: int) -> int:
    """The time of block j of the hour that starts at t."""
    return t + 12 * (j - 1)


# ---------------------------------------------------------------------------- the exchanges' files

DEFILLAMA_INDEX = """const { cexExports } = require('../projects/helper/cex')

// Small static configs are inlined here; larger ones live in their own file (see fileConfigs below)
const configs = {
  '21-co': {
    bitcoin: "twentyOneCo",
    solana: {
      owners: [
        "FvLsZiM3g2ZnehkK42c4EoLASBdchKnqzxyAEmGhViZq"
      ]
    },
  },
  'okx-test': {
    methodology: "We track { hot } and [cold] wallets, '0x' quoted",   // braces inside strings
    ethereum: {
      owners: [
        "%(okx)s", // hot wallet
        /* "%(helper)s" commented out */
      ]
    },
    bitcoin: "okx",
  },
  gate: {
    ethereum: { owners: [...gateOwners] },
  },
}

const gateOwners = ['%(gate)s']

const fileConfigs = [
  'flipster',
]

for (const name of fileConfigs)
  configs[name] = require(`./${name}.js`)
"""

FLIPSTER = """module.exports = {
  ethereum: {
    owners: [
        '%(flip)s',
    ]
  },
}
"""

BITGET_JS = """const { cexExports } = require("../helper/cex");
const evmOwners = [
  "%(bitget)s",
]

const evmChains = ["bsc","ethereum","arbitrum"]

const config = {
  tron: {
    owners: ["TAa8e7U7seCy7NcZ52xYVQXXybFfwvsUxz"],
  },
};

evmChains.forEach(chain => { config[chain] = { owners: [...evmOwners] } })
config.ethereum.owners.push("%(pushed)s") // added later
module.exports = cexExports(config)
"""

HELPER_CEX = """// the helper itself: its examples are not an exchange's
const example = { ethereum: { owners: ['%(helper)s'] } }
module.exports = { cexExports: () => example }
"""

NOT_CEX = """module.exports = { ethereum: { owners: ['%(helper)s'] } }   // a protocol, not an exchange
"""


def write_reference(settings) -> None:
    ref = settings.data_dir / "reference"
    ref.mkdir(parents=True, exist_ok=True)
    names = {"okx": to_checksum_address(OKX_HOT), "gate": GATE, "flip": FLIP, "bitget": BITGET,
             "pushed": to_checksum_address(BITGET_PUSHED), "helper": HELPER}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        root = "DefiLlama-Adapters-main/"
        z.writestr(root + "cex/index.js", DEFILLAMA_INDEX % names)
        z.writestr(root + "cex/flipster.js", FLIPSTER % names)
        z.writestr("__MACOSX/" + root + "cex/._flipster.js", "junk")
        z.writestr(root + "projects/bitget/index.js", BITGET_JS % names)
        z.writestr(root + "projects/helper/cex.js", HELPER_CEX % names)
        z.writestr(root + "projects/uniswap/index.js", NOT_CEX % names)
        z.writestr(root + "projects/bitget/README.md", "not a script")
    (ref / "DefiLlama-Adapters-main.zip").write_bytes(buf.getvalue())
    (ref / "binance_por_address.json").write_text(json.dumps({"code": "000000", "data": [
        {"network": "ETH", "address": to_checksum_address(BIN_HOT), "coin": "ETH"},
        {"network": "BTC", "address": "bc1qm34lsc65zpw79lxes69zkqmk6ee3ewf0j77s3h", "coin": "BTC"},
        {"network": "BSC", "address": to_checksum_address(addr("binance-bsc")), "coin": "BNB"}]}))
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Coin", "Height", "Amount", "Address"])
    w.writerow(["USDC-Ethereum", "23000000", "1000", f"{to_checksum_address(BYBIT_HOT)} {BYBIT_2}"])
    w.writerow(["USDC-BSC", "1", "1", addr("bybit-bsc")])
    (ref / "bybit_por_202609.csv").write_text(out.getvalue())


# ---------------------------------------------------------------------------- D1, R12

def _append_d1(store, month: str, rows: list[tuple]) -> dict[str, int]:
    """Add withdrawals to a month of D1: (hour, block in hour, tx, owner, reserve, tokens in units). Their log
    indexes, by tx."""
    path = store.partition(D1, market="aave_core", month=month)
    have = store.read(path).to_pylist() if path.is_file() else []
    nxt = max((r["log_index"] for r in have), default=-1) + 1
    logs = {}
    for i, (t, j, tx, owner, reserve, units) in enumerate(rows):
        logs[tx] = nxt + i
        have.append({"market": "aave_core", "block_number": blk(t, j), "hour_utc": _t(t), "transaction_hash": tx,
                     "transaction_index": j, "log_index": nxt + i, "part": 0, "reserve": reserve,
                     "token_type": "atoken", "owner": owner, "channel": "withdrawal",
                     "scaled_change": Decimal(-units), "index": Decimal(10**27), "index_exact": True,
                     "balance_after_tx": Decimal(0), "counterparty": None, "routed_via": None, "event": "Burn",
                     "tx_from": owner, "tx_to": None})
    store.write(pa.Table.from_pylist(have, schema=D1_SCHEMA), path, name="D1", params={})
    return logs


class Wd:
    """A withdrawal as R12 keys it."""

    def __init__(self, t, j, tx, log, owner, token):
        self.t, self.j, self.tx, self.log, self.owner, self.token = t, j, tx, log, owner, token
        self.block, self.ts = blk(t, j), _at(t, j)


def _window(w: Wd, *, receiver=None, routed=None, owner_capped=False, receiver_transfers=None,
            receiver_capped=None, carried_into: int | None = None) -> dict:
    lo = carried_into if carried_into is not None else w.ts
    return {"market": "aave_core", "block_number": w.block, "transaction_hash": w.tx, "log_index": w.log, "part": 0,
            "owner": w.owner, "receiver": receiver, "routed_via": routed, "token": w.token,
            "withdrawal_time": _t(w.ts), "time_exact": True, "window_end": _t(w.ts + HOUR),
            "searched_from": _t(max(w.ts, lo)), "searched_to": _t(w.ts + HOUR), "owner_transfers": 0,
            "owner_capped": owner_capped,
            "receiver_transfers": None if carried_into is not None else receiver_transfers,
            "receiver_capped": None if carried_into is not None else receiver_capped, "beyond_extraction": False}


def _transfer(w: Wd, kind: str, t: int, j: int, log: int, frm: str, to: str, tokens: float, dec: int = 6) -> dict:
    ts = _at(t, j)
    return {"market": "aave_core", "withdrawal_block": w.block, "withdrawal_transaction_hash": w.tx,
            "withdrawal_log_index": w.log, "withdrawal_part": 0, "owner": w.owner, "token": w.token, "kind": kind,
            "block_number": blk(t, j), "block_timestamp": _t(ts), "transaction_index": 1, "log_index": log,
            "from_address": frm, "to_address": to, "amount": Decimal(round(tokens * 10**dec)),
            "seconds_after": ts - w.ts}


def _forward(candidate: str, token: str, t: int, j: int, to: str, units: int) -> dict:
    return {"candidate": candidate, "token": token, "receipt_block": blk(t, 1), "receipt_log_index": 0,
            "block_number": blk(t, j), "block_timestamp": _t(_at(t, j)), "transaction_index": 1, "log_index": 0,
            "to_address": to, "amount": Decimal(units), "seconds_after": _at(t, j) - t}


def _write_months(store, table: str, rows: list[dict], schema: pa.Schema, key: str) -> None:
    """Each month's rows, by `key`'s month (a time, or `_month` given with the row)."""
    by: dict[str, list[dict]] = {m: [] for m in ("2023-09", "2023-10", "2023-11")}
    for r in rows:
        r = dict(r)
        m = r.pop("_month") if key == "month" else month_key(int(r[key].timestamp()))
        by[m].append(r)
    for m, mine in by.items():
        store.write(pa.Table.from_pylist(mine, schema=schema), store.partition(table, month=m),
                    name=table.split("/", 1)[1], params={})


def write_r12(store, logs: dict[str, int]) -> dict[str, Wd]:
    o = 0  # panel_world's October log indexes: 0xa1 0, 0xb1 1, 0xe1 5, 0xf1 7 (the round trip's withdrawal), 0xa7 8
    ws = {"W1": Wd(X, 10, "0xa1", 0, P1, USDC), "W2": Wd(X + HOUR, 10, "0xb1", 1, L1, USDC),
          "W3": Wd(X + 5 * HOUR, 10, "0xe1", 5, P1, USDC), "W4": Wd(TM, 200, "0xa7", 8, P2, USDC),
          "RT": Wd(RT, 10, "0xf1", 7, P2, USDC),
          "W5": Wd(X + 10 * HOUR, 10, "0xa8", logs["0xa8"], P2, USDC),
          "W6": Wd(X + 10 * HOUR, 100, "0xa9", logs["0xa9"], P2, USDC),
          "W9a": Wd(SEP_LAST, 150, "0x90", logs["0x90"], P1, USDC),
          "W9b": Wd(OCT, 25, "0x91", logs["0x91"], P1, USDC),
          "W7": Wd(X + 20 * HOUR, 10, "0xaa", logs["0xaa"], Bw, WETH),
          "W8": Wd(X + 30 * HOUR, 10, "0xab", logs["0xab"], Bw, WETH),
          "W10": Wd(X + 40 * HOUR, 10, "0xac", logs["0xac"], W.V, WETH)}
    windows = [
        {**_window(ws["W1"]), "_month": "2023-10"},
        {**_window(ws["W2"], receiver=ROUTER, routed=ROUTER, receiver_transfers=2, receiver_capped=False),
         "_month": "2023-10"},
        {**_window(ws["W3"], receiver=DEP2, receiver_transfers=0, receiver_capped=False), "_month": "2023-10"},
        {**_window(ws["W4"], owner_capped=True), "_month": "2023-10"},
        {**_window(ws["RT"]), "_month": "2023-10"},
        {**_window(ws["W5"]), "_month": "2023-10"}, {**_window(ws["W6"]), "_month": "2023-10"},
        {**_window(ws["W9a"]), "_month": "2023-09"},
        {**_window(ws["W9a"], carried_into=OCT), "_month": "2023-10"},          # carried into October's scan
        {**_window(ws["W9b"]), "_month": "2023-10"},
        {**_window(ws["W7"], receiver=GATEWAY, routed=GATEWAY, receiver_transfers=0, receiver_capped=False),
         "_month": "2023-10"},
        {**_window(ws["W8"], receiver=ROUTER2, routed=ROUTER2, receiver_transfers=0, receiver_capped=False),
         "_month": "2023-10"},
        {**_window(ws["W10"], receiver=GATEWAY, routed=GATEWAY, receiver_transfers=0, receiver_capped=False),
         "_month": "2023-10"},
    ]
    _write_months(store, R12_WINDOWS, windows, WINDOWS_SCHEMA, "month")
    w1, w2 = ws["W1"], ws["W2"]
    tr = [_transfer(w1, "owner", X, 20 + i, o, P1, to, v) for i, (to, v) in enumerate(
        [(BIN_HOT, 150), (DEP, 100), (MORPHO, 50), (A_USDC, 40), (VAULT, 30), (UNIPOOL, 20), (CURVE, 10), (COW, 25),
         (CTOKEN, 15), (MYSTERY, 60), (FRIEND, 40), (BOT, 20)])]
    tr += [_transfer(w2, "receiver", X + HOUR, 10, 101, ROUTER, UNIPOOL, 300),
           _transfer(w2, "receiver", X + HOUR, 10, 102, ROUTER, L1, 650),
           _transfer(w2, "owner", X + HOUR, 10, 100, L1, FRIEND, 30),             # before the router paid L1
           _transfer(w2, "owner", X + HOUR, 50, 0, L1, BYBIT_HOT, 400),
           _transfer(w2, "owner", X + HOUR, 60, 0, L1, FRIEND, 100),
           _transfer(ws["W3"], "owner", X + 5 * HOUR, 30, 0, P1, FRIEND, 100),
           _transfer(ws["W4"], "owner", TM, 210, 0, P2, FRIEND, 70),
           _transfer(ws["W4"], "owner", TM, 220, 0, P2, ZERO, 30),                # a burn: never probed
           _transfer(ws["RT"], "owner", RT, 20, 0, P2, BIN_HOT, 2_000)]
    for w in (ws["W5"], ws["W6"]):                                              # both windows hold both
        tr += [_transfer(w, "owner", X + 10 * HOUR, 150, 0, P2, BIN_HOT, 100),
               _transfer(w, "owner", X + 10 * HOUR, 200, 0, P2, FRIEND, 20)]
    tr += [_transfer(ws["W9a"], "owner", SEP_LAST, 200, 0, P1, FRIEND, 80),      # 30 September
           _transfer(ws["W9a"], "owner", OCT, 50, 0, P1, BIN_HOT, 60),           # 1 October, in both windows
           _transfer(ws["W9b"], "owner", OCT, 50, 0, P1, BIN_HOT, 60)]
    _write_months(store, R12_TRANSFERS, tr, TRANSFERS_SCHEMA, "block_timestamp")
    fw = [_forward(DEP, USDC, X, 300, BIN_HOT, 100 * U6), _forward(DEP2, USDC, X + 5 * HOUR, 300, BYBIT_HOT, 600 * U6),
          _forward(FRIEND, USDC, X, 300, MYSTERY, 40 * U6),                     # not to an exchange: not a deposit
          _forward(BIN_HOT, USDC, X, 300, BYBIT_HOT, 150 * U6)]                 # an exchange's own wallet
    _write_months(store, R12_FORWARDS, fw, FORWARDS_SCHEMA, "block_timestamp")
    return ws


def write_ether(store, ws: dict[str, Wd]) -> None:
    """R12's third scan for October, as `ch1runs transfers --ether` would build it: the windows of the three WETH
    withdrawals paid to an address that sent nothing on, and the owners' payments of ether."""
    def window(w, receiver, payments):
        return {"market": "aave_core", "block_number": w.block, "transaction_hash": w.tx, "transaction_index": 1,
                "log_index": w.log, "part": 0, "owner": w.owner, "receiver": receiver,
                "withdrawal_time": _t(w.ts), "time_exact": True, "window_end": _t(w.ts + HOUR),
                "searched_from": _t(w.ts), "searched_to": _t(w.ts + HOUR), "carried": False, "payments": payments,
                "capped": False, "beyond_extraction": False}

    def pay(w, j, to, ether):
        return {"market": "aave_core", "withdrawal_block": w.block, "withdrawal_transaction_hash": w.tx,
                "withdrawal_log_index": w.log, "withdrawal_part": 0, "owner": w.owner, "block_number": blk(w.t, j),
                "block_timestamp": _t(_at(w.t, j)), "transaction_index": 1, "to_address": to,
                "amount": Decimal(round(ether * 10**18)), "seconds_after": _at(w.t, j) - w.ts}

    w7, w8, w10 = ws["W7"], ws["W8"], ws["W10"]
    windows = [window(w7, GATEWAY, 3), window(w8, ROUTER2, 0), window(w10, GATEWAY, 1)]
    payments = [pay(w7, 20, BIN_HOT, 0.6), pay(w7, 30, WETH, 0.2), pay(w7, 40, GATEWAY, 0.1),
                pay(w10, 20, BIN_HOT, 0.2)]
    store.write(pa.Table.from_pylist(windows, schema=ETHER_WINDOWS_SCHEMA),
                store.partition(R12_ETHER_WINDOWS, month="2023-10"), name="R12_ether_windows", params={})
    store.write(pa.Table.from_pylist(payments, schema=ETHER_PAYMENTS_SCHEMA),
                store.partition(R12_ETHER_PAYMENTS, month="2023-10"), name="R12_ether_payments", params={})


class TxClient:
    """The endpoint's transactions, for `qa destinations`' sample of withdrawals paid out by a gateway: W7 called
    the gateway itself, naming B; W10 was called through the vault."""

    def __init__(self, ws: dict[str, Wd]):
        from ch1runs.qa_destinations import WITHDRAW_ETH

        call = WITHDRAW_ETH + encode(["address", "uint256", "address"], [W.addr("pool-aave_core"), 10**18, Bw])
        self.txs = {ws["W7"].tx: {"to": GATEWAY, "input": "0x" + call.hex()},
                    ws["W10"].tx: {"to": W.V, "input": "0x1234"}}
        self.asked: list[str] = []

    def batch(self, requests, *, allow_null=False):
        out = []
        for method, params in requests:
            assert method == "eth_getTransactionByHash"
            self.asked.append(params[0])
            out.append(self.txs.get(params[0]))
        return out

    def close(self):
        pass


# ---------------------------------------------------------------------------- the chain the probes read

def client(settings):
    from test_labels import LabelClient

    code = {a: [(0, bytes([0x60, i + 1]) * 30)] for i, a in enumerate(CONTRACTS)}
    code[settings.rpc.multicall.address.lower()] = [(0, b"\x60\x08" * 30)]
    code[settings.markets["aave_core"].pool.lower()] = [(0, b"\x60\x09" * 30)]
    c = LabelClient(None, code)
    word = {"address": lambda a: encode(["address"], [a])}
    c.register(VAULT, selector("asset()"), lambda _a, _b: word["address"](USDC))
    c.register(VAULT, selector("totalAssets()"), lambda _a, _b: encode(["uint256"], [10**12]))
    c.register(UNIPOOL, selector("token0()"), lambda _a, _b: word["address"](USDC))
    c.register(UNIPOOL, selector("token1()"), lambda _a, _b: word["address"](WETH))
    c.register(UNIPOOL, selector("factory()"), lambda _a, _b: word["address"](FACTORY))
    coins = [DAI, USDC, USDT]

    def coin(args, _b):
        (i,) = abi_decode(["uint256"], args)
        if i >= len(coins):
            raise ValueError("out of range")
        return word["address"](coins[i])

    c.register(CURVE, selector("coins(uint256)"), coin)
    c.register(CTOKEN, selector("underlying()"), lambda _a, _b: word["address"](USDC))
    c.register(CTOKEN, selector("comptroller()"), lambda _a, _b: word["address"](COMPTROLLER))
    return c


def build(settings, *, destinations: bool = True):
    """panel_world, the withdrawals added here, R12, the reference files, the probes and (optionally) D6."""
    from ch1runs.destinations import build_destination_probes, build_destinations, build_exchange_wallets
    from ch1runs.panel import build_panel

    win, store, hidx = W.build(settings)
    logs = _append_d1(store, "2023-09", [(SEP_LAST, 150, "0x90", P1, USDC, 80 * U6)])
    logs |= _append_d1(store, "2023-10", [(OCT, 25, "0x91", P1, USDC, 60 * U6),
                                          (X + 10 * HOUR, 10, "0xa8", P2, USDC, 50 * U6),
                                          (X + 10 * HOUR, 100, "0xa9", P2, USDC, 70 * U6),
                                          (X + 20 * HOUR, 10, "0xaa", Bw, WETH, U18),
                                          (X + 30 * HOUR, 10, "0xab", Bw, WETH, U18 // 2),
                                          (X + 40 * HOUR, 10, "0xac", W.V, WETH, U18 // 5)])
    ws = write_r12(store, logs)
    write_ether(store, ws)
    write_reference(win)
    build_panel(win, store, hidx)
    build_exchange_wallets(win, store)
    build_destination_probes(win, client(win), store, hidx)
    if destinations:
        build_destinations(win, store, hidx)
    return win, store, hidx, ws


assert B(OCT) < blk(OCT, 25)
