"""Exploratory analyses: written after a registered result, to read it, and testing nothing (Experimental design v2,
"Hypotheses": the exploratory rows). Their readings are written down in their modules before they are run, and what
they find is recorded as exploratory (docs/pipeline.md).

* `concentration`: why H1-S's beta_c came out negative in the secondary family's one run (G3s, 30 October 2026):
  H1-S's C taken apart into concentration within the pure suppliers, their share of the pool and the buffer.
* `suppliers`: for the paper (decided on 27 October 2026, before it was estimated): equation (1) for the direct
  holders and the managed suppliers (vaults and other contracts) apart, and the difference of their beta.
* `hoarding`: for the paper (decided on 27 October 2026, before any vault's own flows or cash were read): how the
  allocators (ERC-4626 vaults holding a study pool, R20) meet their depositors' redemptions, from idle cash, by
  passing them through or by withdrawing more and hoarding the rest, and whether more so where their pools are
  fuller; the liquidity layers described apart.
* `contagion`: H5 (the design's exploratory row): when a lending pool is full, its stranded suppliers' borrowing in
  the market's other pools, its share of their borrowing and of their rise in utilisation, their suppliers' outflow
  against matched hours, the routes out of the full pool and the order of exits in the named episodes.
* `buffers`: H6 (the design's exploratory row): equation (1) with S1 and S1 x U interacted with Umbrella's cover of
  Core USDC, USDT and WETH from 5 June 2025: whether the response and its gradient fall together.
* `receivers`: beside H5 (asked for after its run): to whom the stranded suppliers of a full pool transferred their
  aTokens, and what the receivers did with them (borrowed against them, withdrew them, passed them on, held them).
* `shortfall`: beside H5 (asked for on 30 October 2026, before Core WETH's balances after April 2026 were read):
  whether Core WETH's pure suppliers ran from the pool after its deficit of 6 May 2026 (a pool that broke the buck),
  against the other WETH lending pools and the five-month spans before the exploit.
* `claimprice`: beside H5 and `shortfall` (asked for on 30 October 2026, before any aWETH price was read): aWETH's
  price on Uniswap v3's aWETH/WETH pools before the exploit of 18 April 2026, in Core WETH's lock and after it, and
  what the sellers of stuck claims gave up.

Nothing here is part of a registered test: no record (G2's, G2s's, H3's) names these files, and the registered
packages (analysis, secondary, h3) do not import them.
"""
