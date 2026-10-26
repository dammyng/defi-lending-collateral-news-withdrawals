"""The analysis (chunk 11): the pieces the notebooks in notebooks/ are built from.

* `data`: reads the frozen tables for exploration (DuckDB views over the Parquet files), never the outcomes and
  the shocks together;
* `style`: the charts' look (colours, type, axes) and number formats;
* `blinding`: the secret shift of the shocks until gate G2, drawn once, with its fingerprint;
* `panel`: the blinded analysis panel, the only code that puts outcomes and shocks side by side.

These need the analysis packages (`requirements-analysis.txt`: pandas, matplotlib, DuckDB, the notebook kernel);
the pipeline itself does not.
"""
