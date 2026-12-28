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

## Under the Hood
1. **Patched `SF_classical` (`patches/sf_classical_weights.patch`):**
   * Exposes all 11 `Weight_*` UCI spin options (`0–200`, default `100`) strictly inside `src/ucioption.cpp` and `src/evaluate.cpp` with zero search/pruning constant modifications.
   * All weights are stored in `std::atomic<int>` and snapshotted once per `Evaluation<T>`; `on_weight_change` updates weights and calls `TT.clear()` so stale transposition entries never leak across `setoption` calls.
   * Scaling uses anti-symmetric nearest-integer rounding with an exact `w == 100` short-circuit—verified bit-for-bit identical in `bench` node count (`4,746,616` nodes, 47/47 bestmoves) against unpatched `SF_classical` (`9587eee`).
   * `Weight_Initiative` re-clamps post-scaling to preserve Stockfish's sign-preservation invariant in `winnable()`; `Weight_KingAttack` / `Weight_KingDefense` and `Weight_Trades` use root-perspective `rootUs` (matching native `Thread::contempt`), with `Weight_Trades > 100` smoothly tapering to zero when clearly down material so a losing side never self-liquidates.
2. **DuckDB Read-Only Data Layer (`src/deepscout_mimic/duckdb_source.py`):**
   * Attaches copied DeepScout `.sqlite`/`.lcdb` fixtures via `ATTACH '...' AS db (TYPE SQLITE, READ_ONLY)` inside `try/finally: con.close()` (with a PGN fallback loader).
   * Filters strictly on SQL metadata (`LOWER(TRIM(...))`, parenthesized `OR`, optional `GameQuality.DERIVED_TIER` join by `GAME_ID` UUID4), decoding `pgn`, raw `bytes` `_DATA_`, `XPV`, and `[SetUp "1"]`/`[FEN "..."]` on-demand in Python.
   * Computes a clean Stefan-style `eas_score` alongside three orthogonal zero-engine behavioral axes (`sac_appetite`, `positional_pressure`, and equal-material `trade_appetite`) plus `sample_confidence` (`0..1`, combining sample size and cross-game consistency) to drive multi-axis Mode 4 counter-profiles and Mode 1 Trial #1 warm-start priors.
   * Performs a game-grouped train/holdout split (`game_id`-disjoint by default) to prevent train/holdout leakage.
3. **Rustuna Multiprocess Tuner (`src/deepscout_mimic/tuner.py`):**
   * Coordinates parallel Windows `spawn` workers (`logical_cpus - 2`, `Threads = 1` per worker) over `SQLite3TrialQueue` + `JournalFileStorage`, pre-enqueuing Trial #0 (`all Weight_* = 100`) and optional Trial #1 (`EASStyleVector.suggested_mimic_weights()`) before spawning.
   * Uses a one-sided anti-deflation Centipawn Gap Loss (`gap / min(1.0, max(0.40, mean(Weight_*) / 100))`) during optimization—blocking both `< 100` global weight deflation and `> 100` dummy-weight denominator inflation—while reporting holdout comparisons strictly in un-rescaled raw centipawns (`scale = 1.0`). Enforces manual early-stopping at `< 25%` of training FENs and strict RFC 8259 JSON finiteness (`±10000` cp mate clamp, finite missing-score penalties, `math.isfinite()` guards).
   * Evaluates holdout Centipawn Gap Loss plus Top-1 / Top-3 move agreement and exports DeepScout `UserData/custom_engines.json`-compatible profiles with `UCI_LimitStrength` + `UCI_Elo` applied *after* style tuning.
