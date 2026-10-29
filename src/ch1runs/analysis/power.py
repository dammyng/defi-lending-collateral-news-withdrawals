"""The design's power simulation (Experimental design v2, "Inference, power and decision rules": power is simulated
before G2 from the realised S1 and utilisation paths of the confirmatory window, which are regressors rather than
outcomes, with outcome noise drawn from the pilot; the minimum detectable effect at 80% power is reported against
the smallest effect of interest; if power at the smallest effect of interest is below 80%, SparkLend's and Compound
v3's lending pools join the primary sample at G2). Decided on 27 October 2026 (docs/decisions.md).

* The regressors: equation (1)'s terms that are not outcomes (S1, utilisation, S1 x U, S2, S2 x U, S1's 24-hour sum
  and its product with U, the depeg, net issuance), at their realised alignment, with the hour and pool-month fixed
  effects and the rule for the pool-hours kept. They are read here from D6_state and D6_shocks only, never from
  D6_outcomes, and they stay inside a `Simulation`: what comes out are its draws. The outcome's lags and the group's
  balance are outcomes, so the simulated regression leaves them out; the noise is what is left after them in the
  pilot.
* The noise: the pilot's residuals from equation (1) (notebook 03, part 1), laid down a week at a time. In each
  week of the confirmatory window the pools the pilot had take their own residuals from one pilot week drawn at
  random, the same week for all of them, so that their noises move together as they did. Each pool the pilot lacked
  takes the residuals of a pilot pool of its kind (a stablecoin pool for a stablecoin, WETH for WETH), drawn at
  random, from a week drawn for it alone, so that it is not a copy of another pool.
* The test: y = beta x S1 x U + noise; equation (1) with the fixed effects; beta's Driscoll-Kraay t (Bartlett, 48
  hours) against the fixed-b critical value. Power is the share of draws in which beta comes out positive and
  significant at 5%, two-sided.
* Because the effect enters linearly, beta's estimate is beta plus a term from the noise alone (`error`), and
  neither that term nor the standard error depends on beta: one set of noise draws gives power at every beta.
* H1-P's precision (decided on 27 October 2026): the same draws for a combination of the coefficients
  (`contrast`), the low-utilisation pools' response at their mean utilisation, phi + beta x U-bar; regressors
  with no variation once the fixed effects are out are left out, as in estimation.fit; and the pools the pilot
  lacked take the noise of a pilot pool of their kind (BTC, staked ETH), or of any pilot pool if it has none of
  theirs (`any_kind`). The two one-sided tests' power is `equivalence_power`.
* The sample follows the registered rule (`estimation.sample`), the pools with fewer than 100 non-intermediated
  suppliers before entry left out since 29 October 2026; `keep_few=True` keeps them (the robustness check, and
  H1-P's override, which runs on every low-utilisation pool).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ch1runs.analysis import data, estimation, panel

AAVE_V3 = ["aave_core", "aave_prime"]              # the primary sample's markets; None: every lending pool
REGRESSORS = ["s", "u10", "s_u", "s2", "s2_u", "s_prev24", "s_prev24_u", "own_depeg", "net_issuance_24h"]
STATE_COLUMNS = ["symbol", "utilisation", "net_issuance_24h", "frozen_any", "paused_any", "governance_action"]
SHOCK_COLUMNS = ["s1", "s2", "s1_prev24", "own_depeg"]
STABLECOINS = {"DAI", "USDC", "USDS", "USDT", "USDe", "PYUSD", "GHO", "RLUSD", "USDG", "USDtb", "crvUSD", "LUSD",
               "FRAX", "mUSD", "EURC"}
BTC = {"WBTC", "cbBTC", "tBTC", "FBTC", "LBTC", "eBTC"}
STAKED_ETH = {"wstETH", "rETH", "weETH", "rsETH", "osETH", "ETHx", "cbETH", "ezETH"}
BLOCK_DAYS = 7
DAY = pd.Timedelta(days=1)


def kind(pool: str) -> str:
    """A pool's kind for noise, from its name's last word (its token): `stablecoin` or `WETH` for the lending pools;
    `BTC`, `staked ETH` or `other` for the low-utilisation pools."""
    token = pool.split()[-1]
    if token == "WETH":
        return "WETH"
    if token in STABLECOINS:
        return "stablecoin"
    if token in BTC:
        return "BTC"
    if token in STAKED_ETH:
        return "staked ETH"
    return "other"


def noise_matrix(pools: pd.Series, hours: pd.Series, residuals, seed: int = 20261027) -> pd.DataFrame:
    """Residuals laid out hour by pool over whole days, from the first day with one to the last: one row per hour,
    one column per pool. Hours without a residual (excluded, or a variable missing) take a residual of the same
    pool drawn at random, so that any week can be drawn whole."""
    hours = pd.to_datetime(pd.Series(np.asarray(hours)), utc=True)
    grid = pd.date_range(hours.min().floor("D"), hours.max().floor("D") + DAY, freq="h", inclusive="left")
    m = (pd.DataFrame({"pool": np.asarray(pools), "hour_utc": hours, "r": np.asarray(residuals, dtype=float)})
         .pivot(index="hour_utc", columns="pool", values="r").reindex(grid))
    m.index.name, m.columns.name = "hour_utc", None
    rng = np.random.default_rng(seed)
    for c in m.columns:
        gap = m[c].isna().to_numpy()
        if gap.any():
            m.loc[gap, c] = rng.choice(m[c].dropna().to_numpy(), size=int(gap.sum()))
    return m


def _regressors(settings, window: str, pools, markets, keep_few: bool = False) -> pd.DataFrame:
    """Private: equation (1)'s terms that are not outcomes, at their realised alignment, for the pool-hours kept
    (the module's head). Reads D6_state and D6_shocks only."""
    start, end = data.windows(settings)[window]
    pl = data.pools(data.connect(settings))
    pick = pl[pl["class"] == pools] if isinstance(pools, str) else pl[pl["pool"].isin(pools)]
    if markets:
        pick = pick[pick["market"].isin(markets)]
    if pick.empty:
        raise ValueError(f"no pool matches {pools!r}" + (f" in {markets}" if markets else ""))
    keys = pick[["market", "reserve", "pool", "enters_utc", "fewer_than_100_suppliers"]].reset_index(drop=True)
    on = ["market", "reserve", "hour_utc"]
    df = (panel._read(settings, "derived/D6_state", STATE_COLUMNS, start, end, keys)
          .merge(panel._read(settings, "derived/D6_shocks", SHOCK_COLUMNS, start, end, keys), on=on, how="left")
          .merge(keys, on=["market", "reserve"], how="left")
          .sort_values(["pool", "hour_utc"]).reset_index(drop=True))
    panel.shock_terms(df)
    df["stablecoin"] = df.groupby("pool")["own_depeg"].transform(lambda x: x.notna().any())
    df["pool_month"] = df["pool"] + " " + df["hour_utc"].dt.strftime("%Y-%m")
    panel.exclusions(df, panel.cap_changes(settings, start, end, keys))           # A6, as the panel's
    df["before_entry"] = df["hour_utc"] < pd.to_datetime(df["enters_utc"], utc=True)
    df["few_suppliers"] = df.pop("fewer_than_100_suppliers").fillna(False).astype(bool)
    df.attrs.update({"window": window, "start": start, "end": end})
    return estimation.sample(df, REGRESSORS, y=None, keep_few=keep_few)


class Simulation:
    """The power simulation for one sample of pools (the module's head). Reads the realised regressors once, then
    draws noise as often as asked (`draws`); the regressors stay inside."""

    def __init__(self, settings, *, window: str = "confirmatory", pools="lending", markets=AAVE_V3,
                 bandwidth: int = estimation.BANDWIDTH, contrast: dict | str | None = None, keep_few: bool = False):
        self._prepare(_regressors(settings, window, pools, markets, keep_few), bandwidth, contrast)

    def _prepare(self, est: pd.DataFrame, bandwidth: int, contrast: dict | str | None = None) -> None:
        """`contrast`: the combination of the coefficients to follow, as weights by regressor; None for beta alone,
        "response" for phi + beta x U-bar, U-bar the sample's mean utilisation (H1-P)."""
        self._proj = estimation.Projection(est)
        raw = est[REGRESSORS].to_numpy(dtype=float)
        X = self._proj(raw)
        keep = estimation.independent(X, raw)               # as estimation.fit: no variation left, left out
        self.regressors = [c for c, k in zip(REGRESSORS, keep, strict=True) if k]
        self.dropped = tuple(c for c in REGRESSORS if c not in self.regressors)
        X = X[:, keep]
        self._X = X
        self._A = np.linalg.inv(X.T @ X)
        if contrast is None:
            contrast = {estimation.TARGET: 1.0}
        elif contrast == "response":
            contrast = {"s": 1.0, estimation.TARGET: float(est["u10"].mean())}
        missing = [c for c in contrast if c not in self.regressors]
        if missing:
            raise ValueError(f"the contrast needs {', '.join(missing)}, left out for want of variation")
        self.contrast = dict(contrast)
        self._c = np.array([self.contrast.get(r, 0.0) for r in self.regressors])
        self._w = X @ (self._A @ self._c)                    # each pool-hour's weight in the contrast's estimate
        hours = pd.to_datetime(est["hour_utc"], utc=True)
        start = est.attrs.get("start", hours.min().floor("D"))
        n = ((hours - start) // pd.Timedelta(hours=1)).to_numpy()
        self._t = n - n.min()                                # hour index for the scores
        self._T = int(self._t.max()) + 1
        self._day, self._hod = n // 24, n % 24               # day of the window, hour of the day
        self._pool, names = pd.factorize(est["pool"], sort=True)
        s = est["s"].to_numpy(dtype=float)
        self._top = s >= np.quantile(s, 0.99)                # the 1% of pool-hours with the largest adverse moves
        self.pools = list(names)
        self.bandwidth = bandwidth
        self.n = len(est)
        self.hours = int(est["hour_utc"].nunique())
        self.span = self._T                                  # the hours the scores span: fixed-b's T

    def concentration(self) -> pd.Series:
        """Where beta's precision comes from, with the same noise everywhere: each pool-hour's weight in beta's
        estimate, squared, added up by day. The effective number of days is 1 / (sum of the days' shares squared):
        the number of equal days that would give the same precision."""
        by_day = pd.Series(self._w ** 2).groupby(self._day).sum()
        share = (by_day / by_day.sum()).sort_values(ascending=False)
        return pd.Series({"days": len(share), "effective days": 1 / float((share ** 2).sum()),
                          "share of the top 5 days": float(share.iloc[:5].sum()),
                          "share of the top 20 days": float(share.iloc[:20].sum())})

    def precision_by_pool(self) -> pd.Series:
        """Each pool's share of beta's precision, with the same noise everywhere (the squared weights added up)."""
        w2 = pd.Series(self._w ** 2).groupby(np.asarray(self.pools)[self._pool]).sum()
        return (w2 / w2.sum()).rename("share of beta's precision")

    def lenders(self, noise: pd.DataFrame, any_kind: bool = False) -> pd.DataFrame:
        """Where each pool's noise comes from: its own residuals, or those of the noise's pools of its kind (with
        `any_kind`, any of the noise's pools if none is of its kind)."""
        rows = []
        for p in self.pools:
            if p in noise.columns:
                rows.append((p, kind(p), "its own, the week shared with the others that have their own"))
            else:
                same = _lenders(p, list(noise.columns), any_kind)
                note = "" if any(kind(c) == kind(p) for c in noise.columns) else " (none of its kind)"
                rows.append((p, kind(p), "one of " + ", ".join(same) + f" at random{note}, a week drawn for it alone"))
        return pd.DataFrame(rows, columns=["pool", "kind", "noise from"]).set_index("pool")

    def _noise(self, E: np.ndarray, columns: list[str], rng, block_days: int = BLOCK_DAYS,
               any_kind: bool = False) -> tuple:
        """One draw of noise for every pool-hour kept, and the column of `E` each value came from."""
        days = E.shape[0] // 24
        own = np.array([columns.index(p) if p in columns else -1 for p in self.pools])
        block, offset = self._day // block_days, self._day % block_days
        nb = int(block.max()) + 1
        starts = rng.integers(days, size=(len(self.pools) + 1, nb))      # row 0: the week shared by own-noise pools
        lent = np.full((len(self.pools), nb), -1)
        for i, p in enumerate(self.pools):
            if own[i] < 0:
                lent[i] = rng.choice([columns.index(c) for c in _lenders(p, columns, any_kind)], size=nb)
        has_own = own[self._pool] >= 0
        row = np.where(has_own, 0, 1 + self._pool)
        col = np.where(has_own, own[self._pool], lent[self._pool, block])
        day = (starts[row, block] + offset) % days
        return E[day * 24 + self._hod, col], col

    def _stats(self, eps: np.ndarray) -> tuple[float, float]:
        """What the noise adds to the contrast's estimate (beta's, by default), and its Driscoll-Kraay standard
        error."""
        e = self._proj(eps)
        c = self._A @ (self._X.T @ e)                        # what the noise adds to each coefficient
        res = e - self._X @ c
        g = np.bincount(self._t, weights=self._w * res, minlength=self._T)     # the contrast's score, by hour
        M = self.bandwidth
        lrv = g @ g + 2 * sum((1 - lag / M) * (g[lag:] @ g[:-lag]) for lag in range(1, M))
        return float(self._c @ c), float(np.sqrt(lrv))

    def draws(self, noise: pd.DataFrame, reps: int = 1000, *, sd: dict | None = None, stress: float = 1.0,
              seed: int = 20261027, block_days: int = BLOCK_DAYS, any_kind: bool = False) -> pd.DataFrame:
        """`reps` draws of noise (the module's head): for each, what it adds to beta's estimate (`error`) and beta's
        Driscoll-Kraay standard error (`se`). Two sensitivities: `sd`, each pool's noise rescaled to this standard
        deviation (pools left out keep the noise's own spread); `stress`, the noise multiplied by this in the 1% of
        pool-hours with the largest adverse moves (S1)."""
        E = noise.to_numpy(dtype=float)
        columns = list(noise.columns)
        self.lenders(noise, any_kind)                        # every pool has noise of its kind
        own_sd = E.std(axis=0)
        scale = np.ones((len(self.pools), len(columns)))
        for i, p in enumerate(self.pools):
            if sd is not None and p in sd:
                scale[i] = sd[p] / own_sd
        top = np.where(self._top, stress, 1.0)
        rng = np.random.default_rng(seed)
        out = np.empty((reps, 2))
        for r in range(reps):
            eps, col = self._noise(E, columns, rng, block_days, any_kind)
            out[r] = self._stats(eps * scale[self._pool, col] * top)
        return pd.DataFrame(out, columns=["error", "se"])


def _lenders(pool: str, columns: list[str], any_kind: bool) -> list[str]:
    """The noise's pools a pool without its own may borrow from: those of its kind, or with `any_kind` all of them
    if none is."""
    same = [c for c in columns if kind(c) == kind(pool)]
    if same:
        return same
    if any_kind:
        return list(columns)
    raise ValueError(f"the noise has no pool of {pool}'s kind ({kind(pool)})")


def power(draws: pd.DataFrame, beta: float, critical_value: float) -> float:
    """The share of draws in which beta comes out positive and significant: (beta + error) / se above the
    critical value."""
    return float(((beta + draws["error"]) / draws["se"] > critical_value).mean())


def mde(draws: pd.DataFrame, critical_value: float, target: float = 0.8) -> float:
    """The minimum detectable effect: the smallest beta with power at least `target`."""
    lo, hi = 0.0, float(draws["se"].median()) * (critical_value + 1)
    while power(draws, hi, critical_value) < target:
        lo, hi = hi, 2 * hi
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if power(draws, mid, critical_value) < target else (lo, mid)
    return hi


def equivalence_power(draws: pd.DataFrame, bound: float, critical_value: float, theta: float = 0.0) -> float:
    """The share of draws in which the two one-sided tests show the response inside +/- `bound` (its interval at
    `critical_value`, the 90% one for tests at 5%), if the response is `theta`."""
    value, half = theta + draws["error"], critical_value * draws["se"]
    return float(((value - half > -bound) & (value + half < bound)).mean())


def equivalence_bound(draws: pd.DataFrame, critical_value: float, target: float = 0.8) -> float:
    """The narrowest bound the two one-sided tests reach with probability `target` when the response is zero."""
    return float(np.quantile(np.abs(draws["error"]) + critical_value * draws["se"], target))
