"""The allocators' cash hoarding (ch1runs.exploratory.hoarding), on a made-up world of R20, D1 and D6_state in the
pilot window: twelve allocators holding two pools of one asset, which withdraw (a + b u10) of each dollar redeemed
beyond it and keep that as cash, half of them with a venue outside the study; a wrapper, a vault whose asset no pool
lends, a borrower, a rebalance between the two pools and a liquidity layer. Then the same world following a pecking
order, and the two-way clustered errors against least squares with every fixed effect as a dummy."""

import decimal
import itertools

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from ch1runs import allocators as A  # noqa: E402
from ch1runs.exploratory import hoarding as H  # noqa: E402

ASSET = "0x" + "a0" * 20
OTHER = "0x" + "b0" * 20                    # an aToken: an asset no study pool lends
WRAPPER, ALIEN, LAYER = "0x" + "77" * 20, "0x" + "88" * 20, "0x" + "5e" * 20
MARKETS = ["aave_core", "aave_prime"]
START = pd.Timestamp("2023-11-01", tz="UTC")
DAYS = 112
H10, H14, H09 = pd.Timedelta(hours=10), pd.Timedelta(hours=14), pd.Timedelta(hours=9)
DEC = 1e6
DECIMALS = ("scaled_change", "index", "balance_after_tx")


def _utilisation(i: int) -> tuple[float, float]:
    return 0.80 + 0.12 * np.sin(i / 9), 0.72 + 0.15 * np.cos(i / 13 + 1)


def _write(root, table: str, frame: pd.DataFrame, by: tuple = ("month",), decimals=()):
    frame = frame.copy()
    frame["month"] = frame["_when"].dt.strftime("%Y-%m")
    for keys, part in frame.groupby(list(by)):
        keys = keys if isinstance(keys, tuple) else (keys,)
        path = root / table
        for k, v in zip(by, keys, strict=True):
            path = path / f"{k}={v}"
        path.mkdir(parents=True, exist_ok=True)
        t = pa.Table.from_pandas(part.drop(columns=["_when", "month", *decimals]), preserve_index=False)
        for c in decimals:
            t = t.append_column(c, pa.array([decimal.Decimal(round(x)) for x in part[c]], pa.decimal128(38, 0)))
        pq.write_table(t, path / "part-0.parquet")


class World:
    """The made-up chain's tables, built day by day."""

    def __init__(self):
        self.ledger, self.flows, self.cash, self.vaults = [], [], [], []
        self.tx = itertools.count()

    def d1(self, owner, market, when, channel, change, balance, tx, token="atoken"):
        self.ledger.append({"market": market, "block_number": int(when.timestamp()) // 12, "hour_utc": when,
                            "transaction_hash": tx, "transaction_index": 0, "log_index": len(self.ledger), "part": 0,
                            "reserve": ASSET, "token_type": token, "owner": owner, "channel": channel,
                            "scaled_change": change * DEC, "index": 1e27, "balance_after_tx": balance * DEC,
                            "_when": when})

    def event(self, vault, when, kind, assets):
        self.flows.append({"vault": vault, "block_number": int(when.timestamp()) // 12, "hour_utc": when,
                           "transaction_hash": f"0xe{next(self.tx)}", "log_index": 0,
                           "event": "Withdraw" if kind == "redemption" else "Deposit", "kind": kind,
                           "assets": str(round(assets * DEC)), "shares": "1", "sender": vault, "owner": vault,
                           "receiver": vault, "_when": when})

    def close(self, vault, asset, day, cash, total):
        self.cash.append({"vault": vault, "asset": asset, "day_utc": day, "snapshot_utc": day + H.DAY,
                          "block_number": 1, "cash": str(round(cash * DEC)),
                          "total_assets": str(round(total * DEC)), "cash_ok": True, "total_ok": True,
                          "_when": day})

    def vault(self, address, asset, pools, first):
        self.vaults.append({"address": address, "asset": asset, "asset_decimals": 6, "detail": "ERC-4626 vault",
                            "first_event_block": 1, "first_event_utc": first, "last_event_block": 2,
                            "last_event_utc": first, "events": 10, "pools": pools,
                            "reads_from_utc": START - H.DAY})


