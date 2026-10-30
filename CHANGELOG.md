# Changelog

All notable changes to the pipeline. Changes to the design itself go in the design document's deviations
log; [docs/decisions.md](docs/decisions.md) lists the ones made while writing the code.

## 0.37.0, 30 Oct 2026

Exploratory, beside H5 and the shortfall test (asked for on 30 October 2026, before any aWETH price was read):
`exploratory/claimprice.py`, aWETH's price in WETH on Uniswap v3's two aWETH/WETH pools before the exploit of 18 April
2026, in Core WETH's full spell and after it, from the pools' swaps; what the sellers gave up in the lock, and the
discount against the shortfall that Aave's incident report modelled on Core WETH. `claimprice.pull` fetches the pools'
Swap, Mint and Burn logs with the pipeline's RPC into `exploratory/E1_aweth_pool_logs`, outside the frozen data.
Readings written in the module before the pull. tests/test_claimprice.py.

## 0.36.0, 30 Oct 2026

Exploratory, beside H5 (asked for on 30 October 2026, before any balance, flow or utilisation of Core WETH after April
2026 was read): `exploratory/shortfall.py`, whether Core WETH's pure suppliers ran after the pool recorded its deficit
of 52,964 WETH on 6 May 2026, about 2.6% of its supply and still uncovered at the window's end: a pool that broke the
buck. Cohorts of pure suppliers at month boundaries and the share of their balance still held five months on (scaled
balances, so that interest does not count): Core's against the other WETH lending pools' (Aave Prime, SparkLend and
Compound v3, pooled; Prime also alone) and against the 25 five-month spans from November 2023 that end before the
exploit; the ten largest against the rest; the wanted withdrawals (A5's outflow with the attempts that failed for want
of cash); Core's share of full hours, which leaves the balances unreadable at half or more. Readings written in the
module before it is run, and a check from 1 June that reads nothing. tests/test_shortfall.py.

## 0.35.0, 30 Oct 2026

