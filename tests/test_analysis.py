"""Chunk 11's building blocks (ch1runs.analysis): the blinding's secret and fingerprint, the blinded panel (the
shocks moved, nothing else), the exclusions, the guard on unblinding, randomisation inference's shifts, and the
exploration views. On a small world of two pools over the pilot window, written by hand. Needs the analysis
packages (pandas, DuckDB)."""

import json
import os

import pytest

pd = pytest.importorskip("pandas")
duckdb = pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402

from ch1runs.analysis import (  # noqa: E402
    blinding,
    confirmatory,
    data,
    elsewhere,
    estimation,
    falsification,
    inference,
    panel,
    power,
    randomisation,
    replication,
    robustness,
    style,
    variants,
)

USDC, WETH = "0x" + "a0" * 20, "0x" + "c0" * 20
WBTC, LINK, STETH = "0x" + "b0" * 20, "0x" + "d0" * 20, "0x" + "e0" * 20
HOUR = pd.Timedelta(hours=1)
START, END = pd.Timestamp("2023-10-01", tz="UTC"), pd.Timestamp("2024-04-01", tz="UTC")
HOURS = int((END - START) / pd.Timedelta(hours=1))
DAYS = HOURS // 24                                 # 183
GOV = START + pd.Timedelta(hours=1000)            # a governance action on USDC: its supply cap changed
GOV2 = START + pd.Timedelta(hours=2000)           # another: its rate curve changed, no cap


def _write(store, table, df, month_col=True):
    if not month_col:
        store.write(pa.Table.from_pandas(df, preserve_index=False), store.root / table, name=table)
        return
    for (mk, mo), part in df.groupby([df["market"], df["hour_utc"].dt.strftime("%Y-%m")]):
        store.write(pa.Table.from_pandas(part.reset_index(drop=True), preserve_index=False),
                    store.partition(table, market=mk, month=mo), name=table.split("/")[1])


