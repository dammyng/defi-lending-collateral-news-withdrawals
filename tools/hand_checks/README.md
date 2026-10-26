# Hand checks

Three checks are made by hand: the design's checks of the 500 largest suppliers (R15; the manual part of chunk 8)
and of the largest collateral of the main pools on five dates (D4; chunk 9), and the check of the rule that
recognises exchanges' deposit addresses (chunk 10; decided 24 and 25 October 2026).

## The 500 largest suppliers (24 and 25 October 2026)

The design's manual checks of the 500 largest suppliers were made with these three scripts, run once, outside
the `ch1runs` package. They are kept as run, so that the worksheet in the data deposit and the hand labels in
`config/labels.yaml` can be traced back to the data; only their paths were made portable afterwards.

1. `build.py` prices every wallet's supply at each month end, August 2022 to September 2026: its scaled
   balances in D1's month-end state (`D1_state`) times each reserve's index at the month's last hourly read
   (R05; R07 for Compound v3) and Aave Core's oracle price then (stablecoins without one at one dollar),
   summed over Aave Core, Aave Prime, SparkLend and the five Compound v3 markets. It writes each wallet's peak,
   the month of its peak, its months with a balance and its markets to `stats.json`.
2. `sheet.py` ranks the wallets by their peak and writes the worksheet `top500_suppliers.xlsx`: the 500
   largest, with R15's label for each, and empty columns to fill in by hand (sheet "Suppliers"), the
   instructions ("How to check") and the types ("Types"). It never overwrites a worksheet that exists.
3. The worksheet was filled in by hand on 25 October 2026 (all 500 checked; 439 left unknown); on 26 October
   sources were added for the five named wallets that had none (ranks 83, 305, 310, 342 and 349) and changed
   for two (109 and 320). It is kept in the reports folder of the data deposit,
   `reports/hand_checks/top500_suppliers.xlsx`.
4. `import_labels.py` turns the filled worksheet into the `manual` list of `config/labels.yaml`: a hand label
   names the owner, and changes the type only to an owner's kind (exchange, treasury, D3M, Liquidity Layer)
   or, for a contract, to another kind of contract; a named wallet without a source is left out. It prints
   the list; with `--write` it fills an empty `manual: []`, as it did on 25 October. On 26 October the list it
   printed replaced the old one in `config/labels.yaml` as printed (68 labels: 61 named wallets, and 7 whose
   type was corrected without a name), so the file and the worksheet can be compared line for line.

The scripts read the data folder (`CH1RUNS_DATA_DIR`, default `./data`) and read and write the worksheet's
folder (`HAND_CHECKS_DIR`, default `<CH1RUNS_REPORTS_DIR or data/reports>/hand_checks`). Besides the package's
requirements they need `openpyxl` (`pip install openpyxl`). For example, to check that the labels follow from
the worksheet:

```bash
CH1RUNS_DATA_DIR=~/ch1-data python tools/hand_checks/import_labels.py > /tmp/manual.yaml
```

They are excluded from the lint (`pyproject.toml`) and have no tests; chunk 8 is to fold them into `ch1runs`.

## The largest collateral of the main pools on five dates (chunk 9)

The design's check on the exposure shares (D4): "largest collateral matches public risk dashboards on 5
dates". `ch1runs qa exposure` writes the worksheet `reports/hand_checks/d4_largest_collateral.csv`: on 1 April
2024, 1 December 2024, 1 June 2025, 1 January 2026 and 1 September 2026, each main pool (WETH, USDC, USDT, DAI,
USDe, USDS) of each market, its debt at 00:00 UTC (`pool_debt_usd_m`, in millions of dollars) and the three
collateral assets that back most of it, with their shares. To be done before the data freeze (G1).

**Which rows.** The five largest pools on each date (by `pool_debt_usd_m`) and Compound v3 USDC on each: 30
rows, which between them cover every way D4 is built (Aave Core and SparkLend, Compound v3). Any other row of
$100m or more is welcome where a source turns up; leave the rest blank, as sources rarely cover small pools and
a few borrowers can reorder their collateral from one day to the next.

**What is compared.** Our share is the part of the pool's debt each collateral backs at 00:00 UTC that day,
each borrower's debt split across its collateral in proportion to value × liquidation threshold (e-mode's
threshold where it applies). Public sources usually show the collateral that the asset's borrowers supply, by
value, without that split, so shares differ by a few points. The ranking, the largest collateral above all,
is what must agree.

**Where to look.** No public dashboard we found keeps a dated history of this breakdown, so use dated sources
first, nearest the date and within a month of it:

