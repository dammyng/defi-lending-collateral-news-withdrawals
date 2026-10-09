"""Command-line interface: `ch1runs <command>`. Run `ch1runs --help` for the list."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time

from ch1runs import __version__
from ch1runs.config import Settings, load_settings
from ch1runs.util import iter_months, parse_date, setup_logging

log = logging.getLogger("ch1runs")

USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
SMOKE_BLOCK = 17_000_000  # early April 2023: Aave v3 Core live, well inside archive range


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
        "state_start": str(settings.state_start),
        "extraction_end": str(settings.extraction_end),
        "markets": {k: m.label for k, m in settings.markets.items()},
        "files": {t: len(store.files(t)) for t in ("raw/R01_hour_blocks", "source/logs", "raw/R02_lending_pool_logs",
                                                  "raw/R03_lending_token_logs", "raw/R04_lending_config_logs",
                                                  "raw/R05_lending_hourly_state")},
    }
    if settings.rpc.url and not args.offline:
        with _client(settings) as client:
            info["chain_id"] = client.chain_id()
            info["finalized_head"] = client.head(settings.finality)
    _print(info)
    return 0


def cmd_smoke(settings: Settings, args) -> int:
    """Seven quick probes that tell you whether the endpoint can run chunks 1 to 3."""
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
        elapsed = time.monotonic() - t0
    for name, passed, detail in results:
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
    print(f"{'Ready' if ok else 'Not ready'} ({elapsed:.1f} s, endpoint {client.host})")
    return 0 if ok else 1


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
    print(f"QA {'PASS' if ok else 'FAIL'}: see {settings.reports_dir / 'qa'}")
    return 0 if ok else 1


def cmd_checksums(settings: Settings, args) -> int:
    path = _store(settings).write_checksums(exclude=("source/",) if args.without_source else ())
    print(f"wrote {path}")
    return 0


# ---------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ch1runs", description="Chapter 1 data pipeline (chunks 1 to 3).")
    p.add_argument("--version", action="version", version=f"ch1runs {__version__}")
    p.add_argument("-v", "--verbose", action="count", default=0)
    p.add_argument("--config-dir", help="folder with study.yaml and markets.yaml (default: ./config)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("info", help="show settings, paths and the endpoint's head")
    s.add_argument("--offline", action="store_true", help="do not contact the RPC endpoint")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("smoke", help="check that the endpoint can run chunks 1 to 3")
    s.set_defaults(func=cmd_smoke)

    s = sub.add_parser("hours", help="chunk 1: build the hour index R01")
    s.add_argument("--start", help="first day (default: extraction.history_start)")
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

    s = sub.add_parser("qa", help="quality checks; writes reports/qa/*.md")
    s.add_argument("which", choices=["hours", "logs", "state", "all"])
    s.set_defaults(func=cmd_qa)

    s = sub.add_parser("checksums", help="write CHECKSUMS.sha256 in the data folder, for a deposit")
    s.add_argument("--without-source", action="store_true",
                   help="leave out source/ (raw logs), when the deposit does not include them")
    s.set_defaults(func=cmd_checksums)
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


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
