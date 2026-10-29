"""Chunk 12's secondary hypotheses, the design's Holm family (Experimental design v2, "Hypotheses" and "Estimating
equations"): H1-S (scarcity at a given utilisation), H2 (the rate kink), H4 (liquidity news alone) and, later, H3
(claims relative to spare cash). Decided with the author on 29 October 2026 (docs/decisions.md): the three are
written, rehearsed on the blinded pilot and frozen together (the tag `code-g2s`, record docs/g2s_record.json)
before any of them runs on the confirmatory window; H3 follows to the design's written specification.

* `common`: what they share: the window's guard (the confirmatory window waits for `code-g2s`), the panel, the
  fixed-b p-value and Holm's adjustment;
* `coverage`: H1-S, equation (1b): beta_c on S x C, C the top-10 pure suppliers' balances over spare cash;
* `kink`: H2, equation (2), the response by distance to the rate kink, and equation (3), slope2's regimes;
* `events`: H4, equation (5), borrower-driven liquidity shocks: the events, their controls, the stacked event
  study;
* `family`: the family's registered statistics and Holm's adjustment;
* `record`: the family's record and its check (`ch1runs g2s`), as analysis/g2.py's for H1.

They build on the analysis package, which G2 froze, and change none of it.
"""
