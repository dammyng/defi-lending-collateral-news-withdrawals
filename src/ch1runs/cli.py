"""Command-line interface: `ch1runs <command>`. Run `ch1runs --help` for the list."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time

from ch1runs import __version__
from ch1runs.config import Settings, load_settings
from ch1runs.rpc import AllowanceExhausted
from ch1runs.util import iter_months, parse_date, setup_logging

log = logging.getLogger("ch1runs")

USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
SMOKE_BLOCK = 17_000_000  # early April 2023: Aave v3 Core live, well inside archive range
PRE_MERGE_BLOCK = 15_400_000  # 24 Aug 2022: Compound v3 needs history from before the Merge


def _client(settings: Settings):
    from ch1runs.rpc import RpcClient

    return RpcClient.from_settings(settings)


def _store(settings: Settings):
    from ch1runs.storage import Store

    return Store(settings.data_dir)


def _markets(settings: Settings, chosen: list[str] | None) -> list[str]:
    keys = chosen or list(settings.markets)
    for k in keys:
        settings.market(k)
    return keys


def _comets(settings: Settings, chosen: list[str] | None) -> list[str]:
    keys = chosen or list(settings.comets)
    for k in keys:
        settings.comet(k)
    return keys


def _months(start, end, first: str | None, last: str | None) -> list[str]:
    months = iter_months(start, end)
    if first:
        months = [m for m in months if m >= first]
    if last:
        months = [m for m in months if m <= last]
    return months


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


# ---------------------------------------------------------------------------- commands

def cmd_info(settings: Settings, args) -> int:
    from ch1runs.rpc import redact

    store = _store(settings)
    info = {
        "version": __version__,
        "repo": str(settings.root),
        "data_dir": str(settings.data_dir),
        "reports_dir": str(settings.reports_dir),
        "rpc": redact(settings.rpc.url) if settings.rpc.url else "ETH_RPC_URL not set",
        "windows": {k: f"{w.start} to {w.end}" for k, w in settings.windows.items()},
        "history_start": str(settings.history_start),
        "comet_history_start": str(settings.comet_history_start),
        "index_start": str(settings.index_start),
        "state_start": str(settings.state_start),
        "comet_state_start": str(settings.comet_state_from),
        "extraction_end": str(settings.extraction_end),
        "markets": {k: m.label for k, m in settings.markets.items()},
        "compound_v3": {k: m.label for k, m in settings.comets.items()},
        "sky_vaults": [i.ilk for i in settings.sky.ilks] if settings.sky else [],
        "prices": {"start": str(settings.prices.start), "assets": len(settings.prices.assets),
                   "exchange_pairs": len(settings.prices.pairs), "chainlink_feeds": len(settings.prices.chainlink),
                   "episodes": len(settings.episodes)} if settings.prices else None,
        "files": {t: len(store.files(t)) for t in (
            "raw/R01_hour_blocks", "source/logs", "raw/R02_lending_pool_logs", "raw/R03_lending_token_logs",
            "raw/R04_lending_config_logs", "raw/R05_lending_hourly_state", "source/comet_logs",
            "raw/R06_comet_logs", "raw/R06_comet_config_logs", "raw/R07_comet_hourly_state",
            "raw/R07_comet_collateral_hourly", "raw/R08_sky_rate_changes", "raw/R09_sky_hourly",
            "raw/R09_d3m_hourly", "raw/R09_liquidity_layer_balances", "raw/R10_cex_prices",
            "raw/R11_onchain_prices", "raw/R11_balancer_prices", "raw/R11_uniswap_v4_prices",
            "raw/R11_chainlink_answers", "source/bigquery_tx_meta", "raw/R13_tx_meta", "derived/D1_ledger",
            "derived/D1_state", "derived/D1_hourly_totals", "source/bigquery_transfers",
            "raw/R12_withdrawal_windows", "raw/R12_withdrawal_transfers", "raw/R12_forward_windows",
            "raw/R12_forward_transfers", "derived/D1_comet_debt", "derived/D2_position_spells", "derived/D2_state",
            "derived/D3_wallet_status", "derived/D4_exposure_daily", "derived/D4_near_liquidation",
            "derived/D5_asset_hour_returns", "derived/D5_five_minute", "derived/D6_state", "derived/D6_outcomes",
            "derived/D6_shocks")},
        "bigquery": {"dataset": settings.bigquery.dataset, "project": settings.bigquery.project or
                     "GOOGLE_CLOUD_PROJECT not set"} if settings.bigquery else None,
    }
    if settings.rpc.url and not args.offline:
        with _client(settings) as client:
            info["chain_id"] = client.chain_id()
            info["finalized_head"] = client.head(settings.finality)
    _print(info)
    return 0


def cmd_smoke(settings: Settings, args) -> int:
    """Quick probes that tell you whether the endpoint (and, for chunk 5, the exchanges) can run chunks 1 to 5."""
    from ch1runs.abi import decode_log, encode_call
    from ch1runs.events_aave import REGISTRY
    from ch1runs.logs import normalise_log
    from ch1runs.multicall import Call, run_multicall
    from ch1runs.rpc import RpcError

    core = settings.markets.get("aave_core")
    results, ok = [], True
    with _client(settings) as client:
        t0 = time.monotonic()
        cid = client.chain_id()
        results.append(("chain id", cid == settings.chain_id, f"{cid} (expected {settings.chain_id})"))
        try:  # asked for directly: client.head() would quietly fall back to latest - 64
            header = client.call("eth_getBlockByNumber", [settings.finality, False], allow_null=True)
            when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(header["timestamp"], 16))) if header else ""
            results.append((f"'{settings.finality}' block tag", bool(header),
                            f"block {int(header['number'], 16)}, {when} UTC" if header else "not supported"))
        except RpcError as exc:
            results.append((f"'{settings.finality}' block tag", False, str(exc)[:120]))
        try:
            results.append(("JSON-RPC batches", client.batch_supported(), "two calls in one request"))
        except RpcError as exc:
            results.append(("JSON-RPC batches", False, str(exc)[:120]))
        if core:
            try:
                code = client.get_code(core.pool_addresses_provider, SMOKE_BLOCK)
                results.append(("eth_getCode at block 17,000,000", code not in (None, "", "0x"),
                                f"{max(0, (len(code or '') - 2) // 2)} bytes of code"))
            except RpcError as exc:
                results.append(("eth_getCode at block 17,000,000", False, str(exc)[:120]))
            try:
                out = client.eth_call(core.pool, "0x" + encode_call("getReserveData(address)", USDC).hex(), SMOKE_BLOCK)
                results.append(("archive state (eth_call at block 17,000,000)", len(out) >= 2 + 15 * 64,
                                f"{(len(out) - 2) // 2} bytes"))
            except RpcError as exc:
                results.append(("archive state (eth_call at block 17,000,000)", False, str(exc)[:120]))
            try:
                raw = client.get_logs([core.pool], SMOKE_BLOCK, SMOKE_BLOCK + 99)
                decoded = 0
                for item in raw:
                    r = normalise_log(item)
                    topics = [r["topic0"], r["topic1"], r["topic2"], r["topic3"]]
                    spec = REGISTRY.lookup("pool", r["topic0"], sum(t is not None for t in topics))
                    if spec:
                        decode_log(spec, topics, r["data"])
                        decoded += 1
                results.append(("eth_getLogs over 100 blocks", len(raw) > 0, f"{len(raw)} logs, {decoded} decoded"))
            except RpcError as exc:
                results.append(("eth_getLogs over 100 blocks", False, str(exc)[:120]))
            try:
                res = run_multicall(client, settings.rpc.multicall.address,
                                    [Call(core.pool, encode_call("getReserveNormalizedIncome(address)", USDC), "ni"),
                                     Call(core.pool_addresses_provider, encode_call("getPriceOracle()"), "or")],
                                    SMOKE_BLOCK, 10)
                results.append(("Multicall3 at a historical block", all(r.success for r in res),
                                ", ".join(f"{r.key}={'ok' if r.success else 'failed'}" for r in res)))
            except RpcError as exc:
                results.append(("Multicall3 at a historical block", False, str(exc)[:120]))
        try:
            raw = client.get_logs([USDC], SMOKE_BLOCK, SMOKE_BLOCK + 9, [TRANSFER_TOPIC])
            only = all(item["topics"][0].lower() == TRANSFER_TOPIC for item in raw)
            results.append(("eth_getLogs with a topic filter", bool(raw) and only, f"{len(raw)} USDC transfers"))
        except RpcError as exc:
            results.append(("eth_getLogs with a topic filter", False, str(exc)[:120]))
        try:  # history expiry (EIP-4444) lets nodes drop blocks and receipts from before the Merge
            header = client.call("eth_getBlockByNumber", [hex(PRE_MERGE_BLOCK), False], allow_null=True)
            raw = client.get_logs([USDC], PRE_MERGE_BLOCK, PRE_MERGE_BLOCK + 9, [TRANSFER_TOPIC])
            results.append(("blocks and logs before the Merge (block 15,400,000)", bool(header) and bool(raw),
                             f"header {'found' if header else 'missing'}, {len(raw)} USDC transfers in 10 blocks"))
        except RpcError as exc:
            results.append(("blocks and logs before the Merge (block 15,400,000)", False, str(exc)[:120]))
        if settings.prices:
            results += _price_probes(settings, client)
        elapsed = time.monotonic() - t0
    for name, passed, detail in results:
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
    print(f"{'Ready' if ok else 'Not ready'} ({elapsed:.1f} s, endpoint {client.host})")
    return 0 if ok else 1


def _price_probes(settings: Settings, client) -> list[tuple[str, bool, str]]:
    """Chunk 5: the two exchanges answer from this computer, and the on-chain price sources exist."""
    from eth_abi import decode as abi_decode

    from ch1runs.abi import encode_call
    from ch1runs.http import HttpClient, NotFound
    from ch1runs.prices_cex import BINANCE_PATH
    from ch1runs.registry import _decode_symbol
    from ch1runs.util import month_start, to_unix

    p, out = settings.prices, []

    def failed(label: str, exc: Exception) -> None:
        out.append((label, False, f"{type(exc).__name__}: {str(exc)[:120]}"))

    with HttpClient(per_second=2, max_retries=2) as http:
        label = "Binance public data (data.binance.vision)"
        try:
            text = http.get(p.binance_url + BINANCE_PATH.format(symbol="ETHUSDT", month="2024-01") + ".CHECKSUM").text
            ok = len(text.split()[0]) == 64
            try:  # ETHUSDT was listed in August 2017: a missing month must answer 404, which the code relies on
                http.get(p.binance_url + BINANCE_PATH.format(symbol="ETHUSDT", month="2017-01") + ".CHECKSUM")
                missing, ok = "a month with no file answered as if it had one", False
            except NotFound:
                missing = "a month with no file answers 404"
            out.append((label, ok, f"checksum of ETHUSDT January 2024; {missing}"))
        except Exception as exc:
            failed(label, exc)
        label = "Coinbase candles"
        try:  # both ends of the window are included: R10's 300-minute pages rely on it
            first = to_unix(month_start("2024-01"))
            rows = http.get(f"{p.coinbase_url}/products/ETH-USD/candles", params={
                "granularity": 60, "start": "2024-01-01T00:00:00Z", "end": "2024-01-01T00:59:00Z"}).json()
            times = sorted(int(r[0]) for r in rows) if isinstance(rows, list) else []
            out.append((label, times == list(range(first, first + 3600, 60)),
                        f"{len(times)} of the 60 ETH-USD minutes from 00:00 to 00:59 on 1 January 2024"))
        except Exception as exc:
            failed(label, exc)
    try:
        head, _ts = client.head(settings.finality)
        weth, wsteth = p.address_of("WETH"), p.assets["wstETH"].address if "wstETH" in p.assets else None
        if wsteth:
            raw = client.eth_call(p.uniswap_v3_factory, "0x" + encode_call("getPool(address,address,uint24)", wsteth,
                                                                           weth, 100).hex(), head)
            pool = "0x" + raw[-40:]
            out.append(("Uniswap v3 factory", int(pool, 16) != 0, f"wstETH/WETH 0.01% pool {pool}"))
        if p.curve_metaregistry and "USDC" in p.assets and "USDT" in p.assets:
            data = encode_call("find_pools_for_coins(address,address)", p.assets["USDC"].address,
                               p.assets["USDT"].address)
            raw = client.eth_call(p.curve_metaregistry, "0x" + data.hex(), head)
            (pools,) = abi_decode(["address[]"], bytes.fromhex(raw[2:]))
            out.append(("Curve MetaRegistry", len(pools) > 0, f"{len(pools)} USDC/USDT pools"))
        for feed in p.chainlink[:1]:
            raw = client.eth_call(feed.proxy, "0x" + encode_call("description()").hex(), head)
            desc = _decode_symbol(bytes.fromhex(raw[2:])) or ""
            same = desc.replace(" ", "").lower() == feed.description.replace(" ", "").lower()
            out.append((f"Chainlink {feed.key}", same, f"describes itself as {desc!r}"))
        if p.balancer:
            names = {"v2 Vault": p.balancer.v2_vault, "BalancerQueries": p.balancer.v2_queries,
                     "v3 Vault": p.balancer.v3_vault, "v3 Router": p.balancer.v3_router}
            names = {n: a for n, a in names.items() if a}
            empty = [n for n, a in names.items() if client.get_code(a, head) in (None, "", "0x")]
            out.append(("Balancer contracts", not empty, "no code at " + ", ".join(empty) if empty
                        else f"{', '.join(names)}: all have code"))
        if p.uniswap_v4:
            names = {"PoolManager": p.uniswap_v4.pool_manager, "StateView": p.uniswap_v4.state_view}
            empty = [n for n, a in names.items() if client.get_code(a, head) in (None, "", "0x")]
            out.append(("Uniswap v4 contracts", not empty, "no code at " + ", ".join(empty) if empty
                        else f"{', '.join(names)}: both have code"))
    except Exception as exc:
        failed("on-chain price sources", exc)
    return out


def cmd_hours(settings: Settings, args) -> int:
    from ch1runs.timeindex import build_hour_blocks

    with _client(settings) as client:
        summary = build_hour_blocks(
            settings, client, _store(settings),
            start=parse_date(args.start) if args.start else None,
            end=parse_date(args.end) if args.end else None,
            grid_minutes=args.grid_minutes, force=args.force,
        )
    _print(summary)
    return 0


def cmd_registry(settings: Settings, args) -> int:
    from ch1runs.registry import build_registry
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    with _client(settings) as client:
        summary = build_registry(settings, client, store, HourIndex.from_store(store),
                                 _markets(settings, args.market), verify=not args.no_verify)
    _print(summary)
    return 0


def cmd_logs(settings: Settings, args) -> int:
    from ch1runs.logs import extract_market_month
    from ch1runs.registry import Registry
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), Registry.from_store(store)
    months = _months(settings.history_start, settings.extraction_end, args.start_month, args.end_month)
    out = []
    with _client(settings) as client:
        for market in _markets(settings, args.market):
            for month in months:
                out.append(extract_market_month(settings, client, store, registry, hour_index, market, month,
                                                force=args.force))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_decode(settings: Settings, args) -> int:
    from ch1runs.decode import decode_market_month
    from ch1runs.registry import Registry
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), Registry.from_store(store)
    months = _months(settings.history_start, settings.extraction_end, args.start_month, args.end_month)
    out = [decode_market_month(settings, store, registry, hour_index, market, month, force=args.force)
           for market in _markets(settings, args.market) for month in months]
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_state(settings: Settings, args) -> int:
    from ch1runs.registry import Registry
    from ch1runs.state import StateReader, build_state_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), Registry.from_store(store)
    months = _months(settings.state_start, settings.extraction_end, args.start_month, args.end_month)
    out = []
    with _client(settings) as client:
        for market in _markets(settings, args.market):
            reader = StateReader(settings, client, registry, market)
            for month in months:
                out.append(build_state_month(settings, client, store, registry, hour_index, market, month,
                                             force=args.force, reader=reader))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_comet_registry(settings: Settings, args) -> int:
    from ch1runs.comet import build_comet_registry
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    with _client(settings) as client:
        summary = build_comet_registry(settings, client, store, HourIndex.from_store(store),
                                       _comets(settings, args.market), verify=not args.no_verify)
    _print(summary)
    return 0


def _require_index_from(hour_index, day, what: str) -> None:
    """Stop if the hour index starts after `day`: months before it would be skipped without a word."""
    from ch1runs.util import iso, midnight_utc, to_unix

    if day and hour_index.first_unix > to_unix(midnight_utc(day)):
        raise SystemExit(f"the hour index starts at {iso(hour_index.first_unix)}, after {day} ({what}): run "
                         "`ch1runs hours` (or `make chunk1`) to extend it first.")


def _comet_months(settings: Settings, args) -> list[str]:
    return _months(settings.comet_history_start or settings.index_start, settings.extraction_end,
                   args.start_month, args.end_month)


def cmd_comet_logs(settings: Settings, args) -> int:
    from ch1runs.comet import CometRegistry, extract_comet_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), CometRegistry.from_store(store)
    _require_index_from(hour_index, settings.comet_history_start, "extraction.comet_history_start")
    out = []
    with _client(settings) as client:
        for market in _comets(settings, args.market):
            for month in _comet_months(settings, args):
                out.append(extract_comet_month(settings, client, store, registry, hour_index, market, month,
                                               force=args.force))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_comet_decode(settings: Settings, args) -> int:
    from ch1runs.comet import CometRegistry, decode_comet_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), CometRegistry.from_store(store)
    _require_index_from(hour_index, settings.comet_history_start, "extraction.comet_history_start")
    out = [decode_comet_month(settings, store, registry, hour_index, market, month, force=args.force)
           for market in _comets(settings, args.market) for month in _comet_months(settings, args)]
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_comet_state(settings: Settings, args) -> int:
    from ch1runs.comet import CometRegistry, CometStateReader, build_comet_state_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), CometRegistry.from_store(store)
    months = _months(settings.comet_state_from, settings.extraction_end, args.start_month, args.end_month)
    out = []
    with _client(settings) as client:
        reader = CometStateReader(settings, client, registry)
        for month in months:
            out.append(build_comet_state_month(settings, client, store, registry, hour_index, month,
                                               force=args.force, reader=reader))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_sky_rates(settings: Settings, args) -> int:
    from ch1runs.sky import build_sky_rates
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.index_start, "the start of the hour index in config/study.yaml")
    with _client(settings) as client:
        _print(build_sky_rates(settings, client, store, hour_index, force=args.force))
    return 0


def cmd_sky_state(settings: Settings, args) -> int:
    from ch1runs.registry import Registry
    from ch1runs.sky import build_sky_state_month, find_holder_tokens, verify_sky_config
    from ch1runs.timeindex import HourIndex

    if settings.sky is None:
        raise SystemExit("config/markets.yaml has no `sky:` section")
    store = _store(settings)
    hour_index, registry = HourIndex.from_store(store), Registry.from_store(store)
    pairs = find_holder_tokens(store, registry, settings.sky.holders)
    log.info("%d holder and aToken pairs found in R03", len(pairs))
    months = _months(settings.state_start, settings.extraction_end, args.start_month, args.end_month)
    out = []
    with _client(settings) as client:
        for note in verify_sky_config(settings, client, hour_index.block_before(hour_index.last_unix)):
            log.warning(note)
        for month in months:
            out.append(build_sky_state_month(settings, client, store, hour_index, pairs, month, force=args.force))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def _price_months(settings: Settings, args) -> list[str]:
    if settings.prices is None:
        raise SystemExit("config/prices.yaml is missing")
    return _months(settings.prices.start, settings.extraction_end, args.start_month, args.end_month)


def cmd_cex_prices(settings: Settings, args) -> int:
    from ch1runs.prices_cex import build_cex_prices

    out = build_cex_prices(settings, _store(settings), _price_months(settings, args), venues=args.venue,
                           symbols=args.symbol, force=args.force)
    built = [o for o in out if o["status"] == "built"]
    absent = sorted({f"{o['venue']} {o['symbol']}" for o in out if o["status"] == "no file"})
    _print({"months_built": len(built), "months_skipped": sum(o["status"] == "skipped (complete)" for o in out),
            "months_without_a_file": sum(o["status"] == "no file" for o in out), "pairs_with_missing_months": absent})
    return 0


def cmd_price_sources(settings: Settings, args) -> int:
    from ch1runs.prices_onchain import build_price_sources
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    with _client(settings) as client:
        _print(build_price_sources(settings, client, store, HourIndex.from_store(store), force=args.force,
                                   dry_run=args.dry_run))
    return 0


def cmd_onchain_prices(settings: Settings, args) -> int:
    from ch1runs.prices_onchain import OnchainPriceReader, build_onchain_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.prices.start if settings.prices else None, "prices start")
    out = []
    with _client(settings) as client:
        reader = OnchainPriceReader(settings, client, store)
        for month in _price_months(settings, args):
            out.append(build_onchain_month(settings, client, store, hour_index, month, force=args.force,
                                           reader=reader))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_balancer_sources(settings: Settings, args) -> int:
    from ch1runs.prices_balancer import build_balancer_sources
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    with _client(settings) as client:
        _print(build_balancer_sources(settings, client, store, HourIndex.from_store(store), force=args.force,
                                      dry_run=args.dry_run))
    return 0


def cmd_balancer_prices(settings: Settings, args) -> int:
    from ch1runs.prices_balancer import BalancerPriceReader, build_balancer_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.prices.start if settings.prices else None, "prices start")
    out = []
    with _client(settings) as client:
        reader = BalancerPriceReader.from_store(settings, client, store)
        for month in _price_months(settings, args):
            out.append(build_balancer_month(settings, client, store, hour_index, month, force=args.force,
                                            reader=reader))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_uniswap_v4_sources(settings: Settings, args) -> int:
    from ch1runs.prices_uniswap_v4 import build_uniswap_v4_sources
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    with _client(settings) as client:
        _print(build_uniswap_v4_sources(settings, client, store, HourIndex.from_store(store), force=args.force,
                                        dry_run=args.dry_run))
    return 0


def cmd_uniswap_v4_prices(settings: Settings, args) -> int:
    from ch1runs.prices_uniswap_v4 import UniswapV4PriceReader, build_uniswap_v4_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.prices.start if settings.prices else None, "prices start")
    out = []
    with _client(settings) as client:
        reader = UniswapV4PriceReader.from_store(settings, client, store)
        for month in _price_months(settings, args):
            out.append(build_uniswap_v4_month(settings, client, store, hour_index, month, force=args.force,
                                              reader=reader))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_chainlink_logs(settings: Settings, args) -> int:
    from ch1runs.prices_onchain import build_chainlink_month
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    feeds = [f.key for f in settings.prices.chainlink] if settings.prices else []
    out = []
    with _client(settings) as client:
        for feed in feeds:
            for month in _price_months(settings, args):
                out.append(build_chainlink_month(settings, client, store, hour_index, feed, month, force=args.force))
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def _lending_registries(settings: Settings, store):
    """The Aave-family registry (chunk 2) and the Compound v3 registry (chunk 4), each None if not configured."""
    from ch1runs.comet import CometRegistry
    from ch1runs.registry import Registry

    return (Registry.from_store(store) if settings.markets else None,
            CometRegistry.from_store(store) if settings.comets else None)


def cmd_bq_probe(settings: Settings, args) -> int:
    """Chunk 6: Google credentials, the dataset's columns and a dry run (free), and one tiny query (10 MB)."""
    from ch1runs.bq import BigQueryRunner
    from ch1runs.timeindex import HourIndex
    from ch1runs.tx_meta import probe, probe_markdown

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    registry, comets = _lending_registries(settings, store)
    runner = BigQueryRunner.from_settings(settings)
    month = args.month or settings.extraction_end.strftime("%Y-%m")
    client = _client(settings) if settings.rpc.url else None
    try:
        ok, report = probe(settings, store, runner, client, hour_index, registry, comets, month)
    finally:
        if client is not None:
            client.close()
    out = settings.reports_dir / "bigquery"
    out.mkdir(parents=True, exist_ok=True)
    (out / "probe.json").write_text(json.dumps({"pass": ok, **report}, indent=2, default=str))
    text = probe_markdown(ok, report)
    (out / "probe.md").write_text(text)
    print("\n".join(line for line in text.splitlines() if line.startswith(("PASS", "FAIL", "INFO"))))
    print(f"{'Ready' if ok else 'Not ready'}: see {out / 'probe.md'}")
    return 0 if ok else 1