def allocators(settings, a: float = -0.5, b: float = 0.08, keep: float = 0.0, cash0: float = 0.05, n: int = 12,
               seed: int = 1) -> dict:
    """Writes the world: each allocator j withdraws R + (a + b u10) R + noise each day, supplies (1 - keep) of its
    deposits, and so changes its idle cash by keep x D + (a + b u10) R + noise."""
    rng = np.random.default_rng(seed)
    w = World()
    first = START - 5 * H.DAY + H10
    ids = [f"0x{j:02x}" + "c1" * 19 for j in range(n)]
    for j, v in enumerate(ids):
        size, f = 5e6 * (j + 1), 0.3 + 0.4 * j / (n - 1)
        other = 0.3 * size if j % 2 else 0.0
        c = cash0 * size
        bal = [(size - c - other) * f, (size - c - other) * (1 - f)]
        tx = f"0xi{v}"
        for p, m in enumerate(MARKETS):
            w.d1(v, m, first, "deposit", bal[p], bal[p], tx)
        w.vault(v, ASSET, 2, first)
        w.close(v, ASSET, START - H.DAY, c, sum(bal) + c + other)
        if j == 0:
            w.d1(v, MARKETS[0], first + H.DAY, "borrow", 1.0, 1.0, "0xdebt", token="vdebt")
        for i in range(DAYS):
            day = START + i * H.DAY
            u = _utilisation(i)
            ta = sum(bal) + c + other
            r = (rng.random() < 0.5) * rng.uniform(0, 0.06)
            dep = (rng.random() < 0.5) * rng.uniform(0, 0.06)
            R, D = r * ta, dep * ta
            share = bal[0] / sum(bal)
            u10 = 10 * (share * u[0] + (1 - share) * u[1])
            net = R + (a + b * u10) * R + 0.0005 * ta * rng.standard_normal()
            W, S = max(net, 0.0), (1 - keep) * D + max(-net, 0.0)
            if R > 0:
                w.event(v, day + H09, "redemption", R)
            if D > 0:
                w.event(v, day + H09, "deposit", D)
            for amount, sign, when, channel in ((W, -1, H10, "withdrawal"), (S, 1, H14, "deposit")):
                if amount > 0:
                    tx = f"0x{next(w.tx)}"
                    for p, m in enumerate(MARKETS):
                        part = amount * (share if p == 0 else 1 - share)
                        bal[p] += sign * part
                        w.d1(v, m, day + when, channel, sign * part, bal[p], tx)
            if j == 1 and i == 20:                   # a move from one pool to the other: neither W nor S
                x = 0.1 * bal[0]
                bal[0], bal[1] = bal[0] - x, bal[1] + x
                w.d1(v, MARKETS[0], day + H14, "withdrawal", -x, bal[0], "0xmove")
                w.d1(v, MARKETS[1], day + H14, "deposit", x, bal[1], "0xmove")
            c += D - R + W - S
            w.close(v, ASSET, day, c, sum(bal) + c + other)
    # a wrapper: one pool, no cash, everything passed through
    bal = 30e6
    w.d1(WRAPPER, MARKETS[0], first, "deposit", bal, bal, "0xiw")
    w.vault(WRAPPER, ASSET, 1, first)
    w.close(WRAPPER, ASSET, START - H.DAY, 0.0, bal)
    for i in range(DAYS):
        day = START + i * H.DAY
        R, D = rng.uniform(0, 0.03) * bal, rng.uniform(0, 0.03) * bal
        w.event(WRAPPER, day + H09, "redemption", R)
        w.event(WRAPPER, day + H09, "deposit", D)
        bal -= R
        w.d1(WRAPPER, MARKETS[0], day + H10, "withdrawal", -R, bal, f"0x{next(w.tx)}")
        bal += D
        w.d1(WRAPPER, MARKETS[0], day + H14, "deposit", D, bal, f"0x{next(w.tx)}")
        w.close(WRAPPER, ASSET, day, 0.0, bal)
    # a vault of an aToken: its balance is in a pool of another asset
    w.d1(ALIEN, MARKETS[0], first, "deposit", 20e6, 20e6, "0xia")
    w.vault(ALIEN, OTHER, 1, first)
    for i in range(-1, DAYS):
        w.close(ALIEN, OTHER, START + i * H.DAY, 20e6, 20e6)
    # a liquidity layer: it supplies, and withdraws a little where the first pool is full
    lay = 100e6
    w.d1(LAYER, MARKETS[0], START - 3 * H.DAY, "deposit", lay, lay, "0xil")
    for i in range(DAYS):
        if _utilisation(i)[0] >= 0.9:
            lay -= 1e6
            w.d1(LAYER, MARKETS[0], START + i * H.DAY + H10, "withdrawal", -1e6, lay, f"0x{next(w.tx)}")
    root = settings.data_dir
    _write(root, H.LEDGER, pd.DataFrame(w.ledger), by=("market", "month"), decimals=DECIMALS)
    _write(root, H.FLOWS, pd.DataFrame(w.flows))
    _write(root, H.CASH, pd.DataFrame(w.cash))
    (root / "raw").mkdir(parents=True, exist_ok=True)
    pd.DataFrame(w.vaults).to_parquet(root / H.VAULTS)
    state = []
    for i in range(-7, DAYS + 2):
        day = START + i * H.DAY
        for p, m in enumerate(MARKETS):
            for hour, u in ((0, _utilisation(i)[p]), (12, 0.5)):
                state.append({"market": m, "reserve": ASSET, "symbol": "USDX", "hour_utc": day + pd.Timedelta(hours=hour),
                              "utilisation": u, "price_usd": 1.0, "withdrawn": 1e5, "_when": day})
    _write(root, H.STATE, pd.DataFrame(state), by=("market", "month"))
    (root / "registry").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"market": MARKETS, "reserve": [ASSET] * 2, "decimals": [6, 6]}).to_parquet(
        root / "registry" / "reserves.parquet")
    (root / H.LABELS).mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"address": [LAYER, ids[0]], "type": ["liquidity_layer", "vault"],
                  "detail": ["Spark Liquidity Layer (SLL) — the test's", "a vault"]}).to_parquet(
        root / H.LABELS / "part-0.parquet")
    return {"allocators": ids, "a": a, "b": b}


