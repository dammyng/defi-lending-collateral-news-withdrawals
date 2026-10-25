"""Load the study and market configuration (config/*.yaml) and the environment.

Secrets never live in the YAML files: the RPC endpoint comes from ETH_RPC_URL, and the Google Cloud
project that BigQuery bills from GOOGLE_CLOUD_PROJECT, read from the environment or from a `.env` file
at the repository root.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from collections import Counter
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


PRICE_CLASSES = ("exchange", "staking", "btc_wrapper", "stable", "yield", "pegged", "other")


@dataclass(frozen=True)
class ExchangePair:
    """A market on an exchange: Binance spot pair (ETHUSDT) or Coinbase product (ETH-USD)."""

    venue: str
    symbol: str
    base: str
    quote: str


@dataclass(frozen=True)
class RateSpec:
    """How to read an exchange rate: a call on the token itself, or Aave's price adapter (`aave_adapter`)."""

    mode: str  # "call" or "aave_adapter"
    call: str | None = None
    decimals: int = 18


@dataclass(frozen=True)
class PriceAsset:
    key: str
    address: str
    cls: str
    refs: tuple[str, ...] = ()
    binance: str | None = None
    coinbase: str | None = None
    rate: RateSpec | None = None
    underlying: str | None = None
    peg: str | None = None


@dataclass(frozen=True)
class ChainlinkFeed:
    key: str
    proxy: str
    description: str


@dataclass(frozen=True)
class Episode:
    """A named stress episode: [start, end) in UTC, end already padded."""

    key: str
    start: dt.datetime
    end: dt.datetime
    label: str


@dataclass(frozen=True)
class BalancerConfig:
    """Balancer's contracts: the two Vaults (pools are found from their events), v2's BalancerQueries and the
    v3 Router (the quotes). v3 may be left out (both of its addresses)."""

    v2_vault: str
    v2_queries: str
    v3_vault: str | None = None
    v3_router: str | None = None


@dataclass(frozen=True)
class UniswapV4Config:
    """Uniswap v4's PoolManager (pools are found from its events) and its StateView lens (the hourly reads)."""

    pool_manager: str
    state_view: str


@dataclass(frozen=True)
class NoMarket:
    """Hours declared without a market price for an asset, with the reason: [start, end) in UTC, whole days."""

    asset: str  # its key in config/prices.yaml
    start: dt.datetime
    end: dt.datetime
    reason: str


@dataclass(frozen=True)
class PricesConfig:
    start: dt.date
    binance_url: str
    coinbase_url: str
    coinbase_rps: float
    pairs: tuple[ExchangePair, ...]
    dollar_conversion: dict[str, ExchangePair | None]  # quote asset -> the pair that turns it into dollars
    uniswap_v3_factory: str
    uniswap_v3_fees: tuple[int, ...]
    curve_metaregistry: str | None
    keep_share: float
    sample_every_months: int
    aave_oracle: str | None
    references: dict[str, tuple[str, int]]  # key -> (address, decimals)
    assets: dict[str, PriceAsset]
    chainlink: tuple[ChainlinkFeed, ...]
    balancer: BalancerConfig | None = None
    uniswap_v4: UniswapV4Config | None = None
    no_market: tuple[NoMarket, ...] = ()

    def pair(self, venue: str, symbol: str) -> ExchangePair:
        for p in self.pairs:
            if p.venue == venue and p.symbol == symbol:
                return p
        raise KeyError(f"{venue} {symbol} is not in config/prices.yaml")

    def address_of(self, key: str) -> str:
        """Address of a reference token or a configured asset."""
        if key in self.references:
            return self.references[key][0]
        if key in self.assets:
            return self.assets[key].address
        raise KeyError(f"{key!r} is neither a reference nor an asset in config/prices.yaml")

    def asset_at(self, address: str) -> PriceAsset | None:
        address = address.lower()
        return next((a for a in self.assets.values() if a.address == address), None)


@dataclass(frozen=True)
class BigQueryConfig:
    """Google's public Ethereum dataset on BigQuery (chunk 6) and the limits on what its queries may cost."""

    dataset: str                # project.dataset, e.g. bigquery-public-data.goog_blockchain_ethereum_mainnet_us
    location: str               # where its jobs run (the dataset's location)
    price_usd_per_tib: float    # on-demand list price, for the estimates printed before anything runs
    max_gib_per_query: float    # a query estimated above this is not run, and no job may bill more
    max_usd_per_command: float  # a command whose queries add up to more stops before running any
    project: str | None = None  # the Google Cloud project billed, from GOOGLE_CLOUD_PROJECT (never in the YAML)


