"""Exploratory, beside H5 and the shortfall test (asked for on 30 October 2026, before any aWETH price was read): the
price of a stuck claim.

aWETH redeems one for one in WETH whenever Aave Core's WETH pool holds spare cash, so anyone can buy it below par and
withdraw at par at once: on a market its price stays at par, less a fee. In Core WETH's full spell of 18 to 29 April
2026 that arbitrage stopped. A supplier could then leave only by selling the claim, and a borrower with WETH debt
could buy it below par and retire it against the debt at par (Aave's repayWithATokens), which needs no spare cash.
So the claim's price says what leaving cost while the pool was locked; once cash is back it is pinned at par whatever
the market thinks of the deficit recorded on 6 May, and says nothing about beliefs.

The market: Uniswap v3's two aWETH/WETH pools (R12_destination_probes: token0 aEthWETH, token1 WETH, factory Uniswap
v3), 0xad729a... (trading from April 2025) and 0xb6dab6... (from 19 April 2026). Their Swap, Mint and Burn logs are
pulled month by month from April 2025 to September 2026 with the pipeline's RPC into `exploratory/E1_aweth_pool_logs`
(`pull`; outside the frozen data). Trades elsewhere (CoW Protocol's solvers' own inventory, over the counter) are not
seen. A swap's executed price is the WETH paid per aWETH; a sale of aWETH puts aWETH into the pool (amount0 > 0).

Periods: before the exploit, from the first swap to 17:00 UTC on 18 April 2026, the hour of the exploit; the lock, Core
WETH's full spell (D6_state: the run of hours at 99% utilisation or more that starts after the exploit, from 20:00 on
18 April, 259 hours); after it, to 1 October 2026, the deficit recorded on 6 May included. The hours from 17:00 to
20:00 on 18 April fall in none.

For each period: the swaps, the aWETH sold into the pools, the WETH paid for it and the volume-weighted discount on
those sales, 1 - WETH paid / aWETH sold. In the lock, also: what the sellers gave up, aWETH sold less WETH received, in
WETH and in dollars at the hour's oracle price (D6_state); the discount day by day and pool by pool; and a benchmark B:
the shortfall on Core WETH that Aave's incident report of 20 April modelled in its first scenario, 1.54%, plus the
interest a buyer waited for, the hour's supply rate times the lock's remaining hours, averaged over the sales by
volume. Beside it, from D1: the aWETH retired against WETH debt in the lock (`repay_with_atokens`), withdrawn, and
transferred between holders.

Readings, written before the run (`reading`):

* before the exploit: *at par* if the discount on sales is below 0.1%, otherwise *below par*;
* in the lock: *a discount* if the discount on sales is 0.5% or more, otherwise *about par*; and against B, *less than
  the modelled loss* below half of B, *about the modelled loss* from half of B to twice B, *more than the modelled
  loss (a price for liquidity)* above twice B;
* after the lock: *back at par* if the discount on sales is below 0.1%, otherwise *a discount persisted*.

It tests nothing registered and describes two markets only.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from eth_abi import decode as abi_decode
from eth_utils import keccak

from ch1runs.exploratory import contagion as C
from ch1runs.exploratory import shortfall as S
from ch1runs.secondary import common

AWETH = "0x4d5f47fa6a74757f35c14fd3a6ef8e3c9bc514e8"            # Aave Core's aEthWETH
WETH = S.WETH
V3_FACTORY = "0x1f98431c8ad98523631ae4a59f267346ea31f984"
POOLS = ("0xad729a395657a3d5ecc52e8897d08bcc14392104", "0xb6dab6ad1b394749db7596c283f2bcc7e1be76ef")
PROBES = "raw/R12_destination_probes.parquet"
TABLE = "exploratory/E1_aweth_pool_logs"
MONTHS = tuple(pd.period_range("2025-04", "2026-09", freq="M").strftime("%Y-%m"))
SIGNATURES = {"swap": "Swap(address,address,int256,int256,uint160,uint128,int24)",
              "mint": "Mint(address,address,int24,int24,uint128,uint256,uint256)",
              "burn": "Burn(address,int24,int24,uint128,uint256,uint256)"}
TOPIC = {k: "0x" + keccak(text=v).hex() for k, v in SIGNATURES.items()}
EXPLOIT_HOUR = pd.Timestamp("2026-04-18 17:00", tz="UTC")       # Kelp's bridge released the rsETH at 17:35 UTC
END = pd.Timestamp("2026-10-01", tz="UTC")
MODELLED = 0.0154                                                 # the incident report's first scenario, Core WETH
PAR = 0.001
DISCOUNT = 0.005
Q96 = 2**96
NAN = float("nan")


# ---------------------------------------------------------------------------------------------- data


def pull(settings, months=MONTHS, force: bool = False) -> list[dict]:
    """The two pools' Swap, Mint and Burn logs, month by month, with the pipeline's RPC, into `TABLE`."""
    from ch1runs.logs import extract_filtered_month
    from ch1runs.rpc import RpcClient
    from ch1runs.storage import Store
    from ch1runs.timeindex import HourIndex

    check_pools(settings)
    store = Store(settings.data_dir)
    hour_index = HourIndex.from_store(store)
    out = []
    with RpcClient.from_settings(settings) as client:
        for m in months:
            out.append(extract_filtered_month(settings, client, store, hour_index, TABLE, m, list(POOLS),
                                              [sorted(TOPIC.values())], name="E1_aweth_pool_logs", force=force))
    return out


def check_pools(settings) -> None:
    """Each pool is Uniswap v3's, with aWETH as token0 and WETH as token1 (R12_destination_probes)."""
    p = pd.read_parquet(Path(settings.data_dir) / PROBES, columns=["address", "token0", "token1", "factory"])
    p = p.assign(**{c: p[c].astype(str).str.lower() for c in p.columns}).drop_duplicates("address").set_index("address")
    for a in POOLS:
        if a not in p.index or (p.loc[a, "token0"], p.loc[a, "token1"], p.loc[a, "factory"]) != (AWETH, WETH,
                                                                                               V3_FACTORY):
            raise ValueError(f"{a} is not a Uniswap v3 aWETH/WETH pool in {PROBES}")


