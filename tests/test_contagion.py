"""H5, contagion through borrowing (ch1runs.exploratory.contagion), on a made-up Aave Core in the pilot window: WETH
full for a day, when two of its pure suppliers borrow USDC and USDT against their stuck WETH (a third, with debt, and
a stranger borrow too), USDC's and USDT's pure suppliers withdrawing more than in matched hours; and a named episode
in which the ten largest of 110 WETH suppliers leave first."""

import decimal

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from ch1runs.exploratory import contagion as C  # noqa: E402

WETH, USDC, USDT = "0x" + "e1" * 20, "0x" + "c1" * 20, "0x" + "d1" * 20
DEC = {WETH: 18, USDC: 6, USDT: 6}
PRICE = {WETH: 2000.0, USDC: 1.0, USDT: 1.0}
SYMBOL = {WETH: "WETH", USDC: "USDC", USDT: "USDT"}
T0 = pd.Timestamp("2023-11-01", tz="UTC")
HOURS = 61 * 24                                     # November and December
FULL_FROM = pd.Timestamp("2023-11-20 10:00", tz="UTC")
EPISODE = pd.Timestamp("2023-12-20 10:30", tz="UTC")
A, B, CC, DUST, E, F = ("0x" + c * 20 for c in ("a2", "b2", "c2", "d2", "e2", "f2"))
BIG = [f"0x{j:04x}" + "9" * 36 for j in range(110)]
DECIMALS = ("scaled_change", "index", "balance_after_tx")


def _block(t: pd.Timestamp, minutes: float = 0.0) -> int:
    return 18_000_000 + int((t.floor("h") - T0) / pd.Timedelta(hours=1)) * 300 + int(minutes * 5)


def _write(root, table, frame: pd.DataFrame, by=("month",), decimals=()):
    frame = frame.copy()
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


class Ledger:
    def __init__(self):
        self.rows, self.bal, self.debt = [], {}, {}

    def add(self, owner, reserve, when, channel, tokens, minutes=0.0, tx=None, token="atoken"):
        """A change of `tokens` (signed) in the owner's aToken (or debt) balance in the reserve."""
        key = (owner, reserve, token)
        book = self.debt if token == "vdebt" else self.bal
        book[key] = book.get(key, 0.0) + tokens
        unit = 10.0 ** DEC[reserve]
        self.rows.append({"market": "aave_core", "block_number": _block(when, minutes), "hour_utc": when.floor("h"),
                          "transaction_hash": tx or f"0x{len(self.rows):x}", "transaction_index": 0,
                          "log_index": len(self.rows), "part": 0, "reserve": reserve, "token_type": token,
                          "owner": owner, "channel": channel, "scaled_change": tokens * unit, "index": 1e27,
                          "balance_after_tx": book[key] * unit, "month": when.strftime("%Y-%m")})