@dataclass(frozen=True)
class MorphoConfig:
    """Morpho Blue (chunk 6, R19): one contract that holds every market."""

    address: str
    deploy_block: int | None = None  # None: found by searching eth_getCode


ISSUANCE_STANDARDS = ("fiat_token", "tether")


@dataclass(frozen=True)
class IssuanceToken:
    """A stablecoin whose mints and burns R12 reads (chunk 6)."""

    key: str        # its symbol (USDC, USDT)
    address: str
    standard: str   # fiat_token (Circle: Mint, Burn) or tether (Tether: Issue, Redeem, DestroyedBlackFunds)


ACTOR_TYPES = ("steward", "risk_oracle", "guardian", "automation", "deployer")


@dataclass(frozen=True)
class Actor:
    """An account behind configuration changes that are not votes (config/governance.yaml)."""

    address: str
    match: str        # "to" (the transaction's target) or "from" (its sender)
    type: str         # one of ACTOR_TYPES
    label: str
    source: str
    confidence: str   # documented or inferred


@dataclass(frozen=True)
class GovernanceConfig:
    """Governance contracts (R18, chunk 6) and the actors behind other configuration changes."""

    contracts: dict[str, str]  # key -> address
    actors: tuple[Actor, ...]
    ipfs_gateways: tuple[str, ...] = ()  # tried in turn for each IPFS document
    batchers: dict[str, str] = field(default_factory=dict)  # address -> label: contracts that batch others' calls


@dataclass(frozen=True)
class Source:
    publisher: str
    title: str
    date: dt.date | None  # None when the page shows no date
    url: str


@dataclass(frozen=True)
class Incident:
    """A hand-coded incident (config/incidents.yaml): its start, first on-chain transaction and sources."""

    key: str
    title: str
    start: dt.datetime
    sources: tuple[Source, ...]
    first_tx: str | None = None
    markets: tuple[str, ...] = ()
    assets: tuple[str, ...] = ()
    episode: str | None = None
    note: str = ""


LABEL_TYPES = ("plain", "safe", "erc4337_account", "eip7702_delegated", "proxy_wallet", "vault", "treasury",
               "exchange", "d3m", "liquidity_layer", "contract")


@dataclass(frozen=True)
class ManualLabel:
    address: str
    type: str
    detail: str
    source: str


@dataclass(frozen=True)
class LabelsConfig:
    """Wallet labels (R15, chunk 6): the registries and lists that name contract wallets (config/labels.yaml)."""

    safe_singletons: dict[str, str]   # singleton address -> Safe version
    entry_points: dict[str, str]      # EntryPoint address -> version
    dsproxy_factory: str | None
    instadapp_list: str | None
    manual: tuple[ManualLabel, ...] = ()
    per_call: int = 380
    per_call_override: int = 1000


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
    comet_state_start: dt.date | None = None
    sky: SkyConfig | None = None
    prices: PricesConfig | None = None
    episodes: tuple[Episode, ...] = ()
    episode_pad_hours: int = 0  # config/episodes.yaml `pad_hours`: already in each episode's end
    bigquery: BigQueryConfig | None = None
    morpho: MorphoConfig | None = None
    issuance: tuple[IssuanceToken, ...] = ()
    governance: GovernanceConfig | None = None
    incidents: tuple[Incident, ...] = ()
    labels: LabelsConfig | None = None

    @property
    def index_start(self) -> dt.date:
        """First day of the hour index R01: early enough for every protocol's event history."""
        if self.comets and self.comet_history_start:
            return min(self.history_start, self.comet_history_start)
        return self.history_start

    @property
    def comet_state_from(self) -> dt.date:
        """First day of Compound v3's hourly state (R07): each market's launch, since the ledger's principals need
        the index from then (chunk 7); the other hourly state starts at state_start."""
        return self.comet_state_start or self.state_start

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


