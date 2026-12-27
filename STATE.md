# STATE.md — `deepscout-mimic`

* **Phase:** 1 — Repo & Engine Foundation
* **Branch:** `main`
* **Goal:** Clean scaffold committed; clone `SF_classical` and draft `patches/sf_classical_weights.patch`.
* **Plan:**
  - [x] 1. Rename `AGENT.md` → `AGENTS.md`, fix MD fences, create `.gitignore`, fold `DESIGN.md` into `README.md`, delete `proposed arch read.txt`.
  - [x] 2. Initialize git repo, link remote `origin`, commit scaffold (`18b1efb`).
  - [x] 3. Clone `SF_classical` (`9587eee`) into `Stockfish/` and draft `patches/sf_classical_weights.patch` (`git apply --check` passed).
  - [ ] 4. Run **Hostile Judge** review on `patches/sf_classical_weights.patch`, install MSYS2 MinGW64, and verify baseline vs. patched `bench` node count.
* **Build:** `make -j profile-build ARCH=x86-64-bmi2 COMP=mingw` | Status: `NOT_RUN` (MSYS2 MinGW64 not installed yet)

## Locked Decisions
* **No NNUE:** Pure HCE via `SF_classical` (`9587eee`) exposing 11 `Weight_*` UCI spin options (`0–200`, default `100`):
  * `Weight_Pawns`, `Weight_Mobility`, `Weight_Space`, `Weight_Threats`, `Weight_Passed`, `Weight_Initiative`
  * Asymmetric King Safety: `Weight_KingAttack`, `Weight_KingDefense`
  * Imbalance / Liquidation: `Weight_Knights`, `Weight_Bishops`, `Weight_Trades`
  * Native: `Contempt`, `Analysis Contempt`, `UCI_LimitStrength`, `UCI_Elo`
* **Loss Function:** Smooth Centipawn Gap Loss at shallow fixed depth (depth 7–8) on 150–300 ambiguous middlegame FENs (+ 50 holdout FENs):
  `Loss = mean(max(0, eval(engine_best) - eval(player_move)))`
* **Legacy Reuse:** Port headless modules from `KomodoED-Tidypy-Chess-Repertoire-Builder` (`engine_manager.py`, `ply_utils.py`, `polyglot_writer.py`, `pgn_writer.py`). Drop `PyQt6` and `qt-material`.

## Planned Layout
```text
deepscout-mimic/
├── src/
│   ├── engine_manager.py
│   ├── uci_inspector.py
│   ├── duckdb_source.py
│   ├── tuner.py
│   ├── repertoire_worker.py
│   ├── polyglot_writer.py
│   ├── pgn_writer.py
│   └── ply_utils.py
├── patches/
│   └── sf_classical_weights.patch
├── AGENTS.md
├── STATE.md
├── ISSUES.md
├── TODO.md
└── README.md
```