def test_the_tables_are_r20s():
    assert "/".join(A.VAULTS) == H.VAULTS and H.FLOWS == A.FLOWS and H.CASH == A.CASH


def test_the_panel_adds_up_and_the_vaults_are_told_apart(settings):
    w = allocators(settings)
    b = H.build(settings)
    v, d = b["vaults"], b["days"]
    assert v.loc[WRAPPER, "kind"] == "wrapper" and v.loc[ALIEN, "kind"] == "no pool of its own asset"
    assert (v.loc[w["allocators"], "kind"] == "allocator").all()
    assert b["borrowers"] == {w["allocators"][0]}
    closed = v.loc[w["allocators"], "closed"]
    assert closed.tolist() == [j % 2 == 0 for j in range(12)]                # the odd ones hold another venue
    x = d[d["vault"].isin(w["allocators"]) & d["ok_prev"]]
    x = x[x["vault"].map(v["closed"])]
    assert len(x) > 500 and np.allclose(x["dc"], x["dep"] - x["r"] + x["nw"], atol=1e-9)   # C, W, S, flows add up
    rows = H.ledger(settings, [w["allocators"][1]])
    assert (rows["transaction_hash"] == "0xmove").sum() == 2
    moved, kept = (H.pool_flows(x_).set_index(["owner", "day"]).sort_index()
                   for x_ in (rows, rows[rows["transaction_hash"] != "0xmove"]))
    pd.testing.assert_frame_equal(moved, kept)                               # a move between pools is neither W nor S
    one = d[(d["vault"] == w["allocators"][3]) & (d["day"] == START + 5 * H.DAY)].iloc[0]
    u = _utilisation(5)
    assert min(u) * 10 < one["u10"] < max(u) * 10 and one["coverage"] == pytest.approx(1.0)
    assert one["price"] == 1.0 and one["ta_prev_usd"] == pytest.approx(one["TA_prev"])