def logs(settings) -> pd.DataFrame:
    files = sorted((Path(settings.data_dir) / TABLE).glob("month=*/part-0.parquet"))
    if not files:
        raise FileNotFoundError(f"{TABLE} holds no month: run claimprice.pull first")
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def hours_of(settings, blocks: pd.Series) -> pd.Series:
    """The hour of each block (R01: the last boundary whose first block is at or before it)."""
    r = C._query(settings, C.R01, ("month",), "t.boundary_utc, t.first_block_at_or_after AS b0",
                 columns=["boundary_utc", "b0"])
    r["boundary_utc"] = C.H._utc(r["boundary_utc"])
    r = r.dropna().sort_values("b0").drop_duplicates("b0")
    i = np.searchsorted(r["b0"].to_numpy(dtype=np.int64), blocks.to_numpy(dtype=np.int64), side="right") - 1
    hours = r["boundary_utc"].to_numpy()
    return pd.Series([hours[k] if k >= 0 else pd.NaT for k in i], index=blocks.index, dtype="datetime64[ns, UTC]")


def swaps(settings, lg: pd.DataFrame) -> pd.DataFrame:
    """The pools' swaps: aWETH and WETH into the pool (negative: out of it) and the price after, WETH per aWETH."""
    s = lg[(lg["topic0"].str.lower() == TOPIC["swap"]) & lg["address"].str.lower().isin(POOLS)].copy()
    vals = [abi_decode(["int256", "int256", "uint160", "uint128", "int24"], bytes.fromhex(x[2:])) for x in s["data"]]
    s["aweth"] = [v[0] / 1e18 for v in vals]
    s["weth"] = [v[1] / 1e18 for v in vals]
    s["price_after"] = [(v[2] / Q96) ** 2 for v in vals]
    s["address"] = s["address"].str.lower()
    s["hour_utc"] = hours_of(settings, s["block_number"])
    return s[["address", "block_number", "log_index", "transaction_hash", "hour_utc", "aweth", "weth",
              "price_after"]].sort_values(["block_number", "log_index"]).reset_index(drop=True)


def lock(settings) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Core WETH's first full spell after the exploit: its first hour and the hour after its last (D6_state)."""
    st = C.pool_hours(settings, EXPLOIT_HOUR - C.DAY, END)
    sp = C.spells(C.full_hours(st, C.lending_pools(settings)))
    sp = sp[(sp["market"] == "aave_core") & (sp["reserve"] == WETH) & (sp["start"] >= EXPLOIT_HOUR)]
    if sp.empty:
        raise ValueError("Core WETH has no full spell after the exploit")
    s = sp.sort_values("start").iloc[0]
    return s["start"], s["last"] + C.HOUR