Exploratory, beside H5 (asked for after notebook 10's run): `exploratory/receivers.py`, to whom the stranded pure
suppliers of each full spell of six hours or more transferred their aTokens, in the spell and the day after it. Each
receiver is classed, first match first, as an exchange or a protocol's own account, one that borrowed in the market
after receiving, one that withdrew from the pool, one that passed the aTokens on, or one that held them; also by
the receiver's type, whether the supplier sent the transaction itself, whether it was inside a call to another
contract than the aToken, and the largest receivers with R15's label. A description, written before it is run;
tests/test_receivers.py.

## 0.34.1, 30 Oct 2026

`qa allocators` counts the vaults' daily reads from each vault's first study-pool event on, and the days read before
it (from up to 31 days earlier) apart. A vault often did not exist yet then, so its totalAssets() could not answer:
on the full R20 pull of 30 October 2026, 9,683 of the 12,916 lead days failed, against 1,218 of the 204,612 days
from the first event (99.40% read), which the check had pooled into 94.99% and failed. The analysis reads only the
days with both reads and a study-pool balance, so nothing it uses changes. tests/test_allocators.py adds a vault
that is not deployed before its first event.

## 0.34.0, 30 Oct 2026

Exploratory: H6, loss buffers (Experimental design v2, H6 and equation (7)). Nothing registered changes: no record
names these files, and `ch1runs g2`, `ch1runs g2s` and `ch1runs g2h3` still pass. Its readings are written in the
module and committed before it is run; rehearsed on the blinded pilot with a stand-in date, as the pilot ends before
Umbrella.

- `exploratory/buffers.py`: equation (1) as registered, with S1 and S1 x U interacted with CP, Core USDC, USDT and
  WETH from 5 June 2025 (Umbrella's activation); the covered pools' phi and beta before and after, their response at
  their mean utilisation with the old coefficients and the new, beta / phi before and after and its change (delta
  method), and the readings.
- Notebook 11 (`11_loss_buffers.ipynb`): the confirmatory window only.
- tests/test_buffers.py: a buffer that halves the response and its gradient (the prediction holds), one that turns
  the gradient alone (it fails), and the readings.
- Docs: decisions.md (H6's reading), pipeline.md, notebooks/README.md, the README.

## 0.33.2, 30 Oct 2026

H5's first run on the confirmatory window stopped with an error before showing anything: under the analysis
environment's pandas 3, the wallets of a pool with no position at the month's end (Core USDS before its listing) came
back as objects, which `merge_asof` will not match with strings. The wallets are now one string type on both sides.
No definition or reading changes; the notebook is run again.

## 0.33.1, 30 Oct 2026

H5's matched comparison of outflows now takes, for each full pool, only the pools its stranded suppliers borrowed
from, as the module's definition says ("its pure suppliers' outflow", the borrowed pool's); 0.33.0 compared every
other pool of the market. Found in the notebook's rehearsal on the pilot window (4 seconds, no error; one full hour,
Core DAI's, with no stranded borrowing); before any run on the confirmatory window. Its test checks it.

## 0.33.0, 30 Oct 2026

Exploratory: H5, contagion through borrowing (Experimental design v2, H5 and equation (6)). Nothing registered
changes: no record names these files, and `ch1runs g2`, `ch1runs g2s` and `ch1runs g2h3` still pass. Its definitions
and readings are written in the module and committed before it is run.

- `exploratory/contagion.py`: the full hours (99% or more) of the Aave-family lending pools and their spells; the
  borrowing of their stranded pure suppliers in the market's other pools, with its share of those pools' borrowing
  and of their rise in utilisation; those pools' pure outflow against matched hours; the routes out of each spell
  (withdrawals, aToken transfers, borrowing); and the order of exits in the named episodes (R18), the design's D9
  computed rather than stored.
- Notebook 10 (`10_contagion.ipynb`), with WINDOW "pilot" until its one run on the confirmatory window.
- tests/test_contagion.py: a made-up Aave Core whose WETH fills for a day while two stranded suppliers borrow USDC
  and USDT (the shares, the matched outflow and the routes recovered, and contagion read as seen), and an episode
  whose largest suppliers leave first.
- Docs: decisions.md (H5's reading of the design), pipeline.md, notebooks/README.md, the README.

## 0.32.1, 30 Oct 2026

Notebook 09 shows how its sample comes about, rule by rule (`hoarding.attrition`): descriptive, no rule or reading
changes. Added after the notebook's rehearsal on the pilot window (8 seconds, no error), where only six allocators
reach the sample, most vaults having come later; before any run on the confirmatory window.

## 0.32.0, 30 Oct 2026

Exploratory, for the paper: the allocators' cash hoarding, the second analysis decided on 27 October 2026
(docs/decisions.md). Nothing registered changes: no record names these files, and `ch1runs g2`, `ch1runs g2s` and
`ch1runs g2h3` still pass. Its rules (which vaults are wrappers, the sample, seven checks), its readings and the
paper's go/no-go are written in the module and committed before any vault's own flows or cash were read.

- `exploratory/hoarding.py`: the vault-day panel from R20, D1 and D6_state (redemptions and deposits, withdrawals
  from and supplies to the study's pools of the vault's own asset, idle cash, all over total assets the day before,
  and the utilisation of the vault's pools at the day's start); the two regressions with vault and day effects and
  errors clustered by vault and by day; the checks; the readings; the liquidity layers described apart.
- Notebook 09 (`09_cash_hoarding.ipynb`), with WINDOW "pilot" until its one run on the confirmatory window.
- tests/test_hoarding.py: a made-up world of hoarding allocators (the estimates recover the planted response and
  the readings say go), the same world following a pecking order (no-go), wrappers and vaults with no pool of their
  own asset told apart, the panel adding up, and the two-way clustered errors against least squares with dummies.
- Docs: decisions.md (the analysis's rules and readings), pipeline.md, notebooks/README.md, the README. Notebook
  08's finding is stated more narrowly in pipeline.md: the hour's fixed effects take out whatever moves every pool
  at once, and S1 is news about the collateral, not about the pools' solvency, so it does not say runs are absent.

## 0.31.0, 30 Oct 2026

For the paper: R20, the data of the allocators' cash-hoarding analysis decided on 27 October 2026
(docs/decisions.md). Nothing registered changes: no record names these files, and `ch1runs g2`, `ch1runs g2s` and
`ch1runs g2h3` still pass.

- `allocators.py` and `ch1runs vault-flows`: the vaults (R15's ERC-4626 vaults with a study-pool event in D1), their
  ERC-4626 Deposit and Withdraw logs and their decoding (R20_vault_flows), and at the end of each day their balance of
  their own asset and their totalAssets() (R20_vault_cash), month by month, resumable.
- `qa_allocators.py` and `ch1runs qa allocators` (and in `qa all`): built and current, every log decoded, 99% of the
  vault-days read; `reports/qa/chunk12_allocators.md|json`.
- tests/test_allocators.py.
- Docs: data_dictionary.md (R20), decisions.md (the paper's analyses), pipeline.md, the README.

## 0.30.0, 30 Oct 2026

Exploratory, for the paper: the split of the pure suppliers decided on 27 October 2026 (docs/decisions.md, second
table), equation (1) for the direct holders and the managed suppliers apart. Nothing registered changes: no record
names these files, and `ch1runs g2`, `ch1runs g2s` and `ch1runs g2h3` still pass. Its readings, with what would make
the holder-type channel worth a paper in the line of the fund-fragility literature, are written in the module and
committed before it is run on the confirmatory window. Run once on the confirmatory window the same day
(docs/pipeline.md, "For the paper: who holds the pool"): every reading null, neither part amplifying, holder type
making no difference and neither part responding to bad news at its mean utilisation; the holder-type channel is
absent.

- `exploratory.suppliers`: the managed part's outflow, exact as the capped outflow is a sum over wallets, (y_pure ×
  b_pure − y_direct × b_direct) ÷ (b_pure − b_direct), with its lagged outflows and log balance, where it holds $1m or
  more; equation (1) for each part, for the registered outcome and the outflow without what is put back within a day;
  the difference of the two β from one stacked regression, each part with its own terms and fixed effects, the errors
  joint (twice: each part on its own pool-hours, and on the same ones); each part's response to S1 at its mean
  utilisation; the readings.
- Notebook 08, `08_supplier_types.ipynb`, rehearsed on the blinded pilot (no error); tests in tests/test_exploratory.py.
- Docs: the module map, the notebooks' README.

## 0.29.0, 30 Oct 2026

Chunk 12 continues: H3's code, the last of the secondary family, written and rehearsed on the blinded pilot, with
the record that will register it (decided with the author on 30 October 2026, docs/decisions.md, fourth table).
Nothing registered changes: `ch1runs g2` and `ch1runs g2s` still pass. D7 was frozen the same day (git tag
`exits-v1` on 2656e5c). H3 was registered that morning (git tag `code-g2h3` on b9f717e, the commit of its record,
`docs/g2h3_record.json`, sha256 68c2f0db9abe…), and notebook 07 then ran once on the confirmatory window
(docs/pipeline.md, G3s, H3): β_w is not significant (p = 0.605, the same after Holm's adjustment), and the family's
one rejection remains H1-S's.

- `ch1runs.h3`: `claims`, equation (4) on D7: e, the share of the feasible exit withdrawn over 24 hours, on S1 × log
  b × U (β_w, the registered statistic), S1 × log b, log b × U and W (log b, log tenure, the 90-day exits, the
  wallet's type alone and times S1, U and S1 × U, log gas cost × log b), by weighted least squares with D7's weights
  and pool × hour effects, Driscoll–Kraay errors at 48 hours and the fixed-b p-value; a conditional logit on the exit
  indicator and every Aave v3 lending pool as checks; the family's table with all four; the guard that refuses the
  confirmatory window until the tag `code-g2h3`. `record`: H3's record, `docs/g2h3_record.json`, and its check,
  `ch1runs g2h3` (the data, D7's freeze and files, G2's and G2s's records, the settings, every file).
- Notebook 07, `07_h3_claims.ipynb`, rehearsed on the pilot (no error); tests/test_h3.py.
- Docs: decisions.md (fourth table: H3's model), pipeline.md (chunk 12: D7's freeze, H3's code; the module map), the
  README and the notebooks' README.

## 0.28.0, 30 Oct 2026

Chunk 12 continues: the wallets' exit histories, D7, H3's risk-set sample, with its checks and a checksum file of
its own (decided with the author on 30 October 2026, docs/decisions.md, fourth table). Nothing registered changes:
no record names these files, data v2.2's `CHECKSUMS.sha256` stays as its tag records it, and `ch1runs g2` and
`ch1runs g2s` still pass.

- `exits.py` and `ch1runs exit-histories`: D7 for Aave v3's lending pools, month by month in order. At each
  pool-hour the risk set is D6's pure group holding $1 or more, less the wallets sitting out an exit; an exit is D6's
  wallet exit (half the feasible exit withdrawn over 24 hours), dated at the hour before its first withdrawal, after
  which the wallet sits out 24 hours; every exit is kept with 20 controls drawn by hash from its pool-hour's risk set,
  with sampling weights; each row carries e, the balance, the claim over spare cash, the wallet's type, tenure and
  90-day exits, and the gas cost of the hour before (R13). `--checksums` writes `CHECKSUMS_D7.sha256`, for D7's freeze
  under a git tag of its own, `exits-v<n>`, beside data v2.2.
- `qa_exits.py` and `ch1runs qa exits` (and in `qa all`): built and current, the counts against D6_outcomes, the
  strata and the exit rule, the weights against the risk sets and the weighted balances against theirs (the design's
  check), 50 exits re-derived from D1, the gas cost; `reports/qa/chunk12_exits.md|json`.
- tests/test_exits.py.
- Docs: data_dictionary.md (D7, its checksum file, its QA report), decisions.md (fourth table), pipeline.md (chunk
  12, continued; the module map), the README.

## 0.27.0, 30 Oct 2026

Exploratory, after the secondary family's one run (G3s): why H1-S's β_c came out negative. Nothing registered
changes: no record names these files, and `ch1runs g2` and `ch1runs g2s` still pass. Run once on the confirmatory
window the same day (docs/pipeline.md, G3s): on the primary sample the reading written before the run is the
response's curvature in utilisation, on every Aave v3 lending pool concentration, and β_c rests on Core DAI.

- `ch1runs.exploratory`, a package for analyses written after a registered result to read it. `concentration`:
  H1-S's C taken apart, log C = log c10 + log p − log b (the top ten's share of the pure suppliers' balance, their
  share of supply, and spare cash over supply); equation (1b) with the three parts' products with S1 freed
  (`split`), on the primary sample and on every Aave v3 lending pool; the parts beside equation (2)'s bins
  (`at_the_kink`); and the registered β_c without each pool (`without_each_pool`). Its readings are written in the
  module, and were committed before it was run on the confirmatory window.
- Notebook 06, `06_h1s_concentration.ipynb`; tests/test_exploratory.py.
- Docs: pipeline.md (G3s: the exploratory notebook; the module map), the notebooks' README, the README.

## 0.26.0, 29 Oct 2026

Chunk 12 begins: the code of the secondary hypotheses H1-S, H2 and H4, the design's Holm family with H3 to follow,
written and rehearsed on the blinded pilot, and the record that will register it (decided with the author on 29
October 2026, docs/decisions.md, third table). Nothing here changes what G2 registered: the analysis package and
notebooks 03 and 04 are as recorded, and `ch1runs g2` still passes. G2s was passed on 30 October 2026: git tag
`code-g2s` on c49664a, the commit of the record (`docs/g2s_record.json`, sha256 dc97958ff097…). Notebook 05 then
ran once on the confirmatory window (docs/pipeline.md, G3s): H1-S's β_c is significant at 5% after Holm's
adjustment, with the sign against its prediction; H2 and H4 are not significant.

- `ch1runs.secondary`: `common` (the guard that refuses the confirmatory window until the tag `code-g2s`, the loader,
  the fixed-b p-value from equation (1)'s simulation, Student's t and chi-squared tails, Holm's adjustment);
  `coverage`, H1-S, equation (1b): β_c on S1 × C, C the coverage shortfall in levels, with log C, log hours of
  cover, every Aave v3 lending pool, and SparkLend and Compound v3 beside; `kink`, H2, equation (2): the response in
  five bins of distance to the kink and the registered contrast, with equation (3), slope2's regimes, the risk oracle
  a regime of its own; `events`, H4, equation (5): borrower-driven liquidity shocks (the candidates, bursts, the
  borrower rule from D1 and D2, the conditions on news, governance and A6), up to five matched controls, the stacked
  event study with errors clustered by stack, the pre-trend and S1 after events, and controls at the same hour of the
  day as a check; `family`, the family's table with Holm's adjustment, H3's p-value counting as 1 until it is in;
  `record`, the family's record.
- H4's flat-rate events are those below the kink after the event, in place of the design's post-event slope below
  the median, which on the confirmatory window's state fell inside the events below the kink; the median rule is
  reported beside (with the author; for the deviations log).
- `ch1runs g2s [--write]`: the record, `docs/g2s_record.json` (the data tag, G2's record's SHA-256, the family's
  settings, the SHA-256 of every file the three tests are made of, notebook 05 by its cells' sources, its `WINDOW`
  aside), and its check against the code, the data, H1's record and the tag `code-g2s`.
- Notebook 05, `05_secondary_hypotheses.ipynb`: the three tests and the family's table, rehearsed on the blinded
  pilot in about half a minute (its executed copy in the data folder, `reports/notebooks/`).
- Docs: decisions.md (a third table, the family's code; the open question on the oracle adapters' parameters, for
  H4), pipeline.md (chunk 12, the record's steps, the module map; chunk 11 marked done), the README, the notebooks'
  README; the design's deviations log (the family's registration; H4's flat-rate events).

## 0.25.0, 29 Oct 2026

Gate G2's record and its check, R14's checks, and a guard on the files a data tag records; the uncovered-loss
covariate kept out of equation (1) (decided with the author on 29 October 2026). G2 was passed the same day, the
supervisors having confirmed the decisions of 24 to 29 October: git tag `code-g2` on 31ef25c, the commit of the
record this version wrote (`docs/g2_record.json`, sha256 d80b56cc742f…). G3 followed that evening: notebook 04
run once on the confirmatory window, a Precise null (docs/pipeline.md). The blinding's number, shown at
unblinding, was 81 days; it matches the fingerprint committed on 27 October (docs/blinding_fingerprint.txt).

- `analysis/g2.py` and `ch1runs g2 [--write]`: the record of the registered analysis, `docs/g2_record.json`: the data
  tag and the hashes it records, the blinding's fingerprint, the registered test as the code states it (the windows,
  equation (1), the sample rule, H1-P, the pre-shock placebo, randomisation inference, the decision rule, the
  secondary settings), the smallest effect of interest computed from the pilot, the power the notebooks report with
  the widening rule's verdict, and the SHA-256 of every file the test is made of: the analysis package and notebooks
  03 and 04, every ch1runs module they import at any remove, the configuration and requirements-analysis.txt (a
  notebook by its cells' sources, notebook 04's window aside). `ch1runs g2` checks the record against the code, the
  data folder, the blinding, the pilot and, once it exists, the tag `code-g2`. `--write` is refused with files of the
  record not committed, on data no tag records, or once the tag exists.
- `qa_failed.py` and `ch1runs qa failed` (reports/qa/chunk11_failed.md): R14's months are the design's; each is built
  from its stored answer under the current rules, and every answer is the code's query with the revert data; no row
  is malformed, every row is a failed withdrawal, and only a call that failed itself has revert data; A5's reading
  holds (on the Aave-family Pools, `Panic(0x11)` above the hour's spare cash at least half the time, each of the
  owner's own refusals at most a tenth). The data report counts it (`chunk11_failed`) from the next freeze.
- `ch1runs report` and `ch1runs checksums` refuse to write over the report or the checksums a data tag records
  (`report.refuse_frozen`; `--force` writes them all the same); `util.data_tags` reads the data tags and their
  hashes.
- A5's share above the spare cash is 78% (5,193 of the 6,619 `Panic(0x11)` calls with a stated amount, as `qa
  failed` computes it), not the 79% 0.24.0's notes gave (a rounded share rounded again): corrected in failed.py,
  notebook 04 (section 20), decisions.md and the design's deviations log.
- Notebook 04: section 18 and the closing notes say what was decided and what G2's record allows (`WINDOW`, once);
  notebook 03's guide: what stays open before G2.
- Docs: decisions.md (the covariate kept out, a row of the second table; the open questions apart from those
  answered, each answer first, and a new one, the supervisors' confirmation before G2; Aave's deficit after the
  window is for the prospective run; the deposit's size; R12's ether scan of 26 October), pipeline.md (gate G2,
  R14's checks, the module map), the README, the notebooks' README; the design's deviations log (the covariate).
- Tests: the record written, checked and tagged on a repository made for the test, the files it holds (the modules
  imported at any remove, notebook 04's window), the guard, R14's checks passing and failing. 366 tests.

## 0.24.1, 29 Oct 2026

`qa panel` failed on the rebuilt outcomes: A5's strict outflow stood above the other in 92 of 9.5 million rows, all
in Aave Core's April 2026. Each was netted from its own first attempt in the window, so where a wallet withdrew
between a smaller attempt and one above the spare cash, the strict outflow netted less. Both are now netted from the
window's first attempt of either kind, so the strict one is never above the other (outcome rules 7). The other
outflow is unchanged. D6_outcomes was rebuilt again (the outcomes alone), and data v2.2 frozen from this version's
code on 29 October 2026: git tag `data-v2.2`, `CHECKSUMS.sha256` 92cead0ecb59…, `data_report.md` dbe4959788a1….

- `panel.py`: `_a5_added` takes the window's first attempt from all of them; outcome rules 7.
- Notebook 04 (section 25): the pilot's errors at 12 and 48 hours (0.00133 and 0.00227).
- Tests: the strict outflow netted from a smaller attempt before it, never above the other. 358 tests.

## 0.24.0, 29 Oct 2026

A5's check reads R14, and D6_outcomes gains the horizons of 12 and 48 hours, both decided with the author on 29
October 2026. D6_outcomes is rebuilt (the outcomes alone) and the data are frozen again, as data v2.2.

- `panel.py` (D6_outcomes, outcome rules 6): `outflow_12h` and `outflow_48h`, so that the design's figure over 1 to
  48 hours has 1, 6, 12, 24 and 48 (D6_state's digest keeps its horizons: D6_state is not rebuilt); and A5's outflow
  wanted, `outflow_24h_with_failed`: the 24-hour outflow with the withdrawals that failed for want of cash (R14's
  `Panic(0x11)` on the Aave-family Pools, `failed.cash_failures`), each wallet once in the window at its largest
  attempt, net of what it withdrew from the window's first attempt's hour to its end, up to its balance at t; a
  router's call counts for its sender when the router holds nothing in the pool. `outflow_24h_with_failed_strict`
  keeps only the attempts above the hour's spare cash. R14 enters the Aave-family outcomes' digest, so a change to it
  rebuilds them alone.
- `qa panel`: A5's outflows within [the 24-hour outflow, 1], the strict one between the two, empty exactly where the
  outflow is; a horizon's column missing no longer stops it.
- The robustness set (notebook 04, section 20): A5's two outcomes, and the hours above 99% kept with the failed
  withdrawals added; robustness.NOT_RUN no longer lists A5. The secondary horizons (section 25): 1, 6, 12, 24, 48
  and 72. An outcome or horizon D6_outcomes lacks gives a row that says to rebuild it.
- Tests: A5's outflows in the panel's world (each rule, the router, the strict variant, the outcomes rebuilt alone,
  `qa panel`), `failed.cash_failures`, the horizons at 12 and 48, A5's rows on the pilot. 357 tests.
- Docs: decisions.md (two rows; the open questions on A5 and on the figure's horizons answered), the data dictionary,
  pipeline.md (with data v2.2's steps), the README and the notebooks' README; the design's deviations log (the
  figure's horizons).

## 0.23.2, 29 Oct 2026

R14 run by the author with the revert data over the 31 months: 36,000 calls, 18,956 of which failed themselves and
17,044 went through in a transaction that failed; 6.28 TiB billed, $39.28 at the list price before the free TiB a
month. Its reasons are now decoded in full (rules 2): `ch1runs failed-withdrawals --force` rebuilds R14 from the
stored answers, with no query.

- `failed.py`: a call's revert data and reason only when the call itself failed (one that went through in a failed
  transaction returned its amount, which read as the reason "0x00000000" in 16,434 rows); `Panic(uint256)` with its
  code ("Panic(0x11)"); the custom errors of the Aave-family Pool, Compound v3 and OpenZeppelin's ERC-20s by name
  (`ERRORS`); the build's manifest counts the failed calls that carry revert data.
- Tests: the reasons of a panic, of a known and an unknown custom error, and of a call that went through. 355 tests.
- Docs: the data dictionary (R14's reasons), pipeline.md and the README (the run), decisions.md (R14's open question
  answered, and a new one: which failed withdrawals A5 reads as for want of cash).

## 0.23.1, 29 Oct 2026

R14's dry run, run by the author: 31 months, 5,866 GiB, $35.80 at the list price before the free TiB a month (6,443
GiB, $39.33, with the revert data), the columns read named as expected (`action.from_address`, `action.to_address`,
`action.input`, `result.output`).

- `config/study.yaml`: `bigquery.max_gib_per_query` from 200 to 400 GiB, as R14's months from September 2025 on scan
  203 to 328 GiB (359 with the revert data); the limit on a command stays at $40, and each job's at its estimate
  plus 10%. The guards' tests read the limit from the config.
- The texts that said R14 waits for its dry run (`robustness.NOT_RUN`; notebook 04, section 24 and Next) say it is
  priced and waits for its run; the README, pipeline.md and decisions.md (R14's row and its open question) carry its
  figures. 355 tests.

## 0.23.0, 29 Oct 2026

Notebook 04's part 4, the secondary horizons and the replications, and R14's scan of BigQuery's traces for the
withdrawals that failed, ready for its dry run.

- `analysis/replication.py`: beta at 1, 6, 24 and 72 hours on the primary sample, each at a bandwidth of twice its
  horizon; the replication on SparkLend's and Compound v3's lending pools together, each protocol's beside, with the
  design's rule against the primary beta; Compound v3's paused pools left out of their whole episode (D5_episodes),
  the check of 24 October; and the second look on every market's lending pools, for an Inconclusive outcome.
- Notebook 04, sections 25 to 29: the horizons' table and figure; the replication, with its power on the
  confirmatory window from the pilot's noise (69% at the smallest effect of interest); the paused pools (five
  pool-episodes in the confirmatory window); the second look; and what part 4 does not run (the response at every
  hour from 1 to 48, which D6_outcomes does not hold, and the prospective window).
- `failed.py` (R14): the calls, at any depth, to the Aave-family Pools and the Compound v3 markets with a
  withdrawal's selector that failed or whose transaction failed, in the months in which a lending or
  low-utilisation pool passed 95% utilisation (31 of 36), from `traces` with `transactions` and `receipts`. The
  names it reads in `traces` come from the table's metadata, and the revert data only with `--revert-data`.
  `ch1runs failed-withdrawals --dry-run` prices every month (free) and writes reports/bigquery/r14_dry_run.json.
  `bq.describe` names a record's fields (`leaves`).
- Docs: decisions.md (two rows; R14's open question, and a new one on the figure's horizons), the data dictionary
  (R14), pipeline.md, the notebooks' README and the README. Tests: R14's months, columns, dry run, cap, decoding
  and revert data, and its SQL on DuckDB (with sqlglot); the horizons scaling with their outflows, the
  replication's rule and the second look, the paused episodes. 355 tests.

## 0.22.0, 29 Oct 2026

The primary sample and H1-P's part in the decision, settled with the author before G2 from supplier counts and a
simulation that reads no outcome (docs/decisions.md, 29 October 2026).

- The primary sample: Aave v3's lending pools with 100 or more non-intermediated suppliers before entry, Core DAI,
  USDC, USDT and WETH and Prime WETH (`estimation.sample`; the panel's `few_suppliers`, from D6_pools). `keep_few`
  keeps the others, for the robustness check (β with every lending pool) and for H1-P. Power at the smallest
  effect of interest is 94% and the minimum detectable effect 0.78 times it (63% and 1.21 times with three times
  the noise in the worst 1% of hours), against 100% and 0.15 times with the three thin pools, two of which would
  carry 67% of β's precision.
- H1-P counts through its override alone, on every low-utilisation pool. Its equivalence is reported with the
  narrowest band its 90% interval shows (`Equivalence.band`), on all of them and on the three with 100 or more
  suppliers (`Result.h1p_few`), and `decide` marks the conditions it reads (`read`). With no response,
  equivalence at ±0.00173 would be shown 78% of the time on all eleven pools and 1% on the three; the override
  catches a response of that size 82% of the time, with false alarms 1.6% of the time.
- The robustness set's sample row is β with the pools of few suppliers, and the row without the USDS pools goes.
  A1's diagnostics (`robustness.shock_variance`, `variants.heavy_collateral`), the narrower groups' shares
  (`falsification.left_out`) and the power simulation (`power.Simulation(keep_few=...)`) follow the primary sample.
- The design: its sample, H1-P's part, hours of cover, and the reason for fixed-b critical values (β's precision
  over about 150 effective days, not a few hundred), with three rows in its deviations log. Notebooks 04 (sections
  2, 3, 6, 7, 12, 19, 20 and 22, and the notes), 03 (part 4: the primary sample, with the thin pools beside it in
  section 20), 02 (the flag and its count) and 01 (its notes on the thin pools). Docs: decisions.md (three rows;
  the open questions on H1-P's power, the primary sample and the bandwidth answered), the data dictionary,
  pipeline.md, the notebooks' README and the README. Tests: the sample rule and the pools of the simulation and the
  diagnostics; H1-P on every pool, with its band on the others. 341 tests.

## 0.21.0, 29 Oct 2026

Three choices for the registered analysis, settled with the author before G2, and the design's reason for fixed-b
critical values reworded (docs/decisions.md, 29 October 2026).

- Hours of cover, a moderator: spare cash over the median of the pool's daily withdrawals in the 90 whole days
  before, divided by 24 (`panel.hours_of_cover`; the loader's column, in place of D6_state's). The design's median
  hourly withdrawal is empty in every hour of Core DAI and Comet WETH and, where it is defined, made tiny by dust (a
  median cover of 18 years in Comet USDC); the daily median is defined in every hour of every lending pool but Prime
  USDS and Spark PYUSD. D6_state keeps the design's column, and a gap in it on 1 May 2025 and 2026 is recorded.
- Two-way clustering reports the largest of its formula's error and the two one-way errors (`inference.two_way`):
  in the blinded pilot the formula gives 0.00126, below the error by day (0.00173), which is now reported.
- The pre-shock placebo with utilisation 25 hours earlier, reported beside the one the override reads
  (`confirmatory.placebo(..., utilisation="t-25")`, `Result.placebo_lagged`).
- The design's Inference section: fixed-b critical values keep the test's size right at any bandwidth, and β's
  precision spreads over a few hundred days, not "about a dozen episodes".
- Notebooks 04 (sections 4 and 16) and 01 (its notes on hours of cover). Docs: decisions.md (four rows; the
  simulated options for H1-P's power and the supplier counts behind the choice of primary sample, both still open),
  the data dictionary, pipeline.md, the README. Tests: hours of cover by hand (the median day, one large withdrawal
  that leaves it be, a pool where most days have none), the placebo's lagged utilisation, the largest error. 340
  tests.

## 0.20.0, 28 Oct 2026

Notebook 04, part 3: the design's checks on the errors and the robustness set, rehearsed on the blinded pilot and
reported beside the decision rule; and A6 as the design writes it (docs/decisions.md, 28 October 2026).

- A6: an hour is left out from a freeze, a pause or a change to the pool's own supply or borrow cap to 24 hours
  after it ends (`excluded`; the cap changes from R04, `panel.cap_changes`); the panel's rule until now, the same
  around any configuration change R18 records, is the robustness check (`excluded_wide`). Decided with the author.
  In the pilot the sample goes from 16,511 to 16,791 pool-hours (100 hours excluded, after Core USDT's four cap
  changes, against 380), the smallest effect of interest from 0.00174 to 0.00173, and H1-P's power on the
  confirmatory window from 80% to 78%. Over the confirmatory window the rule removes 1.3% of Aave v3's lending
  pool-hours against the wider one's 8.8% (not the 2.4% given before). Notebooks 02 to 04 and `power.Simulation`
  follow.
- `ch1runs.analysis.inference`: the wild bootstrap over days with the null imposed (Webb's weights, 9,999 draws,
  each computed in the space of days rather than by refitting), two-way clustering by pool and day read against
  Student's t with one fewer degrees of freedom than pools (`t_quantile`), β without each episode (D5_episodes,
  newest first), and β's error at 24, 48, 96 and 168 hours with their fixed-b critical values.
- `ch1runs.analysis.robustness`: the robustness set, one change at a time (outcome, shock, sample, group,
  collateral left out), each on the pool-hours the sample rule keeps with it, a sample that cannot carry the hour
  effects reported rather than stopping the rest; A2's split of utilisation, within the pool-month, into its level
  at the month's first hour and the changes from borrowing and from supply; S1's variance left by the fixed
  effects and its effective days (A1), from D6_shocks alone; and the checks not run, with why.
- `ch1runs.analysis.variants`: S1 without each collateral that backs 10% or more of some lending pool's debt,
  recomputed by shocks.py's own code (equal to D6_shocks' S1 to 9 × 10^-16 with nothing left out), and ETH's
  realised volatility from its 5-minute returns; both decided with the author, and joined to the shocks before the
  blinding moves them (`load_panel(..., leave_out=..., eth_vol=True)`). `from_bar=True` adds the outcome timed from
  the 5-minute bar of the adverse move.
- On the Mac's data, blinded: notebook 04 runs in about 75 seconds; every β is noise and none passes 5%. What is
  real: β's standard error by day is 0.00173 (0.00165 by Driscoll-Kraay) and 0.00126 both ways, against a critical
  value of 3.18; at a week's bandwidth the interval is 12% wider; no episode falls in the pilot; without WETH among
  the collateral β's error doubles; ETH's volatility leaves only its products with U. S1 keeps 30% of its variance
  after the hour effects in the pilot and 40% in the confirmatory window (shocks alone), carried by about 50 and
  220 effective days.
- Docs: decisions.md (A6; the A1 set; A2's split; ETH's volatility; the checks' specifications; the open questions'
  numbers), pipeline.md, the READMEs. Tests: A6's rule (a cap change counts, a curve change only in the wider one)
  and the t quantile; S1 without an asset against shocks.py's code; ETH's volatility, moved with S1 by the
  blinding; the outcome from the 5-minute bar; the bootstrap against refitting each draw; two-way clustering by
  hand; the episodes and the bandwidths; A2's split; and the robustness set on the synthetic pilot, the
  confirmatory window refused before G2. 339 tests.

## 0.19.0, 28 Oct 2026

Notebook 04, part 2: the design's falsification tests, rehearsed on the blinded pilot and reported beside the
decision rule, which reads none of them (docs/decisions.md, 27 and 28 October 2026).

- `ch1runs.analysis.falsification`: good news (the favourable move and its product with utilisation); utilisation
  30 days earlier beside the current one; the placebo of collateral elsewhere, read on the WETH pools, with every
  pool's beside it; the rate gaps to the other two protocols and to Sky's savings rate, each also × S1, with β
  beside β without them, and a check with the outside rates themselves; β for the pure suppliers without the bots'
  wallets and without contracts, with what each leaves out; and β for each destination of the next 24 hours'
  withdrawals, read as out of lending less lending. SparkLend's DAI and USDS (the design placebo) and H1-S are
  listed as not run, with why.
- `ch1runs.analysis.elsewhere`: the placebo, from D4 and D5 alone: the adverse move, against the pool's asset, of
  the market's collateral that backs less than 1% of the pool's debt, weighted by what it backs in the market's
  other pools; 0 where not defined. Decided with the author: the design's set, the collateral that backs none of
  the pool's loans, is 0.2% of Aave Core's collateral in the confirmatory window and nil in the pilot.
- `panel.load_panel`: `elsewhere=True` joins the placebo to the shocks before the blinding moves them, so that it
  moves with S1 hour by hour and has no gap of its own; `destinations=True` adds the group's withdrawals of the
  next 24 hours by destination (D6_destinations), as shares of its balance at t.
- `estimation.fit`: no warning for an outcome that never moves (its t is left empty), and a plain stop when no
  regressor has variation left once the fixed effects are out (one pool alone under the hour effects).
- On the Mac's data, blinded: the notebook runs in about 50 seconds; every statistic is noise, and none is
  significant at 5% but one of the destinations (swap), as chance would have it. What the rehearsal does show bears
  on what the tests can tell apart, and three readings were decided with the author on 28 October 2026. The placebo
  moves with S1 in the stablecoin pools (correlation 0.61 to 0.84; 0.30 in WETH), so the main test reads it on the
  WETH pools, the stablecoin pools kept in the sample for the hour effects (on WETH alone those leave no
  regressor). Utilisation and its square explain 7% to 45% of the rival rate gap within pool-months and 42% to 60%
  of Sky's, so the registered gaps stay and a check with the outside rates themselves (1% to 14%) is the one read
  for yield-chasing. And 42% of the withdrawals go to unidentified addresses, 18% to swaps, so the destinations are
  read as out of lending (exchanges and held) less another lending venue, the rest reported, not read. The bots'
  wallets hold 0.01% of the pilot's pure balance, 3.0% of the confirmatory window's.
- Docs: decisions.md (the placebo's set; the other tests' specifications; the three readings of 28 October),
  pipeline.md, the READMEs. Tests: the basket and the placebo by hand, its blinding with S1, the WETH reading by
  hand, the destinations' sums over the next 24 hours and their statistic, U30's alignment, the rate gaps and the
  outside rates, what the groups leave out, the stop when no regressor is left, and every test on the pilot. 330
  tests.

## 0.18.0, 27 Oct 2026

Notebook 04, part 1: the registered test of H1 and its decision rule, rehearsed on the blinded pilot, with three
cases the design leaves open decided with the author (docs/decisions.md, 27 October 2026).

- `ch1runs.analysis.confirmatory`: the smallest effect of interest, read from the pilot; β's 95% interval (H1); H1-P's
  response at the low-utilisation pools' mean utilisation, φ + β × Ū, with its two one-sided tests against ±0.00174;
  the pre-shock placebo, equation (1) with its outcome-based terms taken 25 hours earlier; randomisation inference's
  p; the decision rule; and `check_window`, which runs nothing but the pilot before G2.
- `estimation`: the hours above 99% utilisation leave the sample (assumption A5, as the design reads; `keep_full`
  keeps them for the robustness check); a regressor with no variation left once the fixed effects are out is left
  out and named (`Fit.dropped`) instead of stopping the estimator; the coefficients' covariance (`Fit.cov`,
  `Fit.combination`); the fixed-b critical values, moved here from notebook 03.
- `power`: the same draws for a combination of the coefficients (`contrast`), the same rule for regressors with no
  variation, noise kinds for the low-utilisation pools (BTC, staked ETH; any pilot pool for one with none of its
  kind, `any_kind`), and the power of the two one-sided tests (`equivalence_power`, `equivalence_bound`).
- On the Mac's data, blinded: the rehearsal runs in about 35 seconds and ends Inconclusive, as noise must. H1-P's
  response in the pilot has a standard error of 0.00139, too large for equivalence ever to be shown there; on the
  confirmatory window, with the pilot's noise, the two one-sided tests at ±0.00174 succeed 80% of the time if the
  response is exactly zero, so H1-P caps how often the test can end in Support: an open question before G2.
- The A5 rule moves notebooks 02 and 03 a little (their hand-written sample rules follow it): 16,511 pilot
  pool-hours kept for equation (1); the power simulation's sample 138,627 pool-hours; the minimum detectable
  effect still 0.15 times the smallest effect of interest (0.29 to 0.42 under the sensitivities); β's precision
  over about 219 effective days. Without the thin pools power falls further than before: 93% (0.83 times)
  without the three under 100 suppliers, 81% (0.99 times) without the USDS pools at the confirmatory spread.
- Docs: decisions.md (four rows; H1-P's power and the placebo's specification as open questions), pipeline.md, the
  READMEs. Tests: the sample rule, the rule for regressors with no variation, the covariance, the fixed-b values, the
  placebo, the equivalence test, every branch of the decision rule, the contrast in the power simulation, and the
  whole test on a world with low-utilisation pools. 325 tests.

## 0.17.2, 27 Oct 2026

How near a moved shock may come to its own hour, now that the blinding counts its days in the hours with shocks
(0.17.1; docs/decisions.md, 27 October 2026). Nothing changes for the pools and windows analysed.

- `panel.blind_shocks` refuses a pool with shocks in fewer than 174 days of the window (`blinding.MAX_DAYS` +
  `blinding.CLEAR_DAYS`, 153 + 21): its shocks could wrap round to within three weeks of their own hours or, below
  153 days, to any distance, none included. `randomisation` refuses a blinded panel in which a pool lacks S1 in
  more than 9 days of the window, since some shift could bring part of it back near its own hours. Neither rule
  depends on the number. No pool of the classes lending and low utilisation is refused in the pilot or the
  confirmatory window; of the class neither, five are in the pilot and two in the confirmatory window.
- Said where it was not: a pool with gaps wraps round fewer hours than the window has, so in the pilot, whose
  first week has no shocks, the shocks that wrap round lie 23 days or more from their own hours, not 30, in the
  blinded panel and in randomisation inference alike (checked by simulation over every number and shift).
- Notebooks 02 and 03 read again on the number drawn again: the pilot keeps 16,512 pool-hours (each pool's first
  week has no shocks); β's standard error is 0.00166 and the shifts' 5% critical value 1.75 (0.00135 and 1.87 with
  the first number), and β's standard error is still rising at a 48-hour bandwidth; power is as before (minimum
  detectable effect 0.15 times the smallest effect of interest, 0.31 to 0.43 under the sensitivities). Docs:
  decisions.md (the rule, the bandwidth, the thin pools' power again), pipeline.md, the READMEs.
- Tests: the two refusals. 316 tests.

## 0.17.1, 27 Oct 2026

A flaw in the blinding, found and closed before any result was seen (docs/decisions.md, 27 October 2026).

- `panel.blind_shocks`: the shocks are moved within the hours in which each pool has them, its gaps staying where
  the data have them. Before, a gap moved with the shift, and its new place showed the secret number: a check of
  the pilot's dropped rows showed it on 27 October 2026. Where a pool has every shock in every hour, as most do,
  nothing changes. S1's 24-hour sum and the 24-hour volatility are computed again from the moved S1, so that no
  seam shows where the hours wrap round.
- `blinding.draw`: where the repository has a fingerprint but the data folder no secret, it stops instead of
  drawing a new number; a new number needs a reason (`redraw=`, `ch1runs blind --redraw REASON`), written beside
  the fingerprint it replaces.
- Tests: the blinded panel's gaps against the data's, and the guard on a new number. 314 tests.

## 0.17.0, 27 Oct 2026

The design's power simulation (notebook 03, part 4), on equation (1)'s estimator as a module.

- `ch1runs.analysis.estimation`: the sample rule, the hour and pool-month fixed effects taken out exactly in one step
  (the hour means, then a small system for the pool-month effects), least squares and Driscoll–Kraay errors; the
  code to be registered at G2. On the blinded pilot it gives what notebook 03's parts 1 and 2 give by hand
  (coefficients within 4 × 10^-16, standard errors within 5 × 10^-14).
- `ch1runs.analysis.power` (decided on 27 October 2026, docs/decisions.md): `Simulation` reads the realised S1 and
  utilisation of the confirmatory window from D6_state and D6_shocks only, never D6_outcomes, and keeps them inside;
  `draws` lays the pilot's residuals down a week at a time (pools without a pilot history borrow a pilot pool of
  their kind) and returns, per draw, what the noise adds to β and β's Driscoll–Kraay standard error, which give power
  at every β; `power`, `mde`; sensitivities with each pool's noise rescaled (`sd`) or made larger in the hours of
  the largest adverse moves (`stress`); `concentration` and `precision_by_pool`, where β's precision comes from.
- `panel.load_panel(..., shocks=False)`: the outcomes beside the state with no shock read at all.
- Notebook 03, part 4 (sections 14 to 20): the module checked against parts 1 and 2; the pilot's noise and how long
  it remembers itself; power for the design's sample; the widening rule; three sensitivities; where the precision
  comes from.
- On the Mac's data: power at the smallest effect of interest (β = 0.00174) is 100%, the minimum detectable effect
  0.15 times it, so the widening rule leaves the sample as it is (widened: 0.12 times). With the confirmatory
  window's spread of noise, 0.38 times; three times the noise in the worst 1% of hours, 0.31; the robustness
  outcome, 0.15 (0.42 with the confirmatory spread). β's precision spreads over about 211 effective days, and the
  two USDS pools carry 65% of it (without them: 0.52 times). Notebook 03 runs in about 100 seconds.
- Docs: decisions.md (the power simulation; its sensitivities; two open questions before G2), pipeline.md, the
  READMEs. 312 tests.

## 0.16.0, 27 Oct 2026

The pilot regression (notebook 03, parts 1 to 3) on the blinded pilot, and randomisation inference.

- `notebooks/03_pilot_regression.ipynb`: equation (1) on Aave Core's lending pools, October 2023 to March 2024,
  with S1 blinded. Part 1: the hour and pool-month fixed effects taken out by alternating projections
  (Frisch–Waugh–Lovell), checked against dummy variables on January 2024; the smallest effect of interest and the
  residual noise, for both outcomes. Part 2: the Driscoll–Kraay errors (Bartlett kernel, 48 hours) beside four
  others, the standard error by bandwidth, fixed-b critical values by simulation, and the interval's width
  against the smallest effect of interest. Part 3: randomisation inference.
- `ch1runs.analysis.randomisation` (decided on 27 October 2026, docs/decisions.md): `shift_s1` moves S1 and its
  24-hour sum by whole days, for all pools together, circularly within the window, and recomputes the terms with
  utilisation; `null_statistics` runs a statistic at every shift that leaves S1 30 days or more from its true
  alignment (D − 59 in a window of D days), using the blinding's secret itself while blinded and returning the
  values sorted; `p_value` and `critical_value`.
- `panel.shock_terms`: equation (1)'s shock terms, used by `load_panel` (same panel as before) and after a shift.
- `tools/simulations/shift_buffer.py`: what leaving out the shifts within 30 days of the observed alignment costs
  in size and power, on synthetic series.
- Notebook 03, part 2: the confirmatory window's hours are read from `config/study.yaml` (21,912; the 21,936
  written by hand was a day too many; the critical value is unchanged).
- On the Mac's data, blinded: the notebook runs in about 30 seconds; the 123 shifts' 5% critical value is 1.87,
  against 1.995 fixed-b, and β's spread across them equals its median Driscoll–Kraay standard error (0.00146).
- Docs: decisions.md (the shifts), pipeline.md, the notebooks' README, the README. 305 tests.

## 0.15.0, 26 Oct 2026

A robustness outcome, decided on 26 October ((b)) after notebook 01 showed that much of what is withdrawn comes back
within a day; the primary outcome is unchanged.

- D6_outcomes' `outflow_24h_kept_out`: the 24-hour outflow without what each wallet puts back. Each withdrawal counts
  net of the deposits the same wallet makes into the same pool after it, in its hour or the 24 hours after (each
  deposit to the wallet's earliest withdrawals still open, first in first out, once; `Events.put_back`), each
  wallet's up to its balance at t; empty where the 48 hours after t run past the data. Outcome rules 5.
- D6_state and D6_outcomes carry digests of their own (`panel.digests`): `ch1runs panel` rebuilds D6_outcomes alone
  ("built (outcomes only)") and leaves D6_state as it was frozen; D6_pools is rebuilt only when D6_state changes.
  The outcomes' manifest records, by pool, the month's withdrawals and what of them was put back.
- `qa panel` checks the new outcome (within [0, the 24-hour outflow], empty exactly where its window runs past the
  data), recomputes what was put back from D1 apart from the build in sample months, and tabulates how much of the
  24-hour outflow it keeps, by pool. On a copy of the Mac's data: 15 checks of 15 pass; in Aave Core USDC the pure
  suppliers' outflow keeps 38.5% of itself (1.12% of 2.90% a day).
- `ch1runs.analysis.panel.load_panel(..., outcome=...)` takes any of D6_outcomes' columns as `y` (the lags stay the
  primary outflow's), and says to rebuild D6_outcomes when the column is missing.
- Docs: decisions.md (the outcome, (b)), pipeline.md (data v2.1 and its freeze), the data dictionary, the README.
  302 tests.

## 0.14.0, 26 Oct 2026

Chunk 11 begins: notebooks to explore the frozen data, the blinding, and the blinded analysis panel.

- `notebooks/` (run in VS Code; `notebooks/README.md` says how): `01_explore.ipynb` looks at data v2.0 section by
  section (the pools, the market's size, utilisation, spare cash, rates, who supplies, the flows, who withdraws,
  the outcome, the shocks on their own, the episodes, where withdrawn money goes, the wallets), each chart with a
  note on how to read it and most with the table under it; a settings cell picks the pool, the window and the
  group. Who withdraws: the largest wallets from the ledger, net of same-transaction round trips, with the share
  they put back within 24 hours, the hour they withdraw at and their status, and the same for every lending pool.
  `02_blinding_and_panel.ipynb` draws the blinding's secret and builds the blinded panel of the pilot.
- `ch1runs.analysis` (`src/ch1runs/analysis/`): `data.py` (DuckDB views over the Parquet files, read in place;
  never the shocks, which `shocks_alone()` reads on their own), `style.py` (the charts' look and number formats),
  `blinding.py` (decision (b) of 26 October: a secret whole number of days, 30 to 153, drawn once and kept in
  `<data>/blinding/s1_shift.json`, its fingerprint in `docs/blinding_fingerprint.txt`; unblinding needs the tag
  `code-g2`) and `panel.py` (`load_panel`: the variables of equation (1), the fixed effects' keys, the exclusion
  of A6 and two flags, the shocks moved by the secret).
- `ch1runs blind` draws the secret (once) and `ch1runs blind --check` checks it against the fingerprint; neither
  needs the analysis packages.
- `requirements-analysis.txt`: the notebooks' packages (exact versions; python-dateutil as in the BigQuery
  client's lock, so the two share `.venv`), installed with `.venv/bin/pip install -r requirements-analysis.txt`;
  `.venv/bin/nbstripout --install` sets the git filter that keeps the notebooks' outputs out of git.
- Docs: decisions.md (the blinding, (b)), pipeline.md (chunk 11 and the module map), the data dictionary (the
  blinding's files), the README. 297 tests (the 7 of the analysis skip without its packages).

## 0.13.0, 26 Oct 2026

The data report for the freeze (G1).

- `ch1runs report` (report.py): `reports/data_report.md` and `.json`, from the QA reports, every table's
  manifest, the hand checks' worksheets and docs/decisions.md; it reads no table. How each of the design's eleven
  checks stands, with the QA checks that carry it; whether each QA report passes and is current (no file it
  checks built after it); the hand checks against their pass rules; the tables (files, rows, size, months, the
  code that built them); the open questions and known gaps; and whether the data may be frozen (it exits 1 until
  they may). docs/pipeline.md sets out the freeze: `qa all`, `report`, `checksums`, a git tag.
- `qa exposure` says how far the hand check of the largest collateral is filled in and whether its pass rule is
  met (no `no`, and a row with figures for each of Aave, SparkLend and Compound v3).
- Every QA report records when it was written (`written_utc`). 290 tests.

## 0.12.0, 26 Oct 2026

Decision (a) of 26 October on the MEV bots: the confirmatory sample stays the pure suppliers, and a falsification
test leaves out the wallets linked to the bots.

- `ch1runs bot-links` (bots.py): D6_bot_links, the wallets linked to the MEV bots `config/destinations.yaml` names:
  the bots, the accounts that sent the transactions creating them (each bot's new `creator`, from Blockscout,
  with the transaction), and funders, whose withdrawal was paid to a named bot or who sent the withdrawn token
  (or ether) to one in the block of the withdrawal (R12's windows, transfers and ether payments). A payment in a
  later block does not count: that is how makers of 1inch Fusion orders pay the bot that fills them (1,448 of the
  1,641 wallets that paid the bots, most once or twice), while the 103 wallets that paid one in the withdrawal's
  block carried 98.8% of the dollars sent to them.
- D6's group `pure_no_bots`: the pure suppliers without the bots and creators, and without each funder in the
  months in which it is known as one from another month (D6_state's `pure_no_bots_balance`; rows in D6_outcomes
  and D6_destinations). `ch1runs panel` and `ch1runs destinations` build D6_bot_links first and rebuild every
  month (panel rules 4, destinations rules 5); the panel now runs after `ch1runs transfers`.
- `qa panel` checks that D6_bot_links is current and reports the share of the pure balance the group leaves out,
  pool by pool, and the funders of each bot; `qa panel` and `qa destinations` check that the group is a part of
  the pure. `qa destinations` names hand-check rows with cells beyond the last column (a comma in an unquoted
  note). 285 tests.

## 0.11.1, 26 Oct 2026

- `ch1runs transfers --ether` stopped on March 2025 at a payment of ether that created a contract (a transaction
  with no recipient: 0.0002 ether, the only one among the 42,435 rows of the answers stored to March 2025).
  R12_ether_payments now keeps it, with `to_address` empty, and counts such payments in its manifest
  (`contract_creations`). The query and the stored answers are unchanged: no month is scanned again, and the
  months built before keep their files.
- `ch1runs destinations` classes ether that created a contract as `unidentified`, counted with the contracts not
  recognised (`unidentified_to_contracts`) but not listed among them (`unidentified_contracts`: it has no
  address), and not counted as not probed. Rules unchanged: no month built before held such a payment.
- `qa destinations`: a word in the hand check's `pattern` column other than the four the README names is reported
  apart (it counts against the pass rule, as before). 281 tests.

## 0.11.0, 26 Oct 2026

Decision 1a of 26 October: WETH paid out as ether is followed.

- `ch1runs transfers --ether`: R12's third scan, of BigQuery's `transactions` with `receipts`: for each withdrawal
  of WETH paid to an address that sent no WETH on in the transaction, the owner's own transactions that carried
  ether and succeeded, within the hour after it (R12_ether_windows, R12_ether_payments; the answers stored in
  `source/bigquery_transfers/hop=3/`, with the guards of hops 1 and 2: a free dry run, the budget, a job cap,
  recovered jobs). About 6 GiB a month expected.
- `ch1runs destinations` follows that ether for owners that send transactions themselves (R15's plain and EIP-7702
  accounts), first in, first out as for tokens: ether wrapped back into WETH is held, ether supplied through a
  gateway is lending (or `same_pool` for the withdrawal's own market); a contract's ether stays unobserved. The
  recipients of ether join the destinations `destination-probes` reads. Rules 4.
- `qa destinations`: R12's ether scan covers every month or none yet; from the endpoint, on a sample of 100
  withdrawals paid out by a gateway, the call names the owner as the ether's recipient (95% of those that can be
  read); `qa destinations` now opens the endpoint when `ETH_RPC_URL` is set. 279 tests (the query also on DuckDB).

## 0.10.2, 26 Oct 2026

Decisions 2a and 3a of 26 October (docs/decisions.md, second table).

- D6_destinations gains a seventh class, `same_pool`: what went back within the hour into the pool it was
  withdrawn from. `lending` now means another venue (another of the study's pools among them).
- `config/destinations.yaml`: converters at par (Spark's USDS–USDC PSM wrapper, Sky's DAI–USDS converter) and
  redemption queues (Lido's, Kelp's) count as `swap`; a new `named:` section names MEV bots (nine), bridges
  (USDT0, Ethena's USDe bridge, Plasma's vault), Sky's AllocatorBuffer and flash lenders, which stay
  `unidentified` and are counted by kind in each month's manifest, with collateral posted to the study's Comets.
- `qa destinations`: the unidentified by kind, the named kinds first; the hand check's `pattern` read by its
  first word, so a note may follow (`deposit: sweeps to Binance 14`). Rules 3: every month is rebuilt, offline.
  273 tests.

## 0.10.1, 26 Oct 2026

After the first full run of chunk 10 on the Mac's data (26 October).

- `qa destinations` failed two checks on the run, both the checks' fault: it asked for D6_state in the months
  before a market existed (Aave Prime and the newer Comets in 2023), where D6_destinations is empty; and it
  counted the 16,393 transfers to the zero address (burns) as going to addresses not probed. Those months are
  now passed over and counted; the zero address is known (still `unidentified`) and never probed.
- The manifests split what is `unidentified` by kind of address (contracts, accounts, the zero address), and
  `qa destinations` tabulates it: contracts can be named, accounts mostly cannot (rules 2: every month is
  rebuilt, offline).
- `config/destinations.yaml`: the venues and swap contracts that received the most among the contracts the run
  did not recognise, each checked on its Etherscan page: Fluid's liquidity layer, Morpho's bundler adapter and
  Mellow's strETH vault (lending); Velora's and KyberSwap's executors, Ekubo's core, a Maverick V2 pool and a 1inch
  swap contract (swap). 272 tests.
- docs/decisions.md: two open questions from the run, the recognisable contracts that fit none of the six classes
  (converters, redemption queues, bridges, MEV bots, Sky's allocator, flash lenders), and the trading bots among
  the pure suppliers.

## 0.10.0, 26 Oct 2026

Chunk 10 continues: where withdrawn funds go within the hour (the design's secondary outcome), decided on 24 to 26
October 2026 (docs/decisions.md, second table).

- `ch1runs exchange-wallets`: R12_exchange_wallets, the wallets exchanges publish, from the files in
  `<data>/reference/` (DefiLlama-Adapters' CEX adapters, read statically, Bitget's loop over EVM chains included;
  Binance's and Bybit's proof-of-reserves files), each with its file's SHA-256 and the time it was saved.
- `ch1runs destination-probes`: R12_destination_probes, one reading of every address that first received withdrawn
  funds (its code; a vault's, aToken's, cToken's, Comet's or pool's answers).
- `ch1runs destinations`: D6_deposit_addresses (an address that forwarded withdrawn funds to an exchange's wallet
  within a day) and D6_destinations, one row per pool, hour and group: what was withdrawn, net of round trips, and
  the parts that went to another lending venue, an exchange, a swap, stayed held, went elsewhere (unidentified) or
  were paid out as ether (unobserved). A withdrawal paid to a router is followed through the router first; each
  transfer counts once, the earliest withdrawal first, each up to its amount, the rest left for the next.
- `config/destinations.yaml`: the venues, routers and gateways no contract's answers reveal, each with its source.
- `ch1runs qa destinations` (reports/qa/chunk10_destinations.md): its inputs current, the classes adding up, the
  groups adding up to D6_state's withdrawals, every withdrawal followed, the blinding; tables in dollars by market
  and year and by group, the contracts not recognised that received the most, what went back to the study's own
  markets; and the hand-check worksheet `reports/hand_checks/d6_deposit_addresses.csv` (50 addresses, seeded,
  written once). 271 tests.

## 0.9.0, 26 Oct 2026

Chunk 10 begins: two changes to D6's outcomes, decided on 26 October 2026 (docs/decisions.md, second table).

- Same-transaction round trips are netted out: a withdrawal counts only net of what the same wallet deposits back
  in the same pool in the same transaction (and a deposit net of what it withdraws again), in every outcome, the
  hour's flows and the hours of cover. In the pilot window $172.8bn of the $173.3bn withdrawn from Aave Core's DAI
  pool was such loops; the uncapped 24-hour outflow of its pure suppliers had reached 540% of their balance.
  D6_state gains `withdrawn_round_trips`; D6_state and D6_outcomes go to rules 3, so `ch1runs panel` rebuilds
  every month.
- The design's 5-minute timing check: D6_outcomes' `outflow_24h_from_bar`, twelve shares per row, the k-th
  counting withdrawals from the hour's k-th 5-minute bar to the end of hour t + 24, each wallet's up to its
  balance; withdrawals are placed by their blocks' times (R13, now an input of D6).
- `qa panel`: round trips recomputed from D1 in sample months, no flow below zero, a table of what was netted by
  pool; the timing outcome never rising across the bars, the last at least the 24-hour outflow. 256 tests.
- docs/decisions.md: the destinations' six classes (the design's three, swapped, unidentified, unobserved), and
  an open question on the hours of cover, empty wherever the median hourly withdrawal is zero.

## 0.8.3, 26 Oct 2026

The supplier hand checks completed.

- `config/labels.yaml`: the five named wallets that waited for a source have one (ranks 83, 305, 310, 342 and
  349: Treehouse's tETH strategy, a vault; Index Coop's ETH2X token, a contract; Aave's Collector, already a
  treasury by the code; a Nexo wallet, an exchange; a wallet reported as compromised, plain), and ranks 109 and
  320 cite their Etherscan pages. 68 hand labels, printed again by `tools/hand_checks/import_labels.py` from
  the worksheet. The only changes of type are Treehouse's strategy (contract to vault) and the Nexo wallet
  (plain to exchange), which fall in the panel's groups as before, so D6's figures should not move; R15, D3
  and D6 are rebuilt from them (`ch1runs labels`, `positions`, `panel`).
- docs: chunk 10 holds the rest of D6 (where withdrawn funds go, the 5-minute timing) before the freeze;
  "registered" becomes "frozen" where it described the plan.

## 0.8.2, 26 Oct 2026

Housekeeping after the first hand checks of D4.

- `qa exposure` writes the hand check's worksheet (`reports/hand_checks/d4_largest_collateral.csv`) once and
  never overwrites it: it is filled in by hand. If D4's figures change, the new ones go to
  `d4_largest_collateral_current.csv` beside it and the report says how many rows differ. A pool with fewer
  than three collateral assets no longer breaks the CSV's columns. 253 tests.
- `tools/hand_checks/README.md`: `close` needs a source; `consistent` for a source that names the main
  collateral without figures; the check passes with no `no` and a row with figures for each of Aave Core,
  SparkLend and Compound v3.
- Nothing is registered or published while the work is under way (decided 26 October 2026): the gates are
  internal milestones recorded by git tags and the data's checksums, and one replication package goes to OSF at
  the end (README, "The replication package"; docs/decisions.md; docs/pipeline.md).

## 0.8.1, 25 Oct 2026

The decisions taken on chunk 9's results (docs/decisions.md, second table, rows 17 and 27 to 30).

- S2 is the design's band again: the debt pushed within 5% of liquidation (`s2`, from D4's `zone_in`); into
  liquidation is `s2_liq`, a robustness check with `s2_underwater`; `s2_oracle` and `s2_fill` follow the band;
  `zone_share` added beside `liq_share`. The reason for choosing into liquidation went with the corrections of
  0.8.0 (row 22). D6_shocks rules 3: `ch1runs shocks` rebuilds it.
- D6_pools: borrowing counts as on where the borrow cap allows $1m or more (LBTC out; rsETH and FBTC stay), and
  `fewer_than_100_suppliers` flags the pools a robustness check leaves out. The frozen rules govern the list
  (12 lending, 15 low-utilisation pools on the Mac's data); Sky's pools are not used (the design's 200-supplier
  minimum). `ch1runs panel` rebuilds D6_pools only.
- `qa shocks` checks the new columns. 252 tests.
- `tools/hand_checks/README.md`: how to make the design's hand check of D4, the largest collateral of the main
  pools on five dates against dated public sources (30 rows), and how to record it.
- Run on the Mac on 25 October 2026: `qa panel` and `qa shocks` pass.

## 0.8.0, 25 Oct 2026

Chunk 9: the asset returns D5 and the episodes, the exposure shares and near-liquidation debt D4, and the pool ×
hour panel D6, with its shocks kept apart from its outcomes.

- `ch1runs returns` (`returns.py`, `emode.py`): D5, one row per asset and hour, with market and oracle prices,
  returns and the gap between them, the exchange series that traces each asset within the hour and its 5-minute
  bars (D5_five_minute), dollar stablecoins' depeg, and whether the asset is material and usable as collateral
  (e-mode included); D5_episodes, the named episodes with the oracle incidents of the design's rule (14 and 2 on
  the Mac's data). Chunk 5's dollar prices read only the months they need (`prices_usd.py`).
- `ch1runs exposure` (`exposure.py`): D4, each pool's debt split across its collateral at 00:00 UTC by value ×
  threshold (e-mode's where it applies), and D4_near_liquidation, the share of each pool's debt entering the 5%
  band, liquidation and the underwater zone each hour, the day's positions valued at market prices at 00:00 and
  moved by the hour's returns (an hour without a market return moving by the oracle's; each borrower entering a
  zone once a day), and at the oracles' prices.
- `ch1runs panel` (`panel.py`): D6_state (state, suppliers by group, flows and mechanisms, exclusion flags),
  D6_outcomes (each group's outflows over 1 to 168 hours, capped at the balance at t and uncapped, the share
  withdrawing half, the net flow, outflow over spare cash, exits by borrowing) and D6_pools (the frozen pool
  rules, measured before each pool enters). `ch1runs shocks` (`shocks.py`): D6_shocks, S1 and its placebo, oracle
  and seven-day checks, S2 (into liquidation) with the band, underwater, oracle and fill versions, the 24-hour
  controls, own depeg and the 5-minute bar with the share of the move it times.
- D3 gains `pure_strict`, the status without the $1 floor (rules 2: `ch1runs positions` rebuilds D3 only).
- Checks: `qa returns`, `qa exposure`, `qa panel` and `qa shocks` (`qa_returns.py`, `qa_exposure.py`,
  `qa_panel.py`), the last two never reading each other's tables. `qa panel` makes three of the design's
  reconciliation checks: spare cash (within 0.01%), indexes and rates against the logs, and the published figures
  of February and April 2026 (all within 1%).
- Decisions of 25 October (docs/decisions.md, second table, rows 17 to 26): S2 into liquidation (set back to the
  design's band in 0.8.1), the outcome cohort and its cap, the share withdrawing, the net flow, the blinding by separate
  tables, S2's computation corrected, the fill versions for unpriced assets, the pool list and the supplier count
  measured before entry, the 5-minute bar where it is founded, and details of the moderators. Known gaps added:
  what ezETH's missing price does to the shocks, thin pools in S2, SparkLend DAI's tokens beyond its accounts, one
  index update without a log. Open: S2's line and where the frozen pool rules differ from the design's table.
- Tried on the Mac's data on 25 October 2026 (docs/pipeline.md): every check of chunk 9 passes; the trial found
  and fixed S2's midnight reset, every month's first hour without balances, Compound v3 balances at the stored
  index, shocks rows before listing and S1 at zero on days a market had no shares.
- 252 tests (22 new for chunk 9, in `tests/price_world.py`, `exposure_world.py` and `panel_world.py`: the
  returns, episodes and e-mode; the shares, zones and their versions; the panel's state, outcomes and pools; the
  shocks; and the four checks).
- docs/decisions.md: the decisions of 25 October for chunk 9 (second table, rows 8 to 16): Sky's accounts and
  the markets' treasuries out of the pure suppliers and the outcome; vaults and other contracts kept, with a
  check that drops them; outflows carried by group, levered wallets' net withdrawals a secondary outcome; D4's
  pro rata backing at 00:00 UTC and oracle prices; each R12 transfer counted once; the exchanges' published
  wallet lists, with 50 forwards checked by hand; ether after WETH withdrawals reported as unobserved; the
  5-minute check timed by blocks; episodes of oracle divergence by rule (5% below the oracle for six hours in a
  row, material collateral). Row 6 revised: the $1 floor logged as a minor deviation, the design's check as run,
  the status without the floor to come with chunk 9. No code changed.

## 0.7.0, 25 Oct 2026

Chunk 8: the Compound v3 debt, the position spells D2 and the wallet status D3, with the design's pure-supplier
status (A4) and its check.

- Compound v3 debt account by account (`comet_debt.py`, built by `ch1runs ledger` after the supply ledger): a
  Withdraw borrowed what it did not take from supply, a Supply repaid what it did not add to it (all of the debt
  when a supply Transfer follows), an AbsorbDebt wiped the debt, and a transfer of base whose sides differ moved
  debt; each change at the hour's replayed borrow index (R07's at the hour's last accrual; a line between R07's
  reads when no replay ends within 10^-9 of them). Transfers with no Transfer on their debt side are kept as
  amounts no account holds, per market. Tables `D1_comet_debt`, `D1_comet_debt_state`, `D1_comet_debt_totals`,
  beside D1, which is not rebuilt (R15 stays as it is). `ledger_comet._replay` also returns the borrow index
  along its path.
- `ch1runs positions` (`positions.py`, then `wallet_status.py`): D2, one row per wallet, reserve and stretch with
  nothing changed, from D1's balances after each transaction, R02's collateral flags and e-mode, D1_comet_debt and
  R06's collateral events (the 2022 market's own collateral sales left out), cut at month ends and chained month
  to month (`D2_state`); then D3, runs of hours per wallet from `state_start`: debt of $1 or more across the eight
  markets at the hour's start, in the 24 hours and the 30 days before (`pure` = none in 24 hours), Morpho Blue
  debt in the 24 hours before (a flag), R15's label and the hour of the first supply in any market. Debt is valued
  at the oracle prices and indexes of R05 and R07 at each transaction that changes it; two months before
  `state_start` are read for the windows.
- `ch1runs qa positions` (`qa_positions.py`): D2 built and chained without problems; the positions open at every
  month's end equal to the ledger's, exactly; Compound v3 collateral equal to R07's totals at every hour (but for
  the market's own, which may change only across an absorption or a sale) and debt within 10^-5 of R07's total
  borrow base; D3 current and consistent; from the endpoint, 30 Aave-family wallets and 20 Compound v3 accounts at
  month ends against D2 (scaled balances, collateral and borrowing flags, e-mode; `userBasic`, `userCollateral`),
  and the pure-supplier status both ways on 100 wallet-hours (pure: under $1.50 at the hour and 12 and 24 hours
  before; with debt: at least $0.50).
- Decisions of 25 October (docs/decisions.md): the $1 floor on debt in A4 (for the supervisors with row 5 of the
  24 October table), tenure from the first supply in any of the eight markets, Morpho Blue debt as a flag, D2's
  added fields, the Compound v3 debt beside D1.
- Tried on the Mac's data on 25 October 2026 (docs/pipeline.md): all offline checks pass; 43,545 of the 67,580
  Aave-family suppliers above $1 at the end of September 2026 were pure, with 25.8% of the $34.0bn supplied.
- Run `ch1runs ledger`, `ch1runs positions`, then `ch1runs qa positions` (with the endpoint). Run on the Mac on
  25 October 2026: every check passes, the endpoint samples included (docs/pipeline.md, "First run").
- 230 tests (seven new: the Compound v3 debt against the model of comet_sim; D2 from the Aave and Compound
  models, with collateral flags, e-mode and collateral; D3 in a world written by hand, `tests/status_world.py`;
  and the checks, with a fake endpoint that answers from D2).

## 0.6.9, 25 Oct 2026

Chunk 6's last table: R12's transfers out of withdrawers' wallets, from BigQuery's token transfers, for the
secondary outcome on where withdrawn funds go and the decision of 24 October on exchanges' deposit addresses.

- `ch1runs transfers` (`transfers.py`): for every withdrawal of the ledger (D1) from `state_start`, timed by R13,
  the withdrawn token's transfers out of the owner's wallet within the hour after it, and, when the funds were
  paid to another address, that address's transfers of them later in the same transaction; then, for the
  addresses the funds reached, their transfers of the token within a day of their first two receipts in the
  month (not for an address more than five owners' funds reached, a hub, nor for the study's lending contracts).
  Four tables, by month: `R12_withdrawal_windows`, `R12_withdrawal_transfers`, `R12_forward_windows`,
  `R12_forward_transfers`.
- One query, run twice a month on `token_transfers` (hop 1, then hop 2, which needs hop 1's answer and the
  previous month's): eight columns, not the transaction hash; the windows go as packed query parameters (at
  most 5.2 MB in the busiest month's first scan, measured on the Mac's D1). Every window returns its first
  transfers (100 a withdrawal, 10 a forward window) and one more, so a window cut short is marked. bq.py's guards
  apply: a free dry run of every month, the command's budget, each job capped at its estimate plus 10%, the job
  log, rows fetched free from a job that ran if their download failed, `--max-gib` for a free TiB. Answers are
  stored (`source/bigquery_transfers/`) with the hash of the windows they answer: a change in D1 or R13 that
  moves no window costs nothing, and `--force` rebuilds the tables free.
- `ch1runs qa transfers` (`qa_transfers.py`): every month built from the current answers and inputs; every
  withdrawal timed by R13; and a sample of windows a month of each kind read again with `eth_getLogs`, which
  must give the same transfers, recipients and amounts as BigQuery, both ways.
- Not followed: ether. WETH paid out as ether (WETH gateways, Compound's bulker) leaves no token transfer; in D1 a
  third of WETH withdrawals by count, about 9% by amount, went that way or through similar contracts
  (docs/decisions.md, 25 October, and open questions).
- Run `ch1runs transfers --dry-run` first (free), then `ch1runs transfers` (with `--max-gib 1000` on a free
  project), then `ch1runs qa transfers`.
- 223 tests; the query itself is also run on DuckDB, translated from BigQuery's dialect by sqlglot, when both
  are installed (`pip install duckdb sqlglot pytz`; skipped otherwise).
- `tools/hand_checks/`: the three scripts that ranked the 500 largest suppliers, wrote their worksheet and turned
  the filled worksheet into 0.6.8's hand labels, kept as run (paths now from the environment; the worksheet is
  never overwritten; the import prints its list unless `--write`), excluded from the lint.
- Run on 25 October 2026: 835 GiB in 72 scans, about $5.10 at list price; `qa transfers` passes (docs/pipeline.md,
  "First full run").

## 0.6.8, 25 Oct 2026

The hand checks of the 500 largest suppliers (chunk 8's manual part, done on 25 October 2026 in
`reports/hand_checks/top500_suppliers.xlsx` in the data folder) enter R15.

- `config/labels.yaml` lists 63 hand labels: the 56 wallets the checks named, and 7 whose type they corrected
  without a name (439 of the 500 remain unknown, which the worksheet records). Each has its source. Five named
  wallets wait for a source (ranks 83, 305, 310, 342 and 349). Ethena's wallet in Coinbase Prime's custody (rank 1)
  is entered as `treasury`, not `exchange`: it is Ethena's own, and only an exchange's wallets count as an
  exchange's among the destinations of withdrawn funds.
- A hand label names the owner and no longer replaces what the code says: it sets an owner's kind (`exchange`,
  `treasury`, `d3m`, `liquidity_layer`) for every stretch of the address, may make a stretch of contract code
  another kind of contract (a vault, a proxy wallet), and leaves a stretch without code `plain` and a delegated
  one `eip7702_delegated`. Its detail comes first, the code's own after it. 28 types the checks gave were not
  entered for that reason: 11 delegated accounts, 10 contracts and 3 proxy wallets called plain, 2 accounts
  without code called Safes, and one account without code and one proxy wallet called delegated; their names are
  kept.
- Run `ch1runs labels` (only the labels table is rebuilt, no calls), then `ch1runs qa labels`.
- 209 tests.

## 0.6.7, 23 Oct 2026

A fix for R15's pace on Infura, found on the run of 0.6.6: with `RPC_MAX_RPS=5` the pace fell to one call every
2 s within minutes and stayed there (a month took an hour and a half), and nothing said how far it had got.

- The code probe sends 10 calls a batch: 800 Infura credits in one request, more than the 500 a second the free plan
  allows, so Infura refused such a request however long the client waited. The client sent it again whole, and
  halved its pace at each refusal, down to its floor. A request now carries no more than a second's worth of calls
  at the current pace (5 at `RPC_MAX_RPS=5`), a batch refused with HTTP 429 is split rather than sent again whole,
  an error inside a batch answer saying a call was refused as too fast slows the pace (and is logged only in
  detail), and the pace climbs back by a quarter after 100 calls without complaint (500 before). Against a
  simulated Infura (500 credits a second, 80 a call) the client keeps about 5 calls a second, with up to 2
  refusals in 400 calls, whether `RPC_MAX_RPS` is 5, 10 or 20; 0.6.6 fell to 0.5 a second and failed.
- Progress: locating changes logs how many months are left; for each month the wallets changed and the calls the
  day starts take, then the searches between events and about how many calls they take; a line a minute with the
  calls so far and their pace; and, when the month is written, its changes, calls and time, and the months left.
- Every probe answer is kept as it comes (`source/R15_probe_answers/month=YYYY-MM.csv`) and taken from there when
  the month is run again, so a run stopped part way, by Ctrl-C or by the daily limit, loses nothing. The file goes
  once the month is written.
- 208 tests.

## 0.6.6, 23 Oct 2026

A fix for R15, found on the first run: locating the changes of code used far more calls than estimated, and each
time Infura's free daily allowance (3 million credits, 37,500 eth_calls) ran out within a month of locating, the
month's work was lost.

- Most "changes" were none. EXTCODEHASH is 0 for an account that does not exist and keccak256("") for one that
  exists without code, so every new address that came into existence during a month counted as a change of
  code, and was located to the day and the event: 49,251 of the 64,001 rows of R15_code_changes on the stored
  data, and most of the calls. No code is now one value. The 39 months already built are rebuilt from their own
  rows, with no call: they keep 14,732 rows, the others being no change, and 18 rows of new accounts that set
  and revoked a delegation within the same month, which a build from scratch does not see either (a change
  undone within a month is not seen; now in the docs). Locating a month's changes takes about half the calls it
  did in September 2025, and a quarter in October.
- The RPC client mistook Infura's answer to a batch sent too fast (error objects with no id or envelope) for
  answers it could not match, and switched to one call at a time for the rest of the run. Such an answer is now
  read as the error it is: a used-up allowance stops the run, and a throttle halves the pace (down to one call
  every 2 s, back up by a quarter after 500 calls without complaint) and the batch goes again; a call refused
  twice goes alone. A single call answered so is retried the same way. Warnings now quote what the endpoint
  answered, with anything that could be a key blanked.
- A probe that the endpoint keeps failing is no longer split into ever smaller probes: once a failure that
  retrying could not fix reaches a single address, or 20 single-address probes fail in a row, the run stops (and
  carries on from that month next time).
- README: R15 needs some 40,000 to 55,000 calls in all, 3 to 4.5 million Infura credits; with Infura's free plan
  set `RPC_MAX_RPS=5` (500 credits a second, 80 an eth_call). A run stopped by the daily limit resumes from the
  month it stopped in.
- 205 tests.

## 0.6.5, 23 Oct 2026

A fix for R18's titles, from the first run of 0.6.4. It read about 300 of the 810 texts, then slowed to a few a
minute while failures climbed. trustless-gateway.link could not be reached from the network the run used (it
served nothing, and every failure shows a ConnectError), 4EVERLAND served 43 and timed out on others, and Pinata,
which served the rest, began to answer 429 after about 250. The client capped every rest at a minute and kept its
pace, so Pinata kept refusing.

- A 429's Retry-After is honoured in full, or 30 s if it gives none; a gateway that asks for more than 15 minutes
  is left out of the run, with the time it may be asked again. Each new rest halves that gateway's pace (two
  requests a second at first, one every 30 s at the slowest), and 20 answers in a row speed it up by half again.
  A text is asked of a gateway that refuses up to six times, each after its rest, so a slowdown no longer fails
  texts.
- A gateway that cannot be reached five times in a row is left out of the run. One whose next request is more than
  5 s off is asked after the others, so a resting gateway does not hold back those that answer. Once every
  gateway is left out, the step stops, and the texts not yet asked wait for the next run rather than being failed.
- `config/governance.yaml` lists an IPFS node of one's own first (`http://127.0.0.1:8080/ipfs/`, Kubo's or IPFS
  Desktop's gateway): it fetches each text from the network itself, with no public service's limit. Such a node
  gets 20 requests a second and 120 s to answer; where none runs, it is left out after five refused connections,
  which take no time. The other gateways now have 30 s rather than 15.
- Six texts at a time (four before). The progress line gives the time left at the pace so far.
- `--retry-titles` asks again only for the titles that failed, not for texts that have no title or contracts that
  have no `description()`; those answers cannot change.
- 198 tests.

## 0.6.4, 23 Oct 2026

A fix for R18's titles, found on the first run: the eight Aave proposal texts read through ipfs.io in 51 minutes
all failed, and nothing was printed meanwhile. A read could take minutes: four attempts of up to 30 s each, with
waits of up to two minutes between them when the gateway asked for one (Retry-After). The IPFS Foundation now
limits backend requests to ipfs.io and dweb.link, and points clients that check what they get to
trustless-gateway.link.

- Aave's texts are now read as raw IPFS blocks (`?format=raw`) and kept only if their SHA-256 is the proposal's
  `ipfsHash`, or, from a gateway that sends the file instead, if the file's one-block encoding has it; a text of
  several blocks is followed link by link. No gateway has to be trusted, so several are tried in turn:
  trustless-gateway.link, Pinata's public gateway (Aave's tooling pins each text there) and 4EVERLAND's. ipfs.io
  and dweb.link share trustless-gateway.link's servers and limits, so they are no longer listed. The encoding was
  checked on IPFS's own examples and on Aave v3 proposal 300, whose text, as BGD's governance cache holds it,
  gives the CID of its on-chain hash.
- Four texts at a time, at most four requests a second to any one gateway. A 429 rests that gateway for its
  Retry-After (at most a minute, logged) before two more tries; a timeout (15 s) or any other answer moves on to
  the next gateway at once.
- A start line with the counts and gateways, then a progress line every 50 titles or 30 seconds, and a save every
  50. Once 25 texts in a row have failed on every gateway, the rest wait for the next run, and the warning gives
  the last failure. Each failure records what every gateway answered, and `qa governance` lists the most common.
- `config/governance.yaml`: `ipfs_gateways` (a list) replaces `ipfs_gateway`, which is still read.
- Proposals: the 37 Ethereum payloads that `qa governance` listed as sent by no proposal (November and December
  2023) were Governance v2.5's, sent by Aave v2 proposals through `forwardPayloadForExecution`, which emits no
  PayloadSent. A v2 proposal's payloads (on every chain) are now read from the calls it was created with, and a
  payload that no proposal names is linked to the proposal executed in the transaction that queued it, when that
  transaction executed only one. On the stored events every one of the 423 executed Ethereum payloads now has its
  proposal (36 by the calls, one, payload 42 through v2 proposal 416, by its transaction). The 32 payloads queued
  by a transaction that executed two to four proposals all have their PayloadSent, which agrees with one of them.
  Three were forwarded by two v2 proposals each, of which one executed them; both are listed.
- Run `ch1runs governance --retry-titles`: only the titles are fetched (the earlier steps are complete), and the
  proposals are rebuilt with them and the new links (with `--no-titles` too). The eight failures of the first run
  are tried again.
- 193 tests.

## 0.6.3, 23 Oct 2026

A fix for R18, found on the first run: 36 of the 236 notes of Sky's pause from August 2022 on (spells scheduled
and cast between August and December 2022) carry call data whose inner `fax`, the 4 bytes of `execute()`, is padded with bytes of
code rather than zeros, which the strict ABI decoder refused, stopping `ch1runs governance` after its logs were
fetched.

- The pause's notes are now read by the call's fixed head words (the spell's action, its tag and its earliest
  time), which do not depend on that padding; the action must equal the note's own `foo` topic, or the note counts
  as a decoding error. On the stored logs all 7,250 governance events decode, none unknown, and the 200 clean pause
  notes give the same values as before.
- A dry run of the rest of the build on the stored logs and tables (with block times from R01) left 20 of 2,849
  configuration changes unidentified, 13 of them rate changes. 19 were sent to Safe's MultiSendCallOnly by a few
  accounts in Aave Core and Prime, November 2024 to June 2025. The batching contract only relays the calls it is
  given, so such a transaction is now classified by the targets of its calls: their list is read once from the
  transaction's input (`source/governance_batches.parquet`) and matched against the actors. If the Risk Council's
  Safe is among them, the change is the steward's. `qa governance` lists the targets of any batch still unnamed.
  Safe's batching contracts (MultiSend and MultiSendCallOnly, 1.1.1 to 1.5.0) are in `config/governance.yaml`
  with their source.
- The other was Compound v3 USDC's set-up in August 2022 through its proxy admin. The launch rule now counts each
  Comet's proxy admin, which its proxy's AdminChanged event names, among the market's own admin contracts.
- Run `ch1runs governance` again: the logs are kept, and the build carries on from decoding.
- 187 tests.

## 0.6.2, 23 Oct 2026

Chunk 6 continues with R15: wallet labels. It needs the ledger (D1, chunk 7) and R06; nothing built before needs
rebuilding.

- R15 (`ch1runs labels`, `ch1runs qa labels`): every wallet that held a position, each owner in D1 and each
  account with a Compound v3 position in R06, is labelled over time from its code.
- Code is read by a deployless eth_call: a 69-byte constructor sent with no `to` returns, for up to 380
  addresses, each one's EXTCODEHASH and the first 32 bytes of its code. Where an endpoint refuses calls without
  `to`, it runs from an empty address given the probe's code by a state override (1,000 a call). The bytecode was
  run in py-evm (Prague) against accounts with no code, contracts, a minimal proxy, an EIP-7702 designator and a
  missing account, and its 380-address answer fits EIP-170. Both forms are tried against eth_getCode on known
  addresses before use.
- Each wallet is read at every month start from the month of its first event to the one after its last. A
  change is located to the day by that month's day starts and, where the wallet had events that day, to the
  event by a binary search over them. A sample of reads is compared with eth_getCode.
- Each stretch of contract code is asked what it is (Multicall3). Safe: VERSION(), getThreshold(), masterCopy()
  against Safe's singletons. Proxy wallets: Maker's DSProxyFactory, Instadapp's InstaList. ERC-4337: entryPoint()
  against the EntryPoints. ERC-4626 vaults: asset(), totalAssets(). EIP-7702 designators are labelled with
  their delegate, and minimal proxies with their implementation.
- Treasuries are taken from D1's treasury mints, D3M and the Liquidity Layer from `config/markets.yaml`, and
  hand-checked labels from `config/labels.yaml`, which come first.
- `config/labels.yaml`: Safe's singletons (safe-deployments 1.37.65), the EntryPoints (viem 2.57.10), the two
  registries, and an empty list for hand-checked labels, all with sources.
- docs/decisions.md: two entries for the design's deviations log (how code is read over time; how kinds are
  named), and an open question for chunk 8 (naming the unnamed contracts).
- 185 tests.

## 0.6.1, 23 Oct 2026

Chunk 6 continues with R18: governance actions and the incident list. It needs R04, R06 and R13, already
built; nothing built before needs rebuilding.

- R18 (`ch1runs governance`, `ch1runs qa governance`): the logs of seven governance contracts, read once
  over the whole hour index with topic filters. These are Aave's Governance v2, Governance v3's core and
  Ethereum's payloads controller, Compound's GovernorBravo and the Compound Governor, Sky's pause (the
  anonymous LogNote of each spell scheduled and cast) and Spark's StarGuard. From them: every event with
  its block time; every proposal, payload and spell with the time of each step and its title (Aave's from
  IPFS, Compound's from the description, a spell's or Spark payload's from `description()`); and the
  markets and reserves changed by the transaction that executed it. Titles are saved as they come; a
  gateway that fails ten times in a row is left until the next run (`--retry-titles` tries the failed ones).
- R18_config_actions: every transaction that changed a market's configuration (R04; Compound v3's
  configuration events and pauses, R06), with its caller type. The type is `vote` when a decision was
  executed in it, whoever sent it. Otherwise it comes from the target or sender, matched against the named
  accounts in `config/governance.yaml` (`steward`, `risk_oracle`, `guardian`, `automation`, `deployer`,
  each with its source and confidence); a market's own admin contract called directly at its launch counts
  as `deployer`; anything else is `unknown`. Interest-rate changes are flagged. `qa governance` requires
  every one to have a known caller, and lists the busiest unidentified callers to name.
- `config/governance.yaml`: the contracts, and 19 accounts with their sources. One of them is Compound v3's
  pause guardian, set in every Comet's configuration (found in R06_comet_config_logs).
- `config/incidents.yaml` and R18_incidents: eight incidents, coded by a rule stated at the top of the file
  (ezETH's depeg, Radiant, Bybit, the crash of 10 October 2025, Balancer v2, Stream and Elixir, Aave's
  wstETH oracle, Kelp's rsETH bridge). Each has a start to the minute, at least two sources, and the
  studied markets directly exposed. Where there is one, it also names its first transaction on Ethereum;
  the build reads that transaction from the endpoint, and `qa governance` requires it within an hour of the
  start. A source's date is optional (some pages show none), and an unknown market key stops the
  configuration from loading.
- docs/decisions.md: three entries for the design's deviations log (R18's sources, the caller types, the
  rule for incidents), and three open questions (hours in which withdrawals were paused; oracle parameters
  outside R04 and R06; borrowing against rsETH in Compound v3 after the exploit).
- 180 tests.

## 0.6.0, 22 Oct 2026

Chunk 6 continues with two tables that need only the chain: Morpho Blue's borrows (R19), for the
pure-supplier check, and USDC and USDT issuance (the issuance part of R12), for the net-issuance control in
the stablecoin pools. Nothing built before needs rebuilding.

- R19 (`ch1runs morpho-borrows`, `ch1runs qa morpho`): Morpho Blue's CreateMarket, Borrow, Repay and
  Liquidate events, fetched month by month with a filter on topic0 from its deployment block (found by
  searching `eth_getCode`). One row per borrow, repayment or liquidation, with the signed change in the
  borrower's borrow shares: only these events move them, so every position is exact without an index. Also
  the markets' parameters and, at every month's end, the contract's totals for every market and the
  positions of 25 of the month's borrowers (drawn by hash). `qa morpho` requires the shares from the events
  to equal the contract's exactly, so a log the endpoint failed to return fails it.
- R12, issuance (`ch1runs stablecoin-supply`, `ch1runs qa issuance`): USDC's Mint and Burn and USDT's
  Issue, Redeem and DestroyedBlackFunds from January 2023, with each token's total supply read at the first
  and last boundary of every month; `qa issuance` requires mints less burns (and destroyed funds) to equal
  the change exactly.
- `config/sources.yaml`: Morpho Blue's address and the two stablecoins, with sources.
- docs/decisions.md: two entries for the design's deviations log, and an open question for chunk 9 (how to
  recognise exchanges among the destinations of withdrawn funds).
- 174 tests.

## 0.5.1, 22 Oct 2026

After the first full run of chunk 7 (0.5.0, on the Mac): sharper Compound v3 checks, and the faults they
found fixed; a top-up by router for the hand audit; and pools charging more than 1% no longer set prices.

- Compound v3, the ledger: an upgrade of the market within the hour (R06's configuration table) switches the
  replay of Comet's accrual to the curve R07 reads at the hour's end, as the contract applies the new curve
  from its first accrual after the upgrade; an index after such an upgrade is marked exact only if the replay
  then ends on R07's index, and an hour's last accrual always takes R07's own index. On 9 May 2025 USDT's index
  after an upgrade that changed its curve had been taken from the old curve (9.3 x 10^-7 off, marked exact).
- Compound v3, the ledger: Comet's first implementation (USDC, August and September 2022) emitted no Transfer
  for the supply an absorption left the borrower; it is now taken from what R07's total supply base gained over
  the hour (four absorptions, $2.68 to $8.02; with two in one hour, the one whose collateral at its liquidation
  factor covered the debt). R06's configuration table and R07's collateral table join the inputs that chain
  the months, so `ch1runs ledger` builds every Compound v3 month again.
- Compound v3, `qa ledger`: from one hour to the next the gap to R07's total supply base may move by no more
  than the error the ledger declares for the events in between (`error_allowance`, a new column of
  D1_hourly_totals), and the gap must stay within 10^-6 of it (was 10^-5). Both were fixed before the run's
  USDC and WETH results were read. The run had shown USDC up to 2.7 x 10^-6 apart and two balances below zero;
  rebuilt with 0.5.1 on the same data, every market's hourly moves are within their allowance, the largest gap
  5 x 10^-10 (USDC), and no balance is below zero.
- Hand audit: `ch1runs ledger-audit` adds `reports/ledger/attribution_audit_routers.csv`, enough more routed
  withdrawals of each of the ten routers that carried the most to have five of each checked (18 rows on the
  real data), drawn beside a random sample that already exists; `qa ledger` has a second attribution check.
- Prices (chunk 5): a pool charging more than 1% a swap sets no price and does not count against an hour
  declared without a market. 56 of the 139 Uniswap v4 pools kept charge more; one charging 40% would have
  priced rsETH at 0.77 ether at 22:00 UTC on 29 June 2026. The rsETH entry of `no_market` in
  config/prices.yaml is corrected (its pools and figures, by the new rule). Run `ch1runs qa prices` again.
- docs/decisions.md: four entries for the design's deviations log.
- 167 tests.

## 0.5.0, 22 Oct 2026

Chunk 7: the ledger of balance changes (D1), its checks and the sample for the hand audit.

- `ch1runs ledger` builds D1 month by month for Aave Core, Aave Prime, SparkLend and the five Compound v3
  markets: one row per change in a wallet's balance, with its channel, the scaled change, the index, the
  balance after the transaction, the counterparty, the contract the tokens were routed through and the
  transaction's sender (R13). Beside it: hourly totals by token, every balance at each month's end, and each
  token's implementation eras with the rounding applied (data dictionary, D1). No endpoint is called.
- Aave family: debt tokens as well as aTokens, from each reserve's listing. The rounding of each
  implementation era is found from the events (Aave v3.5, 7 August 2025, changed what token events report),
  every event's balance increase is checked against the ledger's own balance, GHO's discount is burnt, and
  from AIP 308 (1 September 2023) a full repayment of GHO burns the whole balance (before it, it could leave a
  unit, as the data show).
- Attribution: aTokens are followed through any number of contracts within a transaction. A withdrawal is the
  wallet's whose balance fell, a deposit passed on is the final holder's, and a liquidation is never netted.
- Compound v3: supply principals from the Transfers with the zero address. Between R07's hourly reads Comet's
  own accrual is replayed from R07's indexes, totals and rate curve, and checked against R07's next index.
- `extraction.comet_state_start: 2022-08-01` (config/study.yaml): R07 now starts at Compound v3's launch, since
  every principal depends on the index since then; `comet-state` reads the months it lacks (about 20,000
  calls).
- `ch1runs qa ledger` (reports/qa/chunk7_ledger.md): every month built from its current inputs; scaled aToken
  supply and variable debt equal to R05's at every hour, exactly; no balance-increase mismatch, unmatched
  Mint or Burn, or balance below zero; Compound v3 within 10^-5 of R07; and the hand audit. `ch1runs
  ledger-audit` draws its 100 routed withdrawals (reports/ledger/attribution_audit.csv, with instructions).
- `make chunk7` runs `comet-state`, `qa comet`, `ledger`, `qa ledger` and `ledger-audit`.
- Tried on a copy of the real data before release (22 Oct 2026). Aave Core, Aave Prime and SparkLend:
  1,692,814 reserve-hours of supply and as many of debt equal to R05's, with no problem of any kind (v3.5 found
  at block 23,088,584; one month built twice). Compound v3 USDT, wstETH and USDS: 86% to 92% of their hours with
  events replayed exactly, the principals within 6 x 10^-9 of R07's total supply base. USDC and WETH need R07
  from August 2022 first.
- 160 tests.

## Run, 17 Oct 2026: R13 (code 0.4.4)

R13 is built for all 50 months (August 2022 to September 2026), and `qa tx` passes.

- 4,771,345 transactions. No lending log is missing from the stored logs, and none of the stored logs is missing
  from BigQuery; daily counts equal BigQuery's on all 1,498 days (the design's coverage check). BigQuery had
  every transaction, so none was read from the endpoint, and the 12 sampled each month agreed with it field by
  field.
- The 50 queries billed 3,242 GiB, $19.79 at list price, across four Google Cloud projects, each kept within
  its free TiB a month: 16, 18, 12 and 4 months, oldest first.
- Runs that stopped on a BigQuery error were started again with the same command, which carried on from the
  months already stored. BigQuery bills nothing for a query it refuses, and no month was queried twice (one
  job each, all in `reports/bigquery/jobs.jsonl`).
- The projects' ids appear only under `reports/bigquery/` (that log and the probe's report), not in the data's
  manifests, which record each job's id and location; a deposit of the data does not name them.

## 0.4.4, 17 Oct 2026

R13 can spend a free BigQuery allowance first and carry on under a paid project.

- `tx-meta --max-gib N` queries months, oldest first, while their estimates add up to at most N GiB, and leaves
  the rest for a later run (`--dry-run --max-gib N` shows the split). With 1,000 GiB, inside the free TiB a
  month, the first run takes August 2022 to November 2023 (928 GiB of the 3,245).
- Switching projects between runs loses nothing: the stored answers never depended on the project. Each job in
  `reports/bigquery/jobs.jsonl` now names its project, and a job whose rows were not yet stored is fetched from
  the project it ran in, wherever the next run is billed.
- An allowance used up (a project without billing past its free TiB a month, or a custom quota) stops the
  command with a message saying how to carry on, instead of a generic refusal.
- 137 tests.

## 0.4.3, 17 Oct 2026

`bq-probe` no longer fails on Google's dataset, whose tables are views.

- The probe checked partitioning in the tables' metadata. The four tables of Google's Ethereum dataset are
  views, which BigQuery describes with no partitioning, rows or size, so the check failed (17 Oct 2026) although
  every month's dry run scanned only that month (43 to 104 GiB a month, growing with the chain's activity).
  It now tests what matters with two free dry runs a table: one column over the whole table and over one month
  must differ by at least four to one. The report names views as views.
- 136 tests.

## Configuration, 17 Oct 2026 (code 0.4.2)

Chunk 5 run with Uniswap v4's pools (0.4.2, 16 to 17 Oct 2026). Every check of `qa prices` passed but the
coverage gate, on ezETH (89.7% of its material hours priced, besides those declared) and rsETH (98.8%). In
every such hour each pool read was judged, and none held $10,000 with both of its tokens.

- `config/prices.yaml`: ezETH's span without a market now ends on 22 August 2026, not 23 April. The end had
  been set at the initialisation of its Uniswap v4 pool; the run shows the pool set no price until 13:00 UTC
  on 22 August. rsETH is declared for five spans between 28 June and 23 September 2026, in which its only
  pool of size, Uniswap v4's rsETH/ETH, held almost only rsETH (docs/decisions.md, Known gaps).
- Declaring rsETH keeps every pool found for it: about 58 more pools are read, in the months they existed
  (updated in place); nothing else is read again.
- Run again on 17 Oct 2026: `qa prices` passes. 5,493 material hours are confirmed without a market (ezETH
  5,292, rsETH 201), none declared fails to be confirmed, and every other asset is covered.
- To correct at the next edit of `config/prices.yaml` (an edit makes the searches run again, so it waits):
  rsETH's reason gives under $2,800 as the largest pool holding both tokens, from the pools kept before the
  declaration; with every pool read, the report shows at most $5,869. Both are under the $10,000 that sets a
  price, so no hour's confirmation depends on it.

## 0.4.2, 16 Oct 2026

A Uniswap v4 search stopped part way, for whatever reason, carries on where it stopped.

- `uniswap-v4-sources` read the PoolManager's events (hours of `eth_getLogs` on a hosted endpoint) and kept them
  in memory until the end, so a run stopped part way (Ctrl-C, the computer sleeping, a lost connection, a crash,
  Infura's daily credit limit) started again from nothing; a search that needs more than a day's credits could
  never finish. It now reads them a month at a time and keeps each month as it is read, in
  `source/uniswap_v4_logs/kind=…/month=…/`, and a new run reads only the months not kept (`--force` reads them
  all again). A dry run keeps the months it reads too. At most the month being read when the run stopped is
  read again.
- An endpoint whose allowance is used up (HTTP 402, as Infura answers at its daily credit limit, or an error that
  says so, like Alchemy's monthly capacity) stops the command at once with exit status 75 and a message saying
  that the same command carries on after the reset. Before, such answers were retried with backoff, and an
  `eth_getLogs` refused that way was taken for a range too wide and split, for up to an hour, before failing with
  a misleading message; and the reads that record a failure and carry on (Multicall's, the hourly state's, the
  prices') would have stored every read after the allowance ran out as failed. The error now passes through
  them all (it is not an `RpcError`). A per-second throttle (HTTP 429) is still retried.
- An `eth_getLogs` range the endpoint does not answer within the timeout (90 s) is halved at once, as a range
  refused for being too wide is. Before, it was sent up to eight more times first, each waiting the full timeout,
  so one range too slow for the endpoint could cost a quarter of an hour before it was split. One block for one
  address, which cannot be split, and a connection that cannot be made are retried as before.
- 136 tests.

## 0.4.1, 16 Oct 2026

Uniswap v4's search: a guard, a reuse and progress lines.

- `uniswap-v4-sources` refused nothing when `balancer-sources` had not run since `price-sources` last did (or
  ran with another `config/prices.yaml`), and then judged the pools to keep against out-of-date Balancer pools:
  it now stops and says to run `balancer-sources` (then `balancer-prices`) first. Found on the first run of
  0.3.3, in which `balancer-sources` had not been rerun after the edit of `config/prices.yaml`.
- A search whose window, `config/prices.yaml` and assets are those of the last one reuses its pools and changes of
  liquidity (read from the chain up to the same block, and checked then: they cannot have changed) and decides
  again only which pools to keep, so running it again after `price-sources` or `balancer-sources` takes minutes
  instead of the hour or more that reading the PoolManager's events takes. `--force` reads everything again. The
  pools file records `search_reused_from`.
- A long `eth_getLogs` fetch says how far it has got every two minutes (block, share of the range, logs and
  requests so far), and the v4 search names its steps; before, it was silent for the hour of its events.
- 129 tests.

## 0.4.0, 16 Oct 2026

Chunk 6 begins: transaction metadata (R13) from Google's BigQuery dataset. Written and tested offline; not
yet run.

- `ch1runs tx-meta` builds R13: one row per transaction in which a lending contract of the study emitted a
  log, or that was sent to one (failed direct calls included, with status 0), with sender, target, method
  selector, value, gas limit, fee caps, status, gas used, effective gas price, the block's base fee, the
  transaction type, the lending logs in it and their markets. The lending contracts are every address whose
  logs chunks 2 and 4 store, from the month each protocol's logs start (Aave and SparkLend from January 2023,
  Compound v3 from August 2022). One query a month on `bigquery-public-data.goog_blockchain_ethereum_mainnet_us`
  reads each table once, filtered on its monthly partition; its answer is stored as returned in
  `source/bigquery_tx_meta/` (job id and bytes billed in the manifest), so R13 can be rebuilt without paying
  again (`--force`; `--requery` queries again).
- Checks while building: BigQuery's lending logs against the stored logs, one by one (the design's coverage
  check, made here rather than with D1); transactions BigQuery lacks, or lacks the receipt, block or any field
  of, or holds twice, read from the endpoint (`source = rpc`; more than 2% of a month stops the build); 12
  transactions a month, chosen by hash, read from the endpoint and compared field by field (a disagreement
  stops the build). The shared Compound v3 configurator's logs that the stored logs lack are classified by
  their receipts' topics: an event about a study market is a log chunk 4 missed; others are other markets'
  and are left out. Whole numbers written with a decimal point or an exponent stop the build.
- What queries cost is known before anything is billed (`bq.py`): every query is dry-run (free) and refused
  above `bigquery.max_gib_per_query` (200 GiB); a command whose queries add up to more than
  `bigquery.max_usd_per_command` ($40, or `--max-usd`) stops before running any; each job carries
  `maximum_bytes_billed`; every job is logged in `reports/bigquery/jobs.jsonl` as soon as it finishes, and a job
  whose rows failed to download is fetched on the next run (free, while BigQuery keeps its rows, about a day; a
  failed fetch stops the run rather than pay twice); Ctrl-C cancels a running job, and a job that had finished
  anyway is recorded. `tx-meta --dry-run` prints every month's estimate, and the months to be fetched free.
- `ch1runs bq-probe`: credentials and project, the dataset's tables (partitioned on `block_timestamp`) and
  columns (each column the query reads must exist, and whole numbers must be in types that do not round), a
  dry run of one month, and one tiny query (10 MB billed) that the endpoint confirms; report in
  `reports/bigquery/probe.md`.
- `ch1runs qa tx` (and `qa all`): R13 present and current for every month with stored logs; every
  transaction of those logs in it, once; no lending log missing from the stored logs; daily counts within
  0.1% of BigQuery's; the sample read in full every month; status, gas and EIP-1559 fee rules on every row.
- Settings: `bigquery:` in `config/study.yaml`; `GOOGLE_CLOUD_PROJECT` in `.env` (see `.env.example`). The
  client library is optional: `requirements-bigquery.lock.txt` (google-cloud-bigquery 3.46.2 and
  google-cloud-bigquery-storage 2.43.0, with their dependencies); `pip install -e '.[bigquery]'` also works.
- Two rounds of independent review before release found that months before `history_start` would have stopped
  the run (Aave Core's contracts date from December 2022, its stored logs from January 2023), that a configurator
  event chunk 4 missed could pass unseen, that a billed job's rows could be lost or paid for twice, and that two
  checks could never fail; all are fixed and tested.
- Docs: README (provenance now names BigQuery for R13; set-up steps), docs/pipeline.md (chunk 6),
  docs/data_dictionary.md (R13 and BigQuery's answers), docs/decisions.md (two rows for the deviations log;
  cost guards, the configurator, why BigQuery). 127 tests (one needs the BigQuery client and is skipped
  without it).

## 0.3.3, 16 Oct 2026

Uniswap v4, and hours declared without a market. Written and tested offline; not yet run.

- With Balancer read (0.3.2, run on 15 Oct 2026), `qa prices` failed on coverage alone: ezETH had no market
  price in 34% of its 15,504 material hours (from 3 Nov 2025, when the Balancer v2 exploit left its only
  eligible pool below $10,000, to June 2026) and rsETH in 14.5% of its 16,272 (from 24 June 2026, after the
  exploit of Kelp's bridge). By October 2026 the largest pools of both were on Uniswap v4, not yet searched.
- Uniswap v4 pools are a fourth DEX venue, in a table of their own (`raw/R11_uniswap_v4_prices`).
  `ch1runs uniswap-v4-sources` finds every pool of an asset and one of its references from the PoolManager's
  `Initialize` events, leaves out (and counts) pools with a hook, stores every change of liquidity of the
  candidates' pools (`ModifyLiquidity`, in `registry/uniswap_v4_liquidity.parquet`) and keeps them by the
  rule of `price-sources`, against the deepest pool on any venue; `--dry-run` reports what would change.
  v4's ether pools hold native ether, which counts as the reference WETH or ETH. `ch1runs uniswap-v4-prices`
  reads each pool's price, tick, LP fee and in-range liquidity through Uniswap's StateView lens. The
  PoolManager holds every pool's tokens together, so the depths are what the pool's positions hold at its
  price, with Uniswap's own integer maths (TickMath and SqrtPriceMath, ported exactly); the positions around
  the current tick must add up to the pool's in-range liquidity every hour (`positions` in `failed_reads`
  otherwise). The search stops if they do not at a sampled block, or if every range does not match the pool's
  ticks at the end of the index (its whole tick bitmap and each initialised tick); `uniswap-v4-prices`
  refuses a month later than the events stored.
- Hours declared without a market: `no_market` in `config/prices.yaml` names an asset, whole days and why.
  The three searches keep every pool found for such an asset, whatever its share, so that each is read every
  hour. `qa prices` leaves a declared hour out of the coverage check (and out of its base) only where the data
  confirm it: no route to a price but pools; every pool found kept, and each read in full that hour, its
  reference priced, and under $10,000 or one-sided. It fails a check on any declared material hour it cannot
  confirm, and lists each span with the largest pool in its confirmed hours. ezETH is declared from 3 Nov 2025 to 23 Apr 2026, when its v4 pool was initialised.
  The report also lists the material hours still without a market price, in their longest spans with the
  largest pool in each.
- `prices_usd` reads the v4 table, and tells for each asset and hour whether a pool could not be judged (a
  failed read, a reference without a dollar price) and the dollar value of the largest pool holding both of
  its tokens.
- Any edit of `config/prices.yaml` makes `price-sources` and `balancer-sources` search again; months are
  read again only if their pools change.
- The test world has Uniswap v4 pools: native ether and WETH, a hooked pool, an unfunded one, one initialised
  mid-window, liquidity taken out mid-window, a price exactly on a tick after a fall, and changes of liquidity
  missing in range and out of it. 110 offline tests (an independent review of 0.3.3's first draft found the
  gaps in the confirmation of declared hours and in the positions check that this version closes).

## 0.3.2, 15 Oct 2026

Balancer, and the coverage check on the hours that matter. Run on 15 Oct 2026: osETH and eBTC were then
covered, and `qa prices` failed on ezETH's and rsETH's coverage alone (0.3.3).

- Balancer v2 and v3 pools are a third DEX venue, in a table of their own (`raw/R11_balancer_prices`), so
  the 37 months of R11 are not read again. `ch1runs balancer-sources` finds every pool from the two Vaults'
  registration events (v2 `TokensRegistered`, v3 `PoolRegistered`), makes a candidate of each pool that
  holds an asset and one of its references, and keeps it by the rule of `price-sources`, against the
  deepest pool of the asset on any venue; `--dry-run` reports what would change. A reference held as an
  ERC-4626 wrapper (Aave's waEthWETH in v3 boosted pools) counts at the wrapper's exchange rate; the study's
  own vault tokens (sUSDe, pufETH) are never taken for wrappers. `ch1runs balancer-prices` reads each
  pool's balances, swap fee and wrapper rate, then Balancer's own quote for a small amount (v2
  `BalancerQueries.querySwap`, v3 the Router's `querySwapSingleTokenExactIn`); `prices_usd` chooses among
  the pools of every venue by the same rule. A venue whose contracts do not exist yet (v3 before December
  2024) is left out.
- Every `eth_call` is sent from the zero address: Balancer v3 answers queries only in a static call, which
  it recognises by a zero `tx.origin` (the default of most clients, not of Nethermind).
- A quote a pool refuses with its own error (paused, beyond its limits) is recorded as `price:reverted`,
  its state rather than a failed read; a revert without data or one refusing the call itself counts as a
  failed read. `qa prices` also fails a month in which a Balancer venue gives no quote and some quote failed
  other than by the pool's refusal (a venue's rows may be too few for the 5% gate), and `balancer-sources`
  stops if a venue answers for none of its candidates and no pool refused.
- `qa prices`: market-price coverage counts only the hours in which an asset is material ($25m or more
  supplied at the last midnight): 99% of them, or all but 24 (decided 12 Oct 2026). The tables add the
  hours priced through a wrapped reference, and Balancer's quotes by venue and month.
- Binance's DAIUSDT is dropped from `config/prices.yaml`: there was no file for any month of the window.
- A month whose only change is in the pools kept is updated in place (R11 and its Balancer table): rows of
  pools no longer kept are removed and only the pools added are read, provided the month's sources key,
  rebuilt from the pools in its rows, matches its manifest; otherwise it is read in full. The first search
  with the corrected rule of 0.3.1 keeps 171 pools instead of 176 (five added, ten dropped), which would
  have meant reading all 37 months again. The dry runs report the months to update, the months to read in
  full and the pool-months to read.
- The test world is shared by the price tests (`tests/price_world.py`) and has Balancer v2 and v3 pools,
  including mixed decimals, a pool registered mid-window, a paused pool and a wrapper that fails for three
  hours. 96 offline tests.

## 0.3.1, 12 Oct 2026

The first full `qa prices` failed on three checks; two were real faults, found and fixed here.

- Pool choice: 0.3.0 valued a pool's reference side at the median price of the asset's pools against that
  reference; where a pool was the only one against its reference, that was its own price, so a pool that
  had died at the bottom of Uniswap's price range looked deeper than any other and set the price (weETH at
  8 × 10^-36 dollars after 21 April 2026, tETH at 7 × 10^41, FXS, and BTC.b from two empty Curve pools).
  The choice now happens in `prices_usd`, not in R11: a pool may set a price only if it holds both of its
  tokens (each side at least 0.01% of its value at its own price) and at least $10,000; among those, the
  one that held the most in dollars 24 hours earlier sets it. Pools drained by sellers still qualify, so
  rsETH's fire-sale price after April 2026 is kept. Checked on six months of the real R11: weETH's worst
  hour against Aave's oracle went from 8,861% (log) to 0.97%, tETH's to 3.3%, BTC.b's to 0.6%.
- R11 holds only reads now: `onchain-prices` rewrites the months written by 0.3.0 without their `value_asset`
  and `chosen` columns, with no new reads, and no longer reads a day before each month. Discovery values
  pools the same way; `price-sources --dry-run` reports whether that would change the pools kept, and how
  many R11 months would be read again, without writing anything.
- Exchange outages: Coinbase published nothing for about five hours on 25 October 2025 and six and a half on
  8 May 2026. A conversion rate (USDT or BTC into dollars) is now carried over a gap of up to 12 hours, and
  the gap check passes an hour in which no product of a venue has a price, for up to 24 hours (listed in
  the report); a longer silence fails, as data never downloaded.
- `qa prices`: the gate on gross errors compares each material asset's market price with its other market
  quotes (10%) and with the oracle by a factor of two; distances from the oracle of 10% or more are
  reported, not gated, since oracles lag depegs (rsETH) and some go stale (GNO, MKR). The report gains a
  table of the pools that set each asset's price, and of venue outages.
- Found, not yet fixed: ezETH's and osETH's liquidity, and by the summer of 2026 rsETH's, left the venues
  searched (docs/decisions.md, Open questions).
- 81 offline tests.

## 0.3.0, 11 Oct 2026

Chunk 5: prices. Written and tested offline; not yet run against the chain or the exchanges.

- R10 (`ch1runs cex-prices`): Binance's monthly 1-minute files for 23 spot pairs, each checked against
  its published SHA-256 (times in milliseconds to 2024 and microseconds from 2025, stored as
  milliseconds; identical repeated minutes kept once, conflicting ones refused; a month without a file
  recorded as such and asked for again for 15 days), and Coinbase's 60-second candles for four products.
- Price sources (`ch1runs price-sources`): every asset the lending registries name, with its sources from
  the new `config/prices.yaml` (63 assets); Uniswap v3 and Curve pools found on-chain against each
  asset's reference tokens, one candidate per pool, asset and reference, kept if they ever held 5% of the
  deepest candidate's two-sided value; Pendle markets found from each PT's first recipients; every
  aggregator of nine core Chainlink feeds, each proxy's description checked. Sources are dated by their
  first block with code.
- R11 (`ch1runs onchain-prices`): every hour at B(T), pool prices (Uniswap v3 `slot0`, Curve `get_dy`)
  with both balances, exchange rates (13 getters on tokens, 5 of Aave's ratio adapters) and Pendle PT
  prices from each market's implied rate. Each asset's DEX price that hour is the pool with the most
  two-sided value 24 hours earlier, among those with a price. A read returned without data is sent again
  on its own; one that reverted is taken to revert again for about a day before it is sent alone again;
  an hour that failed as a whole is read again up to three times. Aave's adapters are read on the source
  the oracle named the hour before, so a second round runs only where it changed.
- `ch1runs chainlink-logs`: every `AnswerUpdated` of those feeds (R11_chainlink_answers).
- `qa prices`: gaps in the dollar-conversion series, and a dollar price for ETH, WBTC, USDC and USDT at
  every hour; Binance against Coinbase; every asset with $25m supplied configured, priced and close to
  the protocols' oracle (Aave, SparkLend, then Compound v3); failed reads in R11; Chainlink answers. Named
  stress episodes (`config/episodes.yaml`) are left out of the agreement checks.
- `ch1runs smoke` adds five probes: Binance files (and a 404 for a month without one), Coinbase candles
  (all 60 minutes of an hour), the Uniswap v3 factory, the Curve MetaRegistry and a Chainlink feed.
- `make chunk5`. Deviations from the design are in docs/decisions.md (pool state instead of swap logs,
  the pool choice, the feeds kept, prices from September 2023, the price checks' thresholds).
- 77 offline tests.

## 0.2.4, 11 Oct 2026

- Compound v3: a price the chain refuses is recorded as such rather than as a gap. The first `qa comet`
  failed on 323 collateral rows, all wUSDM in the USDT market from 7 to 22 August 2025: the market's
  `getPrice` failed at every hour (but 24) until governance replaced wUSDM's price feed and retired it as
  collateral, with 4.5 × 10^-7 wUSDM supplied. A price that reverts is now named `ap:reverted` (collateral)
  or `bp:reverted` (base asset) in `failed_reads`, with a null price. A price read that fails without data
  is first sent once on its own, outside Multicall3, which tells a revert from a request that did not
  complete for one call instead of three re-reads of the hour. Each month's manifest lists the reverted
  reads (`reverted_reads`) with what the revert said.
- `qa comet` fails only on reads that did not complete, names their months with the command that rebuilds
  them, and lists reverted prices in a table. Two checks now say "completed" instead of "succeeded".
- RPC client: an `eth_call` that reverted is recognised before anything else in the error is read, since a
  revert reason is the contract's own text ("try again", for instance, would have looked like a rate limit).
- To apply: `ch1runs comet-state --start-month 2025-08 --end-month 2025-08 --force` (the only month with
  such rows), then `ch1runs qa comet` and `ch1runs qa sky`. No other file changes.
- 58 offline tests.

## 0.2.3, 11 Oct 2026

- RPC client: on Infura, batches of reads at old blocks (the savings-rate checks back to August 2022) came
  back with 50 answers for 50 calls but under ids that matched none of the calls, while batches for later
  blocks matched. Ids returned as text are now matched; after two batch answers in a row that match
  nothing, the command sends its calls one by one, so no call is paid for twice. The warning names the ids
  the endpoint returned.
- Logs no longer show request URLs: the HTTP library printed each one at INFO level, API key included.
  If you ran 0.2.2 or earlier with a key in `ETH_RPC_URL`, regenerate the key.
- The batch probe in `smoke` also checks that answers carry the ids sent.
- 55 offline tests.

## 0.2.2, 11 Oct 2026

- RPC client: a call that the endpoint leaves out of a batch answer twice is now asked for on its own,
  and the warning names what the endpoint returned instead. In the first chunk 4 run, `sky-rates` stopped
  with "missing item in batch response" while reading the block times of the savings-rate changes: the
  same batch was sent nine times and the same item was missing each time. Request ids now start at 1,
  since some proxies treat an id of 0 as absent. No data change; rerun `make chunk4`, which skips
  everything already built.
- 52 offline tests.

## 0.2.1, 10 Oct 2026

- Chunk 1 check: after the Merge an hour now fails only with fewer than half its 300 slots filled, and
  hours below 80% are listed instead. The first full run of `qa hours` flagged four hours with 206 to
  229 blocks: 17:00 and 18:00 UTC on 12 May 2023 (Ethereum lost finality) and 03:00 and 04:00 UTC on
  4 December 2025 (a client bug after the Fusaka upgrade). The hour index was right; the bound of 80%
  was too tight for real network incidents. No data change.
- 51 offline tests.

## 0.2.0, 10 Oct 2026

Chunk 4 of 12: Compound v3 and Sky (design tables R6 to R9), tested offline, not yet run against
Ethereum.

- Hour index: now starts on 1 August 2022 (`extraction.comet_history_start`), because Compound v3 USDC
  launched before the Merge. Proof-of-work hours are found by a forward search from the previous hour,
  and their check allows 150 to 450 blocks an hour. Run `make chunk1` once: it adds the five months of
  2022 and skips the rest. Aave and SparkLend logs still start on 1 January 2023, so no existing file
  changes.
- Compound v3 (`comet-registry`, `comet-logs`, `comet-decode`, `comet-state`): the USDC, WETH, USDT,
  wstETH and USDS markets; their events (R06_comet_logs) and configuration changes from the shared
  configurator and from upgrades (R06_comet_config_logs); hourly state for all markets in one file a
  month (R07_comet_hourly_state), with collateral totals, prices and listing parameters
  (R07_comet_collateral_hourly). `qa comet` checks three identities that hold exactly on-chain.
- Sky (`sky-rates`, `sky-state`): every change of the Dai and USDS savings rates, checked against the
  contracts (R08_sky_rate_changes); hourly savings rates (R09_sky_hourly), the D3Ms that supply SparkLend
  DAI and Aave Prime USDS and the Spark Liquidity Layer's allocator (R09_d3m_hourly), and the aToken
  balances of those holders wherever R03 shows them (R09_liquidity_layer_balances). `qa sky` matches
  every hourly rate change to a logged one.
- Log fetcher: optional topic filters, checked against what the endpoint returns.
- History before the Merge: errors that say it was dropped (EIP-4444) get their own message;
  `comet-logs` reads pre-Merge blocks again until two answers agree, and stops if a pre-Merge market's
  deployment block comes back without logs; R08 is cross-checked against the rates read at every midnight
  since August 2022. `smoke` adds two probes: topic filters, and blocks and logs from August 2022.
- Reads that do not complete are told apart from contract reverts (a revert carries data); R07 reads such
  hours again, keeps rows whose reads failed, and its checks cover every read and every collateral row.
  The Compound v3 registry stops on any failed read rather than write an incomplete collateral list.
- `qa all` runs the chunk 4 checks once chunk 4 has data; `make chunk4` runs the whole chunk.
- 50 offline tests (a simulated Compound v3 market, Sky's contracts and a chain that crosses the Merge
  were added, with endpoints that drop requests or old history).

## 0.1.3, 10 Oct 2026

- Chunk 3: an hour in which a core read failed (reserve data, normalised income or debt, supplies,
  aToken balance) is read again, up to three times, before the month is written. In the first full run,
  one request failed part-way at 13:00 on 28 Jul 2025 and left ten Aave Core reserves without data
  for that hour; `qa state` caught it. Rebuild that month with `--force`.
- Documented a known gap: SparkLend DAI has no rate curve from Oct 2023 to Jan 2024, because its rate
  strategy then had no standard curve (see docs/decisions.md).

## 0.1.2, 9 Oct 2026

- Chunk 2 gap check: counted from each market's first busy month (a log in at least half of its hours)
  rather than a week after its first listing. SparkLend was listed in March 2023 but opened on
  8 May 2023, and its quiet pre-launch weeks failed the old rule although no data were missing.
- RPC client: "missing state" errors (for example "header not found") get three retries before the run
  stops, because a lagging server behind a load balancer reports them for blocks another server has.

## 0.1.1, 8 Oct 2026

- RPC client: an empty (null) answer is retried instead of accepted. Public endpoints that spread
  requests over many servers return null when a request lands on a server that is behind; chunk 1
  stopped with "block … not found" on such answers. No stored data were affected.
- Chunk 2 check: no market may go 24 hours without a log after its first week, which catches gaps
  left by servers that answer an empty list instead of failing.

## 0.1.0, 8 Oct 2026

First version: chunks 1 to 3 of 12, tested offline, not yet run against Ethereum.

- Chunk 1: configuration, RPC client (batches, rate limit counted in calls, retries), Parquet storage with
  manifests, command-line tool, hour index R01 (about five headers per hourly boundary).
- Chunk 2: market and reserve registry discovered on-chain; raw logs with adaptive block ranges; decoded
  R02 (pool events), R03 (aToken and debt-token events, including GHO's) and R04 (configuration, oracle,
  rate and upgrade events) for Aave v3 Core, Aave v3 Prime and SparkLend.
- Chunk 3: hourly contract state R05 through Multicall3, including stable debt, virtual balance, deficit,
  prices and rate curves.
- Quality checks and reports for chunks 1 to 3; `make smoke` and `make trial` for a first run.
- 28 offline tests with a simulated chain (including missed slots and outages) and a simulated Aave
  market; lint settings and pinned versions.
- Documentation: README, pipeline, data dictionary, decisions.
