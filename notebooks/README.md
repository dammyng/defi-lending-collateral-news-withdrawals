# Notebooks (chunks 11 and 12)

The analysis, as notebooks to run and read in VS Code. Each notebook opens with a short reader's guide: what it is
for, how to read it, the checks that matter, what it leaves open, and a few questions to test yourself on. Each cell
does one job, named in its first line, and most charts have the table they are drawn from just above them. Every
code cell opens with a docstring: what it does and why, what its output shows and what a good or a worrying result
would look like, the choices made for it (with where they are recorded), and references. The charts are static
(matplotlib); a **settings** cell near the top of each notebook picks what they show, so change it and run the cells
again.

| Notebook | What it does | The blinding |
| --- | --- | --- |
| `01_explore.ipynb` | Looks at the frozen data (data v2.0): the pools, utilisation, spare cash, rates, who supplies, the flows, who withdraws, the outcome, the shocks, the episodes, where withdrawn money goes, the wallets | Reads the outcomes and the shocks separately and never joins them |
| `02_blinding_and_panel.ipynb` | Draws the blinding's secret (once) and builds the blinded analysis panel on the pilot | Draws it; the panel's shocks are moved |
| `03_pilot_regression.ipynb` | Equation (1) on the pilot, built in parts: the regression with its fixed effects taken out by hand, checked against dummy variables (part 1); the Driscoll–Kraay errors with fixed-b critical values (part 2); randomisation inference, S1 shifted by whole days (part 3); the design's power simulation, on the primary sample with the pools of few suppliers beside it (part 4) | Blinded; S1 shifted only by `randomisation.null_statistics`; the power simulation's realised regressors stay inside `power.Simulation` |
| `04_confirmatory_test.ipynb` | The registered test of H1, run once after G2: the smallest effect of interest, β's interval on the primary sample, H1-P's override and its band of equivalence, the pre-shock placebo, randomisation inference and the decision rule, and what H1-P can show (part 1); the design's falsification tests (part 2); the checks on the errors and the robustness set (part 3); the secondary horizons and the replications, with the second look (part 4) | Rehearsed blinded on the pilot; the confirmatory window waits for G2 (`confirmatory.check_window`) |
| `05_secondary_hypotheses.ipynb` | The secondary hypotheses run so far, the design's Holm family: H1-S, β_c on S1 × the coverage shortfall (part 1); H2, the response by distance to the kink, with slope2's regimes (part 2); H4, the event study of borrower-driven liquidity shocks (part 3); the family's statistics and Holm's adjustment, H3 to follow (part 4) | Rehearsed blinded on the pilot; run once on the confirmatory window after the family's registration (`secondary.common.check_window`, the tag `code-g2s`, 30 Oct 2026) |
| `06_h1s_concentration.ipynb` | Exploratory, after the secondary family's run: why H1-S's β_c came out negative, its C taken apart into concentration within the pure suppliers, their share of the pool and the buffer (`exploratory.concentration`), with the readings written down before it was run; run once on 30 Oct 2026, its executed copy in the data folder's `reports/notebooks/` | The confirmatory window, after the family's registration (`code-g2s`) |
| `07_h3_claims.ipynb` | H3, equation (4), on the wallets' exit histories (D7): the exits and their controls, who exits, β_w on S1 × log b × U with equation (4)'s other terms, what a larger claim adds by utilisation, the checks (a conditional logit, every Aave v3 lending pool), and the family's Holm table with all four (`h3.claims`) | Rehearsed blinded on the pilot; run once on the confirmatory window after H3's registration (`h3.claims.check_window`, the tag `code-g2h3`, 30 Oct 2026) |
| `08_supplier_types.ipynb` | Exploratory, for the paper: equation (1) for the direct holders and the managed suppliers (vaults and other contracts) apart, the difference of their β and each part's response to bad news (`exploratory.suppliers`, decided on 27 October 2026), the readings written before it was run | The confirmatory window, after the registrations; rehearsed on the blinded pilot, run once on 30 Oct 2026, its executed copy in the data folder's `reports/notebooks/` |
| `09_cash_hoarding.ipynb` | Exploratory, for the paper: how the allocators (ERC-4626 vaults holding a study pool, R20) meet their depositors' redemptions, from idle cash, by passing them through to the pools or by withdrawing more and keeping the rest, and whether more so where their pools are fuller; seven checks, the liquidity layers apart and the paper's go/no-go (`exploratory.hoarding`, decided on 27 October 2026), the readings written before the vaults' flows and cash were read | None: it uses no shock. Rehearsed on the pilot, run once on the confirmatory window on 30 Oct 2026 after R20's checks passed, its executed copy in the data folder's `reports/notebooks/` |
| `10_contagion.ipynb` | Exploratory, H5: when an Aave-family lending pool is full, where its stranded suppliers' borrowing goes, its share of the borrowed pools' borrowing and rise in utilisation, those pools' outflow against matched hours, the routes out of each spell, the order of exits in the named episodes and the squeeze over time (`exploratory.contagion`), the readings written before the run | None: it uses no shock. Rehearsed on the pilot, run once on the confirmatory window on 30 Oct 2026, its executed copy in the data folder's `reports/notebooks/` |
| `11_loss_buffers.ipynb` | Exploratory, H6: equation (1) with S1 and S1 × U interacted with Umbrella's cover of Core USDC, USDT and WETH from 5 June 2025; whether the response and its gradient fall together (`exploratory.buffers`), the readings written before the run | The confirmatory window only (Umbrella came after the pilot), after the registrations; run once on 30 Oct 2026, its executed copy in the data folder's `reports/notebooks/` |
| `12` onwards (to come) | The incident event studies (chunk 12) | — |