def retired(settings, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    """Core WETH's aTokens leaving holders in [start, end), by channel (D1), in WETH."""
    d = C._query(settings, C.LEDGER, ("market", "month"),
                 "t.channel, SUM(-CAST(t.scaled_change AS DOUBLE) * CAST(t.\"index\" AS DOUBLE) / 1e27 / 1e18) AS weth",
                 f"t.market = 'aave_core' AND lower(t.reserve) = '{WETH}' AND t.token_type = 'atoken' AND "
                 "CAST(t.scaled_change AS DOUBLE) < 0 AND " + C._between(start, end, months=True)
                 + " GROUP BY t.channel", columns=["channel", "weth"])
    return {str(k): float(v) for k, v in zip(d["channel"], d["weth"], strict=True)}


# ---------------------------------------------------------------------------------------------- statistics


def period(sw: pd.DataFrame, lo: pd.Timestamp, hi: pd.Timestamp) -> dict:
    """The swaps in [lo, hi), the aWETH sold into the pools, the WETH paid and the discount on those sales."""
    x = sw[(sw["hour_utc"] >= lo) & (sw["hour_utc"] < hi)]
    sales = x[(x["aweth"] > 0) & (x["weth"] < 0)]
    sold, paid = float(sales["aweth"].sum()), float(-sales["weth"].sum())
    return {"from": lo, "to": hi, "swaps": len(x), "sales": len(sales), "aWETH sold": sold, "WETH paid": paid,
            "discount": 1 - paid / sold if sold > 0 else NAN,
            "median discount after a swap": float((1 - x["price_after"]).median()) if len(x) else NAN}


def daily(sw: pd.DataFrame, lo: pd.Timestamp, hi: pd.Timestamp) -> pd.DataFrame:
    x = sw[(sw["hour_utc"] >= lo) & (sw["hour_utc"] < hi) & (sw["aweth"] > 0) & (sw["weth"] < 0)]
    g = x.groupby(x["hour_utc"].dt.floor("D")).agg(sold=("aweth", "sum"), paid=("weth", lambda w: -w.sum()),
                                                   sales=("aweth", "size"))
    return g.assign(discount=1 - g["paid"] / g["sold"]).rename_axis("day").reset_index()


def compute(settings) -> dict:
    sw = swaps(settings, logs(settings))
    lo, hi = lock(settings)
    first = sw["hour_utc"].min()
    st = S.state(settings, first, END).set_index("hour_utc")
    out = {"lock": (lo, hi), "before": period(sw, first, EXPLOIT_HOUR), "in the lock": period(sw, lo, hi),
           "after": period(sw, hi, END)}
    sales = sw[(sw["hour_utc"] >= lo) & (sw["hour_utc"] < hi) & (sw["aweth"] > 0) & (sw["weth"] < 0)]
    px = sales["hour_utc"].map(st["price_usd"]).astype(float)
    rate = sales["hour_utc"].map(st["supply_rate"]).astype(float)
    wait = (hi - sales["hour_utc"]) / pd.Timedelta(hours=8760)
    gave = sales["aweth"] + sales["weth"]
    out["sellers gave up (WETH)"] = float(gave.sum())
    out["sellers gave up ($)"] = float((gave * px).sum())
    w = sales["aweth"]
    out["interest waited for"] = float((rate * wait * w).sum() / w.sum()) if w.sum() > 0 else NAN
    out["benchmark"] = MODELLED + out["interest waited for"] if np.isfinite(out["interest waited for"]) else NAN
    out["by day"] = daily(sw, lo, hi)
    out["by pool"] = pd.DataFrame([{"pool": a, **period(sw[sw["address"] == a], lo, hi)} for a in POOLS])
    out["retired in the lock (WETH)"] = retired(settings, lo, hi)
    out["reading"] = reading(out)
    return out


def reading(r: dict) -> dict:
    """The readings written before the run (the module's head)."""
    def known(x):
        return np.isfinite(x)

    b, k, a, bench = r["before"]["discount"], r["in the lock"]["discount"], r["after"]["discount"], r["benchmark"]
    before = "no sales" if not known(b) else "at par" if b < PAR else "below par"
    locked = "no sales" if not known(k) else "a discount" if k >= DISCOUNT else "about par"
    if not (known(k) and known(bench)):
        against = "no sales"
    elif k < bench / 2:
        against = "less than the modelled loss"
    elif k <= 2 * bench:
        against = "about the modelled loss"
    else:
        against = "more than the modelled loss (a price for liquidity)"
    after = "no sales" if not known(a) else "back at par" if a < PAR else "a discount persisted"
    return {"before the exploit": before, "in the lock": locked, "against the modelled loss": against,
            "after the lock": after}


def run(settings) -> dict:
    """The price test on the pulled logs (the lock lies in the confirmatory window)."""
    common.check_window(settings, "confirmatory")
    check_pools(settings)
    return compute(settings)
