# ISSUES.md — `deepscout-mimic`

## Open Engineering Fixes (Binary Acceptance Checks Required)

### [ISS-01] Rustuna: Manual Early-Stopping (No Built-In Pruners) — RESOLVED
* **Problem:** `rustuna` lacks built-in pruners (`MedianPruner`, etc.).
* **Acceptance Check:** `tuner.py` checks running Centipawn Gap Loss at FEN checkpoint (20% < 25%) and aborts trials exceeding `best_loss * threshold`, returning a finite penalized score. Verified by `tests/test_milestone3.py::test_iss01_manual_early_stopping_aborts_under_25_percent` (4/20 FENs evaluated).

### [ISS-02] Rustuna: Multiprocess Queue Sharing (`SQLite3TrialQueue`) — RESOLVED
* **Problem:** Default `TrialQueue` is in-memory per process; `add_trial()` does not auto-queue.
* **Acceptance Check:** Multi-worker runs instantiate `rustuna.trial_queue.SQLite3TrialQueue(..., namespace=study_name)` and enqueue Trial #0 (all `Weight_* = 100`) before spawning workers. Verified by `tests/test_milestone3.py::test_iss02_two_worker_sqlite_queue_executes_trial0_exactly_once`.

### [ISS-03] Rustuna: Strict JSON Serialization (No `NaN` / `Infinity`) — RESOLVED
* **Problem:** `JournalFileStorage` rejects `NaN` and `Infinity`.
* **Acceptance Check:** Mate scores clamp to `±10000` cp, missing/empty PVs map to a finite penalty, and `math.isfinite()` guards every returned loss and logged attribute. Verified by `tests/test_milestone3.py::test_iss03_strict_json_finite_guards_mate_none_empty_pv`.

### [ISS-04] Legacy Port: `engine_manager.py` `_robust_ping()` Bug — RESOLVED
* **Problem:** Fallback calls non-existent `self.engine.is_ready()` on `chess.engine.SimpleEngine`, raising uncaught `AttributeError`.
* **Acceptance Check:** Replaced with `self.engine.ping()` retry loop; verified with a mocked slow-init engine test (`tests/test_milestone2.py::test_iss04_robust_ping_retry_without_is_ready`).

### [ISS-05] Legacy Port: In-Place `reconfigure()` & `root_moves` Scoring — RESOLVED
* **Problem:** `engine_manager.py` only applies UCI options in `load()` and cannot score a specific human move via `searchmoves`.
* **Acceptance Check:** `reconfigure(options, clear_hash=True)` updates options without respawning PID; `analyze(..., root_moves=[move])` returns centipawn score for any legal move (`tests/test_milestone2.py::test_iss05_reconfigure_preserves_pid_and_scores_root_moves`).

### [ISS-06] Legacy Port: Decouple PyQt6 from `worker.py` — RESOLVED
* **Problem:** `worker.py` inherits from `QThread` and emits `pyqtSignal`.
* **Acceptance Check:** Zero `PyQt6`, `PySide6`, or `fastapi` imports anywhere in `src/deepscout_mimic/`; progress/events emit via Python callbacks or JSON lines on `stdout` (`tests/test_milestone2.py::test_iss06_zero_forbidden_gui_or_web_imports`, `test_iss06_repertoire_worker_headless_callback_and_json_stdout`).

### [ISS-07] DeepScout SQLite / DuckDB Compatibility Guardrails — RESOLVED
* **Problem:** Proven DeepScout failure modes (`B4`, `B6`, `B9`, `B27`, `B28`, `B43`, `CR-3`, `CR-8`, `P1-1`, `P2-1`, `P3-1`, `DSD-43`, `DSD-56`) include Windows file locks, BLOB regex overhead, `rowid`/`recno` drift, `bytes` vs. `str` decoding, unparenthesized `OR` filters, fake `1500` Elo fallbacks, `*` counted as draws, missing `[FEN]` setup handling, and silent engine fallbacks.
* **Acceptance Check:** `duckdb_source.py` attaches copied SQLite fixtures via `READ_ONLY` in `try/finally: con.close()`, filters metadata in DuckDB without `_DATA_` regex casts, decodes `_DATA_` (`bytes`/`str`) on-demand in Python, keys on `GAME_ID` UUID4, uses parameterized `LOWER(TRIM(...))` SQL with parenthesized `OR` clauses, skips `"*"` results / fake `1500` defaults, respects `DERIVED_TIER` and `[SetUp "1"]`/`[FEN]`, and `engine_manager.py` fails loudly if `uciok` is not received. Verified by `tests/test_milestone3.py::test_iss07_duckdb_sqlite_fixture_guardrails_and_zero_leakage_split`.

### [ISS-08] Persona MoveSelector & Trap-Bait Book Hardening (Hostile Judge `4c21365`) — RESOLVED
* **Problem:** (1) Unvalidated SAN typos in `CURATED_BAIT_LINES` could abort `build_trap_bait_book()` wholesale; (2) `min_material_swing=1` allowed ordinary 1-pawn opening fluctuations to flood the Swindler comeback book; (3) unbounded `+260` `gambit_accept` bonus could let a `-370 cp` piece-hanging pawn grab beat a clean `-210 cp` gift; (4) `select_move_for_fen()` opened and searched the `.bin` book twice on Phase 1 hits.
* **Acceptance Check:** `trap_book.py` exposes `validate_curated_bait_lines()` (strictly verifying all 21 curated SAN lines), guards per-line parsing, and separates `min_comeback_deficit=2` from `min_gambit_grab=1`; `move_selector.py` damps `gambit_accept` by concession (`260 - 0.65 * concession` + `-120` sacrifice penalty `<= -260 cp`) and uses single-pass `_build_book_gift_result()`. Verified by `tests/test_move_selector.py::test_curated_trap_book_accepts_qga_and_london_nc7_fork_and_mines_comebacks` and `test_youre_welcome_two_phase_gambit_trap_latch_and_cat_and_mouse`.

### [ISS-09] Live GUI Sparring Latency: Persistent `EngineManager` vs. One-Shot `/select-move` — OPEN (UI Integration)
* **Problem:** `POST /api/v1/mimic/select-move` calls `select_move_for_fen()`, which spawns and closes a fresh UCI process per request. While `SF_classical` depth-10 + 6 depth-6 reply probes take only ~30–80 ms of search time, respawning a heavy NNUE binary (50–80 MB net) on every move adds ~300–600 ms startup overhead and loses TT warmth in live bullet/blitz GUI sparring.
* **Acceptance Check:** When wiring live DeepScout GUI sparring against `tricky` / `brilliant` / `solid` / `endgame` / `youre_welcome` / `swindler`, hold one persistent `EngineManager` per active game session and call `select_styled_move(mgr, board, ...)` directly (reserving `select_move_for_fen()` for stateless one-off probes).

