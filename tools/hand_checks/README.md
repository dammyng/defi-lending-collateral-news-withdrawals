# Hand checks of the 500 largest suppliers (24 and 25 October 2026)

The design's manual checks of the 500 largest suppliers (R15; the manual part of chunk 8) were made with these
three scripts, run once, outside the `ch1runs` package. They are kept as run, so that the worksheet in the
data deposit and the hand labels in `config/labels.yaml` can be traced back to the data; only their paths
were made portable afterwards.

1. `build.py` prices every wallet's supply at each month end, August 2022 to September 2026: its scaled
   balances in D1's month-end state (`D1_state`) times each reserve's index at the month's last hourly read
   (R05; R07 for Compound v3) and Aave Core's oracle price then (stablecoins without one at one dollar),
   summed over Aave Core, Aave Prime, SparkLend and the five Compound v3 markets. It writes each wallet's peak,
   the month of its peak, its months with a balance and its markets to `stats.json`.
2. `sheet.py` ranks the wallets by their peak and writes the worksheet `top500_suppliers.xlsx`: the 500
   largest, with R15's label for each, and empty columns to fill in by hand (sheet "Suppliers"), the
   instructions ("How to check") and the types ("Types"). It never overwrites a worksheet that exists.
3. The worksheet was filled in by hand on 25 October 2026 (all 500 checked; 439 left unknown). It is kept in
   the reports folder of the data deposit, `reports/hand_checks/top500_suppliers.xlsx`.
4. `import_labels.py` turns the filled worksheet into the `manual` list of `config/labels.yaml`: a hand label
   names the owner, and changes the type only to an owner's kind (exchange, treasury, D3M, Liquidity Layer)
   or, for a contract, to another kind of contract; a named wallet without a source is left out. It prints
   the list; with `--write` it fills an empty `manual: []`, as it did on 25 October.

The scripts read the data folder (`CH1RUNS_DATA_DIR`, default `./data`) and read and write the worksheet's
folder (`HAND_CHECKS_DIR`, default `<CH1RUNS_REPORTS_DIR or data/reports>/hand_checks`). Besides the package's
requirements they need `openpyxl` (`pip install openpyxl`). For example, to check that the labels follow from
the worksheet:

```bash
CH1RUNS_DATA_DIR=~/ch1-data python tools/hand_checks/import_labels.py > /tmp/manual.yaml
```

They are excluded from the lint (`pyproject.toml`) and have no tests; chunk 8 is to fold them into `ch1runs`.
