# For reviewers

This deposit accompanies the Economics Letters submission *Little reason to leave: collateral news and withdrawals
from DeFi lending pools*. With it you can check the pre-specification and reproduce the main result in about ten
minutes on a laptop, without an Ethereum node.

## What the deposit holds

| File | What it is |
| --- | --- |
| `REVIEWERS.md` | This guide (also at the top of the code) |
| `ch1runs.bundle` | The code with its full git history and tags. Clone it rather than copying the code: the analysis lifts the blinding only when the tag `code-g2` is present. |
| `ch1runs-el-data.zip` | The tables the analysis reads (2.3 GB), with their manifests, the frozen data's checksums, the blinding's secret and the executed notebooks (`data/reports/`). Its SHA-256 is in `ch1runs-el-data.zip.sha256`. |

Not deposited: the exchanges' minute prices (`R10`), which come under the exchanges' own terms, and the raw logs and
other raw tables from which the deposited tables were built. The hourly returns built from the prices are deposited.

The design document is not deposited, because it covers the whole thesis chapter, and it is available from the
author on request. `docs/g2_record.json` records the registered test as the code states it, and `docs/decisions.md`
records, with dates, every choice that differs from or adds to the design.

## Setting up

```bash
git clone ch1runs.bundle ch1-liquidity-runs
cd ch1-liquidity-runs
unzip ../ch1runs-el-data.zip             # the tables, into ./data
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.lock.txt -r requirements-analysis.txt
.venv/bin/pip install --no-deps -e .
export CH1RUNS_DATA_DIR="$PWD/data" CH1RUNS_REPORTS_DIR="$PWD/data/reports"
```

Python 3.11 is required, and the two requirements files pin every package. `sha256sum -c --ignore-missing
CHECKSUMS.sha256`, run in `data/`, checks the deposited tables against the frozen data's checksums, which also list
the files not deposited.

## 1. The pre-specification (seconds)

```bash
.venv/bin/python paper/check_prespecification.py
```

The script prints four things.

1. The tags in the order of their dates (UTC): the data frozen (`data-v2.2`, 29 October 2026, 12:16), the analysis
   code registered (`code-g2`, 16:53), the main test run once (`result-g3`, 19:45), then the secondary family's code
   (`code-g2s`, 30 October, 00:40), the exit histories frozen (`exits-v1`, 08:17) and H3's code (`code-g2h3`, 09:07).
2. Whether the blinding's secret matches the fingerprint committed on 27 October 2026. The news series was shifted by
   a secret 81 days until `code-g2` was set.
3. The gates' own checks (`ch1runs g2`, `ch1runs g2s` and `ch1runs g2h3`). Each compares its record in `docs/` with
   the code, the data, the blinding and its tag.
4. The SHA-256s of the executed notebooks of the three confirmatory runs, against those the tag `result-g3` and
   `docs/pipeline.md` record.

Two points help in reading it.

* Git dates are set by the author's machine, so they are not independent evidence. The fingerprint was committed but
  not sent to anyone when it was drawn, so the checks show that the records agree with each other, not when each was
  made.
* In November 2026 the history was rewritten with git filter-repo to correct commit metadata. The rewrite changed
  every commit hash but no file, date or tag message. The gates' records, and documents written before then, quote
  the old hashes, and `docs/commit_map.txt` maps them to the current ones. The gates' check of the data's identity
  therefore fails as it stands. The script runs that check again with the old hashes translated and reports both.

The code of the secondary family and of H3 was registered on 30 October, after the main result was known. Both were
written and rehearsed on the blinded pilot window, and the package refuses to run them on the confirmatory window
until their tags exist.

## 2. The main result (under a minute)

```bash
.venv/bin/python paper/main_result.py
```

The script estimates equation (1) on the 102,580 pool-hours of the confirmatory window and prints panel A of Table 2,
with β = −0.00001 (s.e. 0.00053) and its fixed-b 95% interval, [−0.00105, 0.00104], beside the result the tag
`result-g3` recorded. It recomputes the smallest effect of interest, 0.00173, from the pilot window.

## 3. Where each number comes from

The executed notebooks in `data/reports/` show every pre-specified number with the code that produced it.
`g3_04_confirmatory_test.ipynb` is notebook 04, the main test and its checks. `05_secondary_hypotheses.ipynb` and
`07_h3_claims.ipynb` are the secondary family and H3, each run once. The exploratory notebooks are in
`data/reports/notebooks/`. Re-running notebook 04 takes a few minutes, most of them for the randomisation inference.

| In the paper | Source |
| --- | --- |
| Table 1 | `paper/table1.py` |
| Figure 1 | `paper/figure1.py` |
| Table 2, panel A | `paper/main_result.py`, and notebook 04, part 1 |
| Table 2, panels B to D | notebook 04, parts 1 to 4, and notebook 07 for the wallet-level row |
| Section 4, horizons and robustness checks | notebook 04, parts 3 and 4 |
| Section 4, the secondary hypotheses (footnote 2) | notebook 05 |
| Section 4, the leveraged wallets | `paper/leveraged_outcome.py` |
| Section 5, the order of exits | `paper/order_of_exits.py` (notebook 10 shows only part of the table) |
| Section 5, the price of the claims | `src/ch1runs/exploratory/claimprice.py`, outputs in `data/reports/exploratory/claimprice_2026-10-30/` |
| Section 5, withdrawals after the deficit | `src/ch1runs/exploratory/shortfall.py`, outputs in `data/reports/exploratory/shortfall_2026-10-30/` |
| Online Appendix A, failed withdrawals | `paper/failed_withdrawals.py` |
| Table A1 | notebook 04, part 3 |
| Table A2 | notebook 04, parts 2 to 4, notebooks 05 and 07, and `paper/leveraged_outcome.py` for panel H |
| Online Appendix C | the three exploratory sources of Section 5 |

`docs/pipeline.md` records each analysis's run and readings. `docs/decisions.md` records every choice that differs
from, or adds to, the design document.

## 4. The exploratory analyses

None of these was pre-specified. For the order of exits, the price of the claims and the withdrawals after the
deficit, the rule that classifies the result was written in the module and committed before the module was run on
the confirmatory window (`docs/pipeline.md` gives the commits).

* The order of exits after the April 2026 exploit (`exploratory/contagion.py`, notebook 10) is reported in Section 5
  and Online Appendix C.
* The price of the claims while Core WETH was fully lent (`exploratory/claimprice.py`) is reported in Section 5 and
  Online Appendix C.
* The withdrawals after Core WETH's deficit (`exploratory/shortfall.py`) showed no sign of a run. They are reported
  in Section 5 and Online Appendix C.
* Notebooks 06, 08, 09 and 11 hold further exploratory analyses, which the letter does not report.

## 5. Rebuilding the data

The checks above do not need it. The README's *Running the chunks* rebuilds every table from an Ethereum archive
node and Google BigQuery, which takes days. Each Parquet file's manifest (`<file>.json`) records its row count, its
SHA-256, the code version and the SHA-256 of every input.