def cmd_tx_meta(settings: Settings, args) -> int:
    from ch1runs.bq import LazyRunner
    from ch1runs.timeindex import HourIndex
    from ch1runs.tx_meta import build_tx_meta

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.index_start, "the start of the hour index in config/study.yaml")
    registry, comets = _lending_registries(settings, store)
    months = _months(settings.index_start, settings.extraction_end, args.start_month, args.end_month)
    runner = LazyRunner(settings)
    if args.dry_run:
        _print(build_tx_meta(settings, store, runner, None, hour_index, registry, comets, months, dry_run=True,
                             requery=args.requery, max_gib=args.max_gib))
        return 0
    with _client(settings) as client:
        _print(build_tx_meta(settings, store, runner, client, hour_index, registry, comets, months, force=args.force,
                             requery=args.requery, max_usd=args.max_usd, max_gib=args.max_gib))
    return 0


def cmd_transfers(settings: Settings, args) -> int:
    """Chunk 6: R12's transfers out of withdrawers' wallets, from BigQuery (needs D1 and R13; no endpoint)."""
    from ch1runs.bq import LazyRunner
    from ch1runs.timeindex import HourIndex
    from ch1runs.transfers import build_transfers, transfer_months

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.state_start, "extraction.state_start")
    months = transfer_months(settings, args.start_month, args.end_month)
    if args.ether:   # the third scan (chunk 10): the owners' own payments of ether after WETH paid out as ether
        from ch1runs.ether import build_ether

        _print(build_ether(settings, store, LazyRunner(settings), hour_index, months, force=args.force,
                           requery=args.requery, dry_run=args.dry_run, max_usd=args.max_usd, max_gib=args.max_gib))
        return 0
    registry, comets = _lending_registries(settings, store)
    _print(build_transfers(settings, store, LazyRunner(settings), hour_index, registry, comets, months,
                           force=args.force, requery=args.requery, dry_run=args.dry_run, max_usd=args.max_usd,
                           max_gib=args.max_gib))
    return 0


