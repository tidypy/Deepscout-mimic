# STATE.md — `deepscout-mimic`

* **Phase:** 6 — Complete (Standby / Ready for Real-Player PGN Benchmark & DeepScout UI Wiring)
* **Branch:** `main` (synced with `origin/main`)
* **Goal:** All 4 modes, 3-axis EAS + confidence damping, raw-cp holdout A/B validation, Phase 2 DeepScout FastAPI wiring, and static HTML docs (`workflows.html`, `the-big-idea.html`) complete and pushed.
* **Plan:**
  - [x] 1. Milestone 1: Patched `SF_classical` (`9587eee`) built via portable `tools/w64devkit/` (`4746616` bit-exact bench nodes, 11 `Weight_*` UCI spin options, Hostile Judge approved).
  - [x] 2. Milestone 2: Pure-Python headless core (`engine_manager`, `uci_inspector`, `repertoire_worker`, `polyglot_writer`, `pgn_writer`, `ply_utils`, `config`) fixing `ISS-04..06`.
  - [x] 3. Milestone 3A/3B: `duckdb_source.py` (`ISS-07`) + `tuner.py` (`ISS-01..03`) verified and Hostile Judge approved.
  - [x] 4. Milestone 4 & Phase 2: Modes 1–4 pipeline (`modes.py`), CLI/JSON-lines sidecar (`cli.py`), 7 DeepScout FastAPI routes (`/api/v1/mimic/*`), `README.md` Under the Hood + Mermaid diagrams.
  - [x] 5. Phase 6: 3-axis EAS (`sac_appetite`, `positional_pressure`, equal-non-pawn `trade_appetite`) + `sample_confidence`, one-sided anti-deflation loss, fixed raw-cp holdout A/B benchmark (`Patricia 4 v2`: `66.72 → 57.63 cp` [−13.6%]; `Maia-2200`: `58.45 → 42.61 cp` [−27.1%], Top-3 `60.0% → 73.8%`), plus `workflows.html` and `the-big-idea.html`.
  - [ ] 6. Backlog in `TODO.md`: procure real-player PGN/SQLite (e.g., Hikaru/GothamChess) for blind holdout test; optional Mode 3 **Tricky (`!?`)** & **Brilliant (`!!`)** repertoire filters / presets.
* **Build:** `.venv\Scripts\python.exe -m pytest -v` | Status: `VERIFIED` (17 passed in 3.61s)
