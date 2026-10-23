"""Event and function ABI helpers: parse Solidity declarations, hash, encode, decode.

Event declarations are kept as Solidity text (copied from the protocols'
interface files) so a reader can check them line by line against the source.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from eth_utils import keccak

# Compound v3 structs in Configurator events (compound-finance/comet, contracts/CometConfiguration.sol):
# AssetConfig(asset, priceFeed, decimals, borrowCollateralFactor, liquidateCollateralFactor,
# liquidationFactor, supplyCap) and Configuration(governor, pauseGuardian, baseToken,
# baseTokenPriceFeed, extensionDelegate, 12 uint64 rate and tracking parameters, baseMinForRewards,
# baseBorrowMin, targetReserves, assetConfigs).
COMET_ASSET_CONFIG = "(address,address,uint8,uint64,uint64,uint64,uint128)"
COMET_CONFIGURATION = ("(address,address,address,address,address," + ",".join(["uint64"] * 12)
                       + ",uint104,uint104,uint104," + COMET_ASSET_CONFIG + "[])")

# Morpho Blue (morpho-org/morpho-blue, src/interfaces/IMorpho.sol): a market's id is a bytes32 (`type Id is
# bytes32`), and MarketParams(loanToken, collateralToken, oracle, irm, lltv) is a struct.
MORPHO_MARKET_PARAMS = "(address,address,address,address,uint256)"
# Aave Governance v3 (bgd-labs/aave-governance-v3): AccessControl is an enum, and a payload's ExecutionAction is
# (target, withDelegateCall, accessLevel, value, signature, callData). Aave Governance v2 names its executors by
# their interface, IExecutorWithTimelock.
AAVE_EXECUTION_ACTION = "(address,bool,uint8,uint256,string,bytes)"

# Solidity types in declarations that the ABI encodes as something simpler.
TYPE_ALIASES = {
    "DataTypes.InterestRateMode": "uint8",
    "InterestRateMode": "uint8",
    "AssetConfig": COMET_ASSET_CONFIG,
    "Configuration": COMET_CONFIGURATION,
    "Id": "bytes32",
    "MarketParams": MORPHO_MARKET_PARAMS,
    "PayloadsControllerUtils.AccessControl": "uint8",
    "ExecutionAction[]": AAVE_EXECUTION_ACTION + "[]",
    "IExecutorWithTimelock": "address",
}

_STATIC = re.compile(r"^(address|bool|u?int\d*|bytes([1-9]|[12]\d|3[0-2]))$")


class DecodeError(ValueError):
    pass


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    indexed: bool


@dataclass(frozen=True)
class EventSpec:
    name: str
    params: tuple[Param, ...]
    source: str = ""

    @cached_property
    def signature(self) -> str:
        return f"{self.name}({','.join(p.type for p in self.params)})"

    @cached_property
    def topic0(self) -> str:
        return "0x" + keccak(text=self.signature).hex()

    @cached_property
    def indexed(self) -> tuple[Param, ...]:
        return tuple(p for p in self.params if p.indexed)

    @cached_property
    def data_params(self) -> tuple[Param, ...]:
        return tuple(p for p in self.params if not p.indexed)

    @cached_property
    def static_data(self) -> bool:
        return all(_STATIC.match(p.type) for p in self.data_params)


def canonical_type(raw: str) -> str:
    t = TYPE_ALIASES.get(raw, raw)
    array = re.fullmatch(r"(u?int)((\[\d*\])+)", t)  # uint[] is uint256[] in a signature, as uint is uint256
    if array:
        return array.group(1) + "256" + array.group(2)
    if t == "uint":
        return "uint256"
    if t == "int":
        return "int256"
    return t


def parse_event(declaration: str, source: str = "") -> EventSpec:
    """Parse 'Name(type [indexed] name, ...)' as written in a Solidity interface."""
    text = " ".join(declaration.split())
    m = re.fullmatch(r"(?:event\s+)?(\w+)\s*\((.*)\)\s*;?", text)
    if not m:
        raise ValueError(f"cannot parse event declaration: {declaration!r}")
    name, body = m.group(1), m.group(2).strip()
    params: list[Param] = []
    if body:
        for i, part in enumerate(body.split(",")):
            tokens = part.split()
            if not tokens:
                raise ValueError(f"empty parameter in {declaration!r}")
            ptype = canonical_type(tokens[0])
            indexed = "indexed" in tokens[1:]
            rest = [t for t in tokens[1:] if t != "indexed"]
            pname = rest[-1] if rest else f"arg{i}"
            params.append(Param(pname, ptype, indexed))
    return EventSpec(name, tuple(params), source)


def _static_value(abi_type: str, word: bytes) -> Any:
    if len(word) != 32:
        raise DecodeError(f"word of {len(word)} bytes for {abi_type}")
    if abi_type == "address":
        return "0x" + word[12:].hex()
    if abi_type == "bool":
        return int.from_bytes(word, "big") != 0
    if abi_type.startswith("uint"):
        return int.from_bytes(word, "big")
    if abi_type.startswith("int"):
        return int.from_bytes(word, "big", signed=True)
    if abi_type.startswith("bytes"):
        return "0x" + word[: int(abi_type[5:])].hex()
    raise DecodeError(f"not a static type: {abi_type}")


def _normalise(value: Any) -> Any:
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        return value.lower()
    if isinstance(value, (list, tuple)):
        return [_normalise(v) for v in value]
    return value


def decode_log(spec: EventSpec, topics: Sequence[str | None], data: str) -> dict[str, Any]:
    """Decode one log into {param name: value}; addresses lower-case, ints exact."""
    present = [t for t in topics[1:] if t is not None]
    if len(present) != len(spec.indexed):
        raise DecodeError(f"{spec.name}: {len(present)} topics for {len(spec.indexed)} indexed params")
    values: dict[str, Any] = {}
    for param, topic in zip(spec.indexed, present, strict=True):
        if _STATIC.match(param.type):
            values[param.name] = _static_value(param.type, bytes.fromhex(topic[2:]))
        else:  # dynamic indexed values (string, bytes) are stored as their hash
            values[param.name] = topic.lower()
    payload = bytes.fromhex(data[2:] if data.startswith("0x") else data)
    if spec.data_params:
        if spec.static_data:
            need = 32 * len(spec.data_params)
            if len(payload) < need:
                raise DecodeError(f"{spec.name}: data has {len(payload)} bytes, needs {need}")
            for i, param in enumerate(spec.data_params):
                values[param.name] = _static_value(param.type, payload[32 * i : 32 * (i + 1)])
        else:
            try:
                decoded = abi_decode([p.type for p in spec.data_params], payload)
            except Exception as exc:  # eth_abi raises several exception types
                raise DecodeError(f"{spec.name}: {exc}") from exc
            for param, value in zip(spec.data_params, decoded, strict=True):
                values[param.name] = _normalise(value)
    return values


class EventRegistry:
    """topic0 -> EventSpec, per contract role (pool, configurator, aToken...)."""

    def __init__(self, declarations_by_role: dict[str, Sequence[str]]):
        self._by_role: dict[str, dict[str, list[EventSpec]]] = {}
        for role, decls in declarations_by_role.items():
            table: dict[str, list[EventSpec]] = {}
            for decl in decls:
                spec = parse_event(decl)
                specs = table.setdefault(spec.topic0, [])
                if all(s.params != spec.params for s in specs):
                    specs.append(spec)
            self._by_role[role] = table

    def roles(self) -> list[str]:
        return sorted(self._by_role)

    def lookup(self, role: str, topic0: str | None, n_topics: int) -> EventSpec | None:
        """The spec for a log, using the number of topics to pick between indexing variants."""
        if topic0 is None:
            return None
        specs = self._by_role.get(role, {}).get(topic0.lower())
        if not specs:
            return None
        for spec in specs:
            if len(spec.indexed) == n_topics - 1:
                return spec
        return None

    def specs(self, role: str) -> list[EventSpec]:
        return [s for specs in self._by_role.get(role, {}).values() for s in specs]


# ----------------------------------------------------------------------- functions

def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def encode_call(signature: str, *args: Any) -> bytes:
    """Calldata for 'name(type1,type2)' with the given arguments."""
    m = re.fullmatch(r"\w+\((.*)\)", signature)
    if not m:
        raise ValueError(f"bad function signature {signature!r}")
    types = [t for t in _split_types(m.group(1))]
    if len(types) != len(args):
        raise ValueError(f"{signature} takes {len(types)} args, got {len(args)}")
    return selector(signature) + (abi_encode(types, list(args)) if types else b"")


def _split_types(body: str) -> list[str]:
    """Split a type list at top-level commas (tuples may nest)."""
    out, depth, cur = [], 0, ""
    for ch in body:
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        depth += ch == "("
        depth -= ch == ")"
        cur += ch
    if cur:
        out.append(cur)
    return [t.strip() for t in out if t.strip()]


def decode_return(types: Sequence[str], data: bytes) -> tuple[Any, ...]:
    return tuple(_normalise(v) for v in abi_decode(list(types), data))
