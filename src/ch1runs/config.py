"""Load the study and market configuration (config/*.yaml) and the environment.

Secrets never live in the YAML files: the RPC endpoint comes from ETH_RPC_URL,
read from the environment or from a `.env` file at the repository root.
"""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ch1runs.util import norm_address, parse_date

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Window:
    name: str
    start: dt.date
    end: dt.date


@dataclass(frozen=True)
class LogsConfig:
    initial_block_range: int = 2000
    max_block_range: int = 20000
    min_block_range: int = 1
    target_logs_per_request: int = 5000
    max_addresses_per_request: int = 250


@dataclass(frozen=True)
class MulticallConfig:
    address: str = "0xca11bde05977b3631167028862be2a173976ca11"
    max_calls_per_multicall: int = 150
    hours_per_batch: int = 24


@dataclass(frozen=True)
class RpcConfig:
    url: str | None
    max_requests_per_second: float = 10.0  # calls per second; each call in a batch counts
    max_batch_size: int = 50
    timeout_seconds: float = 90.0
    max_retries: int = 8
    logs: LogsConfig = field(default_factory=LogsConfig)
    multicall: MulticallConfig = field(default_factory=MulticallConfig)


@dataclass(frozen=True)
class MarketConfig:
    key: str
    family: str
    label: str
    design_role: str
    pool_addresses_provider: str
    pool: str
    pool_configurator: str
    oracle: str
    deploy_block: int | None = None


@dataclass(frozen=True)
class CometConfig:
    """A Compound v3 market: the Comet proxy, its base token and the shared configurator."""

    key: str
    label: str
    design_role: str
    comet: str
    base_token: str
    configurator: str
    deploy_block: int | None = None


@dataclass(frozen=True)
class IlkConfig:
    """A Sky vault type that supplies a lending market: a D3M or an allocator.

    `urn` is the address whose vault holds the debt in the Vat: the D3M pool, or the allocator vault.
    """

    ilk: str
    kind: str  # "d3m" or "allocator"
    urn: str
    note: str = ""


@dataclass(frozen=True)
class SkyConfig:
    pot: str
    susds: str
    vat: str
    auto_line: str
    d3m_hub: str
    ilks: tuple[IlkConfig, ...]
    holders: dict[str, str]  # label -> address whose aToken balances R09 reads


@dataclass(frozen=True)
class Settings:
    root: Path
    config_dir: Path
    data_dir: Path
    reports_dir: Path
    chain_id: int
    windows: dict[str, Window]
    history_start: dt.date
    state_start: dt.date
    extraction_end: dt.date
    grid_minutes: int
    finality: str
    rpc: RpcConfig
    markets: dict[str, MarketConfig]
    registry_scan_fallback_block: int
    comet_history_start: dt.date | None = None
    comets: dict[str, CometConfig] = field(default_factory=dict)
    sky: SkyConfig | None = None

    @property
    def index_start(self) -> dt.date:
        """First day of the hour index R01: early enough for every protocol's event history."""
        if self.comets and self.comet_history_start:
            return min(self.history_start, self.comet_history_start)
        return self.history_start

    def market(self, key: str) -> MarketConfig:
        try:
            return self.markets[key]
        except KeyError:
            raise SystemExit(f"unknown market {key!r}; choose from {sorted(self.markets)}") from None

    def comet(self, key: str) -> CometConfig:
        try:
            return self.comets[key]
        except KeyError:
            raise SystemExit(f"unknown Compound v3 market {key!r}; choose from {sorted(self.comets)}") from None


