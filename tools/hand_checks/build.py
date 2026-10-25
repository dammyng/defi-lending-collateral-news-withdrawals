"""The 500 largest suppliers: each wallet's supply in dollars at every month end (D1_state x the month's last
hourly read of each reserve's index and Aave Core's oracle price), summed over the markets, ranked by its peak.

Step 1 of the hand checks of 24 and 25 October 2026 (README.md here), kept as run; only the paths are now
read from the environment. Reads the data folder (CH1RUNS_DATA_DIR, default ./data) and writes stats.json to
the output folder (HAND_CHECKS_DIR, default <CH1RUNS_REPORTS_DIR or data/reports>/hand_checks).
"""
import glob, json, os, time
from collections import defaultdict
import pyarrow as pa, pyarrow.compute as pc, pyarrow.parquet as pq
import numpy as np

D = os.environ.get("CH1RUNS_DATA_DIR", "data")
OUT = os.environ.get("HAND_CHECKS_DIR",
                     os.path.join(os.environ.get("CH1RUNS_REPORTS_DIR", os.path.join(D, "reports")), "hand_checks"))
AAVE = ("aave_core", "aave_prime", "sparklend")
STABLE = {"0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": 6, "0xdac17f958d2ee523a2206206994597c13d831ec7": 6,
          "0xdc035d45d973e3ec169d2276ddab16f1e407384f": 18}


def month_end_factors(D):
    """Month-end factors: dollars per scaled unit, per (market, month, token)."""
    factor = {}
    core_price = {}  # (month, reserve) -> (dollars per whole token, decimals)
    for m in AAVE:
        for f in sorted(glob.glob(f"{D}/raw/R05_lending_hourly_state/market={m}/month=*/part-0.parquet")):
            month = f.split("month=")[1][:7]
            t = pq.read_table(f, columns=["snapshot_utc", "reserve", "decimals", "a_token", "normalized_income", "price", "base_currency_unit"])
            last = pc.max(t["snapshot_utc"])
            t = t.filter(pc.equal(t["snapshot_utc"], last)).to_pylist()
            for r in t:
                if r["price"] is None or r["normalized_income"] is None or not r["a_token"]:
                    continue
                dollars = int(r["price"]) / int(r["base_currency_unit"] or 10**8)
                if m == "aave_core":
                    core_price[(month, r["reserve"].lower())] = (dollars, int(r["decimals"]))
                factor[(m, month, r["a_token"].lower())] = int(r["normalized_income"]) / 1e27 / 10 ** int(r["decimals"]) * dollars
    for f in sorted(glob.glob(f"{D}/raw/R07_comet_hourly_state/month=*/part-0.parquet")):
        month = f.split("month=")[1][:7]
        t = pq.read_table(f, columns=["market", "snapshot_utc", "comet", "base_token", "base_supply_index"]).to_pylist()
        last = {}
        for r in t:
            if r["base_supply_index"] is not None and (r["market"] not in last or r["snapshot_utc"] > last[r["market"]]["snapshot_utc"]):
                last[r["market"]] = r
        for mk, r in last.items():
            base = r["base_token"].lower()
            dollars, dec = core_price.get((month, base), (1.0 if base in STABLE else None, STABLE.get(base, 18)))
            if dollars is None:
                continue
            factor[(mk, month, r["comet"].lower())] = int(r["base_supply_index"]) / 1e15 / 10 ** dec * dollars
    return factor


if __name__ == "__main__":
    t0 = time.time()
    factor = month_end_factors(D)
    print("factors", len(factor), "in %.0f s" % (time.time() - t0), flush=True)
    # every month: dollars per owner, summed over markets
    files = defaultdict(list)
    for f in glob.glob(f"{D}/derived/D1_state/market=*/month=*/part-0.parquet"):
        files[f.split("month=")[1][:7]].append(f)
    peak = {}; peak_month = {}; months_on = defaultdict(int); markets = defaultdict(set); total_by_month = {}
    for month in sorted(files):
        per = defaultdict(float)
        for f in files[month]:
            mk = f.split("market=")[1].split("/")[0]
            t = pq.read_table(f, columns=["token", "owner", "scaled"])
            toks = t["token"].to_pylist()
            fac = np.array([factor.get((mk, month, x.lower()), 0.0) for x in toks])
            scaled = pc.cast(t["scaled"], pa.float64()).to_numpy(zero_copy_only=False)
            usd = scaled * fac
            owners = t["owner"].to_pylist()
            for o, v in zip(owners, usd):
                if v > 1.0:
                    per[o.lower()] += v
                    if v > 1000:
                        markets[o.lower()].add(mk)
        total_by_month[month] = sum(per.values())
        for o, v in per.items():
            months_on[o] += 1
            if v > peak.get(o, 0):
                peak[o], peak_month[o] = v, month
        print(month, len(per), f"${total_by_month[month]/1e9:,.1f}bn", "%.0f s" % (time.time() - t0), flush=True)
    os.makedirs(OUT, exist_ok=True)
    json.dump({"peak": peak, "peak_month": peak_month, "months_on": months_on, "markets": {k: sorted(v) for k, v in markets.items()},
               "total_by_month": total_by_month}, open(os.path.join(OUT, "stats.json"), "w"))
    print("done in %.0f s" % (time.time() - t0))