def world(settings):
    root = settings.data_dir
    led = Ledger()
    start = T0 + pd.Timedelta(days=1)
    for w, eth in ((A, 10.0), (B, 5.0), (CC, 8.0), (DUST, 1e-7)):
        led.add(w, WETH, start, "deposit", eth)
    led.add(CC, USDC, start, "borrow", 100.0, token="vdebt")              # CC has debt: not pure
    led.add(F, USDC, start, "deposit", 50_000.0)
    for j, w in enumerate(BIG):                                           # 110 suppliers for the episode
        led.add(w, WETH, pd.Timestamp("2023-12-01 05:00", tz="UTC"), "deposit",
                1000.0 - j * 5 if j < 10 else 50.0 if j < 100 else 1.0)
    noon = FULL_FROM + pd.Timedelta(hours=2)
    led.add(A, USDC, noon, "borrow", 1000.0, token="vdebt")
    led.add(CC, USDC, noon, "borrow", 300.0, token="vdebt")
    led.add(E, USDC, noon, "borrow", 2000.0, token="vdebt")
    led.add(B, USDT, noon + pd.Timedelta(hours=1), "borrow", 500.0, token="vdebt")
    led.add(A, WETH, noon + pd.Timedelta(hours=3), "transfer", -2.0)        # A sells part of its claim
    led.add(B, WETH, noon + pd.Timedelta(hours=4), "withdrawal", -1.0)      # B gets a little out
    for j, w in enumerate(BIG):                                           # the episode: the largest go first
        if j < 10:
            led.add(w, WETH, EPISODE.floor("h"), "withdrawal", -(1000.0 - j * 5), minutes=35 + 2 * j)
        elif j >= 100:
            led.add(w, WETH, EPISODE + pd.Timedelta(hours=3), "withdrawal", -1.0, minutes=10)
    d1 = pd.DataFrame(led.rows)
    _write(root, C.LEDGER, d1, by=("market", "month"), decimals=DECIMALS)
    # D2_state at the end of each month: the positions after the month's rows
    for month in ("2023-10", "2023-11"):
        cut = pd.Timestamp(month, tz="UTC") + pd.offsets.MonthBegin(1)
        rows = d1[(d1["hour_utc"] < cut) & (d1["token_type"] == "atoken")].groupby(["owner", "reserve"]).last()
        frame = pd.DataFrame({"owner": [o for o, _ in rows.index], "reserve": [r for _, r in rows.index],
                              "kind": "reserve", "supply": rows["balance_after_tx"].to_numpy(), "market": "aave_core",
                              "month": month}) if len(rows) else pd.DataFrame(
            {"owner": [A], "reserve": [WETH], "kind": "reserve", "supply": [0.0], "market": "aave_core", "month": month})
        _write(root, C.D2_STATE, frame, by=("market", "month"), decimals=("supply",))
    # D6: hourly state and the pure outcome
    hours = pd.date_range(T0, periods=HOURS, freq="h")
    full = (hours >= FULL_FROM) & (hours < FULL_FROM + pd.Timedelta(hours=24))
    st, out = [], []
    for r in (WETH, USDC, USDT):
        u = np.where(full, 0.995, 0.85) if r == WETH else np.full(HOURS, 0.80)
        borrowed = np.zeros(HOURS)
        if r == USDC:
            borrowed[hours == noon] = 3300.0
        if r == USDT:
            borrowed[hours == noon + pd.Timedelta(hours=1)] = 500.0
        supply = {WETH: 1e5, USDC: 1e5, USDT: 5e4}[r]
        st.append(pd.DataFrame({"market": "aave_core", "reserve": r, "symbol": SYMBOL[r], "hour_utc": hours,
                                "utilisation": u, "supply": supply, "borrowed": borrowed,
                                "du_borrow": borrowed / supply, "du_supply": 0.0, "price_usd": PRICE[r],
                                "withdrawn": 0.0, "month": hours.strftime("%Y-%m")}))
        y = np.where(full & (r != WETH), 0.03, 0.01)
        out.append(pd.DataFrame({"market": "aave_core", "reserve": r, "hour_utc": hours, "group": "pure",
                                 "outflow_24h": y, "month": hours.strftime("%Y-%m")}))
    _write(root, C.STATE, pd.concat(st), by=("market", "month"))
    _write(root, C.OUTCOMES, pd.concat(out), by=("market", "month"))
    pd.DataFrame({"market": "aave_core", "reserve": [WETH, USDC, USDT], "symbol": ["WETH", "USDC", "USDT"],
                  "class": "lending"}).to_parquet(root / C.POOLS)
    # R05's index, R01's blocks, D3's status, R18's episode, the registry's decimals
    r05 = pd.DataFrame([{"market": "aave_core", "reserve": r, "snapshot_utc": h, "normalized_income": str(10**27),
                         "month": h.strftime("%Y-%m")} for r in (WETH, USDC, USDT) for h in hours])
    _write(root, C.R05, r05, by=("market", "month"))
    r01 = pd.DataFrame({"boundary_utc": hours, "first_block_at_or_after": [_block(h) for h in hours],
                        "first_block_timestamp": [int(h.timestamp()) for h in hours],
                        "month": hours.strftime("%Y-%m")})
    _write(root, C.R01, r01)
    wallets = [A, B, CC, DUST, E, F, *BIG]
    d3 = []
    for month in ("2023-11", "2023-12"):
        lo = pd.Timestamp(month, tz="UTC")
        for w in wallets:
            d3.append({"wallet": w, "from_utc": lo, "to_utc": lo + pd.offsets.MonthBegin(1), "pure": w != CC,
                       "wallet_type": "vault" if w == BIG[0] else "plain", "month": month})
    _write(root, C.D3, pd.DataFrame(d3))
    (root / "raw" / "R18_incidents").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"key": ["test_episode"], "title": ["a test"], "start_utc": [EPISODE],
                  "markets": [["aave_core"]]}).to_parquet(root / C.INCIDENTS)
    (root / "registry").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"market": "aave_core", "reserve": list(DEC), "decimals": list(DEC.values())}).to_parquet(
        root / "registry" / "reserves.parquet")