def test_hoarding_that_grows_with_utilisation_is_found(settings):
    w = allocators(settings)
    r = H.run(settings, "pilot")
    m = r["main"]
    assert m["vaults"] == 12 and m["dc"]["fit"].clusters["vault"] == 12
    assert m["dc"]["kappa (r x u10)"]["value"] == pytest.approx(0.08, abs=0.01)
    assert m["w"]["kappa (r x u10)"]["value"] == pytest.approx(0.08, abs=0.01)
    ubar = m["mean u10"]
    assert m["dc"]["theta at mean U"]["value"] == pytest.approx(-0.5 + 0.08 * ubar, abs=0.01)
    assert m["w"]["theta at mean U"]["value"] == pytest.approx(0.5 + 0.08 * ubar, abs=0.01)
    rd = r["reading"]
    assert rd["allocators"] == "hoard" and rd["prediction"] == "holds" and rd["for the paper"] == "go", rd
    t = r["check table"]
    assert set(t.index) == set(H.CHECKS)
    assert t.loc["without borrowers", "vaults"] == 11 and t.loc["closed vaults", "vaults"] == 6
    assert t.loc["weekly", "allocators"] == "hoard"
    assert r["kinds"].loc["allocator", "in the sample"] == 12 and r["kinds"].loc["wrapper", "in the sample"] == 0
    assert r["describe"]["vaults"] == 12 and 0 < r["describe"]["vault-days with redemptions"] < 1
    assert len(r["largest"]) == 10 and r["largest"].index[0] == w["allocators"][-1]      # the largest redeems most
    a = r["attrition"]
    assert a["vault-days"].iloc[-1] == len(r["sample"]) and a["vault-days"].is_monotonic_decreasing
    assert a["vaults"].iloc[0] == 12 and a["vault-days"].iloc[0] == 12 * (DAYS + 1)         # with the day before
    c = r["curve"]
    assert (np.diff(c["cash kept"]) > 0).all() and np.allclose(c["cash kept"], c["extra withdrawn"], atol=0.02)
    lay = r["layers"]
    assert set(lay.index.get_level_values("band")) <= set(H.BAND_NAMES)
    full = lay.xs("Spark Liquidity Layer (SLL)", level="layer")["withdrawn ($m)"]
    high = sum(_utilisation(i)[0] >= 0.9 for i in range(DAYS))
    assert full.reindex(["90% to 95%", "95% or more"]).sum() == pytest.approx(high) and high > 0
    assert full.reindex(["below 80%", "80% to 90%"]).fillna(0).sum() == 0


def test_a_pecking_order_is_read_as_one(settings):
    allocators(settings, a=-1.0, b=0.0, keep=1.0, cash0=0.6, seed=3)
    r = H.run(settings, "pilot")
    rd = r["reading"]
    assert rd["cash"] == "falls" and rd["withdrawals"] == "less than one for one", rd
    assert rd["allocators"] == "pecking order" and rd["prediction"] == "not shown" and rd["for the paper"] == "no-go"
    assert r["main"]["dc"]["delta (dep)"]["value"] == pytest.approx(1.0, abs=0.02)


