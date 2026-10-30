"""Chunk 12's H3, the last of the secondary family (Experimental design v2, "Hypotheses" H3 and "Estimating
equations" (4)): whether a claim that is large beside spare cash responds more to bad news as spare cash shrinks.
Decided with the author on 30 October 2026 (docs/decisions.md, fourth table): estimated on D7, the wallets' exit
histories, frozen by its own checksum file and tag (`exits-v1`); written and rehearsed on the blinded pilot and
registered by a record of its own (docs/g2h3_record.json) and the tag `code-g2h3` before its one run on the
confirmatory window, where the family's Holm table is completed.

* `claims`: equation (4), the sample, the estimator (weighted least squares with pool x hour effects,
  Driscoll-Kraay errors, the fixed-b p-value) and its checks (a conditional logit on the exit indicator; every
  Aave v3 lending pool);
* `record`: H3's record and its check (`ch1runs g2h3`), as the secondary family's.

It builds on the analysis and secondary packages, which G2 and G2s froze, and changes none of them.
"""
