# STATE.md — `deepscout-mimic`

* **Phase:** 5 — Complete (Benchmark Verified + Phase 2 Live DeepScout Wiring Verified)
* **Branch:** `main`
* **Goal:** All 4 milestones complete, contrasting-player benchmark verified (`Patricia 4 v2` vs `Maia-2200` on copied `test_patricia2800Games_copy.sqlite`), and Phase 2 live editable wiring into DeepScout Chess FastAPI verified.
* **Plan:**
  - [x] 1. Milestones 1–4 complete & Hostile Judge approved (`16/16` pytest passing, `4746616` bit-exact bench nodes).
  - [x] 2. Contrasting-player benchmark (60 trials, 4 workers, engine-ambiguity-filtered `180 train + 50 holdout`, weights `[40..170]`):
    * `Maia-2200` (`EAS=42.0`): holdout gap `49.20 → 46.26 cp`, Top-1 `30.0% → 36.0%`, Top-3 `64.0% → 68.0%` (`Pawns=125, Trades=130, Mobility=70`).
    * `Patricia 4 v2` (`EAS=73.3`): train gap `54.01 → 36.74 cp`, holdout Top-3 `76.0% → 80.0%`, Top-1 `48.0% → 48.0%` (`Mobility=140, Knights=145, Pawns=45`).
  - [x] 3. Phase 2 DeepScout wiring: `pip install -e C:\Users\Dev\Documents\APPS\Deepscout-mimic` in DeepScout `.venv`, mounted `core/features/mimic/router.py` (7 `/api/v1/mimic/*` routes) in `core/api/main.py`, verified OpenAPI & live async handlers.
* **Build:** `.venv\Scripts\python.exe -m pytest -v` | Status: `VERIFIED` (16 passed)