def _load_prices(raw: dict[str, Any]) -> PricesConfig:
    """config/prices.yaml, checked for internal consistency (every name it uses is defined)."""
    ex = raw.get("exchanges") or {}
    pairs: list[ExchangePair] = []
    for venue in ("binance", "coinbase"):
        listed = (ex.get(venue) or {}).get("symbols" if venue == "binance" else "products") or {}
        pairs += [ExchangePair(venue, str(sym), str(v["base"]), str(v["quote"])) for sym, v in listed.items()]

    def find_pair(venue: str, symbol: str) -> ExchangePair:
        hit = [p for p in pairs if p.venue == venue and p.symbol == symbol]
        if not hit:
            raise SystemExit(f"config/prices.yaml: {venue} {symbol} is used but not listed under exchanges")
        return hit[0]

    conversion: dict[str, ExchangePair | None] = {}
    for quote, spec in (raw.get("dollar_conversion") or {"USD": None}).items():
        conversion[str(quote)] = None if spec is None else find_pair(spec["venue"], spec["symbol"])
    for p in pairs:
        if p.quote not in conversion:
            raise SystemExit(f"config/prices.yaml: no dollar conversion for {p.venue} {p.symbol}'s quote {p.quote}")
    refs = {str(k): (norm_address(v["address"]), int(v["decimals"])) for k, v in (raw.get("references") or {}).items()}
    assets: dict[str, PriceAsset] = {}
    for key, v in (raw.get("assets") or {}).items():
        key = str(key)
        cls = v.get("class")
        if cls not in PRICE_CLASSES:
            raise SystemExit(f"config/prices.yaml: {key} has class {cls!r}; use one of {', '.join(PRICE_CLASSES)}")
        rate = v.get("rate")
        if rate == "aave_adapter":
            spec = RateSpec("aave_adapter")
        elif isinstance(rate, dict):
            spec = RateSpec("call", str(rate["call"]), int(rate.get("decimals", 18)))
        elif rate is None:
            spec = None
        else:
            raise SystemExit(f"config/prices.yaml: {key}'s rate must be `aave_adapter` or {{call, decimals}}")
        for venue in ("binance", "coinbase"):
            if v.get(venue):
                find_pair(venue, str(v[venue]))
        assets[key] = PriceAsset(key=key, address=norm_address(v["address"]), cls=cls,
                                 refs=tuple(str(r) for r in v.get("refs") or ()),
                                 binance=v.get("binance"), coinbase=v.get("coinbase"), rate=spec,
                                 underlying=v.get("underlying"), peg=v.get("peg"))
    for a in assets.values():
        for name in (*a.refs, a.underlying, a.peg):
            if name and name not in refs and name not in assets:
                raise SystemExit(f"config/prices.yaml: {a.key} names {name!r}, neither a reference nor an asset")
        if a.cls == "yield" and not (a.underlying and a.rate):
            raise SystemExit(f"config/prices.yaml: {a.key} is a yield token and needs `underlying` and `rate`")
        if a.cls == "pegged" and not a.peg:
            raise SystemExit(f"config/prices.yaml: {a.key} is pegged and needs `peg`")
    dex = raw.get("dex") or {}
    bal = dex.get("balancer")
    balancer = None
    if bal:
        missing = [k for k in ("v2_vault", "v2_queries") if not bal.get(k)]
        if missing:
            raise SystemExit(f"config/prices.yaml: dex.balancer lacks {', '.join(missing)}")
        if bool(bal.get("v3_vault")) != bool(bal.get("v3_router")):
            raise SystemExit("config/prices.yaml: dex.balancer needs both v3_vault and v3_router, or neither")
        balancer = BalancerConfig(*(norm_address(bal[k]) if bal.get(k) else None
                                    for k in ("v2_vault", "v2_queries", "v3_vault", "v3_router")))
    v4 = dex.get("uniswap_v4")
    uniswap_v4 = None
    if v4:
        missing = [k for k in ("pool_manager", "state_view") if not v4.get(k)]
        if missing:
            raise SystemExit(f"config/prices.yaml: dex.uniswap_v4 lacks {', '.join(missing)}")
        uniswap_v4 = UniswapV4Config(norm_address(v4["pool_manager"]), norm_address(v4["state_view"]))
    no_market: list[NoMarket] = []
    for key, spans in (raw.get("no_market") or {}).items():
        key = str(key)
        if key not in assets:
            raise SystemExit(f"config/prices.yaml: no_market names {key!r}, which is not an asset")
        for span in spans or ():
            first, last = parse_date(span["from"]), parse_date(span["to"])
            if last < first:
                raise SystemExit(f"config/prices.yaml: a no_market span of {key} ends before it starts")
            reason = " ".join(str(span.get("reason") or "").split())
            if not reason:
                raise SystemExit(f"config/prices.yaml: a no_market span of {key} gives no reason")
            no_market.append(NoMarket(key, dt.datetime(first.year, first.month, first.day, tzinfo=dt.UTC),
                                      dt.datetime(last.year, last.month, last.day, tzinfo=dt.UTC)
                                      + dt.timedelta(days=1), reason))
    return PricesConfig(
        start=parse_date(raw["start"]),
        binance_url=str((ex.get("binance") or {}).get("base_url", "https://data.binance.vision")).rstrip("/"),
        coinbase_url=str((ex.get("coinbase") or {}).get("base_url", "https://api.exchange.coinbase.com")).rstrip("/"),
        coinbase_rps=float((ex.get("coinbase") or {}).get("requests_per_second", 4)),
        pairs=tuple(pairs),
        dollar_conversion=conversion,
        uniswap_v3_factory=norm_address(dex["uniswap_v3_factory"]),
        uniswap_v3_fees=tuple(int(f) for f in dex.get("uniswap_v3_fees", (100, 500, 3000, 10000))),
        curve_metaregistry=norm_address(dex["curve_metaregistry"]) if dex.get("curve_metaregistry") else None,
        keep_share=float(dex.get("keep_share", 0.05)),
        sample_every_months=int(dex.get("sample_every_months", 3)),
        aave_oracle=norm_address(raw["aave_oracle"]) if raw.get("aave_oracle") else None,
        references=refs,
        assets=assets,
        chainlink=tuple(ChainlinkFeed(str(k), norm_address(v["proxy"]), str(v["description"]))
                        for k, v in (raw.get("chainlink") or {}).items()),
        balancer=balancer,
        uniswap_v4=uniswap_v4,
        no_market=tuple(sorted(no_market, key=lambda n: (n.asset, n.start))),
    )


