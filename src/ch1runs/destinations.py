"""Chunk 10: where withdrawn funds go (D6_destinations), with the tables it needs.

Decided on 24 to 26 October 2026 (docs/decisions.md, second table): each withdrawal's funds, net of same-transaction
round trips (panel.Events.round_trips), are followed for the hour after it through R12's transfers (out of the
owner's wallet; and, when they were paid to another address, that address's transfers of them later in the same
transaction), and classed by where they went:

* `lending`: another lending venue or a savings rate: another pool of the study's markets (an aToken or a Comet of
  the token), an Aave- or Compound-type market outside
  them (an aToken, a cToken or a Comet of the token, by its own answers), a vault of the token (ERC-4626: Morpho's
  vaults, Euler's, Fluid's, sDAI, sUSDS, sUSDe), or a venue named in config/destinations.yaml (Morpho Blue and its
  optimizers);
* `exchange`: a wallet an exchange publishes as its own (R12_exchange_wallets: the exchanges DefiLlama lists, which
  lists only those that publish their wallets, with Binance's and Bybit's proof-of-reserves files), or a deposit
  address of one: an address that forwarded the token to such a wallet within a day of receiving it (R12's second
  hop; D6_deposit_addresses);
* `same_pool`: back into the pool it was withdrawn from, in a later transaction (decided 26 October, 2a: not
  another venue; same-transaction round trips are netted out before);
* `swap`: exchanged for another asset: a DEX pool of the token (a pool that names it as one of its two tokens and
  the factory that made it, or a Curve or DODO pool that holds it), a router, aggregator or settlement contract,
  a converter at par or a redemption queue named in the config (26 October, 3a);
* `held`: what reached the owner's wallet and was not sent on within the hour;
* `unidentified`: what went to any other address (the zero address included), or stayed with an address the
  withdrawal paid that is none of the above. Contracts the config names as MEV bots, bridges, Sky's own or flash
  lenders stay here (26 October, 3a), counted by kind in each month's manifest with the rest by kind of address;
* `unobserved`: WETH paid out as ether by a gateway, one named in the config or the contract the withdrawal was
  routed through when it sent nothing on in the transaction (decided 25 October), where the ether cannot be
  followed: an owner that is a contract (its payments are no transactions of its own), or a month R12's ether scan
  has not reached (from 0.11.0, decided 26 October, 1a: an account's own payments of ether within the hour are
  followed, R12_ether_payments, and classed as the tokens are; ether wrapped back into WETH is held, ether
  supplied through a gateway lending, or `same_pool` for the withdrawal's own market, and ether that created a
  contract unidentified, counted with the contracts not recognised, 0.11.1); and the
  few withdrawals R12 did not follow (no window; paid elsewhere in a transaction whose index R12 lacked), counted in
  each month's manifest and failed by `qa destinations` when there are any of the first kind.

Following a withdrawal (26 October, refining 25 October's counting): its funds are where it paid them. Paid to the
owner, they are followed through the owner's transfers in the hour. Paid to another address (a router, a gateway,
another wallet), they are followed first through that address's transfers later in the transaction: what it sent
the owner is then followed through the owner's transfers after it, what it kept is classed by its own address, and
when it sent nothing on at all, the withdrawal is classed by that address (WETH a gateway paid out as ether:
unobserved). The owner's transfers do not count for funds that never reached the owner.

Each transfer counts once (25 October): the withdrawals take from the transfers their windows hold in the chain's
order, the earliest first, each up to its amount, in the order of the transfers; what a transfer carries beyond
the earliest withdrawal's amount is left for the next (a wallet that withdraws twice in an hour and sends both
on at once). The month before is read too, so that its withdrawals take their own transfers first.

Tables:

* R12_exchange_wallets (raw, one file; `ch1runs exchange-wallets`, from the files in `<data>/reference/`): address,
  exchange, source, file and the file's SHA-256;
* R12_destination_probes (raw, one file; `ch1runs destination-probes`, endpoint calls): every address that received
  withdrawn funds first, read once at the extraction's last block: its code, and for a contract the answers that say
  what it is (ERC-4626 `asset()` and `totalAssets()`, an aToken's `UNDERLYING_ASSET_ADDRESS()`, a cToken's
  `underlying()` and `comptroller()`, a Comet's `baseToken()`, a pool's `token0()`, `token1()` and `factory()`,
  DODO's `_BASE_TOKEN_()` and `_QUOTE_TOKEN_()`, Curve's `coins(i)`);
* D6_deposit_addresses (derived, one file): the addresses that forwarded withdrawn funds to an exchange's wallet;
* D6_destinations (derived, market/month; `ch1runs destinations`): one row per pool, hour and group (the
  withdrawer's at the start of the withdrawal's hour) with withdrawals in it: the tokens withdrawn, net of round
  trips, and the parts of them in each class. An outcome table: the shocks are never read here.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import logging
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import yaml
from eth_utils import keccak

from ch1runs import panel as P
from ch1runs.bots import BOT_LINKS_FILE, build_bot_links
from ch1runs.ether import R12_ETHER_PAYMENTS, R12_ETHER_WINDOWS
from ch1runs.transfers import R12_FORWARDS, R12_TRANSFERS, R12_WINDOWS
from ch1runs.util import iter_months, month_key, month_start, next_month_start, to_unix

log = logging.getLogger("ch1runs.destinations")

WALLETS_FILE = ("raw", "R12_exchange_wallets.parquet")
PROBES_FILE = ("raw", "R12_destination_probes.parquet")
DEPOSITS_FILE = ("derived", "D6_deposit_addresses.parquet")
D6_DESTINATIONS = "derived/D6_destinations"
LISTS = "destinations.yaml"            # in the config folder
REFERENCE = "reference"                # in the data folder: the exchanges' files
RULES = 5   # 2 (0.10.1): the unidentified by kind of address; 3 (0.10.2): `same_pool`, the named kinds; 4 (0.11.0):
            # ether followed; 5 (0.12.0): the group `pure_no_bots`
CLASSES = ("lending", "same_pool", "exchange", "swap", "held", "unidentified", "unobserved")
NAMED = ("bots", "bridges", "sky", "flash_lenders")   # recognised, yet none of the classes: within unidentified
UNKNOWN_LISTED = 20                    # contracts not recognised, listed per token in each month's manifest
GROUPS = P.GROUPS
PARTITION = ("pure", "levered", "sky", "treasury")   # the groups that partition the wallets of known status
ZERO = "0x" + "00" * 20
CREATION = "contract_creation"         # the recipient of a payment of ether that created a contract (no address)
ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
_TS = pa.timestamp("s", tz="UTC")

WALLETS_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("exchange", pa.string(), nullable=False),
    pa.field("source", pa.string(), nullable=False),
    pa.field("file", pa.string(), nullable=False),
    pa.field("file_sha256", pa.string(), nullable=False),
])
PROBES_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("block", pa.int64(), nullable=False),
    pa.field("code", pa.string(), nullable=False),          # none, designator (EIP-7702), contract, failed
    pa.field("code_hash", pa.string()),
    pa.field("asset", pa.string()),                         # ERC-4626 asset(), where totalAssets() answers too
    pa.field("underlying", pa.string()),                    # an aToken's or a cToken's underlying asset
    pa.field("underlying_kind", pa.string()),               # atoken, ctoken
    pa.field("base_token", pa.string()),                    # a Comet's base token
    pa.field("token0", pa.string()),
    pa.field("token1", pa.string()),
    pa.field("factory", pa.string()),
    pa.field("pool_tokens", pa.list_(pa.string())),         # Curve's coins, DODO's base and quote
])
DEPOSITS_SCHEMA = pa.schema([
    pa.field("address", pa.string(), nullable=False),
    pa.field("exchange", pa.string(), nullable=False),
    pa.field("token", pa.string(), nullable=False),
    pa.field("forwards", pa.int64(), nullable=False),
    pa.field("first_block", pa.int64(), nullable=False),
    pa.field("wallet", pa.string(), nullable=False),        # the exchange wallet of its first forward
])
DEST_SCHEMA = pa.schema([
    pa.field("market", pa.string(), nullable=False), pa.field("reserve", pa.string(), nullable=False),
    pa.field("hour_utc", _TS, nullable=False), pa.field("group", pa.string(), nullable=False),
    *[pa.field(c, pa.float64(), nullable=False) for c in ("withdrawn", *CLASSES, "windows_cut_short")],
    pa.field("withdrawals", pa.int64(), nullable=False),
])


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------- the lists (config/destinations.yaml)

def _entries(path: Path, where: str, items) -> dict[str, str]:
    out: dict[str, str] = {}
    for i, e in enumerate(items or []):
        a = str(e.get("address", "")).lower()
        if not ADDRESS.fullmatch(a) or not e.get("name") or not e.get("source"):
            raise SystemExit(f"{path}: {where}[{i}] needs an address, a name and a source")
        if a in out:
            raise SystemExit(f"{path}: {where} lists {a} twice")
        out[a] = str(e["name"])
    return out


def load_lists(settings) -> dict[str, dict[str, str]]:
    """{list: {address: name}} for lending, swap and gateways, and `named`: {address: kind} for the contracts
    recognised as one of NAMED (bots, bridges, sky, flash lenders), which stay unidentified but are counted by
    kind; every entry with its source (checked)."""
    path = Path(settings.config_dir) / LISTS
    if not path.is_file():
        raise SystemExit(f"{path} is missing")
    raw = yaml.safe_load(path.read_text()) or {}
    out: dict[str, dict[str, str]] = {k: _entries(path, k, raw.get(k)) for k in ("lending", "swap", "gateways")}
    named = raw.get("named") or {}
    unknown = set(named) - set(NAMED)
    if unknown:
        raise SystemExit(f"{path}: named has kinds {sorted(unknown)}; the kinds are {', '.join(NAMED)}")
    out["named"] = {}
    for kind in NAMED:
        for a in _entries(path, f"named.{kind}", named.get(kind)):
            if a in out["named"]:
                raise SystemExit(f"{path}: named lists {a} twice")
            out["named"][a] = kind
    for x, y in (("lending", "swap"), ("lending", "named"), ("swap", "named"), ("gateways", "named")):
        clash = set(out[x]) & set(out[y])
        if clash:
            raise SystemExit(f"{path}: listed as both {x} and {y}: {sorted(clash)[:3]}")
    return out


# ---------------------------------------------------------------------------- exchange wallets (R12_exchange_wallets)

def _block_end(text: str, start: int) -> int:
    """text[start] opens a block ('{' or '['): the index after the bracket that closes it (strings and comments
    skipped)."""
    pairs = {"{": "}", "[": "]"}
    want = [pairs[text[start]]]
    i, q = start + 1, None
    while i < len(text) and want:
        c = text[i]
        if q:
            if c == "\\":
                i += 2
                continue
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = len(text) if j < 0 else j
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = len(text) if j < 0 else j + 2
            continue
        elif c in pairs:
            want.append(pairs[c])
        elif c == want[-1]:
            want.pop()
        i += 1
    return i


def _uncomment(text: str) -> str:
    """`text` without its // and /* */ comments (strings kept): a wallet commented out is not listed."""
    out, i, q = [], 0, None
    while i < len(text):
        c = text[i]
        if q:
            out.append(c)
            if c == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
            out.append(c)
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = len(text) if j < 0 else j
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = len(text) if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _arrays(text: str) -> dict[str, str]:
    """`const|let|var name = [ ... ]` in a file: name -> the array's text."""
    out = {}
    for m in re.finditer(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*\[", text):
        s = m.end() - 1
        out[m.group(1)] = _uncomment(text[s:_block_end(text, s)])
    return out


def _owners(block: str, arrays: dict[str, str], depth: int = 0) -> set[str]:
    """The addresses an `ethereum: {...}` block lists as `owners`: an array (with spreads of named arrays) or a name."""
    out: set[str] = set()
    for m in re.finditer(r"\bowners\s*:\s*", block):
        i = m.end()
        if i < len(block) and block[i] == "[":
            arr = _uncomment(block[i:_block_end(block, i)])
            out |= {a.lower() for a in ADDRESS.findall(arr)}
            for name in re.findall(r"\.\.\.\s*([A-Za-z_$][\w$]*)", arr):
                if name in arrays and depth < 3:
                    out |= {a.lower() for a in ADDRESS.findall(arrays[name])}
        else:
            nm = re.match(r"[A-Za-z_$][\w$]*", block[i:])
            if nm and nm.group(0) in arrays:
                out |= {a.lower() for a in ADDRESS.findall(arrays[nm.group(0)])}
    return out


def _ethereum_owners(text: str) -> set[str]:
    """Ethereum's owners in an adapter: `ethereum: { owners: ... }` blocks; owners given to every chain of a list
    that names Ethereum (`evmChains.forEach(chain => { config[chain] = { owners: [...evmOwners] } })`, Bitget's);
    and `config.ethereum.owners.push(...)`."""
    arrays = _arrays(text)
    out: set[str] = set()
    for m in re.finditer(r"\bethereum\s*:\s*\{", text):
        s = m.end() - 1
        out |= _owners(text[s:_block_end(text, s)], arrays)
    for m in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*\.\s*forEach\s*\(", text):
        chains = arrays.get(m.group(1))
        s = text.find("{", m.end())
        if chains is None or s < 0 or not re.search(r"""['"]ethereum['"]""", chains):
            continue
        out |= _owners(text[s:_block_end(text, s)], arrays)
    for m in re.finditer(r"""\bconfig\s*(?:\.\s*ethereum|\[\s*['"]ethereum['"]\s*\])\s*\.\s*owners\s*\.\s*push\s*\(""",
                         text):
        e = text.find(")", m.end())
        out |= {a.lower() for a in ADDRESS.findall(_uncomment(text[m.end():e if e > 0 else len(text)]))}
    return out


def parse_defillama_configs(text: str) -> dict[str, set[str]]:
    """cex/index.js: `const configs = { '<exchange>': { ethereum: { owners: [...] }, ... }, ... }`."""
    m = re.search(r"\bconst\s+configs\s*=\s*\{", text)
    if not m:
        return {}
    s = m.end() - 1
    body = text[s + 1:_block_end(text, s) - 1]
    arrays = _arrays(text)
    out: dict[str, set[str]] = {}
    key = re.compile(r"\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_$-]+))\s*:\s*\{")
    i = 0
    while True:
        k = key.match(body, i) or key.search(body, i)
        if not k:
            break
        name = k.group(1) or k.group(2) or k.group(3)
        bs = k.end() - 1
        be = _block_end(body, bs)
        sub = body[bs:be]
        owners: set[str] = set()
        for em in re.finditer(r"\bethereum\s*:\s*\{", sub):
            es = em.end() - 1
            owners |= _owners(sub[es:_block_end(sub, es)], arrays)
        if owners:
            out[name] = owners
        i = be
        nxt = body.find(",", i)
        i = be if nxt < 0 else nxt + 1
    return out


def _defillama_files(path: Path) -> list[tuple[str, str]]:
    """(name inside the repository, text) of the files that hold exchanges' wallets: cex/*.js and the projects that
    use DefiLlama's CEX helper. `path` is the repository's zip or a clone of it."""
    out = []
    if path.is_dir():
        files = [(str(p.relative_to(path)).replace("\\", "/"), p) for p in path.rglob("*.js")]
        read = {n: p.read_text(errors="replace") for n, p in files
                if n.startswith("cex/") or (n.startswith("projects/") and n.count("/") == 2)}
    else:
        z = zipfile.ZipFile(path)
        read = {}
        for n in z.namelist():
            if n.startswith("__MACOSX") or not n.endswith(".js"):
                continue
            rel = n.split("/", 1)[1] if "/" in n else n
            if rel.startswith("cex/") or (rel.startswith("projects/") and rel.count("/") == 2):
                read[rel] = z.read(n).decode(errors="replace")
    for rel, text in sorted(read.items()):
        if rel.startswith("cex/") or "helper/cex" in text:
            if rel.startswith("projects/helper/"):
                continue
            out.append((rel, text))
    return out


def defillama_wallets(path: Path) -> list[tuple[str, str, str]]:
    """(address, exchange, file in the repository) for every Ethereum owner a CEX adapter lists statically."""
    rows = []
    for rel, text in _defillama_files(path):
        if rel == "cex/index.js":
            for exchange, owners in parse_defillama_configs(text).items():
                rows += [(a, exchange, rel) for a in sorted(owners)]
            continue
        name = Path(rel).stem if rel.startswith("cex/") else rel.split("/")[1]
        rows += [(a, name, rel) for a in sorted(_ethereum_owners(text))]
    return rows


def binance_wallets(path: Path) -> list[str]:
    """Binance's proof-of-reserves address list (bapi .../market/por/address): its Ethereum addresses."""
    data = json.loads(path.read_text()).get("data") or []
    return sorted({r["address"].lower() for r in data if str(r.get("network", "")).upper() == "ETH"
                   and ADDRESS.fullmatch(str(r.get("address", "")))})


def bybit_wallets(path: Path) -> list[str]:
    """Bybit's monthly proof-of-reserves file (Coin,Height,Amount,Address; one row per <coin>-<chain>, the addresses
    separated by spaces): its Ethereum addresses."""
    out = set()
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if str(r.get("Coin", "")).endswith("-Ethereum"):
                out |= {a.lower() for a in str(r.get("Address") or "").split() if ADDRESS.fullmatch(a)}
    return sorted(out)


def reference_files(settings) -> tuple[list[tuple[str, Path]], dict[str, str]]:
    """The exchanges' files in <data>/reference/ ((kind, path)) and their SHA-256 by name."""
    ref = Path(settings.data_dir) / REFERENCE
    sources: list[tuple[str, Path]] = []
    for p in sorted(ref.glob("DefiLlama-Adapters*")):
        if p.is_dir() or p.suffix == ".zip":
            sources.append(("defillama", p))
    sources += [("binance", p) for p in sorted(ref.glob("binance_por_address*.json"))]
    sources += [("bybit", p) for p in sorted(ref.glob("bybit_por_*.csv"))]
    return sources, {p.name: (_sha256(p) if p.is_file() else "folder") for _k, p in sources}


def build_exchange_wallets(settings, store, *, force: bool = False) -> dict[str, Any]:
    sources, hashes = reference_files(settings)
    if not any(k == "defillama" for k, _ in sources):
        raise SystemExit(f"no DefiLlama-Adapters zip or folder in {Path(settings.data_dir) / REFERENCE}: see "
                         "docs/pipeline.md, chunk 10")
    out_path = store.file(*WALLETS_FILE)
    expect = {"rules": RULES, "files": hashes}
    if not force and store.is_complete(out_path, expect):
        return {"step": "exchange wallets", "status": "skipped (complete)"}
    rows: list[dict[str, str]] = []
    for kind, p in sources:
        if kind == "defillama":
            for a, ex, rel in defillama_wallets(p):
                rows.append({"address": a, "exchange": ex, "source": f"DefiLlama-Adapters {rel}", "file": p.name,
                             "file_sha256": hashes[p.name]})
        else:
            got = binance_wallets(p) if kind == "binance" else bybit_wallets(p)
            label = "Binance proof-of-reserves addresses" if kind == "binance" else f"Bybit proof of reserves {p.stem}"
            rows += [{"address": a, "exchange": kind, "source": label, "file": p.name, "file_sha256": hashes[p.name]}
                     for a in got]
    rows = sorted({(r["address"], r["exchange"], r["source"]): r for r in rows}.values(),
                  key=lambda r: (r["exchange"], r["address"]))
    table = pa.Table.from_pylist(rows, schema=WALLETS_SCHEMA)
    by = Counter(r["exchange"] for r in rows)
    saved = {p.name: dt.datetime.fromtimestamp(p.stat().st_mtime, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
             for _k, p in sources}                  # when each file was saved (downloaded): the date it was read
    params = {**expect, "files_saved_utc": saved, "exchanges": len(by), "addresses": len({r["address"] for r in rows}),
              "by_exchange": dict(by)}
    store.write(table, out_path, name="R12_exchange_wallets", params=params)
    log.info("exchange wallets: %d addresses of %d exchanges", params["addresses"], params["exchanges"])
    return {"step": "exchange wallets", "status": "built", "addresses": params["addresses"], "exchanges": len(by)}


def wallets(store) -> dict[str, str]:
    """address -> exchange (the first by name where several list it)."""
    p = store.file(*WALLETS_FILE)
    if not p.is_file():
        return {}
    out: dict[str, str] = {}
    t = store.read(p, columns=["address", "exchange"])
    for a, ex in sorted(zip(t.column("address").to_pylist(), t.column("exchange").to_pylist(), strict=True)):
        out.setdefault(a, ex)
    return out


# ---------------------------------------------------------------------------- destination probes

def _sel(sig: str) -> bytes:
    return keccak(text=sig)[:4]


QUESTIONS = {"asset": _sel("asset()"), "total_assets": _sel("totalAssets()"),
             "underlying_asset": _sel("UNDERLYING_ASSET_ADDRESS()"), "underlying": _sel("underlying()"),
             "comptroller": _sel("comptroller()"), "base_token": _sel("baseToken()"), "token0": _sel("token0()"),
             "token1": _sel("token1()"), "factory": _sel("factory()"), "dodo_base": _sel("_BASE_TOKEN_()"),
             "dodo_quote": _sel("_QUOTE_TOKEN_()")}
COINS = [(f"coins_u{i}", _sel("coins(uint256)") + i.to_bytes(32, "big")) for i in range(4)] + \
        [(f"coins_i{i}", _sel("coins(int128)") + i.to_bytes(32, "big")) for i in range(4)]


def _address_of(ok: bool, data: bytes) -> str | None:
    if not ok or len(data) != 32 or any(data[:12]):
        return None
    a = "0x" + data[12:].hex()
    return None if a == ZERO else a


def destination_addresses(store) -> list[str]:
    """Every address that first received withdrawn funds: the recipients of R12's owner and receiver transfers, and
    the addresses withdrawals were paid to directly."""
    found: set[str] = set()
    for f in store.files(R12_TRANSFERS):
        t = store.read(f, columns=["to_address"])
        found.update(x.lower() for x in pc.unique(t["to_address"]).to_pylist())
    for f in store.files(R12_WINDOWS):
        t = store.read(f, columns=["owner", "receiver"])
        t = t.filter(pc.and_(pc.is_valid(t["receiver"]), pc.not_equal(t["receiver"], t["owner"])))
        found.update(x.lower() for x in pc.unique(t["receiver"]).to_pylist())
    for f in store.files(R12_ETHER_PAYMENTS):            # where owners paid the ether out (R12's third scan)
        t = store.read(f, columns=["to_address"])
        found.update(x.lower() for x in pc.unique(t["to_address"]).to_pylist() if x)   # none: a new contract
    found.discard(ZERO)
    return sorted(found)


def build_destination_probes(settings, client, store, hour_index, *, force: bool = False) -> dict[str, Any]:
    from ch1runs.labels import Prober, choose_mode, code_state
    from ch1runs.multicall import Call, run_multicalls

    block = hour_index.block_before(hour_index.last_unix)
    out_path = store.file(*PROBES_FILE)
    addresses = destination_addresses(store)
    have: dict[str, dict] = {}
    if out_path.is_file() and not force and store.manifest(out_path).get("params", {}).get("block") == block:
        have = {r["address"]: r for r in store.read(out_path).to_pylist()}
    todo = [a for a in addresses if a not in have]
    if not todo:
        return {"step": "destination probes", "status": "skipped (complete)", "addresses": len(have)}
    mode = choose_mode(settings, client, block)
    per = settings.labels.per_call if mode == "create" else settings.labels.per_call_override
    prober = Prober(client, mode, per)
    prober.begin("destination probes: code")
    code = prober.probe([(block, todo)])
    rows: dict[str, dict] = {}
    contracts = []
    for a in todo:
        got = code.get((block, a))
        state = "failed" if got is None else code_state(*got)
        rows[a] = {"address": a, "block": block, "code": state, "code_hash": None if got is None else got[0],
                   "asset": None, "underlying": None, "underlying_kind": None, "base_token": None, "token0": None,
                   "token1": None, "factory": None, "pool_tokens": []}
        if state == "contract":
            contracts.append(a)
    mc, size = settings.rpc.multicall.address, settings.rpc.multicall.max_calls_per_multicall
    log.info("destination probes: %d addresses, %d contracts, block %d", len(todo), len(contracts), block)
    for lo in range(0, len(contracts), 2000):
        chunk = contracts[lo:lo + 2000]
        calls = [Call(a, sel, (a, q)) for a in chunk for q, sel in QUESTIONS.items()]
        ans: dict[tuple[str, str], tuple[bool, bytes]] = {}
        for r in run_multicalls(client, mc, [(block, calls)], size)[0]:
            ans[r.key] = (r.success, r.data)
        second = []
        for a in chunk:
            row = rows[a]

            def addr(q, a=a, ans=ans):
                return _address_of(*ans.get((a, q), (False, b"")))

            ta = ans.get((a, "total_assets"), (False, b""))
            if addr("asset") and ta[0] and len(ta[1]) == 32:
                row["asset"] = addr("asset")
            if addr("underlying_asset"):
                row["underlying"], row["underlying_kind"] = addr("underlying_asset"), "atoken"
            elif addr("underlying") and addr("comptroller"):
                row["underlying"], row["underlying_kind"] = addr("underlying"), "ctoken"
            row["base_token"] = addr("base_token")
            if addr("token0") and addr("token1") and addr("factory"):
                row["token0"], row["token1"], row["factory"] = addr("token0"), addr("token1"), addr("factory")
            if addr("dodo_base") and addr("dodo_quote"):
                row["pool_tokens"] = [addr("dodo_base"), addr("dodo_quote")]
            if not any(row[k] for k in ("asset", "underlying", "base_token", "token0")) and not row["pool_tokens"]:
                second.append(a)
        if second:
            calls = [Call(a, data, (a, q)) for a in second for q, data in COINS]
            got2 = {r.key: (r.success, r.data) for r in run_multicalls(client, mc, [(block, calls)], size)[0]}
            for a in second:
                coins = []
                for v in ("u", "i"):
                    for i in range(4):
                        x = _address_of(*got2.get((a, f"coins_{v}{i}"), (False, b"")))
                        if x:
                            coins.append(x)
                    if len(coins) >= 2:
                        break
                    coins = []
                rows[a]["pool_tokens"] = coins
        log.info("destination probes: %d of %d contracts read", min(lo + 2000, len(contracts)), len(contracts))
    allrows = {**have, **rows}
    table = pa.Table.from_pylist([allrows[a] for a in sorted(allrows)], schema=PROBES_SCHEMA)
    counts = Counter(r["code"] for r in allrows.values())
    params = {"rules": RULES, "block": block, "mode": mode, "rpc_host": client.host, "probe_calls": prober.calls,
              "addresses": len(allrows), "code": dict(counts),
              "vaults": sum(1 for r in allrows.values() if r["asset"]),
              "markets": sum(1 for r in allrows.values() if r["underlying"] or r["base_token"]),
              "pools": sum(1 for r in allrows.values() if r["token0"] or r["pool_tokens"])}
    store.write(table, out_path, name="R12_destination_probes", params=params)
    return {"step": "destination probes", "status": "built", **{k: params[k] for k in ("addresses", "vaults", "pools")}}


def probes(store) -> dict[str, dict]:
    p = store.file(*PROBES_FILE)
    return {r["address"]: r for r in store.read(p).to_pylist()} if p.is_file() else {}


# ---------------------------------------------------------------------------- deposit addresses

def deposit_inputs(store) -> tuple[list[Path], str]:
    """What D6_deposit_addresses is built from (the exchanges' wallets, R12's forwards) and their digest."""
    inputs = [store.file(*WALLETS_FILE), *store.files(R12_FORWARDS)]
    digest = hashlib.sha256(json.dumps(sorted((store.relative(p), store.manifest(p).get("sha256")) for p in inputs))
                            .encode()).hexdigest()
    return inputs, digest


def build_deposit_addresses(settings, store, *, force: bool = False) -> dict[str, Any]:
    """Addresses that forwarded withdrawn funds to an exchange's wallet within a day of receiving them (R12's second
    hop): that exchange's deposit addresses (decided 24 October 2026; checked by hand on a sample)."""
    if not store.file(*WALLETS_FILE).is_file():
        raise SystemExit("run `ch1runs exchange-wallets` first")
    inputs, digest = deposit_inputs(store)
    files = inputs[1:]
    out_path = store.file(*DEPOSITS_FILE)
    if not force and store.is_complete(out_path, {"digest": digest, "rules": RULES}):
        return {"step": "deposit addresses", "status": "skipped (complete)"}
    ex = wallets(store)
    found: dict[tuple[str, str], dict] = {}
    for f in files:
        t = store.read(f, columns=["candidate", "token", "block_number", "to_address"])
        cand = [c.lower() for c in t.column("candidate").to_pylist()]
        tok = [x.lower() for x in t.column("token").to_pylist()]
        blk = t.column("block_number").to_pylist()
        to = [x.lower() for x in t.column("to_address").to_pylist()]
        for c, k, b, w in zip(cand, tok, blk, to, strict=True):
            if w not in ex or c in ex:
                continue
            row = found.setdefault((c, k), {"address": c, "exchange": ex[w], "token": k, "forwards": 0,
                                            "first_block": b, "wallet": w})
            row["forwards"] += 1
            if b < row["first_block"]:
                row.update(first_block=b, wallet=w, exchange=ex[w])
    rows = sorted(found.values(), key=lambda r: (r["address"], r["token"]))
    store.write(pa.Table.from_pylist(rows, schema=DEPOSITS_SCHEMA), out_path, name="D6_deposit_addresses",
                params={"digest": digest, "rules": RULES, "addresses": len({r["address"] for r in rows}),
                        "by_exchange": dict(Counter(r["exchange"] for r in rows))}, inputs=inputs)
    return {"step": "deposit addresses", "status": "built", "addresses": len({r["address"] for r in rows})}


def deposits(store) -> dict[str, str]:
    p = store.file(*DEPOSITS_FILE)
    if not p.is_file():
        return {}
    t = store.read(p, columns=["address", "exchange"])
    return dict(zip(t.column("address").to_pylist(), t.column("exchange").to_pylist(), strict=True))


# ---------------------------------------------------------------------------- classing a destination

class Classifier:
    """Where a token sent to an address went: lending, exchange, swap or unidentified (see the module's head)."""

    def __init__(self, store, lists: dict[str, dict[str, str]]):
        self.pool_of: dict[str, tuple[str, str]] = {}      # the study's contracts: (market, token) of their pool
        reserves = store.file("registry", "reserves.parquet")
        if reserves.is_file():
            for r in store.read(reserves, columns=["market", "reserve", "a_token"]).to_pylist():
                if r["a_token"]:
                    self.pool_of[r["a_token"].lower()] = (r["market"], r["reserve"].lower())
        from ch1runs.comet import MARKETS_FILE

        if store.file(*MARKETS_FILE).is_file():
            for r in store.read(store.file(*MARKETS_FILE), columns=["market", "comet", "base_token"]).to_pylist():
                self.pool_of[r["comet"].lower()] = (r["market"], r["base_token"].lower())
        self.lists = lists
        self.gateway_market = _gateway_markets(store, set(lists.get("gateways", {})))
        self.exchange = wallets(store)
        self.deposit = deposits(store)
        self.probe = probes(store)
        self.counts: Counter = Counter()

    def __call__(self, address: str, token: str, market: str | None = None) -> str:
        """The class of `token` sent to `address`, withdrawn from `market`'s pool of the token."""
        a = address
        if a == ZERO:
            return "unidentified"              # a burn (a repayment or a redemption): never probed, not unknown
        pool = self.pool_of.get(a)
        if pool is not None:
            if pool == (market, token):
                return "same_pool"             # back into the pool it came from (decided 26 October, 2a)
            return "lending" if pool[1] == token else "unidentified"   # else collateral posted to a Comet
        if a in self.lists["lending"]:
            return "lending"
        if a in self.exchange or a in self.deposit:
            return "exchange"
        if a in self.lists["swap"]:
            return "swap"
        if a in self.lists.get("named", {}):
            return "unidentified"              # a bot, a bridge, Sky's or a flash lender: counted by kind
        r = self.probe.get(a)
        if r is not None:
            if token in (r["asset"], r["underlying"], r["base_token"]):
                return "lending"
            if (r["token0"] and token in (r["token0"], r["token1"])) or token in (r["pool_tokens"] or []):
                return "swap"
        else:
            self.counts["not_probed"] += 1
        return "unidentified"

    def ether(self, address: str, market: str, token: str) -> str:
        """The class of ether that the owner of a withdrawal of WETH (`token`) from `market` paid to `address`
        (R12's third scan): wrapped back into WETH, still the owner's (`held`); supplied as ether through a gateway,
        to the gateway's market (`same_pool` if it is the withdrawal's); paid to create a contract, unidentified (a
        contract not recognised: its address is not in R12's answer); else as for the token."""
        if address == CREATION:
            return "unidentified"
        if address == token:
            return "held"
        if address in self.lists["gateways"]:
            return "same_pool" if self.gateway_market.get(address) == market else "lending"
        return self(address, token, market)

    def is_contract(self, address: str) -> bool:
        return (self.probe.get(address) or {}).get("code") == "contract"

    def kind(self, address: str, token: str | None = None) -> str:
        """What an address is, for the unidentified: one of NAMED (config/destinations.yaml), a contract of the
        study's markets sent another token than its pool's (`study_collateral`: collateral posted to a Comet), the
        zero address, a contract (ether that created one too), an account (no code, or an EIP-7702 designator), or
        not known (not probed, or its probe failed)."""
        if address in self.lists.get("named", {}):
            return self.lists["named"][address]
        if address in self.pool_of and self.pool_of[address][1] != token:
            return "study_collateral"
        if address == ZERO:
            return "zero_address"
        if address == CREATION:
            return "contracts"                 # ether that created a contract (0.11.1)
        code = (self.probe.get(address) or {}).get("code")
        return {"contract": "contracts", "none": "accounts", "designator": "accounts"}.get(code, "not_probed")

    def paid_as_ether(self, receiver: str, routed_via: str | None, token: str) -> bool:
        """WETH paid to `receiver`, which sent nothing on in the transaction, was paid out as ether: a gateway named
        in the config, or the contract the withdrawal was routed through when it is nothing recognised."""
        if receiver in self.lists["gateways"]:
            return True
        if routed_via and receiver == routed_via:
            return (self.is_contract(receiver) and receiver not in self.lists.get("named", {})
                    and self(receiver, token) == "unidentified")
        return False


def _gateway_markets(store, gateways: set[str]) -> dict[str, str]:
    """The market whose WETH withdrawals each gateway paid out most often (R12's windows): where ether supplied
    through it goes."""
    if not gateways:
        return {}
    seen: dict[str, Counter] = defaultdict(Counter)
    vs = pa.array(sorted(gateways), pa.string())
    for f in store.files(R12_WINDOWS):
        t = store.read(f, columns=["market", "receiver"])
        t = t.filter(pc.is_in(pc.utf8_lower(t["receiver"]), value_set=vs))
        for m, r in zip(t["market"].to_pylist(), t["receiver"].to_pylist(), strict=True):
            seen[r.lower()][m] += 1
    return {g: c.most_common(1)[0][0] for g, c in seen.items()}


# ---------------------------------------------------------------------------- one month, every market

def _months_around(month: str) -> tuple[str, str]:
    prev = month_key(to_unix(month_start(month)) - 1)
    nxt = month_key(to_unix(next_month_start(month)))
    return prev, nxt


def month_inputs(settings, store, month: str) -> list[Path]:
    from ch1runs.comet_debt import DEBT as COMET_DEBT
    from ch1runs.ledger import D1
    from ch1runs.wallet_status import D3

    prev, nxt = _months_around(month)
    paths: list[Path] = []
    for mk in list(settings.markets) + list(settings.comets):
        paths += [store.partition(D1, market=mk, month=m) for m in (prev, month)]
        if mk in settings.comets:
            paths += [store.partition(COMET_DEBT, market=mk, month=m) for m in (prev, month)]
    paths += [store.partition(D3, month=m) for m in (prev, month, nxt)]
    paths += [store.partition(R12_WINDOWS, month=m) for m in (prev, month, nxt)]
    paths += [store.partition(R12_TRANSFERS, month=m) for m in (prev, month, nxt)]
    paths += [store.partition(t, month=m) for t in (R12_ETHER_WINDOWS, R12_ETHER_PAYMENTS) for m in (prev, month, nxt)]
    paths += [store.file(*WALLETS_FILE), store.file(*DEPOSITS_FILE), store.file(*PROBES_FILE),
              store.file("registry", "reserves.parquet"), store.file("registry", "comet_markets.parquet"),
              store.file(*BOT_LINKS_FILE)]
    return [p for p in dict.fromkeys(paths) if p.is_file()]


def month_digest(settings, store, month: str, paths: list[Path], pools: dict) -> str:
    lists = Path(settings.config_dir) / LISTS
    items = sorted((store.relative(p), store.manifest(p).get("sha256")) for p in paths)
    return hashlib.sha256(json.dumps({"inputs": items, "lists": _sha256(lists), "rules": RULES, "month": month,
                                      "pools": {m: sorted(v) for m, v in sorted(pools.items())}},
                                     sort_keys=True).encode()).hexdigest()


def _withdrawals(settings, store, markets: list[str], pools: dict, frame, ids: dict, months: list[str]
                 ) -> dict[tuple, dict]:
    """The withdrawals of `months` (the month and the one before), net of round trips (panel.Events), keyed as R12
    keys them: (market, transaction, log index, part)."""
    from ch1runs.comet import CometRegistry

    comets = CometRegistry.from_store(store) if settings.comets else None
    reserves = None
    wd: dict[tuple, dict] = {}
    for mk in markets:
        names = sorted(pools[mk])
        comet = mk in settings.comets
        if comet:
            row = comets.market(mk)
            decimals = {row["base_token"].lower(): int(row["base_decimals"])}
        else:
            if reserves is None:
                reserves = store.read(store.file("registry", "reserves.parquet"),
                                      columns=["market", "reserve", "decimals"]).to_pylist()
            decimals = {r["reserve"].lower(): int(r["decimals"]) for r in reserves if r["market"] == mk}
        ev = P.Events(store, mk, months, frame, ids, names, decimals, {}, comet)
        if not ev.n:
            continue
        keep_w, _ = ev.round_trips()
        for i in np.flatnonzero(ev.mask("withdrawal", True) & (ev.pool >= 0) & (ev.hour < frame.H)):
            tokens = float(ev.tokens[i] * keep_w[i])
            if not tokens > 0:
                continue                               # all of it deposited back in the transaction
            pool = names[ev.pool[i]]
            wd[(mk, ev.tx[i], int(ev.log_index[i]), int(ev.part[i]))] = {
                "tokens": tokens, "hour": int(ev.hour[i]), "wid": int(ev.wid[i]), "pool": pool,
                "weth": pool == WETH or pools[mk].get(pool) == "WETH",
                "owner": ev.owner[i], "block": int(ev.block[i]), "dec": decimals[pool],
                "this_month": bool(ev.hour[i] >= 0), "window": False, "receiver": None, "routed": None,
                "receiver_searched": False, "cut": False, "owner_t": [], "receiver_t": [],
                "ether_window": False, "ether_cut": False, "ether_t": [], "eoa": False}
    return wd


def _read_windows(store, wd: dict[tuple, dict], months: list[str]) -> None:
    """R12's windows of the withdrawals: who was paid and through what, whether the address paid was searched, and
    whether a window was cut short. A withdrawal near a month's end has a row in the next month too."""
    cols = ["market", "transaction_hash", "log_index", "part", "receiver", "routed_via", "owner_capped",
            "receiver_transfers", "receiver_capped"]
    for m in months:
        p = store.partition(R12_WINDOWS, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=cols)
        for mk_, h_, li_, pt_, rc_, rv_, oc_, rt_, rcap_ in zip(*(t.column(c).to_pylist() for c in cols), strict=True):
            w = wd.get((mk_, h_, li_, pt_))
            if w is None:
                continue
            w["window"] = True
            w["receiver"] = (rc_ or "").lower() or None
            w["routed"] = (rv_ or "").lower() or None
            w["cut"] |= bool(oc_) or bool(rcap_)
            w["receiver_searched"] |= rt_ is not None


def _read_transfers(store, wd: dict[tuple, dict], months: list[str]) -> dict[tuple[int, int], list]:
    """Each transfer once, (block, log index) -> [tokens not yet taken, to]; each withdrawal's own, by kind."""
    cols = ["market", "withdrawal_transaction_hash", "withdrawal_log_index", "withdrawal_part", "kind",
            "block_number", "log_index", "to_address", "amount"]
    amounts: dict[tuple[int, int], list] = {}
    wanted = pa.array(sorted({k[1] for k in wd}), pa.string())
    for m in months:
        p = store.partition(R12_TRANSFERS, month=m)
        if not p.is_file():
            continue
        t = store.read(p, columns=cols)
        t = t.filter(pc.is_in(t["withdrawal_transaction_hash"], value_set=wanted))
        for mk_, wh_, wl_, wp_, kind, bn_, li_, to_, am_ in zip(*(t.column(c).to_pylist() for c in cols),
                                                                strict=True):
            w = wd.get((mk_, wh_, wl_, wp_))
            if w is None or am_ is None:
                continue
            ident = (int(bn_), int(li_))
            if ident not in amounts:
                amounts[ident] = [int(am_) / 10 ** w["dec"], to_.lower()]
            w["receiver_t" if kind == "receiver" else "owner_t"].append(ident)
    return amounts


def _read_ether(store, wd: dict[tuple, dict], months: list[str]) -> dict[tuple[int, int], list]:
    """R12's ether windows and payments of the withdrawals (the third scan): each payment once, (block,
    transaction index) -> [ether not yet taken, to]; each withdrawal's own."""
    for m in months:
        p = store.partition(R12_ETHER_WINDOWS, month=m)
        if not p.is_file():
            continue
        cols = ["market", "transaction_hash", "log_index", "part", "capped"]
        t = store.read(p, columns=cols)
        for mk_, h_, li_, pt_, cap_ in zip(*(t.column(c).to_pylist() for c in cols), strict=True):
            w = wd.get((mk_, h_, li_, pt_))
            if w is not None:
                w["ether_window"] = True
                w["ether_cut"] |= bool(cap_)
    amounts: dict[tuple[int, int], list] = {}
    wanted = pa.array(sorted({k[1] for k, w in wd.items() if w["ether_window"]}), pa.string())
    cols = ["market", "withdrawal_transaction_hash", "withdrawal_log_index", "withdrawal_part", "block_number",
            "transaction_index", "to_address", "amount"]
    for m in months:
        p = store.partition(R12_ETHER_PAYMENTS, month=m)
        if not p.is_file() or not len(wanted):
            continue
        t = store.read(p, columns=cols)
        t = t.filter(pc.is_in(t["withdrawal_transaction_hash"], value_set=wanted))
        for mk_, wh_, wl_, wp_, bn_, ti_, to_, am_ in zip(*(t.column(c).to_pylist() for c in cols), strict=True):
            w = wd.get((mk_, wh_, wl_, wp_))
            if w is None or am_ is None:
                continue
            ident = (int(bn_), int(ti_))
            if ident not in amounts:
                amounts[ident] = [int(am_) / 1e18, to_.lower() if to_ else CREATION]
            w["ether_t"].append(ident)
    return amounts


def _take(amounts: dict[tuple[int, int], list], idents: list, need: float, *, skip: str | None = None,
          after: tuple[int, int] | None = None) -> tuple[list[tuple[str, float, tuple[int, int]]], float]:
    """Take up to `need` tokens from the transfers `idents`, in the chain's order (those to `skip` and those not
    after `after` left alone): [(to, tokens, transfer)], and what is still needed."""
    got = []
    for ident in sorted(set(idents)):
        if need <= 0:
            break
        left, to = amounts[ident]
        if left <= 0 or to == skip or (after is not None and ident <= after):
            continue
        x = min(left, need)
        amounts[ident][0] = left - x
        need -= x
        got.append((to, x, ident))
    return got, max(0.0, need)


def follow(w: dict, amounts: dict[tuple[int, int], list], classify: Classifier,
           ether: dict[tuple[int, int], list] | None = None) -> tuple[dict[str, float], float, float, str]:
    """Where one withdrawal's funds went (the module's head): ({address: tokens}, held, unobserved, how). WETH paid
    out as ether is followed through the owner's own payments of ether (`ether`, R12's third scan) when the owner is
    an account that sends transactions; else it is unobserved."""
    tokens, owner, rcv = w["tokens"], w["owner"], w["receiver"]
    parts: dict[str, float] = defaultdict(float)
    if not w["window"]:
        return parts, 0.0, tokens, "without_window"               # R12 did not search it
    elsewhere = bool(rcv) and rcv != owner
    if elsewhere and not w["receiver_searched"]:
        return parts, 0.0, tokens, "receiver_not_searched"         # its transaction's index was unknown to R12
    if elsewhere and not w["receiver_t"]:
        if w["weth"] and classify.paid_as_ether(rcv, w["routed"], w["pool"]):
            if ether is not None and w["ether_window"] and w["eoa"]:
                got, held = _take(ether, w["ether_t"], tokens, skip=owner)
                for to, x, _ident in got:
                    parts[to] += x
                return parts, held, 0.0, "paid_as_ether_followed"
            return parts, 0.0, tokens, "paid_as_ether"
        parts[rcv] += tokens
        return parts, 0.0, 0.0, "paid_to_another_address"          # which sent nothing on in the transaction
    back, after = tokens, None
    how = "paid_to_the_owner"
    if elsewhere:
        how = "routed"
        got, kept = _take(amounts, w["receiver_t"], tokens)
        back = 0.0
        for to, x, ident in got:
            if to == owner:
                back += x
                after = ident if after is None else min(after, ident)
            else:
                parts[to] += x
        if kept > 0:
            parts[rcv] += kept                                     # kept by the address paid
    got, held = _take(amounts, w["owner_t"], back, skip=owner, after=after)
    for to, x, _ident in got:
        parts[to] += x
    return parts, held, 0.0, how


def build_month(settings, store, hour_index, month: str, pools: dict[str, dict[str, str]], classify: Classifier, *,
                force: bool = False) -> list[dict[str, Any]]:
    frame = P.Frame(settings, hour_index, month)
    markets = [m for m in list(settings.markets) + list(settings.comets) if pools.get(m)]
    if not frame.H or not markets:
        return [{"month": month, "status": "no hours"}]
    paths = month_inputs(settings, store, month)
    digest = month_digest(settings, store, month, paths, pools)
    outs = {m: store.partition(D6_DESTINATIONS, market=m, month=month) for m in markets}
    if not force and all(store.is_complete(p, {"digest": digest}) for p in outs.values()):
        return [{"month": month, "status": "skipped (complete)"}]
    prev, nxt = _months_around(month)
    ids: dict[str, int] = {}
    wd = _withdrawals(settings, store, markets, pools, frame, ids, [prev, month])
    _read_windows(store, wd, [prev, month, nxt])
    amounts = _read_transfers(store, wd, [prev, month, nxt])
    ether = _read_ether(store, wd, [prev, month, nxt])
    status = P.Status(store, [month, nxt], ids, frame.T0)
    # whose ether can be followed: owners that send transactions themselves (R15's plain and EIP-7702 accounts)
    paid = [k for k, w in wd.items() if w["ether_window"]]
    if paid:
        types = P.Status(store, [prev, month, nxt], ids, frame.T0)
        run = types.at(np.array([wd[k]["wid"] for k in paid], dtype=np.int64),
                       np.array([wd[k]["hour"] for k in paid], dtype=np.int64))
        typ = np.where(run >= 0, types.type[np.maximum(run, 0)], 0) if len(types.type) else np.zeros(len(paid))
        for k, e in zip(paid, np.isin(typ, [P.TYPE_CODES["plain"], P.TYPE_CODES["eip7702_delegated"]]).tolist(),
                        strict=True):
            wd[k]["eoa"] = bool(e)
    keys = sorted((k for k, w in wd.items() if w["this_month"]), key=lambda k: (wd[k]["block"], k[2], k[3], k[0]))
    groups = status.groups(status.at(np.array([wd[k]["wid"] for k in keys], dtype=np.int64),
                                     np.array([wd[k]["hour"] for k in keys], dtype=np.int64))) if keys else {}
    at = {k: j for j, k in enumerate(keys)}
    rows: dict[tuple, dict] = {}
    stats: dict[str, Counter] = defaultdict(Counter)
    tallies: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    unknown: Counter = Counter()          # (market, token, contract): tokens sent to contracts not recognised
    not_probed = classify.counts["not_probed"]
    # every withdrawal in the chain's order, the month before's too: each takes from the transfers it holds
    for k in sorted(wd, key=lambda k: (wd[k]["block"], k[2], k[3], k[0])):
        w = wd[k]
        parts, held, unobserved, how = follow(w, amounts, classify, ether)
        if not w["this_month"]:
            continue
        mk, token, tokens = k[0], w["pool"], w["tokens"]
        st = stats[mk]
        st["withdrawals"] += 1
        st[how] += 1
        amounts_c = dict.fromkeys(CLASSES, 0.0)
        amounts_c["held"], amounts_c["unobserved"] = held, unobserved
        in_ether = how == "paid_as_ether_followed"
        for to, v in parts.items():
            c = classify.ether(to, mk, token) if in_ether else classify(to, token, mk)
            amounts_c[c] += v
            if c == "unidentified":
                kind = classify.kind(to, token)
                tallies[mk][f"unidentified_to_{kind}"][token] += v
                if kind == "contracts" and to != CREATION:           # a new contract has no address to list
                    unknown[(mk, token, to)] += v
            elif c == "lending" and to in classify.pool_of:
                tallies[mk]["lending_to_study_markets"][token] += v       # another of the study's pools
        tallies[mk]["lending"][token] += amounts_c["lending"]
        if how not in ("paid_to_the_owner", "routed"):
            tallies[mk][f"tokens_{how}"][token] += tokens
        in_group = False
        j = at[k]
        for g in GROUPS:
            if not groups[g][j]:
                continue
            in_group |= g in PARTITION
            row = rows.setdefault((mk, token, w["hour"], g), {"withdrawn": 0.0, **dict.fromkeys(CLASSES, 0.0),
                                                                "windows_cut_short": 0.0, "withdrawals": 0})
            row["withdrawn"] += tokens
            for c in CLASSES:
                row[c] += amounts_c[c]
            row["windows_cut_short"] += tokens if w["cut"] or (in_ether and w["ether_cut"]) else 0.0
            row["withdrawals"] += 1
        if not in_group:
            tallies[mk]["ungrouped_tokens"][token] += tokens
    stats_all = {"destinations_not_probed": classify.counts["not_probed"] - not_probed,
                 "transfers_read": len(amounts), "ether_payments_read": len(ether)}
    done = []
    for mk in markets:
        mine = sorted((k, v) for k, v in rows.items() if k[0] == mk)
        table = pa.table({
            "market": pa.array([k[0] for k, _ in mine], pa.string()),
            "reserve": pa.array([k[1] for k, _ in mine], pa.string()),
            "hour_utc": pa.array([int(frame.T0 + k[2] * P.HOUR) for k, _ in mine], pa.int64()).cast(_TS),
            "group": pa.array([k[3] for k, _ in mine], pa.string()),
            **{c: pa.array([v[c] for _, v in mine], pa.float64())
               for c in ("withdrawn", *CLASSES, "windows_cut_short")},
            "withdrawals": pa.array([v["withdrawals"] for _, v in mine], pa.int64()),
        }, schema=DEST_SCHEMA)
        top: dict[str, list] = defaultdict(list)
        for (m_, tok, to), v in unknown.most_common():
            if m_ == mk and len(top[tok]) < UNKNOWN_LISTED:
                top[tok].append([to, round(v, 6)])
        params = {"market": mk, "month": month, "digest": digest, "rules": RULES, "rows": table.num_rows,
                  "unidentified_contracts": dict(top), "stats": dict(stats[mk]), "month_stats": stats_all,
                  **{name: {t: round(v, 9) for t, v in c.items()} for name, c in sorted(tallies[mk].items())}}
        params.setdefault("ungrouped_tokens", {})
        store.write(table, outs[mk], name="D6_destinations", params=params, inputs=paths)
        done.append({"market": mk, "month": month, "status": "built", "rows": table.num_rows})
    return done


def build_destinations(settings, store, hour_index, *, months: list[str] | None = None,
                       force: bool = False) -> list[dict[str, Any]]:
    from ch1runs.shocks import pools_of

    out = [build_bot_links(settings, store), build_deposit_addresses(settings, store, force=force)]
    if not store.file(*PROBES_FILE).is_file():
        raise SystemExit("run `ch1runs destination-probes` first")
    classify = Classifier(store, load_lists(settings))
    pools = pools_of(settings, store)
    every = iter_months(settings.state_start, settings.extraction_end)
    for month in (months or every):
        out += build_month(settings, store, hour_index, month, pools, classify, force=force)
    if classify.counts:
        log.info("destinations: %s", dict(classify.counts))
    return out