def cmd_morpho_borrows(settings: Settings, args) -> int:
    from ch1runs.morpho import build_morpho, deploy_block, missing_months, morpho_months
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    with _client(settings) as client:
        deploy = deploy_block(settings, client, hour_index)
        months = morpho_months(settings, hour_index, deploy, args.start_month, args.end_month)
        earlier = [m for m in missing_months(store, settings, hour_index, deploy) if months and m < months[0]]
        if earlier:
            raise SystemExit(f"R19 lacks {earlier[0]}, before {months[0]}: a month's reads need every market created "
                             "by then, so run `ch1runs morpho-borrows` without --start-month first")
        out = build_morpho(settings, client, store, hour_index, months, deploy, force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_stablecoin_supply(settings: Settings, args) -> int:
    from ch1runs.stablecoins import build_issuance, issuance_months
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    _require_index_from(hour_index, settings.history_start, "extraction.history_start")
    with _client(settings) as client:
        out = build_issuance(settings, client, store, hour_index,
                             issuance_months(settings, args.start_month, args.end_month), force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_vault_flows(settings: Settings, args) -> int:
    """Chunk 12: the allocators' own flows and idle cash (R20), for the paper's cash-hoarding analysis."""
    from ch1runs.allocators import build_allocators, vault_months
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    with _client(settings) as client:
        out = build_allocators(settings, client, store, hour_index,
                               vault_months(settings, args.start_month, args.end_month), force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all months already complete")
    return 0


def cmd_governance(settings: Settings, args) -> int:
    from ch1runs.governance import build_governance
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    with _client(settings) as client:
        out = build_governance(settings, client, store, hour_index, force=args.force, titles=not args.no_titles,
                               retry_titles=args.retry_titles)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all already complete")
    return 0


def cmd_labels(settings: Settings, args) -> int:
    from ch1runs.labels import build_wallet_labels
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    with _client(settings) as client:
        out = build_wallet_labels(settings, client, store, hour_index, force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or "all already complete")
    return 0


def cmd_ledger(settings: Settings, args) -> int:
    from ch1runs.ledger import build_ledger
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    chosen = args.market or []
    aave = [m for m in (chosen or list(settings.markets)) if m in settings.markets]
    comets = [m for m in (chosen or list(settings.comets)) if m in settings.comets]
    unknown = [m for m in chosen if m not in settings.markets and m not in settings.comets]
    if unknown:
        names = sorted(settings.markets) + sorted(settings.comets)
        raise SystemExit(f"unknown market {unknown[0]!r}; choose from {names}")
    out = build_ledger(settings, store, hour_index, aave, force=args.force) if aave else []
    if comets:
        from ch1runs.comet import MARKETS_FILE
        from ch1runs.ledger_comet import build_comet_ledger

        if store.file(*MARKETS_FILE).is_file():
            from ch1runs.comet_debt import build_comet_debt

            out += build_comet_ledger(settings, store, hour_index, comets, force=args.force)
            out += build_comet_debt(settings, store, hour_index, comets, force=args.force)  # 0.7.0: the debt side
        else:
            out.append({"compound_v3": "registry missing: run chunk 4 first; its markets are skipped"})
    _print(out)
    return 0


def cmd_positions(settings: Settings, args) -> int:
    """Chunk 8: the position spells D2, market by market, then the wallet status D3 across all of them."""
    from ch1runs.positions import build_positions
    from ch1runs.timeindex import HourIndex
    from ch1runs.wallet_status import build_wallet_status

    store = _store(settings)
    hour_index = HourIndex.from_store(store)
    chosen = args.market or []
    names = list(settings.markets) + list(settings.comets)
    unknown = [m for m in chosen if m not in names]
    if unknown:
        raise SystemExit(f"unknown market {unknown[0]!r}; choose from {sorted(names)}")
    out = build_positions(settings, store, hour_index, chosen or names, force=args.force)
    if chosen:
        out.append({"table": "D3", "status": "not built: it needs every market (run without --market)"})
    else:
        out.append(build_wallet_status(settings, store, hour_index, force=args.force))
    _print(out)
    return 0


def cmd_returns(settings: Settings, args) -> int:
    """Chunk 9: asset returns by hour (D5), month by month, then the episodes of oracle divergence."""
    from ch1runs.returns import build_returns
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    _print(build_returns(settings, store, HourIndex.from_store(store), months=args.month, force=args.force))
    return 0


def cmd_exposure(settings: Settings, args) -> int:
    """Chunk 9: exposure shares and the debt pushed near liquidation (D4), market by market and month by month."""
    from ch1runs.exposure import build_exposure
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    names = list(settings.markets) + list(settings.comets)
    unknown = [m for m in (args.market or []) if m not in names]
    if unknown:
        raise SystemExit(f"unknown market {unknown[0]!r}; choose from {sorted(names)}")
    _print(build_exposure(settings, store, HourIndex.from_store(store), markets=args.market, months=args.month,
                          force=args.force))
    return 0


def cmd_panel(settings: Settings, args) -> int:
    """Chunk 9: the pool x hour panel: state and outcomes (D6_state, D6_outcomes), then the pool list (D6_pools)."""
    from ch1runs.panel import build_panel
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    names = list(settings.markets) + list(settings.comets)
    unknown = [m for m in (args.market or []) if m not in names]
    if unknown:
        raise SystemExit(f"unknown market {unknown[0]!r}; choose from {sorted(names)}")
    out = build_panel(settings, store, HourIndex.from_store(store), markets=args.market, months=args.month,
                      force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or {"status": "every month complete"})
    return 0


def cmd_exit_histories(settings: Settings, args) -> int:
    """Chunk 12: the wallets' exit histories (D7), H3's risk-set sample; or, with --checksums, D7's checksum file."""
    from ch1runs import exits
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    if args.checksums:
        _print(exits.write_checksums(settings, store, force=args.force))
        return 0
    unknown = [m for m in (args.market or []) if m not in exits.MARKETS]
    if unknown:
        raise SystemExit(f"unknown market {unknown[0]!r}; choose from {list(exits.MARKETS)}")
    out = exits.build_exit_histories(settings, store, HourIndex.from_store(store), markets=args.market,
                                     months=args.month, force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or {"status": "every month complete"})
    return 0


def cmd_shocks(settings: Settings, args) -> int:
    """Chunk 9: the panel's shocks (D6_shocks), apart from its outcomes for the blinding."""
    from ch1runs.shocks import build_shocks
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    out = build_shocks(settings, store, HourIndex.from_store(store), markets=args.market, months=args.month,
                       force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or {"status": "every month complete"})
    return 0


def cmd_bot_links(settings: Settings, args) -> int:
    """Chunk 10: the wallets linked to the named MEV bots (D6_bot_links), for the group `pure_no_bots`."""
    from ch1runs.bots import build_bot_links

    _print(build_bot_links(settings, _store(settings), force=args.force))
    return 0


def cmd_exchange_wallets(settings: Settings, args) -> int:
    """Chunk 10: the exchanges' published wallets (R12_exchange_wallets), from the files in <data>/reference/."""
    from ch1runs.destinations import build_exchange_wallets

    _print(build_exchange_wallets(settings, _store(settings), force=args.force))
    return 0


def cmd_destination_probes(settings: Settings, args) -> int:
    """Chunk 10: one reading of every address that first received withdrawn funds (R12_destination_probes)."""
    from ch1runs.destinations import build_destination_probes
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    with _client(settings) as client:
        _print(build_destination_probes(settings, client, store, HourIndex.from_store(store), force=args.force))
    return 0


def cmd_destinations(settings: Settings, args) -> int:
    """Chunk 10: where withdrawn funds go (D6_deposit_addresses, then D6_destinations)."""
    from ch1runs.destinations import build_destinations
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    out = build_destinations(settings, store, HourIndex.from_store(store), months=args.month, force=args.force)
    _print([o for o in out if o.get("status") != "skipped (complete)"] or {"status": "every month complete"})
    return 0


def cmd_ledger_audit(settings: Settings, args) -> int:
    from ch1runs.qa_ledger import write_audit_sample

    _print(write_audit_sample(settings, _store(settings)))
    return 0


def cmd_qa(settings: Settings, args) -> int:
    from ch1runs import qa
    from ch1runs.registry import Registry
    from ch1runs.timeindex import HourIndex

    store = _store(settings)
    ok = True
    if args.which in ("hours", "all"):
        ok &= qa.qa_hours(settings, store)
    if args.which in ("logs", "all"):
        ok &= qa.qa_logs(settings, store, Registry.from_store(store), HourIndex.from_store(store))
    if args.which in ("state", "all"):
        ok &= qa.qa_state(settings, store, Registry.from_store(store))
    if args.which in ("comet", "all"):
        from ch1runs.comet import MARKETS_FILE, CometRegistry

        if args.which == "all" and not store.file(*MARKETS_FILE).is_file():
            print("chunk 4 (Compound v3) not run yet: its checks are skipped")
        else:
            ok &= qa.qa_comet(settings, store, CometRegistry.from_store(store), HourIndex.from_store(store))
    if args.which in ("sky", "all"):
        from ch1runs.sky import R08

        if args.which == "all" and not store.partition(R08).is_file():
            print("chunk 4 (Sky) not run yet: its checks are skipped")
        else:
            ok &= qa.qa_sky(settings, store, HourIndex.from_store(store))
    if args.which in ("prices", "all"):
        from ch1runs.prices_onchain import ASSETS_FILE as PRICE_ASSETS

        if args.which == "all" and not store.file(*PRICE_ASSETS).is_file():
            print("chunk 5 (prices) not run yet: its checks are skipped")
        else:
            ok &= qa.qa_prices(settings, store, HourIndex.from_store(store))
    if args.which in ("tx", "all"):
        from ch1runs.qa_tx import qa_tx
        from ch1runs.tx_meta import R13

        if args.which == "all" and not store.files(R13):
            print("chunk 6 (transaction metadata) not run yet: its checks are skipped")
        else:
            ok &= qa_tx(settings, store)
    if args.which in ("morpho", "all"):
        from ch1runs.morpho import R19
        from ch1runs.qa_sources import qa_morpho

        if args.which == "all" and not store.files(R19):
            print("chunk 6 (Morpho Blue borrows) not run yet: its checks are skipped")
        else:
            ok &= qa_morpho(settings, store, HourIndex.from_store(store))
    if args.which in ("issuance", "all"):
        from ch1runs.qa_sources import qa_issuance
        from ch1runs.stablecoins import R12_SUPPLY

        if args.which == "all" and not store.files(R12_SUPPLY):
            print("chunk 6 (stablecoin issuance) not run yet: its checks are skipped")
        else:
            ok &= qa_issuance(settings, store, HourIndex.from_store(store))
    if args.which in ("governance", "all"):
        from ch1runs.governance import R18_EVENTS
        from ch1runs.qa_sources import qa_governance

        if args.which == "all" and not store.partition(R18_EVENTS).is_file():
            print("chunk 6 (governance) not run yet: its checks are skipped")
        else:
            ok &= qa_governance(settings, store, HourIndex.from_store(store))
    if args.which in ("ledger", "all"):
        from ch1runs.ledger import D1
        from ch1runs.qa_ledger import qa_ledger

        if args.which == "all" and not store.files(D1):
            print("chunk 7 (ledger) not run yet: its checks are skipped")
        else:
            ok &= qa_ledger(settings, store)
    if args.which in ("labels", "all"):
        from ch1runs.labels import R15
        from ch1runs.qa_labels import qa_labels

        if args.which == "all" and not store.partition(R15).is_file():
            print("chunk 6 (wallet labels) not run yet: its checks are skipped")
        else:
            ok &= qa_labels(settings, store, HourIndex.from_store(store))
    if args.which in ("transfers", "all"):
        from ch1runs.qa_transfers import qa_transfers
        from ch1runs.transfers import R12_WINDOWS

        if args.which == "all" and not store.files(R12_WINDOWS):
            print("chunk 6 (transfers) not run yet: its checks are skipped")
        else:
            registry, comets = _lending_registries(settings, store)
            client = _client(settings) if settings.rpc.url else None
            try:
                ok &= qa_transfers(settings, store, HourIndex.from_store(store), client, registry, comets)
            finally:
                if client is not None:
                    client.close()
    if args.which in ("positions", "all"):
        from ch1runs.positions import D2
        from ch1runs.qa_positions import qa_positions

        if args.which == "all" and not store.files(D2):
            print("chunk 8 (positions) not run yet: its checks are skipped")
        else:
            registry, comets = _lending_registries(settings, store)
            client = _client(settings) if settings.rpc.url else None
            try:
                ok &= qa_positions(settings, store, HourIndex.from_store(store), client, registry, comets)
            finally:
                if client is not None:
                    client.close()
    if args.which in ("exposure", "all"):
        from ch1runs.exposure import D4
        from ch1runs.qa_exposure import qa_exposure

        if args.which == "all" and not store.files(D4):
            print("chunk 9 (exposure shares) not run yet: its checks are skipped")
        else:
            ok &= qa_exposure(settings, store, HourIndex.from_store(store))
    if args.which in ("returns", "all"):
        from ch1runs.qa_returns import qa_returns
        from ch1runs.returns import D5

        if args.which == "all" and not store.files(D5):
            print("chunk 9 (asset returns) not run yet: its checks are skipped")
        else:
            ok &= qa_returns(settings, store, HourIndex.from_store(store))
    # the panel's state and outcomes, and its shocks, are checked apart: no check reads both (the blinding)
    if args.which in ("panel", "all"):
        from ch1runs.panel import D6_STATE
        from ch1runs.qa_panel import qa_panel

        if args.which == "all" and not store.files(D6_STATE):
            print("chunk 9 (the panel) not run yet: its checks are skipped")
        else:
            ok &= qa_panel(settings, store, HourIndex.from_store(store))
    if args.which in ("shocks", "all"):
        from ch1runs.qa_panel import qa_shocks
        from ch1runs.shocks import D6_SHOCKS

        if args.which == "all" and not store.files(D6_SHOCKS):
            print("chunk 9 (the shocks) not run yet: its checks are skipped")
        else:
            ok &= qa_shocks(settings, store, HourIndex.from_store(store))
    if args.which in ("destinations", "all"):
        from ch1runs.destinations import D6_DESTINATIONS
        from ch1runs.qa_destinations import qa_destinations

        if args.which == "all" and not store.files(D6_DESTINATIONS):
            print("chunk 10 (where withdrawn funds go) not run yet: its checks are skipped")
        else:
            client = _client(settings) if settings.rpc.url else None
            try:
                ok &= qa_destinations(settings, store, HourIndex.from_store(store), client)
            finally:
                if client is not None:
                    client.close()
    if args.which in ("failed", "all"):
        from ch1runs.failed import R14
        from ch1runs.qa_failed import qa_failed

        if args.which == "all" and not store.files(R14):
            print("chunk 11 (R14, the withdrawals that failed) not run yet: its checks are skipped")
        else:
            ok &= qa_failed(settings, store)
    if args.which in ("allocators", "all"):
        from ch1runs.allocators import VAULTS
        from ch1runs.qa_allocators import qa_allocators

        if args.which == "all" and not store.file(*VAULTS).is_file():
            print("chunk 12 (R20, the allocators' flows) not run yet: its checks are skipped")
        else:
            ok &= qa_allocators(settings, store)
    if args.which in ("exits", "all"):
        from ch1runs.exits import D7
        from ch1runs.qa_exits import qa_exits

        if args.which == "all" and not store.files(D7):
            print("chunk 12 (D7, the exit histories) not run yet: its checks are skipped")
        else:
            ok &= qa_exits(settings, store)
    print(f"QA {'PASS' if ok else 'FAIL'}: see {settings.reports_dir / 'qa'}")
    return 0 if ok else 1


def cmd_blind(settings: Settings, args) -> int:
    """Chunk 11: draw the blinding's secret number of days once, and write its fingerprint (never the number)."""
    from ch1runs.analysis import blinding

    if args.check:
        ok = blinding.check(settings)
        _print({"fingerprint": blinding.fingerprint(settings), "matches": ok,
                "committed": str(blinding.fingerprint_path(settings))})
        return 0 if ok else 1
    before = blinding.secret_path(settings).is_file()
    fp = blinding.draw(settings, redraw=getattr(args, "redraw", None))
    _print({"fingerprint": fp, "status": "drawn before: nothing drawn now" if before else "drawn now",
            "fingerprint_file": str(blinding.fingerprint_path(settings)),
            "next": "commit docs/blinding_fingerprint.txt and e-mail the fingerprint to the supervisors"
            if not before else "nothing to do"})
    return 0


def cmd_failed_withdrawals(settings: Settings, args) -> int:
    """Chunk 11: R14, the withdrawals that failed, from BigQuery's traces (after D6_state and D6_pools; no endpoint).
    With --dry-run, only what each month would scan and cost (free)."""
    from ch1runs.bq import LazyRunner
    from ch1runs.failed import build_failed

    _print(build_failed(settings, _store(settings), LazyRunner(settings), first=args.start_month,
                        last=args.end_month, revert_data=args.revert_data, dry_run=args.dry_run, force=args.force,
                        requery=args.requery, max_usd=args.max_usd, max_gib=args.max_gib))
    return 0


def cmd_report(settings: Settings, args) -> int:
    """The data report for the freeze (G1): reports/data_report.md, from the QA reports, the manifests and the hand
    checks; reads no table. Refuses to write over the report a data tag records, unless --force."""
    from ch1runs.report import build_report, refuse_frozen

    refuse_frozen(settings, settings.reports_dir / "data_report.md", args.force)
    out = build_report(settings, _store(settings))
    _print(out)
    return 0 if out["ready_to_freeze"] else 1


def cmd_checksums(settings: Settings, args) -> int:
    from ch1runs.report import refuse_frozen

    store = _store(settings)
    refuse_frozen(settings, store.root / "CHECKSUMS.sha256", args.force)
    path = store.write_checksums(exclude=("source/",) if args.without_source else ())
    print(f"wrote {path}")
    return 0


def _print_checks(name: str, checks: list[dict]) -> int:
    for c in checks:
        state = "pending" if c.get("pending") else ("pass" if c["pass"] else "FAIL")
        print(f"{state:>7}  {c['check']}\n         {c['detail']}")
    failed = [c for c in checks if not c["pass"] and not c.get("pending")]
    print(f"{name} {'FAIL' if failed else 'PASS'}" + ("" if failed else
          (" (the tag still to come)" if any(c.get("pending") for c in checks) else "")))
    return 1 if failed else 0


def cmd_g2s(settings: Settings, args) -> int:
    """The secondary family's registration (H1-S, H2, H4): write its record (docs/g2s_record.json), or check it."""
    try:
        from ch1runs.secondary import record
    except ImportError as exc:
        raise SystemExit(f"`ch1runs g2s` needs the analysis packages (requirements-analysis.txt): {exc}") from exc
    if args.write:
        _print(record.write(settings))
        return 0
    return _print_checks("G2s", record.check(settings))


def cmd_g2h3(settings: Settings, args) -> int:
    """H3's registration, the last of the secondary family: write its record (docs/g2h3_record.json), or check it."""
    try:
        from ch1runs.h3 import record
    except ImportError as exc:
        raise SystemExit(f"`ch1runs g2h3` needs the analysis packages (requirements-analysis.txt): {exc}") from exc
    if args.write:
        _print(record.write(settings))
        return 0
    return _print_checks("G2s, H3", record.check(settings))


def cmd_g2(settings: Settings, args) -> int:
    """Gate G2: write the record of the registered analysis (docs/g2_record.json), or check it."""
    try:
        from ch1runs.analysis import g2
    except ImportError as exc:
        raise SystemExit(f"`ch1runs g2` needs the analysis packages (requirements-analysis.txt): {exc}") from exc
    if args.write:
        _print(g2.write(settings))
        return 0
    checks = g2.check(settings)
    for c in checks:
        state = "pending" if c.get("pending") else ("pass" if c["pass"] else "FAIL")
        print(f"{state:>7}  {c['check']}\n         {c['detail']}")
    failed = [c for c in checks if not c["pass"] and not c.get("pending")]
    print(f"G2 {'FAIL' if failed else 'PASS'}" + ("" if failed else
          (" (the tag still to come)" if any(c.get("pending") for c in checks) else "")))
    return 1 if failed else 0


# ---------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ch1runs", description="Chapter 1 data pipeline (chunks 1 to 7).")
    p.add_argument("--version", action="version", version=f"ch1runs {__version__}")
    p.add_argument("-v", "--verbose", action="count", default=0)
    p.add_argument("--config-dir", help="folder with study.yaml and markets.yaml (default: ./config)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("info", help="show settings, paths and the endpoint's head")
    s.add_argument("--offline", action="store_true", help="do not contact the RPC endpoint")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("smoke", help="check that the endpoint and the exchanges can run chunks 1 to 5")
    s.set_defaults(func=cmd_smoke)

    s = sub.add_parser("hours", help="chunk 1: build the hour index R01")
    s.add_argument("--start", help="first day (default: the earlier of history_start and comet_history_start)")
    s.add_argument("--end", help="last day (default: extraction.end)")
    s.add_argument("--grid-minutes", type=int, help="spacing (default: extraction.grid_minutes)")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
    s.set_defaults(func=cmd_hours)

    s = sub.add_parser("registry", help="chunk 2: markets, reserves, tokens and strategies")
    s.add_argument("--market", action="append", help="limit to a market (repeatable)")
    s.add_argument("--no-verify", action="store_true", help="skip the provider cross-check")
    s.set_defaults(func=cmd_registry)

    for name, func, helptext in (("logs", cmd_logs, "chunk 2: raw event logs by market and month"),
                                 ("decode", cmd_decode, "chunk 2: decode logs into R02, R03 and R04"),
                                 ("state", cmd_state, "chunk 3: hourly contract state R05")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--market", action="append", help="limit to a market (repeatable)")
        s.add_argument("--start-month", help="first month, YYYY-MM")
        s.add_argument("--end-month", help="last month, YYYY-MM")
        s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
        s.set_defaults(func=func)

    s = sub.add_parser("comet-registry", help="chunk 4: Compound v3 markets and their collateral")
    s.add_argument("--market", action="append", help="limit to a market (repeatable)")
    s.add_argument("--no-verify", action="store_true", help="skip the base-token check")
    s.set_defaults(func=cmd_comet_registry)

    for name, func, helptext in (("comet-logs", cmd_comet_logs, "chunk 4: Compound v3 raw logs by market and month"),
                                 ("comet-decode", cmd_comet_decode, "chunk 4: decode Compound v3 logs into R06")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--market", action="append", help="limit to a market (repeatable)")
        s.add_argument("--start-month", help="first month, YYYY-MM")
        s.add_argument("--end-month", help="last month, YYYY-MM")
        s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
        s.set_defaults(func=func)

    for name, func, helptext in (("comet-state", cmd_comet_state, "chunk 4: Compound v3 hourly state R07"),
                                 ("sky-state", cmd_sky_state, "chunk 4: Sky vaults and balances, hourly (R09)")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--start-month", help="first month, YYYY-MM")
        s.add_argument("--end-month", help="last month, YYYY-MM")
        s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
        s.set_defaults(func=func)

    s = sub.add_parser("sky-rates", help="chunk 4: Sky savings-rate changes R08")
    s.add_argument("--force", action="store_true", help="fetch and rebuild even if complete")
    s.set_defaults(func=cmd_sky_rates)

    s = sub.add_parser("cex-prices", help="chunk 5: Binance and Coinbase minute prices R10")
    s.add_argument("--venue", action="append", choices=["binance", "coinbase"], help="limit to a venue (repeatable)")
    s.add_argument("--symbol", action="append", help="limit to a pair or product, e.g. ETHUSDT (repeatable)")
    s.add_argument("--start-month", help="first month, YYYY-MM")
    s.add_argument("--end-month", help="last month, YYYY-MM")
    s.add_argument("--force", action="store_true", help="download months that are already stored")
    s.set_defaults(func=cmd_cex_prices)

    s = sub.add_parser("price-sources", help="chunk 5: find DEX pools, rate getters, Pendle markets, Chainlink feeds")
    s.add_argument("--force", action="store_true", help="search again even if nothing changed")
    s.add_argument("--dry-run", action="store_true",
                   help="search, then only report how the pools kept would change and the R11 months to read again")
    s.set_defaults(func=cmd_price_sources)

    s = sub.add_parser("balancer-sources", help="chunk 5: find Balancer v2 and v3 pools (after price-sources)")
    s.add_argument("--force", action="store_true", help="search again even if nothing changed")
    s.add_argument("--dry-run", action="store_true",
                   help="search, then only report how the pools kept would change and the months to read again")
    s.set_defaults(func=cmd_balancer_sources)

    s = sub.add_parser("uniswap-v4-sources",
                       help="chunk 5: find Uniswap v4 pools and their changes of liquidity (after balancer-sources)")
    s.add_argument("--force", action="store_true", help="search again even if nothing changed")
    s.add_argument("--dry-run", action="store_true",
                   help="search, then only report how the pools kept would change and the months to read again")
    s.set_defaults(func=cmd_uniswap_v4_sources)

    for name, func, helptext in (("onchain-prices", cmd_onchain_prices, "chunk 5: hourly on-chain prices R11"),
                                 ("balancer-prices", cmd_balancer_prices, "chunk 5: hourly Balancer prices (R11)"),
                                 ("uniswap-v4-prices", cmd_uniswap_v4_prices,
                                  "chunk 5: hourly Uniswap v4 prices (R11)"),
                                 ("chainlink-logs", cmd_chainlink_logs, "chunk 5: every Chainlink answer R11")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--start-month", help="first month, YYYY-MM")
        s.add_argument("--end-month", help="last month, YYYY-MM")
        s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
        s.set_defaults(func=func)

    s = sub.add_parser("bq-probe", help="chunk 6: check Google BigQuery access, the dataset's columns and one month's "
                                        "dry run (free; one tiny query is billed at the 10 MB minimum)")
    s.add_argument("--month", help="month to dry-run, YYYY-MM (default: the last month of the window)")
    s.set_defaults(func=cmd_bq_probe)

    s = sub.add_parser("tx-meta", help="chunk 6: transaction metadata R13 from BigQuery, checked against the endpoint")
    s.add_argument("--start-month", help="first month, YYYY-MM")
    s.add_argument("--end-month", help="last month, YYYY-MM")
    s.add_argument("--dry-run", action="store_true",
                   help="only estimate what the queries would scan and cost (free), write nothing")
    s.add_argument("--max-usd", type=float, help="stop before running anything if the queries would cost more "
                                                 "(default: bigquery.max_usd_per_command)")
    s.add_argument("--max-gib", type=float,
                   help="query months, oldest first, only while this run's queries add up to at most this many GiB "
                        "(1000 to stay inside a free TiB a month); the rest are left for a later run, with this "
                        "project or another")
    s.add_argument("--force", action="store_true", help="rebuild R13 from the stored answers (no query, free)")
    s.add_argument("--requery", action="store_true", help="query BigQuery again even for months answered (billed)")
    s.set_defaults(func=cmd_tx_meta)

    for name, func, helptext in (
            ("morpho-borrows", cmd_morpho_borrows,
             "chunk 6: Morpho Blue borrows, repayments and liquidations R19, with month-end reads of the contract"),
            ("stablecoin-supply", cmd_stablecoin_supply,
             "chunk 6: USDC and USDT mints and burns (R12), with month-end reads of their total supply"),
            ("vault-flows", cmd_vault_flows,
             "chunk 12: the allocators' ERC-4626 deposits and redemptions and their daily idle cash (R20), for the "
             "paper's cash-hoarding analysis")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--start-month", help="first month, YYYY-MM")
        s.add_argument("--end-month", help="last month, YYYY-MM")
        s.add_argument("--force", action="store_true", help="fetch and rebuild months that are already complete")
        s.set_defaults(func=func)

    s = sub.add_parser("governance", help="chunk 6: governance actions R18 (proposals, payloads and spells; who made "
                                          "each configuration change; incidents)")
    s.add_argument("--force", action="store_true", help="fetch and rebuild even if complete")
    s.add_argument("--no-titles", action="store_true", help="do not fetch titles (IPFS, spells' descriptions)")
    s.add_argument("--retry-titles", action="store_true", help="try the titles that failed before again")
    s.set_defaults(func=cmd_governance)

    s = sub.add_parser("labels", help="chunk 6: wallet labels R15 (contract or not, and of what kind, over time), "
                                      "for the wallets of the ledger D1 and of Compound v3's positions")
    s.add_argument("--force", action="store_true", help="read and rebuild even if complete")
    s.set_defaults(func=cmd_labels)

    s = sub.add_parser("transfers", help="chunk 6: R12's transfers out of withdrawers' wallets within an hour, and "
                                         "on from where they arrived, from BigQuery (after the ledger D1)")
    s.add_argument("--start-month", help="first month, YYYY-MM")
    s.add_argument("--end-month", help="last month, YYYY-MM")
    s.add_argument("--dry-run", action="store_true",
                   help="only estimate what the scans would read and cost (free), write nothing")
    s.add_argument("--max-usd", type=float, help="stop before running anything if the scans would cost more "
                                                 "(default: bigquery.max_usd_per_command)")
    s.add_argument("--max-gib", type=float,
                   help="scan months, oldest first, only while this run's scans add up to at most this many GiB "
                        "(1000 to stay inside a free TiB a month); the rest are left for a later run, with this "
                        "project or another")
    s.add_argument("--force", action="store_true", help="rebuild R12 from the stored answers (no query, free)")
    s.add_argument("--requery", action="store_true", help="scan again even months answered (billed)")
    s.add_argument("--ether", action="store_true",
                   help="chunk 10: the third scan instead, the owners' own payments of ether within the hour after "
                        "WETH was paid out to them as ether (transactions with receipts; after R12's transfers)")
    s.set_defaults(func=cmd_transfers)

    s = sub.add_parser("ledger", help="chunk 7: the ledger of balance changes D1, from R02, R03, R06, R07 and R13 "
                                      "(offline)")
    s.add_argument("--market", action="append", help="limit to a market, Aave-family or Compound v3 (repeatable)")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
    s.set_defaults(func=cmd_ledger)

    s = sub.add_parser("positions", help="chunk 8: the position spells D2 (from D1, D1_comet_debt, R02 and R06) and "
                                         "the wallet status D3 (with R05, R07, R15 and R19); offline")
    s.add_argument("--market", action="append", help="limit D2 to a market (repeatable); D3 then waits for all")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
    s.set_defaults(func=cmd_positions)

    s = sub.add_parser("returns", help="chunk 9: asset returns by hour D5 (from R05, R07, R10 and R11) and the "
                                       "episodes of oracle divergence; offline")
    s.add_argument("--month", action="append", help="limit to a month, YYYY-MM (repeatable); the episodes wait for all")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
    s.set_defaults(func=cmd_returns)

    s = sub.add_parser("exposure", help="chunk 9: exposure shares and the debt pushed near liquidation D4 (from D2, "
                                        "R04, R05, R07 and D5); offline")
    s.add_argument("--market", action="append", help="limit to a market (repeatable)")
    s.add_argument("--month", action="append", help="limit to a month, YYYY-MM (repeatable)")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
    s.set_defaults(func=cmd_exposure)

    for name, func, helptext in (
            ("panel", cmd_panel, "chunk 9: the pool x hour panel's state and outcomes, D6_state and D6_outcomes (from "
                                 "D1 to D3, R04 to R09, R12, R18 and D6_bot_links, built first), then the pool list "
                                 "D6_pools; offline"),
            ("shocks", cmd_shocks, "chunk 9: the panel's shocks D6_shocks (from D4 and D5), kept apart from the "
                                   "outcomes for the blinding; offline")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--market", action="append", help="limit to a market (repeatable)")
        s.add_argument("--month", action="append", help="limit to a month, YYYY-MM (repeatable)")
        s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
        s.set_defaults(func=func)

    s = sub.add_parser("exit-histories", help="chunk 12: the wallets' exit histories D7, H3's risk-set sample (every "
                                              "exit and 20 controls from its pool-hour), for Aave v3's lending pools "
                                              "(from D1 to D3, R05, R13 and D6_pools), month by month in order; "
                                              "offline")
    s.add_argument("--market", action="append", help="limit to a market (repeatable)")
    s.add_argument("--month", action="append", help="limit to a month, YYYY-MM (repeatable)")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete (with "
                                                         "--checksums: write over a file a tag records)")
    s.add_argument("--checksums", action="store_true", help="write CHECKSUMS_D7.sha256, D7's checksums for its "
                                                            "freeze, instead of building")
    s.set_defaults(func=cmd_exit_histories)

    s = sub.add_parser("bot-links", help="chunk 10: the wallets linked to the MEV bots config/destinations.yaml names "
                                         "(the bots, their creators, and wallets that paid one in the block of their "
                                         "withdrawal), D6_bot_links, for the group pure_no_bots (from R12); offline")
    s.add_argument("--force", action="store_true", help="rebuild even if complete")
    s.set_defaults(func=cmd_bot_links)
    s = sub.add_parser("exchange-wallets", help="chunk 10: the exchanges' published wallets R12_exchange_wallets (from "
                                                "the DefiLlama-Adapters zip and the proof-of-reserves files in "
                                                "<data>/reference/); offline")
    s.add_argument("--force", action="store_true", help="rebuild even if complete")
    s.set_defaults(func=cmd_exchange_wallets)
    s = sub.add_parser("destination-probes", help="chunk 10: read once every address that first received "
                                                  "withdrawn funds (code; vault, market and pool answers), "
                                                  "R12_destination_probes")
    s.add_argument("--force", action="store_true", help="read every address again")
    s.set_defaults(func=cmd_destination_probes)
    s = sub.add_parser("destinations", help="chunk 10: where withdrawn funds go, D6_destinations (from D1, D3, R12 and "
                                            "the two tables above); offline")
    s.add_argument("--month", action="append", help="limit to a month, YYYY-MM (repeatable)")
    s.add_argument("--force", action="store_true", help="rebuild months that are already complete")
    s.set_defaults(func=cmd_destinations)

    s = sub.add_parser("ledger-audit", help="chunk 7: write the sample of routed withdrawals for the hand audit "
                                            "(once; a sample already there is kept)")
    s.set_defaults(func=cmd_ledger_audit)

    s = sub.add_parser("qa", help="quality checks; writes reports/qa/*.md")
    s.add_argument("which", choices=["hours", "logs", "state", "comet", "sky", "prices", "tx", "morpho", "issuance",
                                     "governance", "ledger", "labels", "transfers", "positions", "returns",
                                     "exposure", "panel", "shocks", "destinations", "failed", "exits", "allocators",
                                     "all"])
    s.set_defaults(func=cmd_qa)

    s = sub.add_parser("blind", help="chunk 11: draw the blinding's secret number of days once (the shocks are moved "
                                     "by it until G2) and write its fingerprint to docs/blinding_fingerprint.txt; "
                                     "the number is never shown")
    s.add_argument("--check", action="store_true", help="check the secret against the committed fingerprint")
    s.add_argument("--redraw", metavar="REASON", help="draw a new number where the data folder has no secret but "
                                                      "the repository has a fingerprint (the old secret moved "
                                                      "away first); the reason is written beside the new "
                                                      "fingerprint")
    s.set_defaults(func=cmd_blind)
    s = sub.add_parser("failed-withdrawals", help="chunk 11: R14, the withdrawals that failed (calls to the pools at "
                                                  "any depth, from BigQuery's traces), in the months in which a "
                                                  "pool passed 95% utilisation (after D6_state and D6_pools)")
    s.add_argument("--start-month", help="first month, YYYY-MM")
    s.add_argument("--end-month", help="last month, YYYY-MM")
    s.add_argument("--dry-run", action="store_true",
                   help="only estimate what each month's query would read and cost, with and without the revert "
                        "data (free), write nothing")
    s.add_argument("--revert-data", action="store_true",
                   help="also read the calls' output, the revert data that names each error (costs more: see the "
                        "dry run)")
    s.add_argument("--max-usd", type=float, help="stop before running anything if the queries would cost more "
                                                 "(default: bigquery.max_usd_per_command)")
    s.add_argument("--max-gib", type=float,
                   help="scan months, oldest first, only while this run's scans add up to at most this many GiB; "
                        "the rest are left for a later run")
    s.add_argument("--force", action="store_true", help="rebuild R14 from the stored answers (no query, free)")
    s.add_argument("--requery", action="store_true", help="scan again even months answered (billed)")
    s.set_defaults(func=cmd_failed_withdrawals)
    s = sub.add_parser("report", help="the data report for the freeze (G1), reports/data_report.md: the design's "
                                      "eleven checks, the QA reports (and whether each is current), the hand checks, "
                                      "the tables and the open questions; reads no table; exits 1 until the data may "
                                      "be frozen")
    s.add_argument("--force", action="store_true",
                   help="write over the report even where a data tag records it (the data must then be frozen "
                        "again under a new tag)")
    s.set_defaults(func=cmd_report)
    s = sub.add_parser("checksums", help="write CHECKSUMS.sha256 in the data folder, for a deposit")
    s.add_argument("--without-source", action="store_true",
                   help="leave out source/ (raw logs), when the deposit does not include them")
    s.add_argument("--force", action="store_true",
                   help="write over CHECKSUMS.sha256 even where a data tag records it")
    s.set_defaults(func=cmd_checksums)
    s = sub.add_parser("g2", help="gate G2: check the record of the registered analysis (docs/g2_record.json) "
                                  "against the code, the data, the blinding and the tag code-g2")
    s.add_argument("--write", action="store_true",
                   help="write the record from the committed code (before the tag code-g2 only)")
    s.set_defaults(func=cmd_g2)
    s = sub.add_parser("g2s", help="chunk 12: check the secondary family's record (docs/g2s_record.json: H1-S, H2 "
                                   "and H4) against the code, the data, H1's record and the tag code-g2s")
    s.add_argument("--write", action="store_true",
                   help="write the record from the committed code (before the tag code-g2s only)")
    s.set_defaults(func=cmd_g2s)
    s = sub.add_parser("g2h3", help="chunk 12: check H3's record (docs/g2h3_record.json) against the code, the data, "
                                    "D7's freeze, G2's and G2s's records and the tag code-g2h3")
    s.add_argument("--write", action="store_true",
                   help="write the record from the committed code (before the tag code-g2h3 only)")
    s.set_defaults(func=cmd_g2h3)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    settings = load_settings(args.config_dir)
    try:
        return int(args.func(settings, args) or 0)
    except KeyboardInterrupt:
        log.warning("interrupted; completed months are kept and will be skipped next time")
        return 130
    except AllowanceExhausted as exc:
        log.error("the endpoint refused the request because its allowance is used up (%s). Everything saved so far "
                  "is kept: run the same command again once the allowance resets (Infura's resets daily), and it "
                  "carries on from there.", exc)
        return 75


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
