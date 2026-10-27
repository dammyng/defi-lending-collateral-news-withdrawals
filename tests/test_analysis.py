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

from ch1runs.analysis import blinding, data, panel, randomisation, style  # noqa: E402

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


def _world(store, kept=True):
    """Two lending pools of Aave Core over the pilot window (and the week before, for the lags): S1 equal to the
    hours since the window's start, the outflow to that over 1,000 (kept out: over 4,000), utilisation 0.5."""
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
    state = base[base["hour_utc"] >= START].copy()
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
