"""Step 2 of the hand checks: the worksheet top500_suppliers.xlsx (sheets Suppliers, How to check and Types) from
build.py's stats.json, R15's labels and wallets, and the month-end factors, kept as run (the paths are read from
the environment, as in build.py). It never overwrites a worksheet that exists: that one holds the hand checks.
"""
import json, os, glob, sys, datetime as dt
from collections import defaultdict
import pyarrow as pa, pyarrow.compute as pc, pyarrow.parquet as pq
import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import D, OUT, month_end_factors  # noqa: E402

path = os.path.join(OUT, "top500_suppliers.xlsx")
if os.path.exists(path):
    sys.exit(f"{path} exists and holds the hand checks: move it, or set HAND_CHECKS_DIR to another folder")
S = json.load(open(os.path.join(OUT, "stats.json")))
peak, peak_month, months_on, markets, total = S["peak"], S["peak_month"], S["months_on"], S["markets"], S["total_by_month"]
top = sorted(peak, key=lambda o: -peak[o])[:500]
topset = set(top)
# first and last month with a balance, and the 500's share of all supply each month
factor = month_end_factors(D)
files = defaultdict(list)
for f in glob.glob(f"{D}/derived/D1_state/market=*/month=*/part-0.parquet"):
    files[f.split("month=")[1][:7]].append(f)
first, last, share = {}, {}, {}
for month in sorted(files):
    per = defaultdict(float)
    for f in files[month]:
        mk = f.split("market=")[1].split("/")[0]
        t = pq.read_table(f, columns=["token", "owner", "scaled"])
        fac = np.array([factor.get((mk, month, x.lower()), 0.0) for x in t["token"].to_pylist()])
        usd = pc.cast(t["scaled"], pa.float64()).to_numpy(zero_copy_only=False) * fac
        for o, v in zip(t["owner"].to_pylist(), usd):
            if v > 1.0 and o.lower() in topset:
                per[o.lower()] += v
    for o in per:
        first.setdefault(o, month); last[o] = month
    share[month] = sum(per.values()) / total[month] if total.get(month) else 0
labels = {}
lt = pq.read_table(f"{D}/raw/R15_wallet_labels/part-0.parquet").to_pylist()
for r in lt:
    a = r["address"].lower()
    if a in topset and (a not in labels or r["interval"] > labels[a]["interval"]):
        labels[a] = r
uni = {r["address"].lower(): r for r in pq.read_table(f"{D}/raw/R15_universe/part-0.parquet").to_pylist() if r["address"].lower() in topset}
PRIORITY = {"plain": "1 high", "contract": "1 high", "eip7702_delegated": "2 medium", "erc4337_account": "2 medium",
            "safe": "2 medium", "proxy_wallet": "2 medium", "vault": "2 medium", "treasury": "3 low", "d3m": "3 low",
            "liquidity_layer": "3 low", "exchange": "3 low"}
wb = Workbook()
ws = wb.active; ws.title = "Suppliers"
head = ["rank", "address (opens Etherscan)", "peak supply, $", "peak month", "share of all supply then", "first month", "last month",
        "months with a balance", "markets", "events", "label now (R15)", "label detail (R15)", "R15 confidence", "priority",
        "CHECKED (y/n)", "TYPE", "DETAIL (who it is)", "SOURCE (URL or reference)", "NOTES"]
ws.append(head)
for i, o in enumerate(top, 1):
    lab = labels.get(o, {})
    u = uni.get(o, {})
    pm = peak_month[o]
    ws.append([i, o, round(peak[o]), pm, peak[o] / total[pm] if total.get(pm) else None, first.get(o), last.get(o), months_on[o],
               ", ".join(markets.get(o, [])), u.get("events"), lab.get("type"), lab.get("detail"), lab.get("confidence"),
               PRIORITY.get(lab.get("type"), "1 high"), None, None, None, None, None])
    c = ws.cell(row=i + 1, column=2)
    c.hyperlink = f"https://etherscan.io/address/{o}"; c.font = Font(color="0563C1", underline="single")
bold = Font(bold=True)
fill_in = PatternFill("solid", start_color="FFF2CC")
for j, h in enumerate(head, 1):
    c = ws.cell(row=1, column=j); c.font = bold; c.alignment = Alignment(wrap_text=True, vertical="top")
    if j >= 15:
        c.fill = fill_in
for row in ws.iter_rows(min_row=2, max_row=501, min_col=15, max_col=19):
    for c in row:
        c.fill = fill_in
for row in ws.iter_rows(min_row=2, max_row=501, min_col=3, max_col=3):
    for c in row:
        c.number_format = "#,##0"
for row in ws.iter_rows(min_row=2, max_row=501, min_col=5, max_col=5):
    for c in row:
        c.number_format = "0.00%"
widths = [6, 46, 16, 10, 11, 9, 9, 9, 28, 9, 18, 40, 12, 10, 10, 18, 34, 40, 30]
for j, w in enumerate(widths, 1):
    ws.column_dimensions[ws.cell(row=1, column=j).column_letter].width = w