4. **4-Mode CLI, Repertoire Builders, 7-Style Move Selector & Persona Bots (`src/deepscout_mimic/modes.py`, `move_selector.py`, `trap_book.py`, `cli.py`, `polyglot_writer.py`):**
   * Exposes `deepscout-mimic` subcommands (`emulator`, `repertoire`, `anti-repertoire`, `anti-emulator`, `select-move`, `trap-book`, `persona-preset`, `inspect-uci`) with `--json` line output for standalone CLI or DeepScout Tauri/FastAPI sidecar integration.
   * `move_selector.py` wraps **any** UCI engine (tuned `SF_classical` HCE or Stockfish NNUE) with a pure-Python `MultiPV` + depth-6 `MultiPV=2` reply-fragility layer across 7 styles (`normal`, `tricky !?`, `brilliant !!`, `solid`, `endgame`, `youre_welcome`, `swindler`), including a 2-phase `gift` → `snap_back` latch, greedy gambit acceptance, anti-trade comeback scoring, and 1-ply stalemate-trap detection.
   * `trap_book.py` compiles 21 curated gambit-acceptance & trap walk-in lines (QGA, Jobava & Classic London `Nc7+` rook forks, KGA Muzio, Fried Liver, Evans, Danish, Smith-Morra `Bxf7+`, Stafford, Englund, Traxler, etc.) plus a zero-engine DuckDB `READ_ONLY` / PGN comeback miner into Zobrist-sorted Polyglot `.bin` books.
   * `PolyglotWriter` deduplicates by Zobrist hash, encodes standard castling as king-captures-rook per Polyglot specification, and sorts entries within each bucket by descending weight.

## Workflow Diagrams (Per Feature)

### Mode 1 — Player Emulator (`emulator`)
```mermaid
flowchart LR
    A["Copied DeepScout .sqlite or .pgn"] --> B["DuckDB READ_ONLY Attach / PGN Loader"]
    B --> C["compute_eas_vector (Zero-Engine EAS)"]
    B --> D["extract_middlegame_fens (Moves 12-32, >=14 pieces, Zobrist dedup)"]
    D --> E["Optional Engine Ambiguity Filter (2-4 moves within 60cp, non-blunder)"]
    E --> F["Game-Grouped Split (Zero game_id Leakage: Train + Holdout)"]
    F --> G["Coordinator: Enqueue Trial #0 (100s) + Trial #1 (3-Axis EAS Prior)"]
    G --> H["Parallel Rustuna Workers (Scale-Invariant Gap Loss, reconfigure + TT.clear)"]
    H --> I["Early-Stop Check at <25% FENs + Strict Finite JSON Journal"]
    I --> J["Holdout Eval (Gap cp, Top-1%, Top-3%)"]
    J --> K["Apply Post-Tuning UCI_Elo -> custom_engines.json Profile"]
```

### Mode 2 — Player Repertoire (`repertoire`)
```mermaid
flowchart LR
    A["Copied DeepScout .sqlite or .pgn"] --> B["load_player_games (READ_ONLY / Tier-Gated)"]
    B --> C["Walk Opening Plies (1..max_opening_ply)"]
    C --> D["Deduplicate by Polyglot Zobrist Hash + Move UCI"]
    D --> E["Count Frequencies & W/D/L (Skip '*' in Win-Rate)"]
    E --> F["PolyglotWriter (Frequency Weight, King-Captures-Rook Castling, Sort Desc)"]
    F --> G["Export Player .bin Book + Optional Annotated Tabiya .pgn"]
```

### Mode 3 — Anti-Player Repertoire (`anti-repertoire`)
```mermaid
flowchart LR
    A["Copied DeepScout .sqlite or .pgn"] --> B["load_player_games (READ_ONLY)"]
    B --> C["Collect Opponent-Turn Opening Positions"]
    C --> D["Score Target Player Win-Rate per (Zobrist, Counter-Move)"]
    D --> E["Filter Lowest Win-Rate Tabiyas (<= max_target_win_rate)"]
    E --> F["Optional EngineManager Probe (Confirm/Reinforce Top Counter-Moves)"]
    F --> G["Weight Inversely to Target Win-Rate -> PolyglotWriter"]
    G --> H["Export Counter-Repertoire .bin Book + Optional .pgn"]
```

### Mode 4 — Anti-Player Emulator (`anti-emulator`)
```mermaid
flowchart LR
    A["Copied DeepScout .sqlite or .pgn"] --> B["load_player_games (READ_ONLY)"]
    B --> C["compute_eas_vector (Pure EAS + sac_appetite, positional_pressure, trade_appetite, confidence)"]
    C --> D["Multi-Axis Inversion Damped by sample_confidence"]
    D --> E["High Sac/Pressure -> Prophylactic Grinder (KingDefense, Trades, Pawns up)"]
    D --> F["High Trade Simplifier -> Sharp Attacker (Trades down, Initiative & KingAttack up)"]
    E --> G["build_custom_engine_profile (+ Optional UCI_Elo)"]
    F --> G
    G --> H["Export Anti-Player custom_engines.json Profile"]
```

