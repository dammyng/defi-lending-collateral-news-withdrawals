"""A pool that broke the buck (ch1runs.exploratory.shortfall), on four made-up WETH pools from October 2023 to
September 2024, the treated span moved to July: Core's ten largest pure suppliers keep a fifth of their balance after
the treated span starts while every pool otherwise keeps 98% a month; a wallet with debt and a dust wallet stay out
of Core's cohort, Compound's cohort is too small to count, and Prime's pool opens in December."""

import decimal

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from ch1runs.exploratory import contagion as C  # noqa: E402
from ch1runs.exploratory import shortfall as S  # noqa: E402

WETH = S.WETH
FIRST = pd.Timestamp("2023-11-01", tz="UTC")
BEFORE = pd.Timestamp("2024-06-01", tz="UTC")
TREATED = pd.Timestamp("2024-07-01", tz="UTC")
CHECK = pd.Timestamp("2024-08-01", tz="UTC")
END = pd.Timestamp("2024-10-01", tz="UTC")
MONTHS = pd.period_range("2023-10", "2024-09", freq="M")          # D2_state's months: state at each month's end
LARGE = [f"0x{j:02x}" + "a" * 38 for j in range(10)]
SMALL = [f"0x{j:02x}" + "b" * 38 for j in range(20)]
DEBT, DUST = "0x" + "dd" * 20, "0x" + "0d" * 20
PRIME_W = [f"0x{j:02x}" + "c" * 38 for j in range(10)]
SPARK_W = [f"0x{j:02x}" + "e" * 38 for j in range(10)]
COMET_W = [f"0x{j:02x}" + "f" * 38 for j in range(5)]


def _write(root, table, frame: pd.DataFrame, by=("month",), decimals=()):
    for keys, part in frame.groupby(list(by)):
        keys = keys if isinstance(keys, tuple) else (keys,)
        path = root / table
        for k, v in zip(by, keys, strict=True):
            path = path / f"{k}={v}"
        path.mkdir(parents=True, exist_ok=True)
        t = pa.Table.from_pandas(part.drop(columns=[c for c in ("month", *decimals) if c in part]),
                                 preserve_index=False)
        for c in decimals:
            t = t.append_column(c, pa.array([decimal.Decimal(round(x)) for x in part[c]], pa.decimal128(38, 0)))
        pq.write_table(t, path / "part-0.parquet")


def _boundary(p: pd.Period) -> pd.Timestamp:
    return (p + 1).to_timestamp().tz_localize("UTC")


def balances(p: pd.Period) -> dict[str, dict[str, float]]:
    """Each pool's wallets' WETH at the end of month p: 98% kept a month, Core's largest down to a fifth from July."""
    i = (p - MONTHS[0]).n
    r = 0.98 ** i
    core = {w: 100.0 * r * (0.2 if p >= pd.Period("2024-07", "M") else 1.0) for w in LARGE}
    core |= {w: 5.0 * r for w in SMALL}
    core |= {DEBT: 5000.0 * (0.0 if p >= pd.Period("2024-07", "M") else 1.0), DUST: 1e-7}
    prime = {w: 100.0 * r * (1 + 0.01 * (i % 2)) for w in PRIME_W} if p >= pd.Period("2023-12", "M") else {}
    spark = {w: 200.0 * r * (1 - 0.005 * (i % 3)) for w in SPARK_W}
    comet = {w: 20.0 * r * (0.0 if p >= pd.Period("2024-07", "M") else 1.0) for w in COMET_W}   # $200k: too small
    return {"aave_core": core, "aave_prime": prime, "sparklend": spark, "comet_weth": comet}


