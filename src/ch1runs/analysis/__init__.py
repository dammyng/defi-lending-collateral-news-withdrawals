"""The analysis (chunk 11): the pieces the notebooks in notebooks/ are built from.

* `data`: reads the frozen tables for exploration (DuckDB views over the Parquet files), never the outcomes and
  the shocks together;
* `style`: the charts' look (colours, type, axes) and number formats;
* `blinding`: the secret shift of the shocks until gate G2, drawn once, with its fingerprint;
* `panel`: the blinded analysis panel, the only code that puts outcomes and shocks side by side;
* `randomisation`: randomisation inference, S1 shifted by whole days against everything else, leaving out the
  shifts near its true alignment;
* `estimation`: equation (1)'s estimator (the sample rule, the fixed effects taken out exactly, Driscoll-Kraay
  errors), the code to be registered at G2;
* `confirmatory`: the registered test (H1, H1-P, the pre-shock placebo and the decision rule), to be registered
  with `estimation` and `randomisation`;
* `elsewhere`: the falsification placebo of collateral elsewhere, read from the exposures and returns alone;
* `falsification`: the design's falsification tests, reported beside the decision rule;
* `variants`: the shock variants of the robustness set (S1 without one collateral, ETH's realised volatility), read
  from the exposures and returns alone and blinded with the shocks;
* `inference`: the design's checks on the errors (a wild bootstrap over days, two-way clustering by pool and day,
  leaving out each episode, the bandwidth);
* `robustness`: the robustness set, one change at a time, with A2's split of utilisation and S1's share of
  variance left by the fixed effects;
* `power`: the design's power simulation, the realised regressors read and kept inside it.

These need the analysis packages (`requirements-analysis.txt`: pandas, matplotlib, DuckDB, the notebook kernel);
the pipeline itself does not.
"""