DATASET_PATTERN = re.compile(r"^[a-z][a-z0-9-]{4,61}[a-z0-9]\.[A-Za-z0-9_]{1,1024}$")


def _load_bigquery(raw: dict[str, Any] | None) -> BigQueryConfig | None:
    """The `bigquery:` section of config/study.yaml; the billed project comes from GOOGLE_CLOUD_PROJECT."""
    if not raw:
        return None
    missing = [k for k in ("dataset", "location", "price_usd_per_tib", "max_gib_per_query", "max_usd_per_command")
               if raw.get(k) in (None, "")]
    if missing:
        raise SystemExit(f"config/study.yaml: bigquery lacks {', '.join(missing)}")
    dataset = str(raw["dataset"]).strip()
    if not DATASET_PATTERN.match(dataset):  # it is written into the SQL, so only a plain project.dataset will do
        raise SystemExit(f"config/study.yaml: bigquery.dataset {dataset!r} is not of the form project.dataset")
    numbers = {k: float(raw[k]) for k in ("price_usd_per_tib", "max_gib_per_query", "max_usd_per_command")}
    bad = [k for k, v in numbers.items() if not v > 0]
    if bad:
        raise SystemExit(f"config/study.yaml: bigquery.{bad[0]} must be above zero")
    return BigQueryConfig(dataset=dataset, location=str(raw["location"]).strip(), **numbers,
                          project=(os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip() or None)


def _load_sources(raw: dict[str, Any]) -> tuple[MorphoConfig | None, tuple[IssuanceToken, ...]]:
    """config/sources.yaml: Morpho Blue (R19) and the stablecoins whose issuance R12 reads."""
    morpho = None
    if raw.get("morpho_blue"):
        m = raw["morpho_blue"]
        if not m.get("address"):
            raise SystemExit("config/sources.yaml: morpho_blue lacks its address")
        morpho = MorphoConfig(norm_address(m["address"]), m.get("deploy_block"))
    tokens = []
    for key, v in (raw.get("stablecoin_issuance") or {}).items():
        if v.get("standard") not in ISSUANCE_STANDARDS:
            raise SystemExit(f"config/sources.yaml: {key}'s standard must be one of {', '.join(ISSUANCE_STANDARDS)}")
        tokens.append(IssuanceToken(str(key), norm_address(v["address"]), str(v["standard"])))
    return morpho, tuple(tokens)


def _checked_address(value: Any, where: str) -> str:
    """An address from a configuration file: mixed case must be a valid EIP-55 checksum, so that a typo stops."""
    from eth_utils import is_checksum_address

    text = str(value).strip()
    if text != text.lower() and not is_checksum_address(text):
        raise SystemExit(f"{where}: {text} is not a valid checksummed address (write it in lower case, or fix it)")
    return norm_address(text)


def _load_governance(raw: dict[str, Any]) -> GovernanceConfig:
    """config/governance.yaml."""
    contracts = {str(k): _checked_address(v, f"config/governance.yaml governance.{k}")
                 for k, v in (raw.get("governance") or {}).items()}
    actors = []
    for i, a in enumerate(raw.get("actors") or ()):
        where = f"config/governance.yaml actors[{i}]"
        if a.get("type") not in ACTOR_TYPES:
            raise SystemExit(f"{where}: type must be one of {', '.join(ACTOR_TYPES)}")
        if a.get("match", "to") not in ("to", "from"):
            raise SystemExit(f"{where}: match must be `to` or `from`")
        if a.get("confidence") not in ("documented", "inferred"):
            raise SystemExit(f"{where}: confidence must be `documented` or `inferred`")
        if not a.get("label") or not a.get("source"):
            raise SystemExit(f"{where}: give a label and a source")
        actors.append(Actor(_checked_address(a["address"], where), str(a.get("match", "to")), str(a["type"]),
                            " ".join(str(a["label"]).split()), " ".join(str(a["source"]).split()),
                            str(a["confidence"])))
    seen = Counter((a.address, a.match) for a in actors)
    twice = [a for a, n in seen.items() if n > 1]
    if twice:
        raise SystemExit(f"config/governance.yaml: {twice[0][0]} is listed twice")
    gateways = raw.get("ipfs_gateways") or ([raw["ipfs_gateway"]] if raw.get("ipfs_gateway") else [])
    gateways = tuple(str(g).strip() for g in gateways if str(g).strip())
    batchers = {_checked_address(v, f"config/governance.yaml batchers.{k}"): str(k)
                for k, v in (raw.get("batchers") or {}).items()}
    return GovernanceConfig(contracts, tuple(actors), gateways, batchers)


def _load_labels(raw: dict[str, Any]) -> LabelsConfig:
    """config/labels.yaml."""
    where = "config/labels.yaml"
    singletons: dict[str, str] = {}
    for version, addresses in (raw.get("safe_singletons") or {}).items():
        for a in addresses if isinstance(addresses, list) else [addresses]:
            singletons[_checked_address(a, f"{where} safe_singletons.{version}")] = str(version)
    entry_points = {_checked_address(a, f"{where} entry_points.{v}"): str(v)
                    for v, a in (raw.get("entry_points") or {}).items()}
    manual = []
    for i, m in enumerate(raw.get("manual") or ()):
        at = f"{where} manual[{i}]"
        if m.get("type") not in LABEL_TYPES:
            raise SystemExit(f"{at}: type must be one of {', '.join(LABEL_TYPES)}")
        if not m.get("source"):
            raise SystemExit(f"{at}: give the source checked")
        manual.append(ManualLabel(_checked_address(m["address"], at), str(m["type"]),
                                  " ".join(str(m.get("detail", "")).split()), " ".join(str(m["source"]).split())))
    twice = [a for a, n in Counter(m.address for m in manual).items() if n > 1]
    if twice:
        raise SystemExit(f"{where}: {twice[0]} is labelled twice by hand")
    probe = raw.get("probe") or {}
    per_call, per_override = int(probe.get("per_call", 380)), int(probe.get("per_call_override", 1000))
    if not 1 <= per_call <= 383:
        raise SystemExit(f"{where}: probe.per_call must be 1 to 383 (EIP-170 caps a create call's answer)")
    if not 1 <= per_override <= 1500:
        raise SystemExit(f"{where}: probe.per_call_override must be 1 to 1500")

    def optional(key):
        return _checked_address(raw[key], f"{where} {key}") if raw.get(key) else None

    return LabelsConfig(singletons, entry_points, optional("dsproxy_factory"), optional("instadapp_list"),
                        tuple(manual), per_call, per_override)


def _load_incidents(raw: dict[str, Any], episodes: tuple[Episode, ...],
                    markets: set[str] | None = None) -> tuple[Incident, ...]:
    """config/incidents.yaml: every incident needs a start, a title and at least two sources with links."""
    known = {e.key for e in episodes}
    out = []
    for key, v in (raw.get("incidents") or {}).items():
        where = f"config/incidents.yaml {key}"
        start = v.get("start")
        if isinstance(start, dt.datetime):
            start = start if start.tzinfo else start.replace(tzinfo=dt.UTC)
        else:
            try:
                start = dt.datetime.fromisoformat(str(start).replace("Z", "+00:00"))
            except ValueError:
                raise SystemExit(f"{where}: start must be a UTC time such as 2026-04-18T17:35:00Z") from None
        sources = []
        for s in v.get("sources") or ():
            if not s.get("url") or not s.get("publisher"):
                raise SystemExit(f"{where}: every source needs a publisher and a url")
            sources.append(Source(str(s["publisher"]), " ".join(str(s.get("title", "")).split()),
                                  parse_date(s["date"]) if s.get("date") else None, str(s["url"])))
        if len(sources) < 2:
            raise SystemExit(f"{where}: give at least two sources (design, R18)")
        tx = v.get("first_tx")
        if tx is not None and not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(tx)):
            raise SystemExit(f"{where}: first_tx must be a transaction hash")
        episode = v.get("episode")
        if episode is not None and str(episode) not in known:
            raise SystemExit(f"{where}: episode {episode!r} is not in config/episodes.yaml")
        unknown = sorted(set(map(str, v.get("markets") or ())) - markets) if markets is not None else []
        if unknown:
            raise SystemExit(f"{where}: {', '.join(unknown)} not a market in config/markets.yaml")
        out.append(Incident(str(key), " ".join(str(v["title"]).split()), start.astimezone(dt.UTC), tuple(sources),
                            str(tx).lower() if tx else None, tuple(str(m) for m in v.get("markets") or ()),
                            tuple(str(a) for a in v.get("assets") or ()), str(episode) if episode else None,
                            " ".join(str(v.get("note", "")).split())))
    return tuple(sorted(out, key=lambda i: i.start))


