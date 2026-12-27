# STATE.md — `deepscout-mimic`

* **Phase:** 2 — Headless Core & UCI Inspector (Milestone 1 Complete)
* **Branch:** `main`
* **Goal:** Milestone 1 verified (`4746616` bit-exact bench nodes, 47/47 bestmoves, 11 `Weight_*` UCI spin options, Hostile Judge approved). Ready for Milestone 2 legacy port (`ISS-04`, `ISS-05`, `ISS-06`).
* **Plan:**
  - [x] 1. Normalize docs, `.gitignore`, `pyproject.toml`, zero-PATH `.venv/`, and portable `tools/w64devkit/`.
  - [x] 2. Build baseline `engines/sf_classical_base.exe` (`bench` = `4746616` nodes).
  - [x] 3. Pass 2-round **Hostile Judge** review on `patches/sf_classical_weights.patch` (all `HIGH`/`MED`/`LOW` findings resolved, including `TT.clear()` on weight change and losing-side trade taper).
  - [x] 4. Build `engines/sf_classical_mimic.exe` and verify bit-exact `4746616` bench nodes (47/47 bestmoves), all 11 `Weight_*` UCI spin options, and live `setoption` eval shift (`102 cp` → `180 cp`).
  - [ ] 5. Milestone 2: Port `engine_manager.py`, `ply_utils.py`, `polyglot_writer.py`, `pgn_writer.py`, and `uci_inspector.py` into `src/deepscout_mimic/` (`ISS-04..06`).
* **Build:** `.\build_engine.ps1 -Target patched -Arch x86-64-bmi2` | Status: `VERIFIED` (`4746616 == 4746616` nodes, 47/47 bestmoves, 2668137 nps)

## Locked Decisions
* **No NNUE:** Pure HCE via `SF_classical` (`9587eee`) exposing 11 `Weight_*` UCI spin options (`0–200`, default `100`):
  * `Weight_Pawns`, `Weight_Mobility`, `Weight_Space`, `Weight_Threats`, `Weight_Passed`, `Weight_Initiative`
  * Asymmetric King Safety: `Weight_KingAttack`, `Weight_KingDefense`
  * Imbalance / Liquidation: `Weight_Knights`, `Weight_Bishops`, `Weight_Trades`
  * Native: `Contempt`, `Analysis Contempt`, `UCI_LimitStrength`, `UCI_Elo`
* **Zero-PATH Self-Contained Layout:** `.venv/` (Python 3.12, editable `deepscout-mimic`), `tools/w64devkit/` (portable C++ toolchain), `engines/` (`sf_classical_base.exe`, `sf_classical_mimic.exe`). All gitignored.
* **No Cross-Repo Mingling:** `src/deepscout_mimic/` is pure Python (`zero PyQt6/PySide6/fastapi`), reads copied `.sqlite` fixtures via DuckDB `READ_ONLY` attach (`ISS-07`), and outputs `custom_engines.json`-compatible profiles + Polyglot `.bin` books.
* **Loss Function:** Smooth Centipawn Gap Loss at shallow fixed depth (depth 7–8) on 150–300 ambiguous middlegame FENs (+ 50 holdout FENs):
  `Loss = mean(max(0, eval(engine_best) - eval(player_move)))`
