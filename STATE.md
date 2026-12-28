# STATE.md — `deepscout-mimic`

* **Phase:** 6 — Complete (Hostile Judge Spot-Check Resolved; Fixed Raw-CP Holdout A/B Verified)
* **Branch:** `main`
* **Goal:** All Hostile Judge findings resolved: one-sided anti-deflation loss (`min(1.0, mean_w/100)`) during optimization + fixed raw-cp scale (`normalize_by_weight_scale=False`) on holdout. Both contrasting archetypes beat Trial #0 on strict raw-cp holdout when warm-started with the 3-axis EAS Trial #1 prior.
* **Plan:**
  - [x] 1. Pure Stefan-style `eas_score` + 3 orthogonal axes (`sac_appetite`, `positional_pressure`, equal-non-pawn `trade_appetite`) + `sample_confidence`.
  - [x] 2. Resolve Hostile Judge `1b70200` spot-check: cap internal `weight_scale = min(1.0, max(0.40, mean_w / 100.0))` (closing the `> 100` mirror inflation loophole) and evaluate holdout strictly in raw cp (`normalize_by_weight_scale=False`).
  - [x] 3. Controlled Raw-CP Holdout A/B (`filter_depth=8`, `search_depth=7`, 48 trials, 4 workers):
    * `Patricia 4 v2` (`200+100` FENs): Cold raw holdout `66.72 → 70.70 cp` (overfit) vs. **Warm Trial #1 EAS Prior: `66.72 → 57.63 cp` (−13.6% raw cp, Top-3 `72.0% → 74.0%`)**.
    * `Maia-2200` (`160+80` FENs): Cold raw holdout `58.45 → 80.00 cp` (overfit) vs. **Warm Trial #1 EAS Prior: `58.45 → 42.61 cp` (−27.1% raw cp, Top-3 `60.0% → 73.8%` [+13.8 pts])**.
  - [x] 4. Pass `17/17` pytest checks (`3.61s`) including one-sided scale unit tests; sync `README.md`, `TODO.md`, and `workflows.html`.
* **Build:** `.venv\Scripts\python.exe -m pytest -v` | Status: `VERIFIED` (17 passed in 3.61s)