def _world(store, kept=True, listed=0, gap=(), w7_gap=(), low=False, noisy=False, few=(), replicas=False,
           paused=()):
    """Two lending pools of Aave Core over the pilot window (and the week before, for the lags): S1 equal to the
    hours since the window's start, the outflow to that over 1,000 (kept out: over 4,000), utilisation 0.5.
    `listed`: the hours of the window before Core WETH has any row (a pool listed late); `gap`: the hours in which
    its S1 has no market price (S1, the favourable move and S2 empty, the other shock columns not); `w7_gap`: the
    hours in which its S1 with the shares of seven days before is empty (S1 not). `low`: two more pools, Core WBTC
    and Core LINK, of the class low utilisation; `noisy`: each pool's utilisation (about 0.5, or 0.05 in the
    low-utilisation pools), S1 (the hours times the pool's own factor) and outflow (with noise of its own) move
    apart, so that equation (1) can be estimated, and so do the favourable move, the supply rate and the rate gap.
    In every pool utilisation is above 99% in one hour, and its hourly change is split between borrowing and supply
    in a share that moves. The groups pure (with its variants without the bots' wallets, without contracts and without the debt
    floor, equal to it) and levered; Sky's savings rates as in the pilot (no SSR yet), the DSR raised on day 100;
    `few`: the symbols of the pools with fewer than 100 suppliers of their own (none unless asked); the outflow from
    each 5-minute bar of the hour (the k-th
    adds (12 - k) / 12 thousandths), and, when noisy, the hour's adverse bar (none in every fifth hour). The
    outflows over 1, 6 and 72 hours are the 24-hour one times 1/24, 1/4 and 3. `replicas`: three lending pools of
    the replication markets, SparkLend's WETH and Compound v3's USDC and WETH; `paused`: the hours (counted from the
    window's start) in which Compound v3 USDC paused withdrawals."""
    spec = [(USDC, "USDC", "lending", START, "aave_core"),
            (WETH, "WETH", "lending", START + pd.Timedelta(days=31), "aave_core")]
    if low:
        spec += [(WBTC, "WBTC", "low utilisation", START, "aave_core"),
                 (LINK, "LINK", "low utilisation", START, "aave_core")]
    if replicas:
        spec += [(WETH, "WETH", "lending", START, "sparklend"), (USDC, "USDC", "lending", START, "comet_usdc"),
                 (WETH, "WETH", "lending", START, "comet_weth")]
    pools = pd.DataFrame({"market": [x[4] for x in spec], "reserve": [x[0] for x in spec],
                          "symbol": [x[1] for x in spec], "class": [x[2] for x in spec],
                          "enters_utc": [x[3] for x in spec], "fewer_than_100_suppliers": [x[1] in few for x in spec]})
    _write(store, "derived/D6_pools.parquet", pools, month_col=False)
    hours = pd.date_range(START - pd.Timedelta(days=8), END - pd.Timedelta(hours=1), freq="h", tz="UTC")
    rows = []
    for k, (reserve, symbol, cls, _, market) in enumerate(spec):
        f = pd.DataFrame({"market": market, "reserve": reserve, "hour_utc": hours, "symbol": symbol})
        f["n"] = (f["hour_utc"] - START) / pd.Timedelta(hours=1)
        f["k"], f["low"] = k, cls == "low utilisation"
        rows.append(f)
    base = pd.concat(rows, ignore_index=True)
    state = base[(base["hour_utc"] >= START) & ((base["reserve"] != WETH) | (base["market"] != "aave_core")
                                                  | (base["n"] >= listed))].copy()
    for c in panel.STATE:
        state[c] = 0.0
    state["ssr"], state["dsr"] = np.nan, np.where(state["n"] >= 100 * 24, 0.08, 0.05)
    state["price_usd"] = np.where(state["reserve"] == WETH, 3000.0, 1.0)
    state["pure_balance"], state["pure_no_bots_balance"], state["pure_direct_balance"] = 100.0, 99.0, 90.0
    state["utilisation"] = 0.5 + 0.495 * (state["n"] == 7)              # one hour above 99%
    if noisy:
        level, swing = np.where(state["low"], 0.05, 0.5), np.where(state["low"], 0.02, 0.1)
        state["utilisation"] = level + swing * np.sin(state["n"] / 37 + state["k"])
        state.loc[state["n"] == 7, "utilisation"] = 0.995
        state["supply_rate"] = 0.02 + 0.04 * state["utilisation"] ** 2
        state["rate_gap"] = 0.005 * np.cos(state["n"] / 53 + state["k"])
    state["rival_supply_rate"] = state["supply_rate"] + state["rate_gap"]
    du = (state.groupby("reserve")["utilisation"].shift(-1) - state["utilisation"]).fillna(0.0)
    part = 0.5 + 0.3 * np.sin(state["n"] / 11)                                 # borrowing's part of it
    state["du_borrow"], state["du_supply"] = part * du, (1 - part) * du      # they add up to the hour's change
    for c in ("frozen_any", "paused_any", "governance_action"):
        state[c] = False
    state.loc[(state["market"] == "comet_usdc") & state["n"].isin(list(paused)), "paused_any"] = True
    state.loc[(state["reserve"] == USDC) & (state["market"] == "aave_core") & state["hour_utc"].isin([GOV, GOV2]),
              "governance_action"] = True
    _write(store, "raw/R04_lending_config_logs", pd.DataFrame({"market": ["aave_core"], "hour_utc": [GOV],
                                                               "event": ["SupplyCapChanged"], "asset": [USDC]}))
    state["rate_regime"] = "vote"
    _write(store, "derived/D6_state", state.drop(columns=["n", "k", "low"]))
    out = []
    rng = np.random.default_rng(7)
    for group in ("pure", "levered", "pure_no_bots", "pure_direct", "pure_strict"):
        o = base.copy()
        o["group"] = group
        for c in panel.OUTCOMES:
            o[c] = 0.0
        o["balance"] = 100.0
        o["outflow_24h"] = o["n"] / 1000 + (0.5 if group == "levered" else 0.0)
        if noisy and group in ("pure", "levered"):
            o["outflow_24h"] += 0.01 * rng.standard_normal(len(o))
        elif noisy:
            o["outflow_24h"] = out[0]["outflow_24h"].to_numpy()             # as pure
        o["outflow_1h"], o["outflow_6h"], o["outflow_72h"] = (o["outflow_24h"] / 24, o["outflow_24h"] / 4,
                                                              3 * o["outflow_24h"])
        o["outflow_12h"], o["outflow_48h"] = o["outflow_24h"] / 2, 2 * o["outflow_24h"]
        o["outflow_24h_with_failed"] = o["outflow_24h_with_failed_strict"] = o["outflow_24h"]   # none, as in the pilot
        o["outflow_168h"] = o["n"] / 2000
        o["outflow_24h_kept_out"] = o["n"] / 4000
        o["outflow_24h_from_bar"] = [[v + (12 - k) / 12000 for k in range(12)] for v in o["outflow_24h"]]
        out.append(o)
    out = pd.concat(out).drop(columns=["n", "k", "low"])
    _write(store, "derived/D6_outcomes", out if kept else out.drop(columns=[
        "outflow_24h_kept_out", "outflow_12h", "outflow_48h", "outflow_24h_with_failed",
        "outflow_24h_with_failed_strict"]))
    shocks = state[["market", "reserve", "hour_utc"]].copy()
    for c in panel.SHOCKS:
        shocks[c] = 0.0
    shocks["s1"] = ((shocks["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(float)
    if noisy:
        shocks["s1"] *= 1 + 0.5 * state["k"].to_numpy()
        shocks["favourable"] = (state["n"].to_numpy() * 7 % 13) * (1 + 0.3 * state["k"].to_numpy())
        n = state["n"].to_numpy()
        shocks["adverse_bar"] = np.where(n % 5 == 0, -1.0, np.sqrt(np.abs(n)).astype(int) % 12)   # no period
    shocks["own_depeg"] = [0.001 if r == USDC else float("nan") for r in shocks["reserve"]]
    unpriced = (shocks["reserve"] == WETH) & shocks["s1"].isin([float(h) for h in gap])
    no_w7 = (shocks["reserve"] == WETH) & shocks["s1"].isin([float(h) for h in w7_gap])
    shocks.loc[unpriced, ["s1", "favourable", "s2"]] = np.nan
    shocks.loc[no_w7, "s1_w7"] = np.nan
    _write(store, "derived/D6_shocks", shocks)


def test_the_blinding_is_drawn_once_and_checked(settings):
    fp = blinding.draw(settings)
    path = blinding.secret_path(settings)
    assert len(fp) == 64 and path.is_file() and oct(os.stat(path).st_mode & 0o777) == "0o600"
    text = blinding.fingerprint_path(settings).read_text()
    assert text.startswith(f"sha256 {fp}\n") and "30 to 153" in text and "shift_days" not in fp
    before = path.read_text()
    assert blinding.draw(settings) == fp and path.read_text() == before          # drawn once only
    assert blinding.check(settings) and blinding.committed(settings) == fp
    days = blinding.shift_days(settings)
    assert blinding.MIN_DAYS <= days <= blinding.MAX_DAYS
    secret = json.loads(before)
    path.write_text(json.dumps(secret | {"shift_days": days + 1}))              # changed after the fact
    assert not blinding.check(settings)
    with pytest.raises(SystemExit, match="no longer matches"):
        blinding.shift_days(settings)


def test_a_new_number_needs_a_reason(settings):
    fp = blinding.draw(settings)
    path = blinding.secret_path(settings)
    path.rename(path.with_name("archived.json"))                          # the secret moved away, or another folder
    with pytest.raises(SystemExit, match="no secret"):
        blinding.draw(settings)
    new = blinding.draw(settings, redraw="the first was exposed")
    text = blinding.fingerprint_path(settings).read_text()
    assert new != fp and text.startswith(f"sha256 {new}\n") and blinding.check(settings)
    assert f"replaces sha256 {fp}: the first was exposed" in text


def test_the_panel_moves_the_shocks_and_nothing_else(settings, store):
    _world(store)
    blinding.draw(settings)
    days = blinding.shift_days(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    assert df.attrs["blinded"] and df.attrs["pools"] == ["Core USDC", "Core WETH"]
    usdc = df[df["pool"] == "Core USDC"].reset_index(drop=True)
    assert len(usdc) == HOURS
    n = ((usdc["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int)
    assert (usdc["s"] == (n - 24 * days) % HOURS).all()                       # moved forward, wrapping round
    assert (usdc["y"] == n / 1000).all()                                       # the outcomes stay put
    assert (usdc["y_prev24"] == (n - 25) / 1000).all()                         # t-24 to t-1, from the week before
    assert usdc["y_prev168"].iloc[0] == -169 / 2000
    assert (usdc["u10"] == 10 * usdc["utilisation"]).all() and (usdc["s_u"] == usdc["s"] * usdc["u10"]).all()
    assert usdc["stablecoin"].all() and not df.loc[df["pool"] == "Core WETH", "stablecoin"].any()
    assert usdc["pool_month"].iloc[0] == "Core USDC 2023-10"
    levered = panel.load_panel(settings, window="pilot", pools=["Core USDC"], group="levered")
    assert (levered["y"] == n / 1000 + 0.5).all()


def test_the_blinded_gaps_stay_where_the_data_have_them(settings, store, monkeypatch):
    """A pool listed late, a gap in its S1 and one in its S1 with last week's shares: in the blinded panel its hours
    without a shock are exactly the data's gaps, whatever the number, and hold no shock; every other S1 is there
    once, moved; S1's 24-hour sum and the volatility are those of the moved S1, the pool's hours wrapping round, so
    that no seam shows. (The gaps leave it shocks in 174.5 days, just enough: see the next test.)"""
    listed, gap = 5, range(2000, 2030)
    w7_gap = range(listed, listed + 168)                                 # the first week after listing
    _world(store, listed=listed, gap=gap, w7_gap=w7_gap)
    blinding.draw(settings)
    days = blinding.shift_days(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    weth = df[df["pool"] == "Core WETH"].reset_index(drop=True)
    n = ((weth["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int).to_numpy()
    assert n.min() == listed and len(weth) == HOURS - listed
    empty = np.isin(n, gap) | np.isin(n, w7_gap)
    assert (weth["s"].isna().to_numpy() == empty).all()                 # the gaps stay where the data have them
    assert weth.loc[empty, panel.SHOCKS].isna().all().all()             # and hold no shock
    assert (weth["s1_w7"].isna() == weth["s"].isna()).all()
    s = weth["s"].to_numpy()
    assert sorted(s[~empty]) == sorted(n[~empty].astype(float))          # every S1 once
    assert (s[~empty] != n[~empty]).mean() > 0.99                        # moved
    m = len(weth)                                                        # the pool's hours, consecutive here
    before = [s[[(i - k) % m for k in range(1, 25)]] for i in range(m)]
    prev = np.array([np.nansum(b) if np.isfinite(b).any() else np.nan for b in before])
    vol = np.sqrt(np.array([np.nansum(s[[(i - k) % m for k in range(24)]] ** 2) for i in range(m)]))
    assert np.isnan(prev[~empty]).any()                                  # the hours just after the gap see no S1
    assert np.allclose(weth["s_prev24"].to_numpy()[~empty], prev[~empty], equal_nan=True)
    assert np.allclose(weth["vol24"].to_numpy()[~empty], vol[~empty])
    usdc = df[df["pool"] == "Core USDC"]                                 # every hour has S1: the circular shift
    k = ((usdc["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int)
    assert (usdc["s"] == (k - 24 * days) % HOURS).all()
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    truth = panel.load_panel(settings, window="pilot", pools="lending", unblind=True)
    week = (truth["pool"] == "Core WETH") & np.isin((truth["hour_utc"] - START) // pd.Timedelta(hours=1), w7_gap)
    for c in ("s", "s2", "s_u", "s2_u"):                 # the data's empty cells, and the variant's gap: no number
        assert (df[c].isna() == (truth[c].isna() | week)).all(), c


def test_a_pool_too_short_for_the_blind_is_refused(settings, store, monkeypatch):
    """A pool with shocks in fewer than 174 days of the window (153 + 21): its shocks could wrap round to within
    three weeks of their own hours, so the blinded panel refuses it, whatever the number; unblinded, it loads."""
    blinding.draw(settings)
    _world(store, listed=HOURS - 174 * 24)                              # 174 days: enough
    assert panel.load_panel(settings, window="pilot", pools="lending")["s"].notna().all()
    _world(store, listed=HOURS - 174 * 24 + 1)                          # an hour fewer
    with pytest.raises(ValueError, match=r"the shocks of Core WETH far enough: .* fewer than 174 days"):
        panel.load_panel(settings, window="pilot", pools="lending")
    assert panel.load_panel(settings, window="pilot", pools=["Core USDC"])["s"].notna().all()
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    truth = panel.load_panel(settings, window="pilot", pools="lending", unblind=True)
    assert truth.loc[truth["pool"] == "Core WETH", "s"].notna().all()


def test_the_exclusions_and_flags(settings, store):
    """A6 as the design writes it leaves out the hour of a cap change and the 24 after; the wider rule, now the
    robustness check, leaves out the same around any configuration change, the rate curve's among them."""
    _world(store)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    usdc = df[df["pool"] == "Core USDC"].set_index("hour_utc")
    gone = usdc.index[usdc["excluded"]]
    assert gone.min() == GOV and gone.max() == GOV + pd.Timedelta(hours=24) and len(gone) == 25
    assert usdc["cap_change"].sum() == 1 and usdc.loc[GOV, "cap_change"]
    wide = usdc.index[usdc["excluded_wide"]]
    assert len(wide) == 50 and wide.min() == GOV and wide.max() == GOV2 + pd.Timedelta(hours=24)
    assert usdc["excluded"].le(usdc["excluded_wide"]).all()               # the design's rule is the narrower
    assert not df.loc[df["pool"] == "Core WETH", ["excluded", "excluded_wide"]].any().any()
    assert usdc["u_above_99"].sum() == 1
    weth = df[df["pool"] == "Core WETH"]
    assert weth["before_entry"].sum() == 31 * 24 and not usdc["before_entry"].any()


def test_the_robustness_outcome_can_be_y(settings, store):
    _world(store)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools=["Core USDC"], outcome="outflow_24h_kept_out")
    n = ((df["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int)
    assert (df["y"] == n / 4000).all() and df.attrs["outcome"] == "outflow_24h_kept_out"
    assert (df["y_prev24"] == (n - 25) / 1000).all()                    # the lags stay the outflow's
    with pytest.raises(ValueError, match="no outcome"):
        panel.load_panel(settings, window="pilot", outcome="outflow_24h_everything")


def test_the_robustness_outcome_needs_the_rebuilt_outcomes(settings, store):
    _world(store, kept=False)
    blinding.draw(settings)
    assert panel.load_panel(settings, window="pilot", pools=["Core USDC"])["y"].notna().all()
    with pytest.raises(ValueError, match="rebuild it"):
        panel.load_panel(settings, window="pilot", outcome="outflow_24h_kept_out")
    with pytest.raises(ValueError, match="rebuild it"):                    # a horizon of 0.24.0's
        panel.load_panel(settings, window="pilot", horizon=12)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    row = robustness.fit_row("outcome", "A5", df, y="outflow_24h_with_failed")
    assert np.isnan(row["beta"]) and row["left out"].startswith("not estimable: D6_outcomes has no column")
    h = replication.horizons(settings, "pilot")
    assert h.loc[12, "note"].startswith("not estimable") and "no column" not in h.loc[24, "note"]


def test_unblinding_needs_gate_g2(settings, store):
    _world(store)
    blinding.draw(settings)
    with pytest.raises(PermissionError, match="code-g2"):
        panel.load_panel(settings, window="pilot", unblind=True)
    with pytest.raises(ValueError, match="no group"):
        panel.load_panel(settings, window="pilot", group="everyone")


def test_the_circular_shift():
    hours = pd.Series(pd.to_datetime(["2023-10-01 00:00", "2024-03-31 23:00"], utc=True))
    moved = panel.shift_circular(hours, START, END, 30)
    assert list(moved) == [START + pd.Timedelta(days=30), START + pd.Timedelta(days=30, hours=-1)]


def _offset(frame):
    """How many days S1 sits from its true alignment in the world (where S1 is the hours since the window's
    start), read from Core USDC's first hour."""
    row = frame[frame["pool"] == "Core USDC"].iloc[0]
    n = int((row["hour_utc"] - START) / pd.Timedelta(hours=1))
    return ((n - int(row["s"])) % HOURS) / 24


def test_a_shift_moves_s1_and_nothing_else(settings, store):
    _world(store)
    blinding.draw(settings)
    days = blinding.shift_days(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    df["s1_prev24"] = 2 * df["s1"]                                       # S1's 24-hour sum moves with it
    df["s2"] = 10 * df["y"]                                              # S2 stays put
    panel.shock_terms(df)
    moved = randomisation.shift_s1(df, 40)
    usdc = moved[moved["pool"] == "Core USDC"].reset_index(drop=True)
    n = ((usdc["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int)
    assert (usdc["s"] == (n - 24 * (days + 40)) % HOURS).all() and _offset(moved) == (days + 40) % DAYS
    assert (usdc["s_prev24"] == 2 * usdc["s"]).all() and (usdc["s_u"] == usdc["s"] * usdc["u10"]).all()
    assert (usdc["s_prev24_u"] == usdc["s_prev24"] * usdc["u10"]).all()
    for c in ("y", "u10", "s2", "s2_u", "own_depeg", "y_prev24", "y_prev168", "log_balance", "excluded"):
        pd.testing.assert_series_equal(moved[c], df[c])
    assert moved.attrs == df.attrs
    pd.testing.assert_frame_equal(randomisation.shift_s1(moved, -40), df)     # back again
    pd.testing.assert_frame_equal(randomisation.shift_s1(df, DAYS), df)       # all the way round


def test_the_reference_set_leaves_out_the_true_alignment(settings, store, monkeypatch):
    _world(store)
    blinding.draw(settings)
    days = blinding.shift_days(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    assert _offset(df) == days
    far = list(range(30, DAYS - 29))                                     # 30 to 153 days from the truth
    null = randomisation.null_statistics(settings, df, _offset)
    assert list(null.columns) == ["statistic"] and len(null) == DAYS - 60
    assert list(null["statistic"]) == sorted(set(far) - {days})         # the blinded alignment is the observed one
    with pytest.raises(ValueError, match="exactly 30"):
        randomisation.null_statistics(settings, df, _offset, buffer_days=10)
    short = df.copy()
    short.attrs = df.attrs | {"end": START + pd.Timedelta(days=150)}
    with pytest.raises(ValueError, match="too short"):
        randomisation.null_statistics(settings, short, _offset)
    df.attrs["blinded"] = False                                          # saying so is not enough
    with pytest.raises(PermissionError, match="code-g2"):
        randomisation.null_statistics(settings, df, _offset)
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    unblinded = panel.load_panel(settings, window="pilot", pools="lending", unblind=True)
    assert _offset(unblinded) == 0
    null = randomisation.null_statistics(settings, unblinded, _offset)
    assert list(null["statistic"]) == far and len(null) == DAYS - 59
    every = randomisation.null_statistics(settings, unblinded, _offset, buffer_days=0)
    assert list(every["statistic"]) == list(range(1, DAYS))
    named = randomisation.null_statistics(settings, unblinded, lambda f: {"o": _offset(f), "minus": -_offset(f)})
    assert list(named.columns) == ["o", "minus"] and list(named["o"]) == far     # sorted by the first


def test_the_blinded_reference_set_needs_s1_in_almost_every_hour(settings, store):
    """While blinded, a pool lacking S1 in more than 9 days of the window is refused: the blinding counts its days
    in the hours with S1, so some of that pool's S1 sits nearer its own hours than the shift says, and some shift
    could bring it back to them. A pool with no S1 at all has nothing to move."""
    _world(store)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    weth = df["pool"] == "Core WETH"
    hour = (df["hour_utc"] - START) // pd.Timedelta(hours=1)
    for lacking, ok in ((9 * 24, True), (9 * 24 + 1, False), (HOURS, True)):
        holed = df.copy()
        holed.loc[weth & (hour < lacking), "s1"] = np.nan
        if ok:
            assert len(randomisation.null_statistics(settings, holed, _offset)) == DAYS - 60
        else:
            with pytest.raises(ValueError, match=r"all but 9 days of the window.*: Core WETH"):
                randomisation.null_statistics(settings, holed, _offset)


def test_the_p_value_and_critical_value():
    null = [-3.0, -1.0, 0.5, 2.5]
    assert randomisation.p_value(2.0, null) == 3 / 5 and randomisation.p_value(-3.0, null) == 2 / 5
    assert randomisation.p_value(9.0, null) == 1 / 5
    assert randomisation.critical_value(null) == float("inf")               # four shifts cannot reject at 5%
    big = np.random.default_rng(1).standard_normal(123)
    c = randomisation.critical_value(big)
    assert c == np.sort(np.abs(big))[::-1][5]                               # p < 0.05: at most 5 as far out
    for t in np.linspace(0, 4, 401):
        assert (randomisation.p_value(t, big) < 0.05) == (t > c)
    with pytest.raises(ValueError, match="missing"):
        randomisation.p_value(1.0, [0.5, float("nan")])


def test_the_panel_without_shocks_reads_none(settings, store):
    _world(store)                                                        # no secret drawn: none is needed
    df = panel.load_panel(settings, window="pilot", pools=["Core USDC"], shocks=False)
    assert not set(panel.SHOCKS) & set(df.columns) and "s" not in df.columns
    assert (df["u10"] == 10 * df["utilisation"]).all() and df["y"].notna().all()
    assert df.attrs["shocks"] is False and df.attrs["blinded"] is None


def _random_panel(rng, pools=("Core USDC", "Core WETH", "Core USDT", "Prime WETH"), hours=240, drop=0.1):
    """Pools over `hours` hours with some pool-hours missing, and "months" of 60 hours."""
    rows = [(p, h) for p in pools for h in range(hours) if rng.random() > drop]
    f = pd.DataFrame(rows, columns=["pool", "h"])
    f["hour_utc"] = pd.Timestamp("2024-01-01", tz="UTC") + pd.to_timedelta(f["h"], unit="h")
    f["pool_month"] = f["pool"] + " " + (f["h"] // 60).astype(str)
    return f


def _dummies(f):
    return np.column_stack([pd.get_dummies(f["hour_utc"].astype(str)).to_numpy(float),
                            pd.get_dummies(f["pool_month"]).to_numpy(float)])


def test_the_projection_takes_the_fixed_effects_out_exactly():
    rng = np.random.default_rng(0)
    f = _random_panel(rng)
    v = rng.standard_normal((len(f), 3))
    out = estimation.Projection(f)(v)
    D = _dummies(f)
    lsdv = v - D @ np.linalg.lstsq(D, v, rcond=None)[0]                 # what dummy variables leave
    assert np.abs(out - lsdv).max() < 1e-10
    assert np.abs(estimation.Projection(f)(v[:, 1]) - out[:, 1]).max() < 1e-12


def test_the_estimator_against_dummies_and_driscoll_kraay_by_hand():
    rng = np.random.default_rng(1)
    f = _random_panel(rng)
    f["x1"], f["x2"] = rng.standard_normal((2, len(f)))
    f["y"] = 0.5 * f["x1"] - 0.2 * f["x2"] + rng.standard_normal(len(f))
    res = estimation.fit(f, ["x1", "x2"], bandwidth=5)
    D = _dummies(f)
    Z = np.column_stack([f[["x1", "x2"]].to_numpy(), D])
    full = np.linalg.lstsq(Z, f["y"].to_numpy(), rcond=None)[0]
    assert np.allclose(res.table["coefficient"], full[:2], atol=1e-10)
    e = f["y"].to_numpy() - Z @ full
    X = f[["x1", "x2"]].to_numpy() - D @ np.linalg.lstsq(D, f[["x1", "x2"]].to_numpy(), rcond=None)[0]
    h = np.zeros((f["h"].max() + 1, 2))
    for i, t in enumerate(f["h"]):
        h[t] += X[i] * e[i]
    S = sum((1 - abs(lag) / 5) * sum(np.outer(h[t], h[t - lag]) for t in range(len(h)) if 0 <= t - lag < len(h))
            for lag in range(-4, 5))
    A = np.linalg.inv(X.T @ X)
    assert np.allclose(res.table["se"], np.sqrt(np.diag(A @ S @ A)), rtol=1e-8)
    assert np.allclose(res.residuals, e, atol=1e-10)


def test_the_hours_above_99_percent_are_left_out(settings, store):
    """A5: in a full pool nobody can withdraw, so the hours above 99% utilisation leave the sample (decided on 27
    October 2026); the robustness check keeps them."""
    _world(store)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    n = (df["hour_utc"] - START) // pd.Timedelta(hours=1)
    est, kept = estimation.sample(df), estimation.sample(df, keep_full=True)
    full = (est["hour_utc"] - START) // pd.Timedelta(hours=1) == 7
    assert not full.any() and est.attrs["full_hours_left_out"] == 2 and len(kept) == len(est) + 2
    assert ((kept["hour_utc"] - START) // pd.Timedelta(hours=1) == 7).sum() == 2
    assert df.loc[n == 7, "u_above_99"].all() and kept.attrs["full_hours_left_out"] == 0


def test_a_regressor_with_no_variation_left_is_left_out_and_named():
    """A term with nothing left once the fixed effects are out (constant within each pool-month, all zero, or a
    copy of another) is left out and named; the rest is the regression without it, and its covariance is kept."""
    rng = np.random.default_rng(3)
    f = _random_panel(rng)
    f["x1"], f["x2"] = rng.standard_normal((2, len(f)))
    f["month_level"] = f["pool_month"].factorize()[0].astype(float)     # absorbed by the pool-month effects
    f["zero"], f["twice"] = 0.0, 2 * f["x1"]
    f["y"] = 0.5 * f["x1"] - 0.2 * f["x2"] + rng.standard_normal(len(f))
    res = estimation.fit(f, ["x1", "month_level", "zero", "x2", "twice"], bandwidth=5)
    plain = estimation.fit(f, ["x1", "x2"], bandwidth=5)
    assert res.dropped == ("month_level", "zero", "twice") and list(res.cov.index) == ["x1", "x2"]
    assert res.table.loc[["month_level", "zero", "twice"]].isna().all().all()
    assert np.allclose(res.table.loc[["x1", "x2"]], plain.table, rtol=1e-10) and res.dof == plain.dof
    assert np.allclose(np.sqrt(np.diag(res.cov)), plain.table["se"], rtol=1e-12) and res.hours == f["h"].max() + 1
    value, se = res.combination({"x1": 1.0, "x2": 3.0})
    V = res.cov.to_numpy()
    assert np.isclose(value, plain.table.loc["x1", "coefficient"] + 3 * plain.table.loc["x2", "coefficient"])
    assert np.isclose(se, np.sqrt(V[0, 0] + 9 * V[1, 1] + 6 * V[0, 1]))
    with pytest.raises(ValueError, match="no coefficient for zero"):
        res.combination({"zero": 1.0})
    one = f[f["pool"] == f["pool"].iloc[0]]                             # one pool: the hour effects take all of it
    with pytest.raises(ValueError, match="no regressor has variation left"):
        estimation.fit(one, ["x1", "x2"], bandwidth=5)


def test_the_fixed_b_critical_values():
    """The module's simulation is notebook 03's: the pilot's 1.995 at 48 of 4,223 hours, and with almost no
    smoothing the normal's 1.96; one draw serves both levels."""
    both = estimation.fixed_b_critical_values(48 / 4223, (0.95, 0.90))
    assert round(both[0.95], 3) == 1.995 and both[0.90] < both[0.95]
    few = estimation.fixed_b_critical_values(48 / 4223, (0.95, 0.90), reps=10_000)
    assert estimation.fixed_b_critical_value(48 / 4223, 0.90, reps=10_000) == few[0.90]
    assert abs(estimation.fixed_b_critical_value(1 / 1000, reps=20_000) - 1.96) < 0.04


def test_the_placebo_takes_the_outcome_from_before_the_shock(settings, store):
    """The pre-shock placebo's outcome is the outflow over hours t-24 to t-1 (y 25 hours earlier, the panel's
    y_prev24), and its outcome-based controls are those of 25 hours earlier; the shock terms stay at t."""
    _world(store, noisy=True)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    d = confirmatory.placebo_frame(df)
    usdc = d[d["pool"] == "Core USDC"].set_index("hour_utc")
    t, before = START + pd.Timedelta(hours=500), START + pd.Timedelta(hours=475)
    assert usdc.loc[t, "y_pre"] == usdc.loc[before, "y"] == usdc.loc[t, "y_prev24"]
    assert usdc.loc[t, "y_prev24_before"] == usdc.loc[before, "y_prev24"]
    assert usdc.loc[t, "y_prev168_before"] == usdc.loc[before, "y_prev168"]
    assert usdc.loc[t, "log_balance_before"] == usdc.loc[before, "log_balance"]
    assert usdc.loc[t, "s_u"] == df.set_index(["pool", "hour_utc"]).loc[("Core USDC", t), "s_u"]
    assert usdc["y_pre"].iloc[:25].isna().all() and len(d) == len(df)
    # beside it, with utilisation 25 hours earlier too: u10 and its products, the shocks at t
    lag = confirmatory.placebo_frame(df, utilisation="t-25")
    u, orig = lag[lag["pool"] == "Core USDC"].set_index("hour_utc"), df[df["pool"] == "Core USDC"].set_index("hour_utc")
    assert u.loc[t, "u10"] == orig.loc[before, "u10"] != orig.loc[t, "u10"] and u.loc[t, "s"] == orig.loc[t, "s"]
    for prod, shock in (("s_u", "s"), ("s2_u", "s2"), ("s_prev24_u", "s_prev24")):
        assert np.isclose(u.loc[t, prod], orig.loc[t, shock] * orig.loc[before, "u10"])
    assert u.loc[t, "y_pre"] == usdc.loc[t, "y_pre"] and u["u10"].iloc[:25].isna().all()
    assert confirmatory.placebo(df, utilisation="t-25")[0].name == "placebo, utilisation at t-25"
    with pytest.raises(ValueError, match="'t' or 't-25'"):
        confirmatory.placebo_frame(df, utilisation="t-1")


def test_the_equivalence_test():
    """H1-P: equivalent to zero when the response's 90% interval lies inside the bound; significantly positive when
    its 95% interval lies above zero."""
    eq = confirmatory.Equivalence
    assert eq(0.0, 0.001, 0.00174, 1.65, 1.97, 0.5).equivalent                    # 0 +/- 0.00165
    assert not eq(0.0, 0.0011, 0.00174, 1.65, 1.97, 0.5).equivalent               # 0 +/- 0.00182
    assert not eq(0.001, 0.0005, 0.00174, 1.65, 1.97, 0.5).equivalent             # up to 0.00183
    assert eq(-0.0005, 0.0005, 0.00174, 1.65, 1.97, 0.5).equivalent
    assert eq(0.003, 0.001, 0.00174, 1.65, 1.97, 0.5).positive                    # 0.003 - 0.00197 > 0
    assert not eq(0.0019, 0.001, 0.00174, 1.65, 1.97, 0.5).positive


def test_the_decision_rule_in_every_case():
    """Every outcome of the design's table, the three cases it leaves open as decided on 27 October 2026, and H1-P's
    part since 29 October 2026: its override is read, its equivalence reported with its band."""
    sesoi = 0.00174
    est = confirmatory.Estimate
    pre_ok, pre_bad = est("placebo", 0.0001, 0.001, 2.0), est("placebo", 0.005, 0.001, 2.0)
    eq_ok = confirmatory.Equivalence(0.0, 0.0005, sesoi, 1.65, 1.97, 0.5)
    eq_wide = confirmatory.Equivalence(0.0, 0.002, sesoi, 1.65, 1.97, 0.5)
    eq_pos = confirmatory.Equivalence(0.004, 0.001, sesoi, 1.65, 1.97, 0.5)

    def outcome(beta, ri_p=0.01, eq=eq_ok, pre=pre_ok):
        return confirmatory.decide(beta, ri_p, eq, pre, sesoi)

    big, small = est("beta", 0.004, 0.001, 2.0), est("beta", 0.001, 0.0002, 2.0)       # 0.002-0.006; 0.0006-0.0014
    near_zero, negative = est("beta", 0.0002, 0.0005, 2.0), est("beta", -0.003, 0.001, 2.0)
    wide = est("beta", 0.001, 0.001, 2.0)                                              # -0.001 to 0.003
    assert outcome(big).outcome == "Support" and outcome(big).why == "every condition met"
    assert outcome(big, ri_p=0.2).outcome == "Inconclusive"                            # case 1
    assert "randomisation" in outcome(big, ri_p=0.2).why
    assert outcome(big, eq=eq_wide).outcome == "Support"                               # equivalence: reported
    assert not outcome(big, eq=eq_wide).conditions.loc[
        "H1-P: the response's 90% interval lies inside the bound (every low-utilisation pool)", "holds"]
    assert outcome(small).outcome == "Support, below the smallest effect of interest"   # case 3
    assert outcome(small, ri_p=0.2).outcome == "Precise null"
    assert outcome(near_zero).outcome == "Precise null" and outcome(negative).outcome == "Precise null"
    assert outcome(wide).outcome == "Inconclusive" and "both zero" in outcome(wide).why
    for beta in (big, small, wide):                                                    # the override, first
        assert outcome(beta, eq=eq_pos).outcome == "Not supported (override)"
        assert outcome(beta, pre=pre_bad).outcome == "Not supported (override)"
    d = outcome(big)
    assert d.reading == confirmatory.READINGS["Support"] and len(d.conditions) == 6
    assert d.conditions["holds"].iloc[:4].all() and not d.conditions["holds"].iloc[4]  # not below the SESOI
    assert list(d.conditions["read"]) == [True] * 5 + [False] and d.conditions["holds"].iloc[5]
    assert np.isclose(eq_ok.band, 1.65 * 0.0005) and np.isclose(eq_pos.band, 0.004 + 1.65 * 0.001)
    both = confirmatory.decide(big, 0.01, eq_ok, pre_ok, sesoi, eq_wide)
    assert len(both.conditions) == 7 and not both.conditions["holds"].iloc[6] and both.outcome == "Support"


def test_the_registered_test_runs_on_the_pilot_and_waits_for_g2(settings, store, monkeypatch):
    """The whole test on a world with two lending and two low-utilisation pools: it runs blinded on the pilot, and
    the confirmatory window waits for the tag of G2."""
    _world(store, low=True, noisy=True)
    blinding.draw(settings)
    r = confirmatory.run(settings, "pilot")
    assert r.decision.outcome in confirmatory.READINGS and len(r.null) == DAYS - 60
    assert r.samples["hours above 99% left out"] == 2 and r.samples["low utilisation"] > 8000
    assert {"s2", "s2_u", "log_balance"} <= set(r.fit.dropped) and "s_u" not in r.fit.dropped
    assert np.isclose(r.sesoi, 0.10 * estimation.sample(panel.load_panel(settings, window="pilot",
                                                                           pools="lending"))["y"].mean())
    assert r.h1p.bound == r.sesoi and 0.3 < r.h1p.u_bar < 0.7                     # utilisation near 5%
    assert np.isclose(r.beta.value, confirmatory.beta_t(panel.load_panel(settings, window="pilot",
                                                                           pools="lending")) * r.beta.se)
    assert confirmatory.summary(r).index[0] == "smallest effect of interest"
    assert r.placebo_lagged.name == "placebo, utilisation at t-25" and "placebo, utilisation at t-25: t" in (
        confirmatory.summary(r).index)
    assert r.h1p_few is not None and np.isclose(r.h1p_few.value, r.h1p.value)     # no thin pool: the same
    assert r.samples["pools left out for few suppliers"] == [] and "H1-P: narrowest band" in confirmatory.summary(r).index
    with pytest.raises(PermissionError, match="waits for gate G2"):
        confirmatory.run(settings, "confirmatory")
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    confirmatory.check_window(settings, "confirmatory")                            # after G2: allowed


def _returns_of(n):
    """The market returns of the world of collateral (`_collateral`) in hours n of the window: Core USDC's own asset
    has none in hour 50, and LINK none in hours 300 to 305."""
    r = {USDC: 0.0001 * np.sin(n / 3), WETH: 0.001 * np.sin(n / 5), STETH: 0.001 * np.sin(n / 5) + 0.0002,
         WBTC: 0.002 * np.sin(n / 7), LINK: 0.003 * np.cos(n / 11)}
    r[USDC] = np.where(n == 50, np.nan, r[USDC])
    r[LINK] = np.where((n >= 300) & (n < 306), np.nan, r[LINK])
    return r


def _placebo_of(n, reserve=USDC):
    """The placebo of collateral elsewhere, by hand. Core USDC's: until day 120 its basket is WBTC (backing 0.5% of
    its debt, and 50 of the market's other pools') and LINK (0.3% of it, and 4 elsewhere), weighted 50 and 4; then
    WBTC backs 2% of it and LINK is left alone. Core WETH's: LINK alone (0.4% of its debt, and 3 elsewhere). Where
    LINK has no return it is more than 5% of the basket, and where the pool's own asset has none there is nothing
    to measure against: 0."""
    r = _returns_of(n)
    if reserve == WETH:
        x = r[LINK] - r[WETH]
    else:
        early = 50 / 54 * (r[WBTC] - r[USDC]) + 4 / 54 * (r[LINK] - r[USDC])
        x = np.where(n < 120 * 24, early, r[LINK] - r[USDC])
    return np.nan_to_num(100 * np.maximum(0.0, -x), nan=0.0)


def _collateral(store):
    """D4 and D5 for the placebo of collateral elsewhere: Core USDC's debt (1,000) backed by WETH (900), stETH (50),
    WBTC (5; 20 from day 120), LINK (3) and nothing (42); Core WETH's by USDC (600), stETH (300), WBTC (50), LINK
    (4) and nothing (46)."""
    days = pd.date_range(START, END, freq="D", inclusive="left")
    rows = []
    for i, d in enumerate(days):
        wbtc = 20.0 if i >= 120 else 5.0
        for reserve, coll, usd in ((USDC, WETH, 900.0), (USDC, STETH, 50.0), (USDC, WBTC, wbtc), (USDC, LINK, 3.0),
                                   (USDC, "", 42.0), (WETH, USDC, 600.0), (WETH, STETH, 300.0), (WETH, WBTC, 50.0),
                                   (WETH, LINK, 4.0), (WETH, "", 46.0)):
            rows.append(("aave_core", reserve, coll, d.date(), d, usd, usd / 1000))
    d4 = pd.DataFrame(rows, columns=["market", "reserve", "collateral", "day", "snapshot_utc", "backed_usd", "share"])
    for mo, part in d4.groupby(pd.to_datetime(d4["day"]).dt.strftime("%Y-%m")):
        store.write(pa.Table.from_pandas(part.reset_index(drop=True), preserve_index=False),
                    store.partition("derived/D4_exposure_daily", market="aave_core", month=mo),
                    name="D4_exposure_daily")
    n = np.arange(HOURS)
    d5 = pd.concat([pd.DataFrame({"asset": a, "hour_utc": START + n * HOUR, "log_return": v,
                                  "path": "binance:ETHUSDT" if a == WETH else None})
                    for a, v in _returns_of(n).items()], ignore_index=True)
    d5["oracle_return"], d5["own_depeg"] = np.nan, np.nan
    for mo, part in d5.groupby(d5["hour_utc"].dt.strftime("%Y-%m")):
        store.write(pa.Table.from_pandas(part.reset_index(drop=True), preserve_index=False),
                    store.partition("derived/D5_asset_hour_returns", month=mo), name="D5_asset_hour_returns")


def _destinations_world(store, extra=48):
    """D6_destinations for Core USDC, to 48 hours past the window's end: in hour n the pure suppliers' withdrawals
    send n mod 5 tokens to another lending venue, 1 to an exchange and 2 stay held, except every seventh hour, which
    has none; the levered wallets' send 100 to lending."""
    n = np.arange(-8 * 24, HOURS + extra)
    n = n[n % 7 != 0]
    rows = []
    for group in ("pure", "levered"):
        f = pd.DataFrame({"market": "aave_core", "reserve": USDC, "hour_utc": START + n * HOUR, "group": group})
        for c in panel.DESTINATIONS:
            f[c] = 0.0
        if group == "pure":
            f["lending"], f["exchange"], f["held"] = (n % 5).astype(float), 1.0, 2.0
        else:
            f["lending"] = 100.0
        f["withdrawn"] = f[list(panel.DESTINATIONS)].sum(axis=1)
        f["windows_cut_short"], f["withdrawals"] = 0.0, 1
        rows.append(f)
    _write(store, "derived/D6_destinations", pd.concat(rows, ignore_index=True))


def test_the_placebo_of_collateral_elsewhere(settings, store):
    """The basket (collateral of the market backing less than 1% of the pool's debt, the pool's own asset left out,
    weighted by what it backs in the market's other pools) and the placebo, against the hand-made values."""
    _world(store)
    _collateral(store)
    keys = pd.DataFrame({"market": "aave_core", "reserve": [USDC, WETH]})
    b = elsewhere.baskets(settings, START, END, keys)
    day, usdc_rows = pd.to_datetime(b["day"]), b["reserve"] == USDC
    first = b[(day == pd.Timestamp(START.date())) & usdc_rows].set_index("asset")
    assert set(b["reserve"]) == {USDC, WETH} and set(first.index) == {WBTC, LINK}
    assert np.isclose(first.loc[WBTC, "weight"], 50 / 54) and np.isclose(first.loc[LINK, "weight"], 4 / 54)
    assert np.isclose(first["basket_share"], 54 / 354).all()          # of what the other pools are backed by
    late = b[(day == pd.Timestamp((START + pd.Timedelta(days=150)).date())) & usdc_rows]
    assert late["asset"].tolist() == [LINK] and np.isclose(late["weight"], 1.0).all()
    weth = b[(day == pd.Timestamp(START.date())) & ~usdc_rows]        # LINK backs 3 of the other pools' debt
    assert weth["asset"].tolist() == [LINK] and np.isclose(weth["basket_share"], 3 / 58).all()
    x = elsewhere.collateral_elsewhere(settings, START, END, keys)
    n = np.arange(HOURS)
    usdc = x[x["reserve"] == USDC].reset_index(drop=True)
    assert len(usdc) == HOURS and np.allclose(usdc["s1_elsewhere"], _placebo_of(n))
    assert usdc.loc[[50, 300], "s1_elsewhere"].eq(0).all() and (usdc["s1_elsewhere"] > 0).mean() > 0.3
    w = x[x["reserve"] == WETH].reset_index(drop=True)
    assert np.allclose(w["s1_elsewhere"], _placebo_of(n, WETH)) and w.loc[300, "s1_elsewhere"] == 0
    assert x["s1_elsewhere"].notna().all()


def test_the_placebo_of_collateral_elsewhere_moves_with_s1(settings, store, monkeypatch):
    """Joined to the shocks before the blinding, the placebo moves with S1, hour by hour; blinded, its only gaps are
    S1's, where the data have them; unblinded, it is the placebo."""
    _world(store, gap=range(2000, 2030))
    _collateral(store)
    blinding.draw(settings)
    days = blinding.shift_days(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending", elsewhere=True)
    assert df.attrs["elsewhere"] and not df.attrs["destinations"]
    usdc = df[df["pool"] == "Core USDC"].reset_index(drop=True)
    source = (np.arange(HOURS) - 24 * days) % HOURS                     # the hour whose shocks each hour holds
    assert (usdc["s"] == source).all() and np.allclose(usdc["s1_elsewhere"], _placebo_of(source))
    assert (df["s1_elsewhere"].isna() == df["s"].isna()).all() and df["s"].isna().sum() == 30
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    truth = panel.load_panel(settings, window="pilot", pools="lending", elsewhere=True, unblind=True)
    t = truth[truth["pool"] == "Core USDC"]
    assert np.allclose(t["s1_elsewhere"], _placebo_of(np.arange(HOURS))) and truth["s1_elsewhere"].notna().all()


def test_the_destinations_of_the_next_24_hours(settings, store):
    """Each destination is the group's withdrawals there in hours t+1 to t+24, read past the window's end, as a
    share of its balance at t; a pool without any has none; the group is the one asked for."""
    _world(store)
    _destinations_world(store)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending", destinations=True)
    assert df.attrs["destinations"]
    usdc = df[df["pool"] == "Core USDC"].reset_index(drop=True)
    ahead = np.arange(HOURS)[:, None] + np.arange(1, 25)[None, :]       # hours t+1 .. t+24
    some = ahead % 7 != 0
    assert np.allclose(usdc["dest_lending"], (some * (ahead % 5)).sum(axis=1) / 100)
    assert np.allclose(usdc["dest_exchange"], some.sum(axis=1) / 100)
    assert np.allclose(usdc["dest_held"], 2 * some.sum(axis=1) / 100)
    assert (usdc[["dest_swap", "dest_same_pool", "dest_unidentified", "dest_unobserved"]] == 0).all().all()
    assert (df.loc[df["pool"] == "Core WETH", [f"dest_{c}" for c in panel.DESTINATIONS]] == 0).all().all()
    levered = panel.load_panel(settings, window="pilot", pools=["Core USDC"], group="levered", destinations=True)
    assert np.allclose(levered["dest_lending"], some.sum(axis=1)) and (levered["dest_exchange"] == 0).all()
    with pytest.raises(ValueError, match="destinations=True"):
        falsification.destinations(panel.load_panel(settings, window="pilot", pools="lending"))


def test_utilisation_30_days_earlier_and_the_rate_gaps(settings, store):
    """U30 is the pool's utilisation 720 hours before (none in the state's first 30 days); the rate gaps are in
    percentage points, the gap to Sky's savings rate only in stablecoin pools; so are the outside rates of the
    check, which leave the pool's own rate out."""
    _world(store, noisy=True)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    u = df.merge(falsification.utilisation_before(settings, df), on=falsification.KEYS, how="left")
    usdc = u[u["pool"] == "Core USDC"].set_index("hour_utc")
    t = START + pd.Timedelta(days=40, hours=5)
    assert usdc.loc[t, "utilisation_before"] == usdc.loc[t - pd.Timedelta(days=30), "utilisation"]
    assert usdc["utilisation_before"].isna().sum() == 30 * 24 and usdc.loc[START + pd.Timedelta(days=30):,
                                                                           "utilisation_before"].notna().all()
    g = falsification.rate_gaps(settings, df)
    usdc, weth = g[g["pool"] == "Core USDC"], g[g["pool"] == "Core WETH"]
    dsr = np.where(usdc["hour_utc"] >= START + pd.Timedelta(days=100), 0.08, 0.05)
    assert np.allclose(usdc["sky_gap"], 100 * (dsr - usdc["supply_rate"])) and (weth["sky_gap"] == 0).all()
    assert np.allclose(g["gap"], 100 * g["rate_gap"]) and np.allclose(g["sky_gap_s"], g["sky_gap"] * g["s"])
    share = falsification.explained_by_utilisation(g.assign(curve=g["u10"] ** 2 - 3 * g["u10"]), "curve")
    assert np.allclose(share, 1.0)                                       # a function of utilisation alone
    before = g[g["hour_utc"] < START + pd.Timedelta(days=90)]            # before the DSR's step
    share = falsification.explained_by_utilisation(before, "sky_gap")
    assert np.isclose(share["Core USDC"], 1.0) and np.isnan(share["Core WETH"])  # the supply rate: 0.02 + 0.04 U^2
    assert falsification.explained_by_utilisation(g, "sky_gap")["Core USDC"] < 0.5   # the step is not utilisation's
    o = falsification.outside_rates(settings, df)
    usdc, weth = o[o["pool"] == "Core USDC"], o[o["pool"] == "Core WETH"]
    dsr = np.where(usdc["hour_utc"] >= START + pd.Timedelta(days=100), 0.08, 0.05)
    assert np.allclose(o["rival"], 100 * (o["supply_rate"] + o["rate_gap"]))     # the rivals' best rate
    assert np.allclose(usdc["sky"], 100 * dsr) and (weth["sky"] == 0).all()
    assert np.allclose(o["rival_s"], o["rival"] * o["s"]) and np.allclose(o["sky_s"], o["sky"] * o["s"])


def test_the_falsification_tests_run_on_the_pilot_and_wait_for_g2(settings, store, monkeypatch):
    """Every test on the noisy world: each statistic estimated, the betas of the destinations adding up, beta for
    each group; the confirmatory window waits for the tag of G2."""
    _world(store, noisy=True)
    _collateral(store)
    _destinations_world(store)
    blinding.draw(settings)
    r = falsification.run(settings, "pilot")
    s = r["summary"]
    assert list(s.index) == ["good news", "utilisation 30 days earlier", "collateral elsewhere, non-stablecoin pools",
                             "collateral elsewhere, all pools", "yield-chasing", "yield-chasing, outside rates (check)"]
    assert s["term"].tolist() == ["f_u", "s_u_before", "s_else_u", "s_else_u", "s_u", "s_u"]
    assert np.isfinite(s[["coefficient", "se", "lower", "upper"]].astype(float)).all().all()
    assert s.loc["utilisation 30 days earlier", "pool-hours"] < s.loc["good news", "pool-hours"]   # no U30 at first
    main, every, yc, check = r["tests"][2:]
    p = panel.load_panel(settings, window="pilot", pools="lending", elsewhere=True)
    hand = p.assign(s_else=p["s1_elsewhere"].where(~p["stablecoin"], 0.0))       # the placebo in WETH only
    hand["s_else_u"] = hand["s_else"] * hand["u10"]
    assert np.isclose(main.row["coefficient"],
                      falsification.with_terms(hand, ["s_else", "s_else_u"])[2].loc["s_else_u", "coefficient"])
    assert not np.isclose(main.row["coefficient"], every.row["coefficient"])
    assert list(yc.terms.index[:2]) == ["s_u", "s_u without the gaps"] and yc.terms.notna().all().all()
    assert list(check.terms.index[:2]) == ["s_u", "s_u without the outside rates"]
    d = r["destinations"]
    seven = [c.replace("_", " ") for c in panel.DESTINATIONS]
    assert np.isclose(d.loc[seven, "coefficient"].sum(), d.loc["all", "coefficient"])
    assert np.isclose(d.loc[["exchange", "held"], "coefficient"].sum(), d.loc["out of lending", "coefficient"])
    assert np.isclose(d.loc["out of lending less lending", "coefficient"],
                      d.loc["out of lending", "coefficient"] - d.loc["lending", "coefficient"])
    assert d.loc["lending", "read as"] == "the rival" and d.loc["swap", "read as"] == "not read"
    assert d["pool-hours"].nunique() == 1
    g = r["groups"]
    assert list(g.index) == ["pure", "pure_no_bots", "pure_direct"]
    assert np.isclose(g.loc["pure", "coefficient"], g.loc["pure_no_bots", "coefficient"])   # the same wallets here
    assert np.isclose(d.loc["all", "share of the withdrawals"], 1.0)
    shares = falsification.left_out(settings, "pilot", ["aave_core"])
    assert list(shares.index) == ["Core USDC", "Core WETH", "all"]
    assert np.allclose(shares["the bots' wallets"], 0.01) and np.allclose(shares["vaults and other contracts"], 0.1)
    assert r["not run"] == falsification.NOT_RUN
    with pytest.raises(PermissionError, match="waits for gate G2"):
        falsification.run(settings, "confirmatory")


def _five_minute(store, missing=(40, 41)):
    """D5_five_minute along ETH's path (WETH's path in `_collateral`'s D5): in hour n the k-th 5-minute return is
    0.001 sin(n + k); hours 40 and 41 have none."""
    n = np.array([h for h in range(HOURS) if h not in missing])
    f = pd.DataFrame({"path": "binance:ETHUSDT", "hour_utc": START + n * HOUR,
                      "r5": [[0.001 * np.sin(h + k) for k in range(12)] for h in n], "adverse_bar": -1})
    for mo, part in f.groupby(f["hour_utc"].dt.strftime("%Y-%m")):
        store.write(pa.Table.from_pandas(part.reset_index(drop=True), preserve_index=False),
                    store.partition("derived/D5_five_minute", month=mo), name="D5_five_minute")


def _s1_of(n, reserve=USDC, without=None):
    """S1 by hand from `_collateral`'s shares and returns: 100 x max(0, -sum_k s_k (r_k - r_j)), an asset without a
    return unmoved unless such assets back more than 5% of the debt, none where the pool's own asset has no return;
    `without`: that asset's share set to 0."""
    r = _returns_of(n)
    if reserve == USDC:
        shares = {WETH: 0.9, STETH: 0.05, WBTC: np.where(n < 120 * 24, 0.005, 0.02), LINK: 0.003}
    else:
        shares = {USDC: 0.6, STETH: 0.3, WBTC: 0.05, LINK: 0.004}
    x, unpriced = np.zeros(len(n)), np.zeros(len(n))
    for k, s in shares.items():
        if k != without:
            x = x + s * np.nan_to_num(r[k] - np.nan_to_num(r[reserve]), nan=0.0)
            unpriced = unpriced + s * np.isnan(r[k])
    return np.where(np.isnan(r[reserve]) | (unpriced > 0.05), np.nan, 100 * np.maximum(0.0, -x))


def test_the_design_rule_for_a6_and_the_t_quantile():
    """Student's t quantiles, computed without scipy, against the tables."""
    for df, want in ((1, 12.7062), (3, 3.18245), (7, 2.36462), (30, 2.04227)):
        assert abs(inference.t_quantile(0.975, df) - want) < 1e-4


def test_s1_without_an_asset_is_shocks_code(settings, store, monkeypatch):
    """S1 without an asset is recomputed by shocks.py's own code: with none left out it is S1 by hand, without WETH
    it is S1 by hand with WETH's share at 0, and it has no gap of S1's own; joined before the blinding, it moves with
    S1, hour by hour."""
    _world(store)
    _collateral(store)
    keys = pd.DataFrame({"market": "aave_core", "reserve": [USDC, WETH]})
    x = variants.s1_without(settings, START, END, keys, {WETH: "WETH", LINK: "LINK"})
    n = np.arange(HOURS)
    usdc, weth = x[x["reserve"] == USDC].reset_index(drop=True), x[x["reserve"] == WETH].reset_index(drop=True)
    assert np.allclose(usdc["s1_recomputed"], _s1_of(n), equal_nan=True)
    assert np.allclose(usdc["s1_without_WETH"], _s1_of(n, without=WETH), equal_nan=True)
    assert np.allclose(usdc["s1_without_LINK"], _s1_of(n, without=LINK), equal_nan=True)
    assert np.allclose(weth["s1_recomputed"], _s1_of(n, WETH), equal_nan=True)
    assert np.allclose(weth["s1_without_WETH"], weth["s1_recomputed"], equal_nan=True)   # WETH backs none of it
    assert (usdc["s1_without_WETH"].isna() == usdc["s1_recomputed"].isna()).all()
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools=["Core USDC"], leave_out={WETH: "WETH"})
    on = df["s"].notna()
    source = df.loc[on, "s"].astype(int).to_numpy()                   # this world's S1 is the hour it belongs to
    assert (source != np.arange(HOURS)[on.to_numpy()]).mean() > 0.99   # moved
    assert np.allclose(df.loc[on, "s1_without_WETH"], _s1_of(n, without=WETH)[source])
    assert df.loc[~on, "s1_without_WETH"].isna().all() and (~on).sum() == 1      # hour 50: USDC has no return
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    truth = panel.load_panel(settings, window="pilot", pools=["Core USDC"], leave_out={WETH: "WETH"}, unblind=True)
    assert np.allclose(truth["s1_without_WETH"], _s1_of(n, without=WETH), equal_nan=True)


def test_eth_volatility_moves_with_s1(settings, store, monkeypatch):
    """ETH's realised volatility is 100 x the root of its squared 5-minute returns, empty without them; joined before
    the blinding, it moves with S1, and the hours without it hold no shock, where the data have them."""
    monkeypatch.setattr(variants, "WETH", WETH)                         # this world's WETH
    _world(store)
    _collateral(store)
    _five_minute(store)
    v = variants.eth_volatility(settings, START, END)
    n = np.arange(HOURS)
    want = 100 * np.sqrt(((0.001 * np.sin(n[:, None] + np.arange(12)[None, :])) ** 2).sum(axis=1))
    want[[40, 41]] = np.nan
    assert len(v) == HOURS and np.allclose(v["eth_vol"], want, equal_nan=True)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools=["Core USDC"], eth_vol=True)
    on = df["s"].notna()
    assert (~on).sum() == 2 and np.isin(((df.loc[~on, "hour_utc"] - START) // HOUR), [40, 41]).all()
    source = df.loc[on, "s"].astype(int).to_numpy()
    assert np.allclose(df.loc[on, "eth_vol"], want[source])
    d = robustness.as_s1(df, "eth_vol")
    h = 300                                                              # its 24-hour sum, over the panel's hours
    assert np.isclose(d.loc[h, "s_prev24"], d.loc[h - 24:h - 1, "eth_vol"].sum())
    assert np.allclose(d["s_u"], d["eth_vol"] * d["u10"], equal_nan=True)


def test_the_outcome_from_the_5_minute_bar(settings, store, monkeypatch):
    """The timing check's outcome starts at the bar of the hour's adverse move, which moves with the shocks while
    the outcome stays; from the hour's start where no adverse move is timed."""
    _world(store, noisy=True)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending", from_bar=True)
    bar = df["adverse_bar"].fillna(-1.0).to_numpy()
    k = np.where(bar >= 0, bar, 0)
    assert np.allclose(df["y_from_bar"], df["outflow_24h"] + (12 - k) / 12000)
    assert df.attrs["from_bar"] and "outflow_24h_from_bar" not in df
    monkeypatch.setattr(blinding, "may_unblind", lambda settings: True)
    truth = panel.load_panel(settings, window="pilot", pools="lending", from_bar=True, unblind=True)
    n = ((truth["hour_utc"] - START) // HOUR).to_numpy()
    assert np.allclose(truth["adverse_bar"], np.where(n % 5 == 0, -1, np.sqrt(n).astype(int) % 12))
    assert (truth["adverse_bar"].to_numpy() != df["adverse_bar"].fillna(-2).to_numpy()).mean() > 0.5   # moved


def test_the_wild_bootstrap_is_refitting():
    """Each draw of the bootstrap, computed in the space of days, is the regression refitted on y* = the fit under
    the null plus the residuals times their day's weight, with its t clustered by day."""
    rng = np.random.default_rng(5)
    f = _random_panel(rng, hours=24 * 12)                             # twelve days
    f["x2"] = rng.standard_normal(len(f))
    f["s_u"] = rng.standard_normal(len(f)) + 0.3 * f["x2"]
    f["y"] = 0.2 * f["x2"] + rng.standard_normal(len(f))
    cols = ["x2", "s_u"]
    boot = inference.Bootstrap(f, cols)
    W = rng.choice(inference.WEBB, size=(boot.days, 25))
    x, e = inference.residuals(f, cols)
    day = pd.factorize(f["hour_utc"].dt.floor("D"), sort=True)[0]
    brute = []
    for b in range(25):
        fit = estimation.fit(f.assign(y=f["y"] - e + e * W[day, b]), cols)
        score = np.bincount(day, weights=x * fit.residuals)
        var = boot.days / (boot.days - 1) * (score @ score) / (x @ x) ** 2
        brute.append(fit.table.loc["s_u", "coefficient"] / np.sqrt(var))
    assert boot.days == 12 and np.allclose(boot.t_star(W), brute)
    r = inference.wild_bootstrap(f, cols, reps=2000)
    assert 0 <= r["p"] <= 1 and np.isclose(r["t"], boot.t) and r["draws"] == 2000
    assert np.isclose(r["beta"], estimation.fit(f, cols).table.loc["s_u", "coefficient"])


def test_two_way_clustering():
    """Two-way clustering by pool and day: V_pool + V_day - V_pool x day, each with G / (G - 1), and Student's t
    with one fewer degrees of freedom than pools."""
    rng = np.random.default_rng(6)
    f = _random_panel(rng, hours=24 * 12)
    f["x2"] = rng.standard_normal(len(f))
    f["s_u"] = rng.standard_normal(len(f)) + 0.3 * f["x2"]
    f["y"] = 0.2 * f["x2"] + 0.1 * f["s_u"] + rng.standard_normal(len(f))
    cols = ["x2", "s_u"]
    r = inference.two_way(f, cols)
    x, e = inference.residuals(f, cols)
    res = e - (x @ e) / (x @ x) * x

    def one(groups):
        c = pd.factorize(groups, sort=True)[0]
        g = c.max() + 1
        sc = np.bincount(c, weights=x * res)
        return g / (g - 1) * (sc @ sc) / (x @ x) ** 2

    day = f["hour_utc"].dt.floor("D")
    v = one(f["pool"]) + one(day) - one(f["pool"] + " " + day.astype(str))
    assert np.isclose(r["se"], np.sqrt(max(v, one(f["pool"]), one(day))))      # the largest is reported
    assert np.isclose(r["se (formula)"], np.sqrt(v)) and r["floored"] == (v < max(one(f["pool"]), one(day)))
    # the formula below the error by day: the day's is reported, and the interval is the wider for it
    slope = rng.standard_normal(12) * 3                                      # a slope of each day's own
    dd = (day - day.min()).dt.days.to_numpy()
    r2 = inference.two_way(f.assign(y=f["y"] + slope[dd] * f["s_u"]), cols)
    assert np.isclose(r2["se"], max(np.nan_to_num(r2["se (formula)"]), r2["se by pool"], r2["se by day"]))
    assert r["degrees of freedom"] == 3 and np.isclose(r["critical value"], inference.t_quantile(0.975, 3))
    assert np.isclose(r["se by day"], np.sqrt(one(day))) and r["pools"] == 4 and r["days"] == 12


def test_leaving_out_each_episode_and_the_bandwidth(settings, store):
    """Beta without each episode's block, newest first, for the episodes in the window; and beta's error at each
    bandwidth, the registered one as estimation's."""
    _world(store, noisy=True)
    blinding.draw(settings)
    eps = pd.DataFrame({"episode": ["early", "late", "after"], "source": ["named", "rule", "named"],
                        "start_utc": [START + pd.Timedelta(days=50), START + pd.Timedelta(days=100),
                                      END + pd.Timedelta(days=10)],
                        "end_utc": [START + pd.Timedelta(days=53), START + pd.Timedelta(days=101),
                                    END + pd.Timedelta(days=12)]})
    _write(store, "derived/D5_episodes.parquet", eps, month_col=False)
    est = estimation.sample(panel.load_panel(settings, window="pilot", pools="lending"))
    t = inference.leave_one_episode_out(settings, est)
    assert list(t["episode"]) == ["late", "early"]                     # newest first; "after" is outside
    block = (est["hour_utc"] >= START + pd.Timedelta(days=50)) & (est["hour_utc"] < START + pd.Timedelta(days=53))
    early = t.set_index("episode").loc["early"]
    assert early["pool-hours left out"] == block.sum() > 0
    assert np.isclose(early["beta"], estimation.fit(est[~block].reset_index(drop=True)).table.loc["s_u",
                                                                                                 "coefficient"])
    b = inference.bandwidths(est)
    assert list(b.index) == [24, 48, 96, 168] and b.loc[48, "registered"] and not b.loc[24, "registered"]
    assert np.isclose(b.loc[48, "se"], estimation.fit(est).table.loc["s_u", "se"])


def test_the_utilisation_split(settings, store):
    """A2: within each pool-month, utilisation is its level at the month's first hour plus its change since from
    borrowing and from supply, exactly; beta for each of the three."""
    _world(store, noisy=True)
    blinding.draw(settings)
    t = robustness.utilisation_split(panel.load_panel(settings, window="pilot", pools="lending"))
    assert t.attrs["largest gap from utilisation"] < 1e-12
    assert list(t.index) == ["level at the month's first hour", "change since, from borrowing",
                             "change since, from supply"]
    assert np.isfinite(t[["coefficient", "se", "lower", "upper"]].to_numpy(dtype=float)).all()


def test_the_robustness_checks_run_on_the_pilot_and_wait_for_g2(settings, store, monkeypatch):
    """Every check on the noisy world: the registered row is beta; a sample with one pool left is said to be
    unestimable rather than stopping the rest; one row for each collateral left out; A1's numbers from the shocks
    alone; the confirmatory window waits for the tag of G2."""
    monkeypatch.setattr(variants, "WETH", WETH)
    _world(store, noisy=True)
    _collateral(store)
    _five_minute(store)
    blinding.draw(settings)
    r = robustness.run(settings, "pilot")
    t = r["table"].set_index("check")
    est = estimation.sample(panel.load_panel(settings, window="pilot", pools="lending"))
    assert np.isclose(t.loc["registered: the 24-hour outflow", "beta"],
                      estimation.fit(est).table.loc["s_u", "coefficient"])
    assert set(r["table"]["kind"]) == {"outcome", "shock", "sample", "group", "collateral left out"}
    assert np.isclose(t.loc["with the pools with fewer than 100 suppliers", "beta"],     # none here: the same
                      t.loc["registered: the 24-hour outflow", "beta"]) and "without the USDS pools" not in t.index
    alone = "the stablecoin pools alone"
    assert np.isnan(t.loc[alone, "beta"]) and t.loc[alone, "left out"].startswith("not estimable")
    assert len(r["left out"]) == 3 and (r["table"]["kind"] == "collateral left out").sum() == 3   # WETH, USDC, stETH
    assert np.isfinite(t.loc["ETH's realised volatility in place of S1", "beta"])
    assert "s" in t.loc["ETH's realised volatility in place of S1", "left out"]                  # the hour's effect
    assert len(r["split"]) == 3 and r["not run"] == robustness.NOT_RUN
    assert not any("A5" in k for k in robustness.NOT_RUN)                     # run since 0.24.0
    for check in ("with the withdrawals that failed for want of cash (A5)",       # none in the pilot: the same
                  "the same, only those above the hour's spare cash"):
        assert np.isclose(t.loc[check, "beta"], t.loc["registered: the 24-hour outflow", "beta"])
    assert np.isclose(t.loc["the hours above 99% kept, with the withdrawals that failed for want of cash", "beta"],
                      t.loc["the hours above 99% utilisation kept", "beta"])
    v = r["shocks"]
    assert 0 < v["left once the pool-month's is out too"] <= v["left once the hour's mean is out"] <= 1
    assert 1 <= v["effective days"] <= v["days"]
    with pytest.raises(PermissionError, match="waits for gate G2"):
        robustness.run(settings, "confirmatory")


def _simulation(rng):
    """A Simulation on a hand-made sample (its constructor reads the data; this skips that)."""
    f = _random_panel(rng, pools=("Core USDC", "Core WETH", "Prime WETH", "Core USDS"), hours=24 * 30, drop=0.05)
    for c in power.REGRESSORS:
        f[c] = rng.standard_normal(len(f))
    f.attrs["start"] = pd.Timestamp("2024-01-01", tz="UTC")
    sim = power.Simulation.__new__(power.Simulation)
    sim._prepare(f, bandwidth=6)
    return sim, f


def test_one_set_of_noise_draws_gives_power_at_every_beta():
    rng = np.random.default_rng(2)
    sim, f = _simulation(rng)
    noise = pd.DataFrame(rng.standard_normal((24 * 20, 2)), columns=["Core USDC", "Core WETH"])
    eps, _ = sim._noise(noise.to_numpy(), list(noise.columns), rng)
    error, se = sim._stats(eps)
    for beta in (0.0, 0.3):                                            # planted and estimated in full
        full = estimation.fit(f.assign(y=beta * f["s_u"] + eps), power.REGRESSORS, bandwidth=6).table.loc["s_u"]
        assert abs(full["coefficient"] - (beta + error)) < 1e-10 and abs(full["se"] - se) < 1e-10
    shares = sim.precision_by_pool()
    assert abs(shares.sum() - 1) < 1e-12 and set(shares.index) == set(sim.pools)
    assert sim.concentration()["days"] == 30 and 1 <= sim.concentration()["effective days"] <= 30


def test_the_noise_comes_a_week_at_a_time_from_the_right_pools():
    rng = np.random.default_rng(3)
    sim, _ = _simulation(rng)
    days = 20
    E = np.add.outer(np.arange(24 * days), 100_000 * np.arange(2)).astype(float)     # value = row + 100,000 x column
    eps, col = sim._noise(E, ["Core USDC", "Core WETH"], rng)
    row = (eps % 100_000).astype(int)
    assert (eps // 100_000 == col).all() and (row % 24 == sim._hod).all()           # same hour of the day
    got = pd.DataFrame({"pool": np.array(sim.pools)[sim._pool], "col": col, "week": sim._day // 7,
                        "start": (row // 24 - sim._day % 7) % days})
    assert (got.groupby(["pool", "week"])["start"].nunique() == 1).all()             # whole weeks
    own = got[got["pool"].isin(["Core USDC", "Core WETH"])]
    assert (own.groupby("week")["start"].nunique() == 1).all()                       # one week for both
    assert (own["col"] == own["pool"].map({"Core USDC": 0, "Core WETH": 1})).all()   # their own noise
    assert (got.loc[got["pool"] == "Prime WETH", "col"] == 1).all()                  # WETH lends to WETH
    assert (got.loc[got["pool"] == "Core USDS", "col"] == 0).all()                   # a stablecoin to USDS
    assert sim.lenders(pd.DataFrame(E, columns=["Core USDC", "Core WETH"])).loc["Prime WETH", "kind"] == "WETH"


def test_a_contrast_and_the_regressors_left_out_follow_estimation():
    """H1-P's simulation: the same draws for phi + beta x U-bar, with a regressor that has no variation left out
    as estimation.fit leaves it out; the noise of a pool with none of its kind in the pilot comes from any pool."""
    rng = np.random.default_rng(5)
    f = _random_panel(rng, pools=("Core WBTC", "Core LINK", "Core cbBTC", "Core RLUSD"), hours=24 * 30, drop=0.05)
    for c in power.REGRESSORS:
        f[c] = rng.standard_normal(len(f))
    f["net_issuance_24h"] = 0.0                                          # none in these pools
    f["u10"] = 0.5 + 0.1 * rng.standard_normal(len(f))
    f.attrs["start"] = pd.Timestamp("2024-01-01", tz="UTC")
    sim = power.Simulation.__new__(power.Simulation)
    sim._prepare(f, bandwidth=6, contrast="response")
    u_bar = f["u10"].mean()
    assert sim.dropped == ("net_issuance_24h",) and sim.contrast == {"s": 1.0, "s_u": u_bar}
    noise = pd.DataFrame(rng.standard_normal((24 * 20, 2)), columns=["Core WBTC", "Core LINK"])
    with pytest.raises(ValueError, match="RLUSD's kind"):
        sim._noise(noise.to_numpy(), list(noise.columns), rng)
    eps, col = sim._noise(noise.to_numpy(), list(noise.columns), rng, any_kind=True)
    assert (col[np.array(sim.pools)[sim._pool] == "Core cbBTC"] == 0).all()           # BTC lends to BTC
    error, se = sim._stats(eps)
    fit = estimation.fit(f.assign(y=eps), power.REGRESSORS, bandwidth=6)
    value, se_fit = fit.combination({"s": 1.0, "s_u": u_bar})
    assert fit.dropped == ("net_issuance_24h",) and abs(value - error) < 1e-10 and abs(se - se_fit) < 1e-10
    assert "none of its kind" in sim.lenders(noise, any_kind=True).loc["Core RLUSD", "noise from"]
    assert power.kind("Core wstETH") == "staked ETH" and power.kind("Core LINK") == "other"


def test_the_power_of_the_two_one_sided_tests():
    z = np.random.default_rng(6).standard_normal(200_000)
    draws = pd.DataFrame({"error": 0.001 * z, "se": 0.001})
    # inside +/-0.003 with a 90% interval of +/-0.00165: |error| < 0.00135, a probability of 2 x Phi(1.35) - 1
    assert abs(power.equivalence_power(draws, 0.003, 1.65) - 0.823) < 0.005
    assert power.equivalence_power(draws, 0.0015, 1.65) == 0.0                     # the interval alone is wider
    bound = power.equivalence_bound(draws, 1.65)
    assert abs(bound - 0.001 * (1.65 + 1.2816)) < 0.00002                         # |Z| < 1.2816 four times in five
    assert abs(power.equivalence_power(draws, bound, 1.65) - 0.8) < 0.002


def test_power_and_the_minimum_detectable_effect():
    z = np.random.default_rng(4).standard_normal(200_000)
    draws = pd.DataFrame({"error": 0.002 * z, "se": 0.002})
    assert abs(power.power(draws, 0.0, 1.97) - 0.0244) < 0.002                     # P(Z > 1.97)
    assert abs(power.mde(draws, 1.97) / (0.002 * (1.97 + 0.8416)) - 1) < 0.01       # z(0.8) = 0.8416
    noise = power.noise_matrix(pd.Series(["Core USDC"] * 3), pd.Series(pd.to_datetime(
        ["2024-01-01 05:00", "2024-01-01 06:00", "2024-01-02 03:00"], utc=True)), [1.0, 2.0, 3.0])
    assert noise.shape == (48, 1) and set(noise["Core USDC"]) <= {1.0, 2.0, 3.0}    # whole days, gaps filled


def test_the_realised_regressors_read_no_outcome(settings, store):
    _world(store)                                                        # no secret drawn: the regressors need none
    import shutil
    shutil.rmtree(store.root / "derived" / "D6_outcomes")
    est = power._regressors(settings, "pilot", "lending", ["aave_core"])
    usdc = est[est["pool"] == "Core USDC"]
    n = ((usdc["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int)
    assert (usdc["s"] == n).all()                                        # S1 at its true alignment
    assert list(est.columns) == ["pool", "hour_utc", "pool_month", *power.REGRESSORS]
    assert len(usdc) == HOURS - 25 - 1                                   # less the excluded hours (A6) and
    assert est.attrs["full_hours_left_out"] == 2                         # the hour above 99% (A5), both pools


def test_the_exploration_views_leave_the_shocks_out(settings, store):
    _world(store)
    con = data.connect(settings)
    names = set(data.views(con)["view"])
    assert {"pools", "state", "outcomes"} <= names and "shocks" not in names
    pools = data.pools(con)
    assert list(pools["pool"]) == ["Core USDC", "Core WETH"]
    alone = data.shocks_alone(settings, ["s1"], where="reserve = '" + USDC + "'")
    assert list(alone.columns) == ["market", "reserve", "hour_utc", "s1"] and len(alone) == HOURS
    assert data.windows(settings)["pilot"] == (START, END)


def test_the_number_formats():
    assert [style.usd(x) for x in (1.234e9, 3.4e8, 12_000, 950, -2.5e6)] == ["$1.2bn", "$340m", "$12k", "$950",
                                                                             "-$2.5m"]
    assert style.pct(0.1234, 1) == "12.3%" and style.usd(float("nan")) == ""


def test_hours_of_cover_takes_the_median_day(settings, store):
    """The hours of cover (29 October 2026): spare cash over the median of the 90 whole days' withdrawals before
    the hour's day, over 24; empty where more than half of those days have none, and before 90 days of D6_state;
    the loader's column is it, in place of D6_state's own."""
    _world(store)
    con = duckdb.connect()
    path = str(store.root / "derived/D6_state/market=*/month=*/part-0.parquet")
    state = con.execute(f"SELECT * FROM read_parquet('{path}', union_by_name = true)").df()
    state["hour_utc"] = pd.to_datetime(state["hour_utc"], utc=True)
    n = ((state["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(int)
    d, h = n // 24, n % 24
    usdc = state["reserve"] == USDC
    whale = usdc & (d == 50) & (h == 9)                                     # one large withdrawal: the median holds
    state["withdrawn"] = np.where(usdc & (h == 5), 24.0 * (d % 7 + 1), 0.0) + np.where(whale, 1e6, 0.0)
    state.loc[~usdc & (h == 5) & (d % 3 == 0), "withdrawn"] = 10.0         # WETH: one day in three
    state["spare_cash"] = 1000.0
    state["hours_of_cover"] = 7.0                                           # D6_state's own: replaced
    _write(store, "derived/D6_state", state)
    keys = pd.DataFrame({"market": ["aave_core"] * 2, "reserve": [USDC, WETH]})
    cover = panel.hours_of_cover(settings, START, END, keys)
    days = np.array([24.0 * (k % 7 + 1) + (1e6 if k == 50 else 0.0) for k in range(DAYS)])
    for k in (89, 90, 91, 120, 150):
        got = cover[(cover["reserve"] == USDC) & (cover["hour_utc"] == START + pd.Timedelta(days=k, hours=13))]
        want = np.nan if k < 90 else 1000.0 / (np.median(days[k - 90:k]) / 24)
        assert np.allclose(got["hours_of_cover"], want, equal_nan=True)
    assert cover.loc[cover["reserve"] == WETH, "hours_of_cover"].isna().all()       # the median day: none
    blinding.draw(settings)
    p = panel.load_panel(settings, window="pilot", pools="lending").set_index(["reserve", "hour_utc"])
    c = cover.set_index(["reserve", "hour_utc"])["hours_of_cover"]
    assert np.allclose(p["hours_of_cover"], c.reindex(p.index), equal_nan=True) and (p["hours_of_cover"] != 7.0).all()


def test_the_primary_sample_leaves_out_the_thin_pools(settings, store):
    """The pools with fewer than 100 non-intermediated suppliers before entry (29 October 2026): flagged in the panel,
    left out of the sample unless `keep_few`, out of the power simulation's and the diagnostics' too; H1-P's override
    runs on every low-utilisation pool, and its band is reported on the others where two or more are left."""
    _world(store, low=True, noisy=True, few=("WETH", "LINK"))
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    assert set(df.loc[df["few_suppliers"], "pool"]) == {"Core WETH"}
    est, both = estimation.sample(df), estimation.sample(df, keep_few=True)
    assert set(est["pool"]) == {"Core USDC"} and set(both["pool"]) == {"Core USDC", "Core WETH"}
    assert est.attrs["pools_left_out_few_suppliers"] == ["Core WETH"]
    assert len(both) == len(estimation.sample(df.drop(columns="few_suppliers")))    # no flag: every pool
    sim = power._regressors(settings, "pilot", "lending", ["aave_core"])
    assert set(sim["pool"]) == {"Core USDC"}
    assert set(power._regressors(settings, "pilot", "lending", ["aave_core"], keep_few=True)["pool"]) == {
        "Core USDC", "Core WETH"}
    low = panel.load_panel(settings, window="pilot", pools="low utilisation")
    eq, _ = confirmatory.h1p(estimation.sample(low, keep_few=True), 0.001)
    assert eq.u_bar == pytest.approx(estimation.sample(low, keep_few=True)["u10"].mean())
    with pytest.raises(ValueError):                                     # one pool left: nothing to estimate
        confirmatory.h1p(estimation.sample(low), 0.001)
    assert list(falsification.left_out(settings, "pilot", ["aave_core"]).index) == ["Core USDC", "all"]
    assert list(falsification.left_out(settings, "pilot", ["aave_core"], keep_few=True).index) == [
        "Core USDC", "Core WETH", "all"]
    assert robustness.shock_variance(settings, "pilot", ["aave_core"], keep_few=True)["pools"] == 2


def test_the_horizons_scale_with_their_outflows(settings, store):
    """Beta at 1, 6, 12, 24, 48 and 72 hours, each at twice its horizon's bandwidth: the world's outflows over them
    are the 24-hour one times 1/24, 1/4, 1/2, 2 and 3, so beta is too, and the 24-hour row is the registered beta."""
    _world(store, noisy=True)
    blinding.draw(settings)
    h = replication.horizons(settings, "pilot")
    assert list(h.index) == [1, 6, 12, 24, 48, 72] and list(h["bandwidth"]) == [2, 12, 24, 48, 96, 144]
    b24 = float(h.loc[24, "beta"])
    assert np.isclose(h.loc[1, "beta"], b24 / 24) and np.isclose(h.loc[6, "beta"], b24 / 4)
    assert np.isclose(h.loc[12, "beta"], b24 / 2) and np.isclose(h.loc[48, "beta"], 2 * b24)
    assert np.isclose(h.loc[72, "beta"], 3 * b24)
    beta, _ = confirmatory.h1(estimation.sample(panel.load_panel(settings, window="pilot", pools="lending")))
    assert np.isclose(b24, beta.value) and np.isclose(h.loc[24, "se"], beta.se) and np.isclose(h.loc[24, "c95"], beta.cv)


def test_the_replication_its_rule_and_the_second_look(settings, store):
    """SparkLend's and Compound v3's pools together, each protocol's beside (SparkLend's one pool cannot carry the
    hour effects), the design's rule against the primary beta's sign, and the second look on every market's pools."""
    _world(store, noisy=True, replicas=True)
    blinding.draw(settings)
    rep = replication.replication(settings, "pilot", primary_beta=1.0)
    t = rep["table"]
    assert rep["pools"] == ["Comet USDC", "Comet WETH", "Spark WETH"] and rep["left out for few suppliers"] == []
    assert t.loc["SparkLend and Compound v3", "pools"] == 3 and t.loc["Compound v3", "pools"] == 2
    assert t.loc["SparkLend", "note"].startswith("not estimable") and np.isnan(t.loc["SparkLend", "beta"])
    pooled, v = t.loc["SparkLend and Compound v3"], rep["verdict"]
    assert v["same sign"] == bool(pooled["beta"] > 0)
    assert v["90% interval excludes zero"] == bool(pooled["lower90"] > 0 or pooled["upper90"] < 0)
    assert v["replicates"] == (v["same sign"] and v["90% interval excludes zero"]) and pooled["c90"] < pooled["c95"]
    assert replication.replication(settings, "pilot")["verdict"]["replicates"] is None    # no primary beta to match
    look = replication.second_look(settings, "pilot")
    assert look["pools"] == ["Comet USDC", "Comet WETH", "Core USDC", "Core WETH", "Spark WETH"]
    assert look["fit"]["pools"] == 5 and look["markets"] == ["aave_core", *replication.replication_markets(settings)]
    assert replication.replication_markets(settings) == ["comet_usdc", "comet_usds", "comet_usdt", "comet_weth",
                                                         "comet_wsteth", "sparklend"]


def test_the_paused_pools_are_left_out_of_their_whole_episode(settings, store):
    """Compound v3 USDC pauses for ten hours of an episode: the check leaves the pool out of the whole episode, and
    nothing of an episode in which no pool paused."""
    _world(store, noisy=True, replicas=True, paused=range(1000, 1010))
    episodes = [("e1", START + 990 * HOUR, START + 1100 * HOUR), ("e2", START + 3000 * HOUR, START + 3050 * HOUR)]
    store.write(pa.Table.from_pylist([{"episode": e, "source": "design", "start_utc": a.to_pydatetime(),
                                       "end_utc": b.to_pydatetime()} for e, a, b in episodes]),
                store.root / "derived" / "D5_episodes.parquet", name="D5_episodes")
    blinding.draw(settings)
    paused = replication.paused_in_episodes(settings, "pilot", replication.replication_markets(settings))
    assert paused[["pool", "episode", "paused hours"]].values.tolist() == [["Comet USDC", "e1", 10]]
    est = replication.replication(settings, "pilot")["est"]
    kept = replication.without_paused_episodes(est, paused)
    inside = (est["pool"] == "Comet USDC") & (est["hour_utc"] >= START + 990 * HOUR) & (
        est["hour_utc"] < START + 1100 * HOUR)
    assert inside.sum() > 0 and len(kept) == len(est) - inside.sum()
    assert not (est["pool"].eq("Comet USDC") & est["hour_utc"].between(START + 1000 * HOUR, START + 1033 * HOUR)).any()
    out = replication.run(settings, "pilot", primary_beta=0.5)
    assert out["without paused episodes"]["pool-hours"] == len(kept) and out["not run"] == replication.NOT_RUN
    assert out["replication"]["verdict"]["the primary beta"] == 0.5 and list(out["horizons"].index) == [1, 6, 12, 24, 48, 72]
    with pytest.raises(PermissionError, match="waits for gate G2"):
        replication.run(settings, "confirmatory")
