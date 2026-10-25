"""Step 4 of the hand checks: the filled worksheet -> the `manual` list of config/labels.yaml, kept as run on
25 October 2026 (the paths are read from the environment, as in build.py; it prints the list unless --write).

A hand label names the owner; it changes the type only to an owner's kind (exchange, treasury, D3M, Liquidity
Layer) or, for a contract, to another kind of contract; a type that the code contradicts (a contract called
plain, a delegated account called plain) is not written: the code's kind stays, with the name. A named wallet
without a source is left out.
"""
import json, os, re, sys
from collections import Counter
from pathlib import Path
from openpyxl import load_workbook
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import OUT  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ws = load_workbook(os.path.join(OUT, "top500_suppliers.xlsx"), read_only=True, data_only=True)["Suppliers"]
rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if r and r[1]]
UNKNOWN = re.compile(r"\b(unknown|unlabel+ed|unidentified|no (public )?(label|name|tag)|not (publicly )?(identified|labelled|labeled))\b", re.I)
OWNER = {"exchange", "treasury", "d3m", "liquidity_layer"}
CONTRACT_KINDS = {"contract", "vault", "proxy_wallet", "safe", "erc4337_account"}
FIX = {"0xb8734a14fbd4aa2d44e6aa830405ffc861ba313c": "treasury"}  # Ethena's own wallet in Coinbase Prime's custody
entries, no_source, not_applied = [], [], []
for r in rows:
    rank, addr, r15 = r[0], r[1].strip().lower(), (r[10] or "").strip()
    typ, detail, source = (r[15] or "").strip(), " ".join(str(r[16] or "").split()), " ".join(str(r[17] or "").split())
    named = bool(detail) and not UNKNOWN.search(detail)
    want = FIX.get(addr, typ) or r15
    if want in OWNER or (want in CONTRACT_KINDS and r15 in CONTRACT_KINDS):
        final = want
    else:
        final = r15
        if want != r15:
            not_applied.append((rank, r15, want))
    if not named and final == r15:
        continue  # nothing found and nothing to change
    if not source:
        no_source.append((rank, addr, final, detail[:60]))
        continue
    if source.lower().rstrip(".") in ("etherscan", "etherscan address page"):
        source = f"Etherscan address page: https://etherscan.io/address/{addr}"
    entries.append({"address": addr, "type": final, "detail": detail if named else "", "source": source,
                    "_rank": rank})
entries.sort(key=lambda e: e["_rank"])
lines = ["manual:  # hand checks of the 500 largest suppliers, 25 October 2026 (reports/hand_checks/top500_suppliers.xlsx in the data folder), by peak rank"]
for e in entries:
    lines.append(f"  - {{address: \"{e['address']}\", type: {e['type']}, detail: {json.dumps(e['detail'], ensure_ascii=False)}, "
                 f"source: {json.dumps(e['source'], ensure_ascii=False)}}}  # rank {e['_rank']}")
block = "\n".join(lines) + "\n"
yaml.safe_load(block)  # parses
path = ROOT / "config" / "labels.yaml"
if "--write" in sys.argv:
    text = path.read_text()
    if text.count("manual: []\n") != 1:
        sys.exit(f"{path} has no empty `manual: []` to fill: compare the list below with it instead\n{block}")
    path.write_text(text.replace("manual: []\n", block))
    cfg = yaml.safe_load(path.read_text())
    print("written", len(cfg["manual"]), Counter(m["type"] for m in cfg["manual"]).most_common())
else:
    print(block, end="")
print("named", sum(1 for e in entries if e["detail"]), "| type only", sum(1 for e in entries if not e["detail"]), file=sys.stderr)
print("not applied (code contradicts):", Counter((a, b) for _, a, b in not_applied).most_common(), file=sys.stderr)
print("named but no source, left out:", no_source, file=sys.stderr)