1. The risk managers' posts, which state or chart the collateral behind a borrowed asset on the day they were
   written: for Aave Core and Prime, Chaos Labs' and LlamaRisk's posts on governance.aave.com (cap increases,
   parameter and e-mode changes; for example, on 21 November 2025, "The largest collateral assets backing
   rlUSD debt are cbBTC and WETH"); for SparkLend, BA Labs' posts on forum.sky.money; for Compound v3,
   Gauntlet's posts on comp.xyz. Search the forum for the asset and "collateral", or a search engine for, say,
   `site:governance.aave.com "USDT debt" collateral 2024`.
2. Archived pages of the risk dashboards (Chaos Labs' Aave risk portal, Spark's and Compound's risk
   dashboards) on web.archive.org, from the days near the date, where the snapshot shows the figures.
3. For 1 September 2026 only, the live dashboards, if nothing dated is nearer: they show today's figures, so
   say so.

**How to record.** Fill in the last two columns, in the CSV or in a copy opened in Excel or Numbers and saved
as CSV:

* `dashboard_and_date_read`: the source (name and URL), the date its figures describe, and the date you read
  it, for example `Chaos Labs, governance.aave.com/t/23447, figures of 20 Nov 2025, read 26 Oct 2026`;
* `matches_dashboard`, one of:
  * `yes`: the source's figures put our `collateral_1` first;
  * `close`: the source's figures put our first and second the other way round, and ours are within 5 points
    of each other (a source is needed: our own gap alone is not a check);
  * `consistent`: the source names our `collateral_1` as the main collateral without figures ("Prime is built
    for wstETH loops"): weak support;
  * `no`: the source puts another asset first, followed by that asset and its share (`no; wstETH 41%`);
  * `no source`: nothing dated within a month, or nothing about this pool.

**When it is done.** `qa exposure` and the data report (`ch1runs report`) count the answers and say whether
the rule is met. The check passes if no row reads `no`, and at least one row with figures (`yes` or `close`)
supports each protocol's way of building D4: Aave Core, SparkLend and Compound v3. Any `no` is traced back to D4
(the borrowers behind the share that day) before G1. The filled CSV stays in `reports/hand_checks/` for the data
package. `qa exposure` writes it once and never overwrites it; if D4's figures ever change, the new ones go to
`d4_largest_collateral_current.csv` beside it, and the report says how many rows differ.

## Exchanges' deposit addresses (chunk 10)

The rule (docs/decisions.md, 24 October 2026): an address that received withdrawn funds and forwarded the token
to a wallet an exchange publishes as its own within a day is that exchange's deposit address, and what was sent
to it counts as gone to the exchange. `ch1runs qa destinations` writes the worksheet
`reports/hand_checks/d6_deposit_addresses.csv`: 50 of the deposit addresses found (D6_deposit_addresses), drawn
with a fixed seed, each with its exchange, the token, how many forwards it made, the block and hour of its first
forward, the exchange's wallet it went to, and links to both on Etherscan. To be done before the data freeze
(G1).

**What is checked.** Whether the address behaves as a deposit address: an account the exchange gave one customer,
which passes on what it receives to the exchange's own wallets. Open the address's page (`address_page`, the
token transfers tab) and look at its transfers over its life, not only the one forward:

* `deposit`: it receives tokens from one or a few senders and passes each receipt on, about whole, to the
  exchange's wallets (the one in `exchange_wallet` or others of the same exchange) within hours, and sends
  nowhere else; it rarely holds a balance for long;
* `wallet`: an ordinary wallet that also sent to the exchange: it sends to DEXes, lending venues or other
  wallets too, keeps balances for days, or receives from the exchange's wallets (withdrawals from the exchange);
* `other`: a contract or a service (a bridge, a payment processor, a market maker's or another exchange's
  wallet): say which;
* `unclear`: say why.

Fill in, in the CSV or in a copy opened in Excel or Numbers and saved as CSV:

* `pattern`: one of the four words above, alone or followed by a colon and a note (`deposit`, `deposit: sweeps
  each receipt to Binance 14`, `other: a bridge`); the report reads the first word, and reports a word other
  than these four apart (it counts against, as `unclear` does). A note with a comma in it (`2,977 USDC`) goes in
  double quotes, or the comma splits it over the next columns; the report names rows with cells beyond the last
  column;
* `label_seen`: any public label of the address (Etherscan's name tag, or another explorer's), with the site, or
  `none`; a label is supporting evidence only: the pattern decides;
* `checked`: the date and your initials (`26 Oct 2026 KD`).

For example, a filled row ends `…,deposit: sweeps each receipt to Binance,Etherscan: Binance Deposit,26 Oct 2026 KD`.
If you save from Excel or Numbers, keep it as CSV: the report compares the address, exchange, token, block and wallet
columns with the sample as built, to tell whether the worksheet still matches.

**When it is done.** The check passes if at least 45 of the 50 (90%) read `deposit`; an `unclear` counts against.
If it fails, the rule is tightened before G1 (for example, an address must pass on what it receives whole, or
send to nothing but exchanges' wallets within the day) and a new sample is drawn under the tightened rule. The
report counts what has been filled in each time it runs and says whether the rule is met. The filled CSV stays in
`reports/hand_checks/` for the data package. `qa destinations` writes it once and never overwrites it; if the
deposit addresses change (R12 or the exchanges' lists rebuilt), the new sample goes to
`d6_deposit_addresses_current.csv` beside it, and the report says how many rows differ.