def test_contagion_through_borrowing_is_traced(settings):
    world(settings)
    r = C.run(settings, "pilot")
    sp = r["spells"]
    assert len(sp) == 1 and sp.iloc[0]["hours"] == 24 and sp.iloc[0]["symbol"] == "WETH"
    sb = r["stranded borrowing"]
    assert sorted(sb["owner"]) == [A, B] and sb["usd"].sum() == pytest.approx(1500.0)
    into = r["into pools"].set_index("borrowed pool")
    assert into.loc["USDC", "share of the borrowing"] == pytest.approx(1000 / 3300)
    assert into.loc["USDT", "share of the borrowing"] == pytest.approx(1.0)
    assert into.loc["USDC", "share of the rise"] == pytest.approx(1000 / 3300)
    pooled = r["pooled"]
    assert pooled["share of the borrowing"] == pytest.approx(1500 / 3800)
    assert pooled["share of the rise"] == pytest.approx(1500 / 3800)
    m = r["matched"].set_index("borrowed pool")
    assert set(m.index) == {"USDC", "USDT"} and np.allclose(m["difference"], 0.02)
    start, end = C.data.windows(settings)["pilot"]                       # only the pools borrowed from are compared
    st = C.pool_hours(settings, start, end)
    full = C.full_hours(st, C.lending_pools(settings))
    only = C.matched_outflow(st, C.pure_outflow(settings, start, end), full, r["episodes"], sb[sb["q"] == USDC])[0]
    assert list(only["borrowed pool"]) == ["USDC"]
    assert r["reading"] == {"borrowing": "carries the squeeze", "the borrowed pools' suppliers": "leave more",
                            "contagion through borrowing": "seen"}
    rt = r["routes"].iloc[0]
    bal = (10 + 5) * 2000.0
    assert rt["stranded wallets"] == 2 and rt["their balance ($m)"] == pytest.approx(bal / 1e6)
    assert rt["withdrawn"] == pytest.approx(1 * 2000 / bal) and rt["transferred out"] == pytest.approx(2 * 2000 / bal)
    assert rt["borrowed elsewhere"] == pytest.approx(1500 / bal) and rt["wallets that borrowed"] == 1.0


def test_the_order_of_exits_in_an_episode(settings):
    world(settings)
    r = C.run(settings, "pilot")
    ex = r["exits"].set_index("pool")
    assert ex.loc["WETH", "exits"] == "led by the largest"
    size = r["exits by size"].set_index("size")
    weth = size[size["pool"] == "WETH"]
    assert weth.loc["the 10 largest", "wallets"] == 10 and weth.loc["the rest", "wallets"] == 12      # with A, B
    assert weth.loc["the 10 largest", "share of balance withdrawn in the day"] == pytest.approx(1.0)
    assert weth.loc["the 10 largest", "minutes to half"] < 60 < weth.loc["the rest", "minutes to half"]
    assert weth.loc["the 10 largest", "withdrawn, first hour ($m)"] > 0
    by_type = r["exits by type"]
    assert set(by_type.loc[by_type["pool"] == "WETH", "type"]) == {"plain", "vault"}
    tl = r["timelines"]["test_episode"]
    assert list(tl.columns) == ["core USDC", "core USDT", "core WETH"] and len(tl) == 12 + 7 * 24 + 1


def test_the_readings_written_before_the_run():
    pooled = {"share of the borrowing": 0.2, "share of the rise": 0.3}
    up = {"difference, mean": 0.01, "pairs": 3, "pairs above zero": 2}
    assert C.reading(pooled, up)["contagion through borrowing"] == "seen"
    down = {"difference, mean": -0.01, "pairs": 3, "pairs above zero": 1}
    assert C.reading(pooled, down)["contagion through borrowing"] == "a borrowing route only"
    assert C.reading({"share of the borrowing": 0.06, "share of the rise": 0.01}, up)["borrowing"] == "some"
    assert C.reading({"share of the borrowing": 0.01, "share of the rise": 0.01}, up) == {
        "borrowing": "little", "the borrowed pools' suppliers": "leave more", "contagion through borrowing": "not seen"}
    assert C.type_group("safe") == "smart wallet" and C.type_group(None) == "unknown"