def world(settings, locked: bool = False):
    root = settings.data_dir
    d2 = []
    for p in MONTHS:
        for market, ws in balances(p).items():
            kind = "base" if market.startswith("comet") else "reserve"
            d2 += [{"market": market, "month": p.strftime("%Y-%m"), "owner": w, "reserve": WETH, "kind": kind,
                    "supply": tok * 1e18} for w, tok in ws.items()]
    _write(root, C.D2_STATE, pd.DataFrame(d2), by=("market", "month"), decimals=("supply",))
    bounds = [_boundary(p) for p in MONTHS]
    r05 = pd.DataFrame([{"market": m, "reserve": WETH, "snapshot_utc": b, "normalized_income": str(10**27),
                         "month": b.strftime("%Y-%m")} for m in ("aave_core", "aave_prime", "sparklend")
                        for b in bounds])
    _write(root, C.R05, r05, by=("market", "month"))
    r07 = pd.DataFrame({"market": "comet_weth", "snapshot_utc": bounds, "base_supply_index": 1e15,
                        "month": [b.strftime("%Y-%m") for b in bounds]})
    _write(root, C.R07, r07)
    wallets = [*LARGE, *SMALL, DEBT, DUST, *PRIME_W, *SPARK_W, *COMET_W]
    d3 = [{"wallet": w, "from_utc": b, "to_utc": b + pd.offsets.MonthBegin(1), "pure": w != DEBT,
           "wallet_type": "plain", "month": b.strftime("%Y-%m")} for b in bounds for w in wallets]
    _write(root, C.D3, pd.DataFrame(d3))
    hours = pd.date_range(FIRST, END, freq="h", inclusive="left")
    after = hours >= TREATED
    st = pd.DataFrame({"market": "aave_core", "reserve": WETH, "symbol": "WETH", "hour_utc": hours,
                       "utilisation": np.where(after & locked, 0.995, 0.85), "price_usd": 2000.0,
                       "supply_rate": 0.02, "rate_gap": 0.001, "uncovered_loss_share": np.where(after, 0.026, 0.0),
                       "month": hours.strftime("%Y-%m")})
    _write(root, C.STATE, st, by=("market", "month"))
    days = pd.date_range(FIRST, END, freq="D", inclusive="left")
    out = []
    for m in S.POOLS:
        for h, y in ((0, None), (1, 0.9)):                       # the 01:00 rows must not be read
            t = days + pd.Timedelta(hours=h)
            treated_core = (t >= TREATED) & (m == "aave_core")
            base = 0.01 if y is None else y
            out.append(pd.DataFrame({"market": m, "reserve": WETH, "hour_utc": t, "group": "pure",
                                     "balance": 1000.0, "outflow_24h": np.where(treated_core, 0.02, base),
                                     "outflow_24h_with_failed": np.where(treated_core, 0.05, base),
                                     "month": t.strftime("%Y-%m")}))
    _write(root, C.OUTCOMES, pd.concat(out), by=("market", "month"))
    (root / "registry").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"market": ["aave_core", "aave_prime", "sparklend"], "reserve": WETH, "decimals": 18}).to_parquet(
        root / "registry" / "reserves.parquet")
    pd.DataFrame({"market": ["comet_weth"], "base_token": [WETH], "base_decimals": [18]}).to_parquet(
        root / "registry" / "comet_markets.parquet")


def _compute(settings):
    return S.compute(settings, treated=TREATED, check=CHECK, end=END, first=FIRST, before=BEFORE)


def test_the_spans():
    sp = S.spans(FIRST, BEFORE, TREATED, END)
    assert list(sp["kind"]).count("placebo") == 5 and sp.iloc[-1]["kind"] == "treated"
    assert sp.iloc[0]["start"] == FIRST and sp.iloc[0]["end"] == pd.Timestamp("2024-02-01", tz="UTC")
    assert (sp.loc[sp["kind"] == "placebo", "end"] <= BEFORE).all()
    assert list(S.spans(FIRST, BEFORE, CHECK, END)["kind"]).count("placebo") == 6
    real = S.spans(S.FIRST, S.BEFORE, S.TREATED, S.END)
    assert list(real["kind"]).count("placebo") == 25 and real["end"].max() == S.END
    assert list(S.spans(S.FIRST, S.BEFORE, S.CHECK, S.END)["kind"]).count("placebo") == 26


