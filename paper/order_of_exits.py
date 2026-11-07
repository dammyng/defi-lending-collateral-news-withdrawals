"""Section 5 of the letter: the order of exits in the rsETH episode of April 2026 and in the crash of 10 October 2025.

Exploratory (H5, notebook 10). It calls the module's own `order_of_exits` on the named episodes, as notebook 10
does, and prints, for each Aave Core pool, the non-borrowing lenders at the episode's start in three size classes
(the 10 largest, the next 90 and the rest), their balance, the share of it withdrawn in the next 24 hours and the
minutes until each class had made half of its day's withdrawals, with the module's reading for the pool. The
executed notebook shows only part of this table, so this script prints the rows the letter uses in full.

    python paper/order_of_exits.py          # about two minutes
"""
import pandas as pd

from ch1runs.analysis import data
from ch1runs.config import load_settings
from ch1runs.exploratory import contagion as C

EPISODES = ("rseth", "2025_10")          # the rsETH exploit of 18 April 2026 and the crash of 10 October 2025


def main():
    settings = load_settings()
    window = "confirmatory"
    C.common.check_window(settings, window)
    start, end = data.windows(settings)[window]
    pools = C.lending_pools(settings)
    st = C.pool_hours(settings, start - C.DAY, end + 2 * C.DAY)
    episodes = C.incidents(settings, start, end)
    episodes = episodes[episodes["key"].astype(str).str.contains("|".join(EPISODES))]
    by_size, _, readings = C.order_of_exits(settings, episodes, pools, st)
    core = by_size[by_size["market"] == "aave_core"]
    cols = ["episode", "pool", "size", "wallets", "balance ($m)", "share of balance withdrawn in the day",
            "minutes to half"]
    pd.set_option("display.width", 200, "display.max_rows", 200)
    print(core[cols].round({"balance ($m)": 1, "share of balance withdrawn in the day": 3,
                            "minutes to half": 0}).to_string(index=False))
    print()
    print(readings[readings["market"].isin(["aave_core", "aave_prime", "sparklend"])].to_string(index=False))


if __name__ == "__main__":
    main()
