# STATE.md — `deepscout-mimic`

* **Phase:** 1 — Repo & Engine Foundation (Baseline Verified; Patched Binary Held for Hostile Judge)
* **Branch:** `main`
* **Goal:** Zero-PATH `.venv/` + portable `tools/w64devkit/` verified; baseline `SF_classical` built; awaiting Hostile Judge review on `patches/sf_classical_weights.patch`.
* **Plan:**
  - [x] 1. Normalize docs (`AGENTS.md`, `README.md`, `ISSUES.md`, `STATE.md`, `TODO.md`, `.gitignore`).
  - [x] 2. Clone `SF_classical` (`9587eee`) and draft `patches/sf_classical_weights.patch` (`git apply --check` passed).
  - [x] 3. Scaffold `src/deepscout_mimic/` + `pyproject.toml` (`pydantic>=2.6.0` included), create `.venv/`, install editable (`pip install -e .`).
  - [x] 4. Unpack portable `w64devkit` v2.12.1 (GCC 16.2.0 / Make 4.4.1) into `tools/w64devkit/` and build unpatched baseline `engines/sf_classical_base.exe`.
  - [~] 5. Resolve Hostile Judge v1 findings (`1 HIGH` + `2 MED` + `3 LOW` fixed in `patches/sf_classical_weights.patch` v2) and re-verify before building patched binary.
* **Build:** `.\build_engine.ps1 -Target baseline -Arch x86-64-bmi2` | Status: `VERIFIED` (Nodes searched: `4746616`, 1903 ms, 2494280 nps)

## Locked Decisions
* **No NNUE:** Pure HCE via `SF_classical` (`9587eee`) exposing 11 `Weight_*` UCI spin options (`0–200`, default `100`):
  * `Weight_Pawns`, `Weight_Mobility`, `Weight_Space`, `Weight_Threats`, `Weight_Passed`, `Weight_Initiative`
  * Asymmetric King Safety: `Weight_KingAttack`, `Weight_KingDefense`
  * Imbalance / Liquidation: `Weight_Knights`, `Weight_Bishops`, `Weight_Trades`
  * Native: `Contempt`, `Analysis Contempt`, `UCI_LimitStrength`, `UCI_Elo`
* **Zero-PATH Self-Contained Layout:** `.venv/` (Python 3.12, editable `deepscout-mimic`), `tools/w64devkit/` (portable C++ toolchain), `engines/` (binaries). All gitignored.
* **No Cross-Repo Mingling:** `src/deepscout_mimic/` is pure Python (`zero PyQt6/PySide6/fastapi`), reads copied `.sqlite` fixtures via DuckDB `READ_ONLY` attach (`ISS-07`), and outputs `custom_engines.json`-compatible profiles + Polyglot `.bin` books.
* **Loss Function:** Smooth Centipawn Gap Loss at shallow fixed depth (depth 7–8) on 150–300 ambiguous middlegame FENs (+ 50 holdout FENs):
  `Loss = mean(max(0, eval(engine_best) - eval(player_move)))`

## Planned Layout
```text
deepscout-mimic/
├── pyproject.toml
├── build_engine.ps1
├── src/
│   └── deepscout_mimic/
│       ├── __init__.py
│       ├── engine_manager.py
│       ├── uci_inspector.py
│       ├── duckdb_source.py
│       ├── tuner.py
│       ├── repertoire_worker.py
│       ├── polyglot_writer.py
│       ├── pgn_writer.py
│       └── ply_utils.py
├── patches/
│   └── sf_classical_weights.patch
├── AGENTS.md
├── STATE.md
├── ISSUES.md
├── TODO.md
└── README.md
```
