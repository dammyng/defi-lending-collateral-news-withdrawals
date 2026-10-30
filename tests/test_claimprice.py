"""The price of a stuck claim (ch1runs.exploratory.claimprice), on two made-up aWETH/WETH pools around a made-up lock
of Core WETH from 20:00 on 18 April 2026 for 100 hours: sales at 0.05% below par before it, 5% below during it and
0.07% below after it; a purchase, a Mint and another contract's log that are not sales; and D1's aTokens retired,
withdrawn and transferred in the lock."""

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
from eth_abi import encode as abi_encode  # noqa: E402
from test_shortfall import _write  # noqa: E402

from ch1runs.exploratory import claimprice as P  # noqa: E402
from ch1runs.exploratory import contagion as C  # noqa: E402

A, B = P.POOLS
T0 = pd.Timestamp("2026-03-01", tz="UTC")
LOCK0 = pd.Timestamp("2026-04-18 20:00", tz="UTC")
LOCK_HOURS = 100


def _block(t: pd.Timestamp) -> int:
    return 25_000_000 + int((t.floor("h") - T0) / pd.Timedelta(hours=1)) * 300 + 7


def _swap(pool, when, aweth, weth, price, i):
    data = abi_encode(["int256", "int256", "uint160", "uint128", "int24"],
                      [round(aweth * 1e18), round(weth * 1e18), int(np.sqrt(price) * P.Q96), 10**20, 0])
    return {"block_number": _block(when), "block_hash": None, "transaction_hash": f"0x{i:064x}",
            "transaction_index": 0, "log_index": i, "address": pool, "topic0": P.TOPIC["swap"],
            "topic1": "0x" + "00" * 32, "topic2": "0x" + "00" * 32, "topic3": None, "data": "0x" + data.hex()}


def world(settings, wrong_pool: bool = False):
    root = settings.data_dir
    hours = pd.date_range(T0, pd.Timestamp("2026-06-01", tz="UTC"), freq="h", inclusive="left")
    r01 = pd.DataFrame({"boundary_utc": hours, "first_block_at_or_after": [_block(h) - 7 for h in hours],
                        "first_block_timestamp": [int(h.timestamp()) for h in hours],
                        "month": hours.strftime("%Y-%m")})
    _write(root, C.R01, r01)
    full = (hours >= LOCK0) & (hours < LOCK0 + pd.Timedelta(hours=LOCK_HOURS))
    st = pd.DataFrame({"market": "aave_core", "reserve": P.WETH, "symbol": "WETH", "hour_utc": hours,
                       "utilisation": np.where(full, 1.0, 0.9), "supply": 1e6, "borrowed": 0.0, "du_borrow": 0.0,
                       "du_supply": 0.0, "price_usd": 2000.0, "supply_rate": 0.071, "rate_gap": 0.0,
                       "uncovered_loss_share": 0.0, "month": hours.strftime("%Y-%m")})
    _write(root, C.STATE, st, by=("market", "month"))
    pd.DataFrame({"market": ["aave_core"], "reserve": [P.WETH], "symbol": ["WETH"], "class": ["lending"]}).to_parquet(
        root / C.POOLS)
    probes = pd.DataFrame({"address": [A, B], "token0": [P.AWETH, P.WETH if wrong_pool else P.AWETH],
                           "token1": [P.WETH, P.AWETH if wrong_pool else P.WETH], "factory": P.V3_FACTORY})
    (root / "raw").mkdir(parents=True, exist_ok=True)
    probes.to_parquet(root / P.PROBES)
    trades = [(A, "2026-04-10 12:00", 10.0, -9.995, 0.9995),       # a sale before
              (A, "2026-04-11 12:00", -5.0, 5.001, 0.9996),        # a purchase
              (B, "2026-04-19 10:00", 100.0, -95.0, 0.95),         # sales in the lock
              (A, "2026-04-20 12:00", 50.0, -47.5, 0.95),
              (A, "2026-05-10 12:00", 20.0, -19.986, 0.9993)]      # a sale after
    rows = [_swap(p, pd.Timestamp(t, tz="UTC"), a, w, x, i) for i, (p, t, a, w, x) in enumerate(trades, start=1)]
    months = [t[:7] for _, t, *_ in trades]
    rows += [dict(rows[0], topic0=P.TOPIC["mint"], log_index=9, transaction_hash="0x" + "9" * 64),     # a Mint
             dict(rows[2], address="0x" + "77" * 20, log_index=10, transaction_hash="0x" + "a" * 64)]  # a stranger
    months += [months[0], months[2]]
    lg = pd.DataFrame(rows).assign(month=months)
    for m, part in lg.groupby("month"):
        path = root / P.TABLE / f"month={m}"
        path.mkdir(parents=True, exist_ok=True)
        part.drop(columns=["month"]).to_parquet(path / "part-0.parquet")
    d1 = []
    for j, (ch, tok) in enumerate((("repay_with_atokens", -30.0), ("withdrawal", -20.0), ("transfer", -10.0),
                                   ("transfer", 10.0))):
        when = LOCK0 + pd.Timedelta(hours=5 + j)
        d1.append({"market": "aave_core", "month": when.strftime("%Y-%m"), "reserve": P.WETH, "token_type": "atoken",
                   "owner": "0x" + f"{j:02x}" * 20, "channel": ch, "block_number": _block(when), "hour_utc": when,
                   "scaled_change": tok * 1e18, "index": 1e27})
    d1.append(dict(d1[0], hour_utc=LOCK0 - pd.Timedelta(days=3), month="2026-04", scaled_change=-99e18))  # before
    _write(root, C.LEDGER, pd.DataFrame(d1), by=("market", "month"), decimals=("scaled_change", "index"))