The code the notebooks call is in `src/ch1runs/analysis/`: `data.py` reads the tables (DuckDB views over the Parquet
files), `style.py` gives the charts their look, `blinding.py` keeps the secret, and `panel.py` builds the blinded
panel, the only code that puts outcomes and shocks side by side. Its `y` is the 24-hour outflow, or with
`outcome="outflow_24h_kept_out"` the robustness outcome of 26 October: the same outflow without what each wallet
puts back into the pool within 24 hours (data v2.1), or with `outcome="outflow_24h_with_failed"` A5's outflow
wanted, with the withdrawals that failed for want of cash added (data v2.2). `randomisation.py` shifts S1 by whole
days for randomisation inference; `estimation.py` is equation (1)'s estimator, to be registered at G2; `power.py` is
the design's power simulation (all three decided on 27 October). `confirmatory.py` is the registered test and its
decision rule, `falsification.py` the design's falsification tests, with the placebo of collateral elsewhere from
`elsewhere.py`, `inference.py` the design's checks on the errors, and `robustness.py` its robustness set, with the
shock variants of `variants.py` (S1 without one collateral, ETH's realised volatility). The secondary hypotheses'
code is in `src/ch1runs/secondary/`: `coverage.py` (H1-S), `kink.py` (H2), `events.py` (H4), `family.py` (Holm's
adjustment) and `record.py` (their registration), with what they share in `common.py`.

## Setting up (once)

1. The pipeline's environment: `make setup` (already done if the pipeline runs).
2. The analysis packages (`requirements-analysis.txt`: pandas, matplotlib, DuckDB, the kernel VS Code uses) into
   `.venv`, and nbstripout's git filter for this repository, from the repository's folder:

   ```bash
   .venv/bin/pip install -r requirements-analysis.txt
   .venv/bin/nbstripout --install
   ```

3. In VS Code, open the repository's folder (not the notebook on its own), install the Python and Jupyter
   extensions if it asks, open a notebook, then *Select Kernel* → *Python Environments* → `.venv`.
4. The notebooks read the same `.env` as the pipeline: `CH1RUNS_DATA_DIR` says where the data are.

Then *Run All*, or Shift+Enter cell by cell. On the Mac's data notebook 01 takes about half a minute, notebook 03
under two minutes, notebook 04 a little over two, and notebooks 05 and 07 about half a minute each (07 on the
pilot).

## The blinding, until gate G2

The design blinds the shocks until the analysis code is registered (G2). Notebook 02 draws a secret whole number
of days, between 30 and 153; until G2 every shock column is moved forward by it, circularly within the window, so
no shock sits beside the withdrawals that followed it (docs/decisions.md, 26 October 2026). The rules:

* **Draw once.** Notebook 02's draw cell writes the secret to `<data>/blinding/s1_shift.json` and its fingerprint to
  `docs/blinding_fingerprint.txt`; running it again draws nothing. The same day, commit
  `docs/blinding_fingerprint.txt` and e-mail its first line (the fingerprint) to the supervisors. At unblinding the
  number and its salt are shown, and anyone can check them against the fingerprint. A new number replaces it only
  with a reason (`blinding.draw(settings, redraw=...)`), written beside the fingerprint it replaces: this happened
  once, on 27 October 2026, after a flaw in the code had shown the first number (docs/decisions.md); the first
  secret is kept, unopened, in `<data>/blinding/archive/`.
* **Outcomes beside shocks only through `panel.load_panel`.** Notebook 01 reads them apart: no table or chart with
  both, and no reading one against the other by date to see whether withdrawals follow the shocks.
* **Don't look for the number.** Don't open `s1_shift.json`, and don't compare the panel's shocks with D6_shocks
  read on their own, nor its placebo of collateral elsewhere (`s1_elsewhere`) with `elsewhere.collateral_elsewhere`,
  nor its shock variants (`s1_without_*`, `eth_vol`) with `variants.s1_without` or `variants.eth_volatility`: any of
  them would show the shift. The fingerprint proves the number was never drawn again; the rest rests on
  your word.
* **Leave the power simulation's regressors inside it.** `power.Simulation` reads S1 at its true alignment beside
  utilisation, as the design's power simulation needs, but never an outcome; it gives out only its draws. Don't
  read its private attributes, and don't put D6_shocks beside D6_state or D6_outcomes yourself.
* **Shift S1 only through `randomisation.null_statistics`.** It leaves out every shift that would put S1 back within
  30 days of its true alignment, and returns its results sorted. Estimating on panels shifted by hand
  (`randomisation.shift_s1`) at shift after shift would show where the true alignment is, and the result with it.
* **The confirmatory window waits for G2.** `confirmatory.check_window` refuses any window but the pilot until the
  repository has the tag `code-g2`: the design computes no confirmatory outcome before the analysis code is
  registered. Notebook 04 is rehearsed on the pilot and run once on the confirmatory window after G2. G2 was
  passed on 29 October 2026, and notebook 04 run on the confirmatory window that evening (G3, a Precise null);
  its executed copy is kept in the data folder, `reports/g3_04_confirmatory_test.ipynb`.
* **Unblinding** (`load_panel(..., unblind=True)`) works only once the repository has the tag `code-g2`.
* **Gate G2's record.** `ch1runs g2` checks that notebooks 03 and 04 (by their cells' sources: running them
  changes nothing), the analysis package and the modules it imports are those `docs/g2_record.json` registers;
  notebook 04's `WINDOW` is the one setting that changes after G2 (docs/pipeline.md, gate G2).