def test_a_run_by_the_largest_is_read(settings):
    world(settings)
    r = _compute(settings)
    t = r["spans"].set_index("kind").loc["treated"]
    assert t["aave_core: wallets"] == 30                         # the wallet with debt and the dust wallet are out
    assert bool(t["sparklend: in"]) and bool(t["aave_prime: in"]) and not bool(t["comet_weth: in"])
    keep = 0.98 ** 3
    assert t["R core"] == pytest.approx((1000 * 0.2 * keep + 100 * keep) / 1100, rel=1e-6)
    assert t["R controls"] == pytest.approx(keep, rel=0.02) and t["R prime"] == pytest.approx(keep, rel=0.02)
    assert t["D top"] == pytest.approx(0.2 * keep - keep, rel=1e-6)
    assert t["W"] == pytest.approx(0.04) and t["W core"] == pytest.approx(0.05)    # 00:00 only, the failed included
    assert t["hours at 99% or more"] == 0.0 and t["uncovered loss share"] == pytest.approx(0.026)
    p = r["spans"][r["spans"]["kind"] == "placebo"]
    assert p["G prime"].notna().sum() == 3                       # Prime's pool opens in December: from January
    assert p["G"].abs().max() < 0.02 and p["W"].abs().max() < 1e-12
    assert r["reading"] == {"run": "ran", "wanted withdrawals": "more asked to leave", "who left": "the largest first",
                            "flag: rival rates": "none"}
    rk = r["ranks"].set_index("statistic")
    assert rk.loc["G", "p, as low"] == pytest.approx(1 / 6) and rk.loc["G", "placebo spans"] == 5
    assert len(r["check"]) == 7 and set(r["check reading"]) == set(r["reading"])


def test_a_locked_pool_is_not_read_from_its_balances(settings):
    world(settings, locked=True)
    r = _compute(settings)
    assert r["reading"]["run"] == "not readable (locked)"
    assert r["reading"]["wanted withdrawals"] == "more asked to leave"


def test_the_readings_written_before_the_run():
    def tab(g, gp, d, w, full=0.0, gap=0.001):
        p = pd.DataFrame({"kind": "placebo", "G": [0.0, 0.01, -0.01], "G prime": [0.0, 0.02, -0.02],
                          "D top": [0.0, 0.01, -0.01], "W": [0.0, 0.001, -0.001], "rival-rate gap": 0.001,
                          "hours at 99% or more": 0.0, "R core": 0.9})
        t = pd.DataFrame({"kind": ["treated"], "G": [g], "G prime": [gp], "D top": [d], "W": [w],
                          "rival-rate gap": [gap], "hours at 99% or more": [full], "R core": [0.5]})
        return pd.concat([p, t], ignore_index=True)

    assert S.reading(tab(0.0, 0.0, 0.0, 0.0)) == {"run": "stayed", "wanted withdrawals": "no sign",
                                                  "who left": "no difference by size", "flag: rival rates": "none"}
    assert S.reading(tab(-0.5, 0.0, 0.0, 0.0))["run"] == "mixed"
    assert S.reading(tab(-0.5, float("nan"), 0.0, 0.0))["run"] == "mixed"
    assert S.reading(tab(0.5, 0.5, 0.5, -0.5)) == {"run": "stayed more than usual",
                                                   "wanted withdrawals": "fewer asked to leave",
                                                   "who left": "the rest first", "flag: rival rates": "none"}
    assert S.reading(tab(-0.5, -0.5, 0.0, 0.0, full=0.5))["run"] == "not readable (locked)"
    assert S.reading(tab(-0.5, -0.5, 0.0, 0.0, gap=0.01))["flag: rival rates"] == "yield-chasing could explain it too"


def test_the_run_waits_for_the_registration(settings):
    with pytest.raises(PermissionError):
        S.run(settings)
