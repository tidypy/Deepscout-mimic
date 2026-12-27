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
