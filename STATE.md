# STATE.md — `deepscout-mimic`

* **Phase:** 6 — Complete (3-Axis EAS + Confidence + Scale-Invariant Loss + `filter_depth=8` A/B Verified)
* **Branch:** `main`
* **Goal:** Pure `eas_score` separated from 3 orthogonal behavioral axes (`sac_appetite`, `positional_pressure`, `trade_appetite`) + `sample_confidence`, scale-invariant gap loss, and `filter_depth=8` A/B holdout benchmark verified across both hyper-tactical and positional players.
* **Plan:**
  - [x] 1. Extend `EASStyleVector` in `duckdb_source.py` with pure `eas_score`, `sac_appetite`, `positional_pressure`, `trade_appetite` (`equal_trade_rate`), `sample_confidence`, multi-axis Mode 4 inversion, and `suggested_mimic_weights()`.
  - [x] 2. Add Trial #1 EAS warm-start prior + scale-invariant gap normalization (`gap / (mean(Weight_*) / 100)`) in `tuner.py`.
  - [x] 3. Verify `Fischer` vs `Karpov` vs `Maia-2200` vs `Patricia` separation and low-sample (`n=8`) confidence damping.
  - [x] 4. Verify `filter_depth=8` A/B holdout benchmark (48 trials, 4 workers, `search_depth=7`):
    * `Patricia 4 v2` (`200+100` FENs): Holdout gap **`66.72 → 56.07 cp` (−16.0%)** with Trial #1 EAS prior (vs. `59.52 cp` cold), Top-1 **`35.0% → 37.0%`**.
    * `Maia-2200` (`160+80` FENs): Holdout gap **`58.45 → 57.37 cp`** warm / **`54.21 cp`** cold (zero scale-deflation blowup), Top-3 **`60.0% → 67.5%` (+7.5 pts)**.
  - [x] 5. Pass `17/17` pytest checks (`3.64s`) and update `README.md` + `workflows.html`.
* **Build:** `.venv\Scripts\python.exe -m pytest -v` | Status: `VERIFIED` (17 passed in 3.64s)
