# AGENTS.md — `deepscout-mimic`

## Mission & Architecture
Companion module for **DeepScout Chess GUI** (Tauri/Rust + DuckDB + Python sidecar) that builds 4-mode human-play sparring profiles (< 2850 Elo):
1. **Player Emulator:** Tunes HCE UCI weights via `rustuna` on DuckDB middlegame FENs to reproduce a player's move choices.
2. **Player Repertoire:** Frequency-weighted Polyglot `.bin` + DeepScout repertoire table deduplicated by Zobrist hash.
3. **Anti-Player Repertoire:** Counter-repertoire targeting the player's lowest win-rate tabiyas and high-error plies.
4. **Anti-Player Emulator:** Inverts the player's EAS style vector to neutralize their style.

## Locked Stack & Rules
* **Engine Base:** Stockfish `SF_classical` (tag `SF_classical`, commit `9587eee`) — pure HCE, zero NNUE, intact `Contempt` and `UCI_Elo`.
* **Optimizer:** `rustuna` (Python 3.11+, zero runtime deps).
* **Environment:** Windows (Acer A16 gaming laptop), self-contained zero-PATH `.venv/` + portable `tools/w64devkit/` for C++ builds. (MSYS2 / Linux fallback optional.)
* **Package Layout:** Namespaced `src/deepscout_mimic/` with `pyproject.toml` (`pip install -e .`). Separate `.venv`s, zero `../` or `sys.path` imports. Test against copied `.sqlite` fixtures, never DeepScout's live DB.
* **Documentation Discipline:** No ad-hoc `.md` files. Only maintain `README.md`, `AGENTS.md`, `STATE.md`, `ISSUES.md`, `TODO.md`.
* **No Excuse Comments:** Use binary, verifiable acceptance checks. Never leave comments explaining away skipped requirements.
* **Task Planning:** Always include a Suggested Model & Reasoning level per task.

## Trust Ladder (One-Way Doors — Require Explicit Human Approval)
* Deleting source files, force-pushing, or rewriting git history.
* Modifying DeepScout's production DuckDB schema or tables directly.
* Altering `SF_classical` search/pruning constants outside `ucioption.cpp` and `evaluate.cpp`.

## Hostile Judge Requirement
Flag any non-trivial diff (especially `patches/sf_classical_weights.patch`, `src/tuner.py`, and `src/duckdb_source.py`) for a clean-context review by a **different model family** instructed to hunt for bugs, edge cases, and invalid assumptions.