* **The secondary family's record.** Notebook 05 follows the same rule after G2: `secondary.common.check_window`
  refuses the confirmatory window until the repository has the tag `code-g2s`, which `ch1runs g2s` checks with its
  record, `docs/g2s_record.json`; notebook 05's `WINDOW` is then the one setting that changes, for its one run
  (docs/pipeline.md, chunk 12). The tag was set on 30 October 2026 and notebook 05 run once that night (G3s); its
  executed copy is kept in the data folder, `reports/05_secondary_hypotheses.ipynb`.
* **H3's record.** Notebook 07 follows the same rule: `h3.claims.check_window` refuses the confirmatory window until
  the repository has the tag `code-g2h3`, which `ch1runs g2h3` checks with its record, `docs/g2h3_record.json`, D7's
  freeze (the tag `exits-v1`) among what it checks; notebook 07's `WINDOW` is then the one setting that changes, for
  its one run (docs/pipeline.md, chunk 12). The tag was set on 30 October 2026 and notebook 07 run once that
  morning; its executed copy is kept in the data folder, `reports/07_h3_claims.ipynb`.

## Outputs and git

nbstripout removes the outputs when a notebook is committed: the repository keeps the code, and the numbers stay
with the data. The copy on disk keeps its outputs. To run a notebook from a terminal instead:
`.venv/bin/jupyter execute --inplace notebooks/01_explore.ipynb`.

The notebooks themselves are the source: edit them in VS Code and commit them like any other file.