ws.freeze_panes = "C2"
ws.auto_filter.ref = "A1:S501"
types = ["plain", "safe", "erc4337_account", "eip7702_delegated", "proxy_wallet", "vault", "treasury", "exchange",
         "d3m", "liquidity_layer", "contract"]
dv = DataValidation(type="list", formula1='"' + ",".join(types) + '"', allow_blank=True); ws.add_data_validation(dv); dv.add("P2:P501")
yn = DataValidation(type="list", formula1='"y,n"', allow_blank=True); ws.add_data_validation(yn); yn.add("O2:O501")
# instructions and types
wi = wb.create_sheet("How to check")
lines = [
 ("Hand checks of the 500 largest suppliers (chunk 8)", True),
 (f"Made {dt.date.today():%d %B %Y} from D1_state (every wallet's supply at each month end, August 2022 to September 2026), priced with Aave Core's oracle at the month's last hour, summed over Aave Core, Aave Prime, SparkLend and the five Compound v3 markets, and ranked by each wallet's peak.", False),
 (f"These 500 hold {np.mean([share[m] for m in share]) * 100:.0f}% of all supply on average over the months (between {min(share.values()) * 100:.0f}% and {max(share.values()) * 100:.0f}%).", False),
 ("", False),
 ("What to do for each wallet (yellow columns)", True),
 ("1. Click the address: Etherscan opens. Note any public name tag (top of the page), and for a contract the contract's name and whether its code is verified.", False),
 ("2. Decide who it is: an exchange, a fund or trading firm, a DAO treasury, a protocol's vault or strategy, a bridge, a known individual, or unknown. Look for the entity's own documentation, its governance forum, or its own published list of wallets (exchanges' proof-of-reserves pages).", False),
 ("3. TYPE: pick one from the list (see the sheet 'Types'). Keep R15's type unless you find it wrong; an exchange's wallet becomes 'exchange', a treasury 'treasury'.", False),
 ("4. DETAIL: who it is, in a few words (e.g. 'Binance hot wallet 20', 'Steakhouse USDC vault (Morpho)', 'Ethena reserve fund'). Leave it empty if nothing is known: an unknown large wallet is a result too.", False),
 ("5. SOURCE: the page you relied on (a URL), or 'Etherscan name tag', 'verified contract name'. Every label needs one: config/labels.yaml refuses a label without a source.", False),
 ("6. CHECKED: y when done (also when nothing was found). NOTES: anything odd (several entities, a change of owner, a wallet that only lends one asset).", False),
 ("", False),
 ("Order of work", True),
 ("Sort or filter on 'priority': '1 high' first (R15 says only 'plain' or 'contract', so it does not know who it is), then '2 medium' (a smart wallet or vault: its owner may still be an exchange or fund), and '3 low' last (D3M, Liquidity Layer and treasuries are documented already). Within each, work down the ranks: the first 100 carry most of the balances.", False),
 ("About 5 minutes a wallet: some 40 hours for all 500. If time is short, finish the first 200 and every '1 high' among the rest.", False),
 ("", False),
 ("Rules", True),
 ("Use public sources only, and cite them. Do not label from guesswork: 'inferred' belongs to R15's code checks, not to hand labels.", False),
 ("Do not edit the grey columns. Save the file under the same name; it is read back into config/labels.yaml (the 'manual' list) when chunk 8 is built.", False),
]
for text, is_head in lines:
    wi.append([text])
    c = wi.cell(row=wi.max_row, column=1); c.alignment = Alignment(wrap_text=True, vertical="top")
    if is_head:
        c.font = Font(bold=True, size=12)
wi.column_dimensions["A"].width = 120
wt = wb.create_sheet("Types")
wt.append(["type", "meaning"]); wt["A1"].font = bold; wt["B1"].font = bold
for k, v in [("plain", "an account without code (an ordinary wallet), not otherwise named"), ("safe", "a Safe multisig"),
             ("erc4337_account", "an ERC-4337 smart account"), ("eip7702_delegated", "an account that delegates its code by EIP-7702"),
             ("proxy_wallet", "a DSProxy or Instadapp account"), ("vault", "a vault or strategy that lends others' funds (ERC-4626 and the like)"),
             ("treasury", "a protocol's or DAO's treasury"), ("exchange", "a centralised exchange's wallet (hot, cold or deposit)"),
             ("d3m", "Sky's Direct Deposit Module"), ("liquidity_layer", "Spark's Liquidity Layer"),
             ("contract", "a contract of any other kind (a protocol, router, bridge...): say which in DETAIL")]:
    wt.append([k, v])
wt.column_dimensions["A"].width = 20; wt.column_dimensions["B"].width = 90
os.makedirs(OUT, exist_ok=True)
wb.save(path)
from collections import Counter
print(path, "| priority", Counter(PRIORITY.get(labels.get(o, {}).get("type"), "1 high") for o in top),
      "| R15 types", Counter(labels.get(o, {}).get("type") for o in top).most_common(),
      f"| peak #1 ${peak[top[0]]/1e9:,.2f}bn, #500 ${peak[top[-1]]/1e6:,.1f}m | share mean {np.mean(list(share.values()))*100:.0f}%")