def test_the_readings_written_before_the_run():
    def st(lo, hi):
        return {"value": (lo + hi) / 2, "lower": lo, "upper": hi}

    def res(c, w, kc, kw, g, c90):
        return {"dc": {"theta at mean U": st(*c), "kappa (r x u10)": st(*kc), "gamma (u10)": st(*g),
                       "theta at the 90th percentile of U": st(c90, c90)},
                "w": {"theta at mean U": st(*w), "kappa (r x u10)": st(*kw)}}

    pos, neg, zero = (0.05, 0.2), (-0.3, -0.1), (-0.1, 0.1)
    up, one = (1.05, 1.3), (0.9, 1.1)
    week = {"dc": {"theta at mean U": {"value": 0.1}, "kappa (r x u10)": {"value": 0.02}}}
    go = H.reading(res(pos, up, pos, zero, zero, 0.15), week)
    assert (go["allocators"], go["prediction"], go["for the paper"]) == ("hoard", "holds", "go")
    assert H.reading(res(pos, up, pos, zero, zero, 0.05), week)["for the paper"] == "no-go, but a section"
    assert H.reading(res(pos, up, pos, zero, zero, 0.15), None)["for the paper"] == "no-go, but a section"
    assert H.reading(res(pos, one, zero, zero, zero, 0.1), week)["allocators"] == "hoarding suggestive"
    assert H.reading(res(zero, up, zero, pos, zero, 0.1), week)["prediction"] == "suggestive"
    flat = H.reading(res(zero, one, zero, zero, zero, 0.0), week)
    assert (flat["allocators"], flat["for the paper"]) == ("pass redemptions through", "no-go")
    pre = H.reading(res(zero, one, zero, zero, pos, 0.0), week)
    assert (pre["as the pools fill"], pre["for the paper"]) == ("cash built as the pools fill", "no-go, but a section")
    low = (0.2, 0.6)
    peck = H.reading(res(neg, low, neg, zero, zero, -0.2), week)
    assert (peck["allocators"], peck["prediction"], peck["for the paper"]) == ("pecking order", "reversed", "no-go")
    assert H.reading(res(neg, up, zero, zero, zero, 0.0), week)["allocators"] == "withdraw beyond redemptions, cash falls"
    beyond = H.reading(res(zero, up, zero, zero, zero, 0.0), week)
    assert (beyond["allocators"], beyond["for the paper"]) == ("withdraw beyond redemptions, not into cash",
                                                               "no-go, but a section")
    assert H.reading(res(pos, low, zero, zero, zero, 0.1), week)["allocators"] == "cash kept, drawn from elsewhere"
    assert H.reading(res(zero, low, zero, zero, zero, 0.0), week)["allocators"] == "redemptions met from elsewhere"
    assert len(set(H.ALLOCATORS.values())) == 8 and set(H.SECTION) <= set(H.ALLOCATORS.values())


def test_the_two_way_clustered_errors_match_least_squares_with_dummies():
    rng = np.random.default_rng(9)
    days = pd.date_range("2024-01-01", periods=25, freq="D", tz="UTC")
    df = pd.DataFrame([(f"v{i}", d) for i in range(9) for d in days], columns=["vault", "day"])
    df = df.sample(frac=0.85, random_state=1).reset_index(drop=True)          # unbalanced
    n = len(df)
    for c in H.TERMS:
        df[c] = rng.standard_normal(n) + df["vault"].str[1:].astype(int) * 0.1
    df["y"] = (0.5 * df["r"] - 0.2 * df["u10"] + df["vault"].str[1:].astype(int) + df["day"].dt.day * 0.05
               + rng.standard_normal(n))
    f = H.fit(df, "y")
    D = pd.get_dummies(df[["vault", "day"]].astype(str), drop_first=True).to_numpy(dtype=float)
    X = np.column_stack([df[H.TERMS].to_numpy(), np.ones(n), D])
    b, *_ = np.linalg.lstsq(X, df["y"].to_numpy(), rcond=None)
    assert np.allclose(f.table["coefficient"].to_numpy(), b[:4], atol=1e-9)
    e = df["y"].to_numpy() - X @ b
    A_ = np.linalg.pinv(X.T @ X)
    k = len(H.TERMS)
    meat = -n / (n - k) * (X * e[:, None]).T @ (X * e[:, None])
    for c in ("vault", "day"):
        g = df[c].nunique()
        S = pd.DataFrame(X * e[:, None]).groupby(df[c].to_numpy()).sum().to_numpy()
        meat += g / (g - 1) * (n - 1) / (n - k) * S.T @ S
    V = (A_ @ meat @ A_)[:4, :4]
    vals, vecs = np.linalg.eigh(V)
    V = (vecs * np.clip(vals, 0, None)) @ vecs.T
    assert np.allclose(f.table["se"].to_numpy(), np.sqrt(np.diag(V)), rtol=1e-6)
    assert f.df == 8 and f.clusters == {"day": 25, "vault": 9}
    s = f.stat({"r": 1.0})
    assert s["upper"] - s["value"] == pytest.approx(H._critical(8) * s["se"]) and H._critical(8) > 2.3