def test_the_price_of_a_stuck_claim(settings):
    world(settings)
    r = P.compute(settings)
    assert r["lock"] == (LOCK0, LOCK0 + pd.Timedelta(hours=LOCK_HOURS))
    assert r["before"]["sales"] == 1 and r["before"]["swaps"] == 2
    assert r["before"]["discount"] == pytest.approx(0.0005)
    k = r["in the lock"]
    assert k["sales"] == 2 and k["aWETH sold"] == pytest.approx(150.0) and k["discount"] == pytest.approx(0.05)
    assert r["sellers gave up (WETH)"] == pytest.approx(7.5) and r["sellers gave up ($)"] == pytest.approx(15_000.0)
    wait = (0.071 * 86 / 8760 * 100 + 0.071 * 60 / 8760 * 50) / 150
    assert r["interest waited for"] == pytest.approx(wait) and r["benchmark"] == pytest.approx(P.MODELLED + wait)
    assert r["after"]["discount"] == pytest.approx(0.0007)
    assert list(r["by day"]["sales"]) == [1, 1]
    bp = r["by pool"].set_index("pool")
    assert bp.loc[B, "aWETH sold"] == pytest.approx(100.0) and bp.loc[A, "aWETH sold"] == pytest.approx(50.0)
    assert r["retired in the lock (WETH)"] == {"repay_with_atokens": pytest.approx(30.0),
                                               "withdrawal": pytest.approx(20.0), "transfer": pytest.approx(10.0)}
    assert r["reading"] == {"before the exploit": "at par", "in the lock": "a discount",
                            "against the modelled loss": "more than the modelled loss (a price for liquidity)",
                            "after the lock": "back at par"}


def test_the_readings_written_before_the_run():
    def r(b, k, a, bench=0.02):
        return {"before": {"discount": b}, "in the lock": {"discount": k}, "after": {"discount": a}, "benchmark": bench}

    assert P.reading(r(0.002, 0.004, 0.002)) == {"before the exploit": "below par", "in the lock": "about par",
                                                 "against the modelled loss": "less than the modelled loss",
                                                 "after the lock": "a discount persisted"}
    assert P.reading(r(0.0, 0.02, 0.0))["against the modelled loss"] == "about the modelled loss"
    assert P.reading(r(0.0, 0.04, 0.0))["against the modelled loss"] == "about the modelled loss"
    assert P.reading(r(0.0, 0.041, 0.0))["against the modelled loss"] == "more than the modelled loss (a price for "\
                                                                          "liquidity)"
    assert P.reading(r(float("nan"), float("nan"), float("nan"))) == {
        "before the exploit": "no sales", "in the lock": "no sales", "against the modelled loss": "no sales",
        "after the lock": "no sales"}
    assert P.TOPIC["swap"] == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"


def test_the_pools_are_checked_and_the_pull_asks_for_their_logs(settings, monkeypatch):
    world(settings, wrong_pool=True)
    with pytest.raises(ValueError):
        P.check_pools(settings)
    world(settings)
    P.check_pools(settings)
    asked = []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    import ch1runs.logs
    import ch1runs.rpc
    import ch1runs.timeindex
    monkeypatch.setattr(ch1runs.rpc.RpcClient, "from_settings", classmethod(lambda cls, s: Client()))
    monkeypatch.setattr(ch1runs.timeindex.HourIndex, "from_store", classmethod(lambda cls, store: "index"))
    monkeypatch.setattr(ch1runs.logs, "extract_filtered_month",
                        lambda s, client, store, hi, table, month, addresses, topics, **k: asked.append(
                            (table, month, tuple(addresses), topics, k["name"])) or {"month": month})
    out = P.pull(settings, months=("2026-04", "2026-05"))
    assert [o["month"] for o in out] == ["2026-04", "2026-05"]
    assert asked[0] == (P.TABLE, "2026-04", P.POOLS, [sorted(P.TOPIC.values())], "E1_aweth_pool_logs")
    assert len(P.MONTHS) == 18 and P.MONTHS[0] == "2025-04" and P.MONTHS[-1] == "2026-09"


def test_the_run_waits_for_the_registration(settings):
    world(settings)
    with pytest.raises(PermissionError):
        P.run(settings)
    assert pq.read_table(settings.data_dir / P.PROBES).num_rows == 2