def _load_episodes(raw: dict[str, Any]) -> tuple[Episode, ...]:
    pad = dt.timedelta(hours=int(raw.get("pad_hours", 0)))
    out = []
    for key, v in (raw.get("episodes") or {}).items():
        first, last = parse_date(v["start"]), parse_date(v["end"])
        if last < first:
            raise SystemExit(f"config/episodes.yaml: {key} ends before it starts")
        start = dt.datetime(first.year, first.month, first.day, tzinfo=dt.UTC)
        end = dt.datetime(last.year, last.month, last.day, tzinfo=dt.UTC) + dt.timedelta(days=1) + pad
        out.append(Episode(str(key), start, end, str(v.get("label", ""))))
    return tuple(sorted(out, key=lambda e: e.start))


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

    prices = _load_prices(_read_yaml(cfg_dir / "prices.yaml")) if (cfg_dir / "prices.yaml").is_file() else None
    episodes_raw = _read_yaml(cfg_dir / "episodes.yaml") if (cfg_dir / "episodes.yaml").is_file() else {}
    episodes = _load_episodes(episodes_raw) if episodes_raw else ()
    morpho, issuance = (_load_sources(_read_yaml(cfg_dir / "sources.yaml")) if (cfg_dir / "sources.yaml").is_file()
                        else (None, ()))
    governance = (_load_governance(_read_yaml(cfg_dir / "governance.yaml"))
                  if (cfg_dir / "governance.yaml").is_file() else None)
    incidents = (_load_incidents(_read_yaml(cfg_dir / "incidents.yaml"), episodes, set(markets) | set(comets))
                 if (cfg_dir / "incidents.yaml").is_file() else ())
    labels = _load_labels(_read_yaml(cfg_dir / "labels.yaml")) if (cfg_dir / "labels.yaml").is_file() else None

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
        comet_state_start=parse_date(ext["comet_state_start"]) if ext.get("comet_state_start") else None,
        sky=sky,
        prices=prices,
        episodes=episodes,
        episode_pad_hours=int(episodes_raw.get("pad_hours", 0) or 0),
        bigquery=_load_bigquery(study.get("bigquery")),
        morpho=morpho,
        issuance=issuance,
        governance=governance,
        incidents=incidents,
        labels=labels,
    )
