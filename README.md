# deepscout-mimic

Companion engine-tuning and repertoire module for **DeepScout Chess GUI** that mimics human players and builds **Emulated** or **Anti-Player** repertoires and sparring profiles.

## Core Modes
1. **Player Emulator:** Extracts a player's middlegame decision set and style vector from DeepScout's DuckDB tables, then tunes HCE UCI weights via **Rustuna** until the engine reproduces their move choices.
2. **Player Repertoire:** Deduplicates a player's actual opening lines by Zobrist hash, validates/patches thin branches, and exports a frequency-weighted Polyglot `.bin` book.
3. **Anti-Player Repertoire:** Targets a player's lowest win-rate tabiyas, high-error plies, and overextended gambits to build a counter-repertoire `.bin` / PGN.
4. **Anti-Player Emulator:** Inverts the target player's style vector (e.g., high-EAS attacker → low-EAS prophylactic grinder) to produce a sparring opponent engineered to neutralize their style.

## Architecture & Design
### Core Thesis
For human sparring (< 2850 Elo), NNUE strength is counterproductive because neural weights cannot be cleanly steered toward human middlegame styles (e.g., Kramnik structural pawn pushes vs. Kasparov piece activity). Instead, `deepscout-mimic` combines:
* **Opening Identity:** Frequency-weighted or counter-repertoire Polyglot `.bin` books.
* **Middlegame Style:** Pure Hand-Crafted Evaluation (HCE) using a patched **Stockfish `SF_classical`** (commit `9587eee`, final peak of Stockfish's pure classical search/eval with `Contempt` and `UCI_Elo` intact) exposing 11 asymmetric `Weight_*` UCI multipliers (`0–200`, default `100`).
* **Human Strength Cap:** Native `UCI_LimitStrength` + `UCI_Elo` applied *after* style tuning.

### Data Pipeline (DuckDB-First)
1. **Style Profiling (Zero-Engine Pass):** Query DeepScout's DuckDB tables to compute a player's EAS-style vector (total sacs, early sacs ≤ move 39, short wins ≤ 49 moves, bad draws, average win length, trade rate) and unique Zobrist tabiyas.
2. **Stylistic FEN Extraction:** Filter for middlegame positions (moves ~12–32, piece count ≥ 14) where 2–4 candidate moves are within 40–60 cp and the human's move is non-blunder—eliminating forced recaptures and book moves. Split into ~150–300 training FENs + 50 holdout FENs.
3. **Optimization Loop (Rustuna):**
   * Introspect tunable `spin` options dynamically via `uci` handshake.
   * Run shallow fixed-depth search (depth 7–8) across parallel workers.
   * Minimize smooth **Centipawn Gap Loss**: `Loss = mean(max(0, eval(engine_best) - eval(player_move)))`
   * Save winning UCI option profile JSON alongside Mode 2 / Mode 3 `.bin` book.

### Target `SF_classical` UCI Levers
* `Weight_Pawns`, `Weight_Mobility`, `Weight_Space`, `Weight_Threats`, `Weight_Passed`, `Weight_Initiative`
* Asymmetric King Safety: `Weight_KingAttack` (own attack) vs. `Weight_KingDefense` (own defense)
* Imbalance / Liquidation: `Weight_Knights`, `Weight_Bishops`, `Weight_Trades`
* Native: `Contempt`, `Analysis Contempt`, `UCI_LimitStrength`, `UCI_Elo`

## Stack
* **Database Source:** DeepScout DuckDB tables (with PGN fallback)
* **Base Tunable Engine:** Patched Stockfish `SF_classical` (pure HCE, zero NNUE) + universal UCI introspection
* **Optimizer:** `rustuna` (Python 3.11+, zero runtime dependencies)
* **Target Integration:** Standalone CLI/sidecar worker first; direct Tauri/Rust integration into DeepScout later

## Setup (Windows / Python 3.11+)
```bash
python -m venv .venv
.venv\Scripts\activate
pip install python-chess psutil rustuna duckdb
```
