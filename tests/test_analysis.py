"""Chunk 11's building blocks (ch1runs.analysis): the blinding's secret and fingerprint, the blinded panel (the
shocks moved, nothing else), the exclusions, the guard on unblinding, randomisation inference's shifts, and the
exploration views. On a small world of two pools over the pilot window, written by hand. Needs the analysis
packages (pandas, DuckDB)."""

import json
import os

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402

from ch1runs.analysis import blinding, data, estimation, panel, power, randomisation, style  # noqa: E402

USDC, WETH = "0x" + "a0" * 20, "0x" + "c0" * 20
START, END = pd.Timestamp("2023-10-01", tz="UTC"), pd.Timestamp("2024-04-01", tz="UTC")
HOURS = int((END - START) / pd.Timedelta(hours=1))
DAYS = HOURS // 24                                 # 183
GOV = START + pd.Timedelta(hours=1000)            # a governance action on USDC


def _write(store, table, df, month_col=True):
    if not month_col:
        store.write(pa.Table.from_pandas(df, preserve_index=False), store.root / table, name=table)
        return
    for (mk, mo), part in df.groupby([df["market"], df["hour_utc"].dt.strftime("%Y-%m")]):
        store.write(pa.Table.from_pandas(part.reset_index(drop=True), preserve_index=False),
                    store.partition(table, market=mk, month=mo), name=table.split("/")[1])


def _world(store, kept=True, listed=0, gap=(), w7_gap=()):
    """Two lending pools of Aave Core over the pilot window (and the week before, for the lags): S1 equal to the
    hours since the window's start, the outflow to that over 1,000 (kept out: over 4,000), utilisation 0.5.
    `listed`: the hours of the window before Core WETH has any row (a pool listed late); `gap`: the hours in which
    its S1 has no market price (S1, the favourable move and S2 empty, the other shock columns not); `w7_gap`: the
    hours in which its S1 with the shares of seven days before is empty (S1 not)."""
    pools = pd.DataFrame({"market": ["aave_core", "aave_core"], "reserve": [USDC, WETH], "symbol": ["USDC", "WETH"],
                          "class": ["lending", "lending"],
                          "enters_utc": [START, START + pd.Timedelta(days=31)]})
    _write(store, "derived/D6_pools.parquet", pools, month_col=False)
    hours = pd.date_range(START - pd.Timedelta(days=8), END - pd.Timedelta(hours=1), freq="h", tz="UTC")
    rows = []
    for reserve, symbol in ((USDC, "USDC"), (WETH, "WETH")):
        f = pd.DataFrame({"market": "aave_core", "reserve": reserve, "hour_utc": hours, "symbol": symbol})
        f["n"] = (f["hour_utc"] - START) / pd.Timedelta(hours=1)
        rows.append(f)
    base = pd.concat(rows, ignore_index=True)
    state = base[(base["hour_utc"] >= START) & ((base["reserve"] != WETH) | (base["n"] >= listed))].copy()
    for c in panel.STATE:
        state[c] = 0.0
    state["utilisation"] = 0.5 + 0.495 * (state["n"] == 7)              # one hour above 99%
    for c in ("frozen_any", "paused_any", "governance_action"):
        state[c] = False
    state.loc[(state["reserve"] == USDC) & (state["hour_utc"] == GOV), "governance_action"] = True
    state["rate_regime"] = "vote"
    _write(store, "derived/D6_state", state.drop(columns="n"))
    out = []
    for group in ("pure", "levered"):
        o = base.copy()
        o["group"] = group
        for c in panel.OUTCOMES:
            o[c] = 0.0
        o["balance"] = 100.0
        o["outflow_24h"] = o["n"] / 1000 + (0.5 if group == "levered" else 0.0)
        o["outflow_168h"] = o["n"] / 2000
        o["outflow_24h_kept_out"] = o["n"] / 4000
        out.append(o)
    out = pd.concat(out).drop(columns="n")
    _write(store, "derived/D6_outcomes", out if kept else out.drop(columns="outflow_24h_kept_out"))
    shocks = state[["market", "reserve", "hour_utc"]].copy()
    for c in panel.SHOCKS:
        shocks[c] = 0.0
    shocks["s1"] = ((shocks["hour_utc"] - START) / pd.Timedelta(hours=1)).astype(float)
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
    _world(store)
    blinding.draw(settings)
    df = panel.load_panel(settings, window="pilot", pools="lending")
    usdc = df[df["pool"] == "Core USDC"].set_index("hour_utc")
    gone = usdc.index[usdc["excluded"]]
    assert gone.min() == GOV and gone.max() == GOV + pd.Timedelta(hours=24) and len(gone) == 25
    assert not df.loc[df["pool"] == "Core WETH", "excluded"].any()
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
    assert len(usdc) == HOURS - 25                                       # less the excluded hours (A6)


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