### Phase 2 — DeepScout Chess Integration (`/api/v1/mimic/*`)
```mermaid
flowchart TD
    UI["DeepScout Tauri / React UI"] --> API["DeepScout FastAPI (core/api/main.py)"]
    API --> R["core/features/mimic/router.py (/api/v1/mimic/*)"]
    R --> PKG["Editable Package: deepscout_mimic (Separate Repo, Zero ../ Imports)"]
    PKG --> DB["DuckDB READ_ONLY SQLite Attach (Zero Schema Mutations)"]
    PKG --> ENG["engines/sf_classical_mimic.exe (11 Weight_* HCE Levers)"]
    PKG --> OUT["Outputs: custom_engines.json Profile + Polyglot .bin Book"]
```

## Stack
* **Database Source:** DeepScout SQLite fixtures via DuckDB `READ_ONLY` attach (with PGN fallback)
* **Base Tunable Engine:** Patched Stockfish `SF_classical` (`9587eee`, pure HCE, zero NNUE) + universal UCI introspection
* **Optimizer:** `rustuna` (Python 3.11+, zero runtime dependencies)
* **Target Integration:** Standalone namespaced package (`src/deepscout_mimic/`) + CLI/JSON-lines sidecar; Phase 2 live editable install (`pip install -e`) into DeepScout's `.venv`

## Setup (Windows / Python 3.11+ — Zero-PATH)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\build_engine.ps1 -Target patched -Arch x86-64-bmi2
.\.venv\Scripts\python.exe -m pytest -v
```

## CLI Usage
```powershell
# Inspect tunable Weight_* options on the patched binary
.\.venv\Scripts\deepscout-mimic.exe inspect-uci --engine engines\sf_classical_mimic.exe

# Mode 1: Player Emulator (tune HCE weights + export DeepScout profile JSON)
.\.venv\Scripts\deepscout-mimic.exe emulator --source samples\games.sqlite --player "Kasparov" --engine engines\sf_classical_mimic.exe --output-dir out\kasparov --elo 2750

# Mode 2: Player Repertoire (frequency-weighted Polyglot .bin book)
.\.venv\Scripts\deepscout-mimic.exe repertoire --source samples\games.sqlite --player "Kasparov" --output-bin out\kasparov.bin

# Mode 3: Anti-Player Repertoire (counter-repertoire targeting lowest win-rate tabiyas, optional tricky/brilliant style)
.\.venv\Scripts\deepscout-mimic.exe anti-repertoire --source samples\games.sqlite --player "Kasparov" --output-bin out\anti_kasparov.bin --engine engines\sf_classical_mimic.exe --style tricky

# Styled Move Selector (tricky !?, brilliant !!, solid, endgame, youre_welcome, or swindler on any UCI engine)
.\.venv\Scripts\deepscout-mimic.exe select-move --fen "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4" --engine engines\sf_classical_mimic.exe --style tricky --elo 1750

# Turn-key Persona Presets ("You're Welcome Bot" & "Swindler Bot" profile JSON + Trap-Bait .bin book)
.\.venv\Scripts\deepscout-mimic.exe persona-preset --persona youre_welcome --engine engines\sf_classical_mimic.exe --output-dir out\personas --elo 1800
.\.venv\Scripts\deepscout-mimic.exe persona-preset --persona swindler --engine engines\sf_classical_mimic.exe --output-dir out\personas --elo 1850 --export-pgn

# Mode 4: Anti-Player Emulator (invert EAS style vector into neutralizing profile JSON)
.\.venv\Scripts\deepscout-mimic.exe anti-emulator --source samples\games.sqlite --player "Kasparov" --engine engines\sf_classical_mimic.exe --output-dir out\anti_kasparov --elo 2750
```