def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines; existing environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def load_settings(config_dir: str | Path | None = None, root: str | Path | None = None) -> Settings:
    root_path = Path(root or os.environ.get("CH1RUNS_ROOT") or REPO_ROOT).resolve()
    load_dotenv(root_path / ".env")
    cfg_dir = Path(config_dir or os.environ.get("CH1RUNS_CONFIG_DIR") or root_path / "config").resolve()
    study = _read_yaml(cfg_dir / "study.yaml")
    markets_yaml = _read_yaml(cfg_dir / "markets.yaml")

    windows = {
        name: Window(name, parse_date(w["start"]), parse_date(w["end"]))
        for name, w in (study.get("windows") or {}).items()
    }
    ext = study["extraction"]
    rpc_raw = study.get("rpc", {})
    logs_raw = dict(rpc_raw.get("logs") or {})
    if os.environ.get("RPC_MAX_BLOCK_RANGE"):  # provider cap on eth_getLogs block ranges
        cap = int(os.environ["RPC_MAX_BLOCK_RANGE"])
        logs_raw["max_block_range"] = cap
        logs_raw["initial_block_range"] = min(int(logs_raw.get("initial_block_range", 2000)), cap)
    logs_cfg = LogsConfig(**logs_raw)
    mc_raw = dict(rpc_raw.get("multicall") or {})
    if "address" in mc_raw:
        mc_raw["address"] = norm_address(mc_raw["address"])
    rpc = RpcConfig(
        url=os.environ.get("ETH_RPC_URL") or None,
        max_requests_per_second=float(os.environ.get("RPC_MAX_RPS") or rpc_raw.get(
            "max_calls_per_second", rpc_raw.get("max_requests_per_second", 10))),
        max_batch_size=int(os.environ.get("RPC_MAX_BATCH", rpc_raw.get("max_batch_size", 50))),
        timeout_seconds=float(rpc_raw.get("timeout_seconds", 90)),
        max_retries=int(rpc_raw.get("max_retries", 8)),
        logs=logs_cfg,
        multicall=MulticallConfig(**mc_raw),
    )
    markets: dict[str, MarketConfig] = {}
    for key, m in (markets_yaml.get("markets") or {}).items():
        markets[key] = MarketConfig(
            key=key,
            family=m["family"],
            label=m["label"],
            design_role=m.get("design_role", ""),
            pool_addresses_provider=norm_address(m["pool_addresses_provider"]),
            pool=norm_address(m["pool"]),
            pool_configurator=norm_address(m["pool_configurator"]),
            oracle=norm_address(m["oracle"]),
            deploy_block=m.get("deploy_block"),
        )
    comets: dict[str, CometConfig] = {}
    comet_raw = markets_yaml.get("compound_v3") or {}
    for key, m in (comet_raw.get("markets") or {}).items():
        comets[key] = CometConfig(
            key=key,
            label=m["label"],
            design_role=m.get("design_role", ""),
            comet=norm_address(m["comet"]),
            base_token=norm_address(m["base_token"]),
            configurator=norm_address(comet_raw["configurator"]),
            deploy_block=m.get("deploy_block"),
        )
    sky = None
    if markets_yaml.get("sky"):
        s = markets_yaml["sky"]
        sky = SkyConfig(
            pot=norm_address(s["pot"]),
            susds=norm_address(s["susds"]),
            vat=norm_address(s["vat"]),
            auto_line=norm_address(s["auto_line"]),
            d3m_hub=norm_address(s["d3m_hub"]),
            ilks=tuple(IlkConfig(ilk=name, kind=v["kind"], urn=norm_address(v["urn"]), note=v.get("note", ""))
                       for name, v in (s.get("ilks") or {}).items()),
            holders={label: norm_address(a) for label, a in (s.get("holders") or {}).items()},
        )

    data_dir = Path(os.environ.get("CH1RUNS_DATA_DIR") or root_path / "data").expanduser().resolve()
    reports_dir = Path(os.environ.get("CH1RUNS_REPORTS_DIR") or root_path / "reports").expanduser().resolve()
    return Settings(
        root=root_path,
        config_dir=cfg_dir,
        data_dir=data_dir,
        reports_dir=reports_dir,
        chain_id=int(study.get("chain", {}).get("chain_id", 1)),
        windows=windows,
        history_start=parse_date(ext["history_start"]),
        state_start=parse_date(ext["state_start"]),
        extraction_end=parse_date(ext["end"]),
        grid_minutes=int(ext.get("grid_minutes", 60)),
        finality=str(ext.get("finality", "finalized")),
        rpc=rpc,
        markets=markets,
        registry_scan_fallback_block=int(markets_yaml.get("registry_scan_fallback_block", 16_000_000)),
        comet_history_start=parse_date(ext["comet_history_start"]) if ext.get("comet_history_start") else None,
        comets=comets,
        sky=sky,
    )
