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
- [x] Benchmark convergence on two contrasting player sets (`Patricia 4 v2` `EAS=73.3` vs. `Maia-2200` `EAS=42.0` on copied `test_patricia2800Games_copy.sqlite`, 60 trials, 4 workers, ambiguity-filtered `180+50` FENs): `Maia-2200` holdout gap dropped `49.20 → 46.26 cp` (Top-1 `30% → 36%`, Top-3 `64% → 68%`); `Patricia 4 v2` holdout Top-3 rose `76% → 80%` with contrasting learned weights (`Mobility=140, Pawns=45` vs. `Mobility=70, Pawns=125`).

## Milestone 4 — Repertoire Modes & Docs
- [x] Wire Modes 1–4 CLI entrypoint (Player Emulator, Player Repertoire, Anti-Player Repertoire, Anti-Player Emulator) (`src/deepscout_mimic/modes.py`, `src/deepscout_mimic/cli.py`, `deepscout-mimic` script; 16/16 pytest checks passing).
- [x] Write "Under the Hood" architecture section in `README.md`.