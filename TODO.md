# TODO.md — `deepscout-mimic`

## Milestone 1 — Repo & Engine Foundation
- [x] Initialize `deepscout-mimic` git repo with `.gitignore`, `README.md`, `AGENTS.md`, `STATE.md`, `ISSUES.md`, `TODO.md`.
- [x] Clone `SF_classical` (`9587eee`) locally and verify baseline build (`.\build_engine.ps1 -Target baseline -Arch x86-64-bmi2` via portable `tools/w64devkit/`; `bench` = `4746616` nodes).
- [x] Author `patches/sf_classical_weights.patch` (`src/ucioption.cpp` + `src/evaluate.cpp`) exposing the `Weight_*` spin options.
- [x] Run **Hostile Judge** pass (different model family) on `sf_classical_weights.patch` before compiling.
- [x] Verify binary check: `uci` output lists all `Weight_*` options; `bench` with all weights at `100` matches unpatched `SF_classical` node count (`4746616`) identically.

## Milestone 2 — Headless Core & UCI Inspector
- [x] Port `engine_manager.py`, `ply_utils.py`, `polyglot_writer.py`, `pgn_writer.py` into `src/deepscout_mimic/` (fixing `ISS-04`, `ISS-05`, `ISS-06`; 9/9 pytest checks passing).
- [x] Extract headless `src/deepscout_mimic/uci_inspector.py` from `uci_dialog.py` (including Komodo mutex rules for BYO-engine compatibility).

## Milestone 3 — DuckDB Source & Rustuna Tuner
- [x] Build `src/deepscout_mimic/duckdb_source.py`: compute player EAS vector + extract 150–300 ambiguous middlegame FENs (+ 50 holdout, game-grouped, `ISS-07` verified).
- [x] Build `src/deepscout_mimic/tuner.py` using `rustuna` with `ISS-01`, `ISS-02`, and `ISS-03` fixes baked in (13/13 pytest checks passing).
- [x] Run **Hostile Judge** pass on `tuner.py` and `duckdb_source.py`.
- [x] Benchmark convergence on two contrasting player sets (`Patricia 4 v2` `EAS=72.0` vs. `Maia-2200` `EAS=39.8` at `filter_depth=8`, `search_depth=7`, 48 trials, 4 workers, one-sided anti-deflation loss + fixed **raw-cp** holdout evaluation): Cold no-prior overfits raw holdout (`66.72 → 70.70 cp` and `58.45 → 80.00 cp`), whereas **Trial #1 3-axis EAS warm-start prior drops raw holdout gap decisively on both** (`Patricia 4 v2` `200+100` FENs: **`66.72 → 57.63 cp` [−13.6%]**, Top-3 `72% → 74%`; `Maia-2200` `160+80` FENs: **`58.45 → 42.61 cp` [−27.1%]**, Top-3 **`60.0% → 73.8%`**).

## Milestone 4 — Repertoire Modes & Docs
- [x] Wire Modes 1–4 CLI entrypoint (Player Emulator, Player Repertoire, Anti-Player Repertoire, Anti-Player Emulator) (`src/deepscout_mimic/modes.py`, `src/deepscout_mimic/cli.py`, `deepscout-mimic` script; 16/16 pytest checks passing).
- [x] Write "Under the Hood" architecture section in `README.md`.
- [ ] Procure a real PGN/SQLite set (100–300 games, e.g., Hikaru, GothamChess, or another recognizable player) into `samples/` for a blind Default `SF_classical` vs. Tuned `deepscout-mimic` holdout test (+ optional 1-video YouTube qualitative demo).
- [x] Optional Mode 3 upgrade: wired **Tricky (`!?`)**, **Brilliant (`!!`)**, **Solid (`solid` — uber-defensive fortress)**, and **Endgame (`endgame` — Queen-trade/passed-pawn/active-king sorcery)** root selectors in `src/deepscout_mimic/move_selector.py`, Mode 3 (`--style`), CLI `select-move`, and DeepScout `POST /api/v1/mimic/select-move`.
- [x] 2-Phase Persona Sparring Bots (**"You're Welcome Bot"** `youre_welcome` & **"Swindler Bot"** `swindler`): wired `gift` → `snap_back` latch (+ `--cat-and-mouse`), 21-line curated + DuckDB-mined Trap-Bait Polyglot `.bin` builder (`src/deepscout_mimic/trap_book.py`), `persona-preset` CLI, and DeepScout `POST /api/v1/mimic/persona-preset` (`25/25` pytest passing).
