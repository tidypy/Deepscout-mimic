# ISSUES.md — `deepscout-mimic`

## Open Engineering Fixes (Binary Acceptance Checks Required)

### [ISS-01] Rustuna: Manual Early-Stopping (No Built-In Pruners)
* **Problem:** `rustuna` lacks built-in pruners (`MedianPruner`, etc.).
* **Acceptance Check:** `tuner.py` checks running Centipawn Gap Loss at FEN checkpoint (e.g., 40/200) and aborts trials exceeding `best_loss * threshold`, returning a finite penalized score. Verified by a unit test confirming aborted trials evaluate < 25% of FENs.

### [ISS-02] Rustuna: Multiprocess Queue Sharing (`SQLite3TrialQueue`)
* **Problem:** Default `TrialQueue` is in-memory per process; `add_trial()` does not auto-queue.
* **Acceptance Check:** Multi-worker runs instantiate `rustuna.trial_queue.SQLite3TrialQueue(..., namespace=study_name)` and enqueue Trial #0 (all `Weight_* = 100`) before spawning workers. Verified by a 2-worker test executing Trial #0 exactly once.

### [ISS-03] Rustuna: Strict JSON Serialization (No `NaN` / `Infinity`)
* **Problem:** `JournalFileStorage` rejects `NaN` and `Infinity`.
* **Acceptance Check:** Mate scores clamp to `±10000` cp, missing/empty PVs map to a finite penalty, and `math.isfinite()` guards every returned loss and logged attribute. Verified by unit tests passing mate, `None`, and empty-PV fixtures.

### [ISS-04] Legacy Port: `engine_manager.py` `_robust_ping()` Bug
* **Problem:** Fallback calls non-existent `self.engine.is_ready()` on `chess.engine.SimpleEngine`, raising uncaught `AttributeError`.
* **Acceptance Check:** Replaced with `self.engine.ping()` retry loop; verified with a mocked slow-init engine test.

### [ISS-05] Legacy Port: In-Place `reconfigure()` & `root_moves` Scoring
* **Problem:** `engine_manager.py` only applies UCI options in `load()` and cannot score a specific human move via `searchmoves`.
* **Acceptance Check:** `reconfigure(options, clear_hash=True)` updates options without respawning PID; `analyze(..., root_moves=[move])` returns centipawn score for any legal move.

### [ISS-06] Legacy Port: Decouple PyQt6 from `worker.py`
* **Problem:** `worker.py` inherits from `QThread` and emits `pyqtSignal`.
* **Acceptance Check:** Zero `PyQt6` imports anywhere in `src/`; progress/events emit via Python callbacks or JSON lines on `stdout`.
