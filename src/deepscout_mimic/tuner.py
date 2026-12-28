"""Rustuna HCE weight optimizer with manual early-stopping (ISS-01), SQLite3TrialQueue (ISS-02), and strict finite JSON guards (ISS-03)."""

import gc
import json
import math
import multiprocessing
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

import chess
from pydantic import BaseModel, Field
import rustuna
from rustuna.samplers import TPESampler
from rustuna.storages import JournalFileStorage
from rustuna.trial import TrialState
from rustuna.trial_queue import SQLite3TrialQueue

from deepscout_mimic.config import Priority, SystemResources
from deepscout_mimic.duckdb_source import MiddlegameSample
from deepscout_mimic.engine_manager import AnalysisResult, EngineManager
from deepscout_mimic.uci_inspector import enforce_komodo_mutex, inspect_engine

MATE_CLAMP_CP = 10000
MISSING_PV_GAP_PENALTY_CP = 500.0


class PositionEvaluator(Protocol):
    """Minimal evaluator protocol satisfied by EngineManager and mock test fixtures."""

    def reconfigure(self, options: Dict[str, Any], clear_hash: bool = True) -> None: ...

    def analyze(
        self,
        board: chess.Board,
        depth_limit: int = 0,
        time_limit: float = 0.0,
        multipv: int = 1,
        root_moves: Optional[List[chess.Move]] = None,
    ) -> List[AnalysisResult]: ...


class TunerConfig(BaseModel):
    """Configuration for a Rustuna HCE style-tuning run."""

    engine_path: Path
    study_name: str
    work_dir: Path
    n_trials: int = 40
    n_workers: int = 0  # 0 = auto (logical_cpus - 2)
    search_depth: int = 7
    hash_mb_per_worker: int = 32
    priority: Priority = Priority.BELOW_NORMAL
    # ISS-01: manual early-stopping at < 25% FEN checkpoint
    early_stop_enabled: bool = True
    early_stop_checkpoint_fraction: float = 0.20
    early_stop_threshold: float = 1.25
    early_stop_min_margin_cp: float = 8.0
    early_stop_penalty_cp: float = 50.0
    # ISS-03: finite score clamps
    mate_cp: int = MATE_CLAMP_CP
    missing_pv_penalty_cp: float = MISSING_PV_GAP_PENALTY_CP
    # Optional subset of Weight_* options (None = auto-introspect via UCI)
    weight_names: Optional[List[str]] = None
    weight_min: int = 40
    weight_max: int = 170
    weight_step: int = 5
    # Optional Trial #1 warm-start prior (e.g. from EASStyleVector.suggested_mimic_weights())
    warm_start_weights: Optional[Dict[str, int]] = None
    # Prevent degenerate scale-deflation (shrinking all Weight_* -> 40 to compress raw cp diffs)
    normalize_by_weight_scale: bool = True
    seed: int = 42


class EvalSummary(BaseModel):
    """Aggregate evaluation metrics on a FEN split (train or holdout)."""

    mean_gap_cp: float
    top1_agreement: float
    top3_agreement: Optional[float] = None
    fens_evaluated: int
    fens_total: int
    early_stopped: bool = False


class CustomEngineProfile(BaseModel):
    """DeepScout UserData/custom_engines.json-compatible engine profile."""

    id: str
    name: str
    path: str
    elo: str
    style: str
    icon: str = "🎭"
    supports_elo: bool = True
    options: Dict[str, Any] = Field(default_factory=dict)
    is_custom: bool = True
    book_path: Optional[str] = None
    move_style: Optional[str] = None
    cat_and_mouse: bool = False


class TuningResult(BaseModel):
    """Final output of a completed Rustuna tuning session."""

    study_name: str
    engine_path: str
    n_trials_completed: int
    baseline_trial_number: Optional[int] = None
    baseline_train_loss_cp: Optional[float] = None
    best_trial_number: int
    best_train_loss_cp: float
    best_weights: Dict[str, int]
    baseline_holdout: Optional[EvalSummary] = None
    best_holdout: Optional[EvalSummary] = None
    journal_path: str
    queue_path: str


def clamp_score_cp(
    score_cp: Optional[int],
    score_mate: Optional[int],
    mate_cp: int = MATE_CLAMP_CP,
    missing_penalty: int = -MATE_CLAMP_CP,
) -> int:
    """Clamp mate/cp/None scores to a guaranteed-finite integer in [-mate_cp, +mate_cp] (ISS-03)."""
    if score_mate is not None:
        if score_mate > 0:
            return int(max(1, mate_cp - min(abs(score_mate), 999)))
        if score_mate < 0:
            return -int(max(1, mate_cp - min(abs(score_mate), 999)))
        return -int(mate_cp)
    if score_cp is not None and math.isfinite(score_cp):
        return int(max(-mate_cp, min(mate_cp, score_cp)))
    return int(missing_penalty)


def ensure_finite_float(value: Any, fallback: float = float(MATE_CLAMP_CP)) -> float:
    """Guarantee a strict JSON-serializable finite float (ISS-03)."""
    try:
        val = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    if not math.isfinite(val):
        return float(fallback)
    return val


def sanitize_user_attrs(attrs: Dict[str, Any]) -> Dict[str, Any]:
    """Sanitize trial user attributes so JournalFileStorage never sees NaN or Infinity (ISS-03)."""
    clean: Dict[str, Any] = {}
    for key, value in attrs.items():
        if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
            clean[str(key)] = value
        elif isinstance(value, float):
            clean[str(key)] = ensure_finite_float(value)
        elif isinstance(value, (list, tuple)):
            clean[str(key)] = [
                ensure_finite_float(v) if isinstance(v, float) else v for v in value
            ]
        else:
            clean[str(key)] = str(value)
    # Binary guard: must serialize under strict RFC 8259 JSON (allow_nan=False)
    json.dumps(clean, allow_nan=False)
    return clean


def compute_position_gap_cp(
    evaluator: PositionEvaluator,
    sample: MiddlegameSample,
    depth: int,
    mate_cp: int = MATE_CLAMP_CP,
    missing_pv_penalty_cp: float = MISSING_PV_GAP_PENALTY_CP,
    check_top3: bool = False,
) -> Tuple[float, bool, bool]:
    """
    Evaluate one FEN and return (centipawn_gap, is_top1, is_top3).

    All mate, None, empty-PV, and non-finite outcomes map to finite numbers (ISS-03).
    """
    board = chess.Board(sample.fen)
    player_move = chess.Move.from_uci(sample.player_move_uci)
    if player_move not in board.legal_moves:
        return ensure_finite_float(missing_pv_penalty_cp), False, False

    multipv = 3 if check_top3 else 1
    best_results = evaluator.analyze(board, depth_limit=depth, multipv=multipv)
    if not best_results:
        return ensure_finite_float(missing_pv_penalty_cp), False, False

    best_res = best_results[0]
    if best_res.score_cp is None and best_res.score_mate is None:
        # Missing engine score must be penalized, never clamped to -10000 (which collapses gap to 0)
        return ensure_finite_float(missing_pv_penalty_cp), False, False

    best_cp = clamp_score_cp(best_res.score_cp, best_res.score_mate, mate_cp=mate_cp)
    is_top1 = best_res.move == player_move
    top_moves = [r.move for r in best_results]
    is_top3 = player_move in top_moves

    if is_top1:
        return 0.0, True, True

    player_cp: Optional[int] = None
    for res in best_results:
        if res.move == player_move:
            if res.score_cp is not None or res.score_mate is not None:
                player_cp = clamp_score_cp(res.score_cp, res.score_mate, mate_cp=mate_cp)
            break

    if player_cp is None:
        forced = evaluator.analyze(board, depth_limit=depth, root_moves=[player_move])
        if not forced or (forced[0].score_cp is None and forced[0].score_mate is None):
            return ensure_finite_float(missing_pv_penalty_cp), False, is_top3
        player_cp = clamp_score_cp(forced[0].score_cp, forced[0].score_mate, mate_cp=mate_cp)

    raw_gap = max(0.0, float(best_cp - player_cp))
    clamped_gap = min(float(2 * mate_cp), raw_gap)
    return ensure_finite_float(clamped_gap, fallback=missing_pv_penalty_cp), False, is_top3


def evaluate_fen_batch(
    evaluator: PositionEvaluator,
    samples: Sequence[MiddlegameSample],
    weights: Dict[str, int],
    depth: int,
    best_loss_so_far: Optional[float] = None,
    early_stop_enabled: bool = True,
    checkpoint_fraction: float = 0.20,
    early_stop_threshold: float = 1.25,
    early_stop_min_margin_cp: float = 8.0,
    early_stop_penalty_cp: float = 50.0,
    mate_cp: int = MATE_CLAMP_CP,
    missing_pv_penalty_cp: float = MISSING_PV_GAP_PENALTY_CP,
    check_top3: bool = False,
    clear_hash: bool = True,
    normalize_by_weight_scale: bool = False,
) -> EvalSummary:
    """
    Reconfigure evaluator in-place and compute mean Centipawn Gap Loss across samples.

    Implements ISS-01 manual early-stopping at checkpoint_fraction (< 25% of FENs) and
    ISS-03 strict finiteness guarantees.
    """
    total = len(samples)
    if total == 0:
        return EvalSummary(
            mean_gap_cp=ensure_finite_float(missing_pv_penalty_cp),
            top1_agreement=0.0,
            top3_agreement=0.0 if check_top3 else None,
            fens_evaluated=0,
            fens_total=0,
            early_stopped=False,
        )

    evaluator.reconfigure(dict(weights), clear_hash=clear_hash)

    weight_vals = [int(v) for k, v in weights.items() if k.startswith("Weight_")]
    if normalize_by_weight_scale and weight_vals:
        # One-sided anti-deflation guard: prevents shrinking mean(Weight_*) < 100 to compress
        # raw cp diffs, while capping at 1.0 so inflating insensitive weights > 100 cannot game
        # the denominator either.
        weight_scale = min(1.0, max(0.40, (sum(weight_vals) / len(weight_vals)) / 100.0))
    else:
        weight_scale = 1.0

    # Checkpoint strictly < 25% when early_stop_enabled and total >= 5
    checkpoint_idx = max(1, int(total * checkpoint_fraction))
    if early_stop_enabled and total >= 5:
        checkpoint_idx = min(checkpoint_idx, max(1, (total - 1) // 4))

    gap_sum = 0.0
    top1_hits = 0
    top3_hits = 0
    evaluated = 0
    early_stopped = False

    for sample in samples:
        gap, is_top1, is_top3 = compute_position_gap_cp(
            evaluator=evaluator,
            sample=sample,
            depth=depth,
            mate_cp=mate_cp,
            missing_pv_penalty_cp=missing_pv_penalty_cp,
            check_top3=check_top3,
        )
        gap_sum += gap / weight_scale
        evaluated += 1
        if is_top1:
            top1_hits += 1
        if is_top3:
            top3_hits += 1

        if (
            early_stop_enabled
            and best_loss_so_far is not None
            and math.isfinite(best_loss_so_far)
            and evaluated == checkpoint_idx
            and evaluated < total
        ):
            running_loss = gap_sum / evaluated
            cutoff = max(
                best_loss_so_far * early_stop_threshold,
                best_loss_so_far + early_stop_min_margin_cp,
            )
            if running_loss > cutoff:
                early_stopped = True
                penalized = ensure_finite_float(running_loss + early_stop_penalty_cp)
                return EvalSummary(
                    mean_gap_cp=penalized,
                    top1_agreement=round(top1_hits / evaluated, 4),
                    top3_agreement=round(top3_hits / evaluated, 4) if check_top3 else None,
                    fens_evaluated=evaluated,
                    fens_total=total,
                    early_stopped=True,
                )

    mean_loss = ensure_finite_float(gap_sum / evaluated, fallback=missing_pv_penalty_cp)
    return EvalSummary(
        mean_gap_cp=mean_loss,
        top1_agreement=round(top1_hits / evaluated, 4),
        top3_agreement=round(top3_hits / evaluated, 4) if check_top3 else None,
        fens_evaluated=evaluated,
        fens_total=total,
        early_stopped=early_stopped,
    )


def _get_best_completed_loss(study: rustuna.Study) -> Optional[float]:
    """
    Read best finite completed loss from shared JournalFileStorage.

    Note: rustuna 0.3.1 JournalFileStorage replays newly appended records from sibling
    processes on read, so completed trials from other workers are immediately visible;
    in-flight trials become visible once their worker calls tell().
    """
    best: Optional[float] = None
    for trial in study.trials:
        if trial.state != TrialState.COMPLETE or not trial.values:
            continue
        if trial.user_attrs.get("early_stopped", False):
            continue
        val = trial.values[0]
        if isinstance(val, (int, float)) and math.isfinite(val):
            fval = float(val)
            if best is None or fval < best:
                best = fval
    return best


def _tuner_worker_entry(
    config_dict: Dict[str, Any],
    train_dicts: List[Dict[str, Any]],
    weight_names: List[str],
    journal_path: str,
    queue_path: str,
    worker_trials: int,
    worker_id: int,
) -> None:
    """Top-level Windows-spawn-picklable worker function sharing SQLite3TrialQueue (ISS-02)."""
    if worker_trials <= 0:
        return

    cfg = TunerConfig.model_validate(config_dict)
    samples = [MiddlegameSample.model_validate(d) for d in train_dicts]

    storage = JournalFileStorage(journal_path)
    queue = SQLite3TrialQueue(queue_path, namespace=cfg.study_name)
    sampler = TPESampler(seed=cfg.seed + worker_id)
    study = rustuna.create_study(
        study_name=cfg.study_name,
        storage=storage,
        trial_queue=queue,
        sampler=sampler,
        direction="minimize",
        load_if_exists=True,
    )

    mgr = EngineManager()
    try:
        mgr.load(
            cfg.engine_path,
            uci_options={"Threads": 1, "Hash": cfg.hash_mb_per_worker},
            priority=cfg.priority,
        )

        def objective(trial: rustuna.Trial) -> float:
            weights: Dict[str, int] = {}
            for name in weight_names:
                weights[name] = int(
                    trial.suggest_int(
                        name,
                        cfg.weight_min,
                        cfg.weight_max,
                        step=cfg.weight_step,
                    )
                )

            # Never early-stop Trial #0 (baseline all-100) or Trial #1 (optional EAS warm-start prior)
            has_warm = bool(cfg.warm_start_weights)
            is_protected_trial = trial.number == 0 or (has_warm and trial.number == 1)
            best_loss = None if is_protected_trial else _get_best_completed_loss(study)

            summary = evaluate_fen_batch(
                evaluator=mgr,
                samples=samples,
                weights=weights,
                depth=cfg.search_depth,
                best_loss_so_far=best_loss,
                early_stop_enabled=cfg.early_stop_enabled and not is_protected_trial,
                checkpoint_fraction=cfg.early_stop_checkpoint_fraction,
                early_stop_threshold=cfg.early_stop_threshold,
                early_stop_min_margin_cp=cfg.early_stop_min_margin_cp,
                early_stop_penalty_cp=cfg.early_stop_penalty_cp,
                mate_cp=cfg.mate_cp,
                missing_pv_penalty_cp=cfg.missing_pv_penalty_cp,
                check_top3=False,
                clear_hash=True,
                normalize_by_weight_scale=cfg.normalize_by_weight_scale,
            )

            attrs = sanitize_user_attrs(
                {
                    "worker_id": worker_id,
                    "early_stopped": summary.early_stopped,
                    "fens_evaluated": summary.fens_evaluated,
                    "fens_total": summary.fens_total,
                    "top1_agreement": summary.top1_agreement,
                }
            )
            for k, v in attrs.items():
                trial.set_user_attr(k, v)

            return ensure_finite_float(summary.mean_gap_cp, fallback=cfg.missing_pv_penalty_cp)

        study.optimize(objective, n_trials=worker_trials)
    finally:
        mgr.close()
        del study, queue, storage
        gc.collect()


def run_tuning(
    config: TunerConfig,
    train_samples: Sequence[MiddlegameSample],
    holdout_samples: Optional[Sequence[MiddlegameSample]] = None,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> TuningResult:
    """
    Execute a single- or multi-worker Rustuna study optimizing Weight_* UCI options.

    Enforces:
    - ISS-01: manual early-stopping inside worker objective at < 25% FEN checkpoint.
    - ISS-02: shared SQLite3TrialQueue + coordinator pre-enqueue of Trial #0 (all 100s) before spawning.
    - ISS-03: strict finite floats and JSON attributes for JournalFileStorage.
    """
    if not train_samples:
        raise ValueError("train_samples must be non-empty")

    work_dir = Path(config.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", config.study_name).strip("_") or "mimic_study"
    journal_path = work_dir / f"{safe_name}.journal.log"
    queue_path = work_dir / f"{safe_name}_queue.sqlite3"

    # Discover Weight_* options dynamically from UCI handshake unless explicitly provided
    if config.weight_names is not None:
        weight_names = list(config.weight_names)
    else:
        schema = inspect_engine(config.engine_path)
        weight_names = sorted(schema.tunable_weight_options().keys())
        if not weight_names:
            raise ValueError(
                f"Engine {config.engine_path} exposes no Weight_* UCI spin options"
            )

    baseline_weights = {name: 100 for name in weight_names}

    # Coordinator setup: create study & enqueue Trial #0 once BEFORE spawning workers (ISS-02)
    storage = JournalFileStorage(str(journal_path))
    queue = SQLite3TrialQueue(str(queue_path), namespace=config.study_name)
    study = rustuna.create_study(
        study_name=config.study_name,
        storage=storage,
        trial_queue=queue,
        direction="minimize",
        load_if_exists=True,
    )
    if len(study.trials) == 0:
        study.enqueue_trial(baseline_weights)
        if config.warm_start_weights and config.n_trials >= 2:
            prior = {}
            for name in weight_names:
                raw_w = int(config.warm_start_weights.get(name, 100))
                clamped_w = max(config.weight_min, min(config.weight_max, raw_w))
                prior[name] = clamped_w
            if prior != baseline_weights:
                study.enqueue_trial(prior)
    del study, queue, storage
    gc.collect()

    resources = SystemResources.detect(reserve_cores=2)
    n_workers = (
        config.n_workers
        if config.n_workers > 0
        else min(resources.recommended_workers, max(1, config.n_trials))
    )
    n_workers = max(1, min(n_workers, config.n_trials))

    if on_event is not None:
        on_event(
            {
                "type": "tuner_started",
                "study_name": config.study_name,
                "n_trials": config.n_trials,
                "n_workers": n_workers,
                "train_fens": len(train_samples),
                "holdout_fens": len(holdout_samples) if holdout_samples else 0,
            }
        )

    # Split total trial budget evenly across workers
    base_quota, remainder = divmod(config.n_trials, n_workers)
    quotas = [base_quota + (1 if idx < remainder else 0) for idx in range(n_workers)]

    config_dict = config.model_dump(mode="json")
    train_dicts = [s.model_dump(mode="json") for s in train_samples]

    if n_workers == 1:
        _tuner_worker_entry(
            config_dict=config_dict,
            train_dicts=train_dicts,
            weight_names=weight_names,
            journal_path=str(journal_path),
            queue_path=str(queue_path),
            worker_trials=quotas[0],
            worker_id=0,
        )
    else:
        ctx = multiprocessing.get_context("spawn")
        procs: List[multiprocessing.Process] = []
        for wid, quota in enumerate(quotas):
            proc = ctx.Process(
                target=_tuner_worker_entry,
                args=(
                    config_dict,
                    train_dicts,
                    weight_names,
                    str(journal_path),
                    str(queue_path),
                    quota,
                    wid,
                ),
            )
            proc.start()
            procs.append(proc)

        for proc in procs:
            proc.join()

        failed = [(i, p.exitcode) for i, p in enumerate(procs) if p.exitcode != 0]
        if failed:
            raise RuntimeError(f"Tuner worker process(es) failed: {failed}")

    # Collect study summary and release file locks cleanly
    storage = JournalFileStorage(str(journal_path))
    queue = SQLite3TrialQueue(str(queue_path), namespace=config.study_name)
    study = rustuna.create_study(
        study_name=config.study_name,
        storage=storage,
        trial_queue=queue,
        direction="minimize",
        load_if_exists=True,
    )
    try:
        completed = [t for t in study.trials if t.state == TrialState.COMPLETE and t.values]
        if not completed:
            raise RuntimeError("No completed trials found in Rustuna study")

        baseline_trial = next((t for t in completed if t.number == 0), None)
        best_trial = study.best_trial

        baseline_loss = (
            ensure_finite_float(baseline_trial.values[0])
            if baseline_trial is not None and baseline_trial.values
            else None
        )
        best_loss = ensure_finite_float(best_trial.values[0])
        best_weights = {name: int(best_trial.params.get(name, 100)) for name in weight_names}
        baseline_num = baseline_trial.number if baseline_trial is not None else None
        best_num = best_trial.number
        n_completed = len(completed)
    finally:
        del study, queue, storage
        gc.collect()

    # Optional holdout comparison (baseline Trial #0 vs best tuned weights, with Top-1 & Top-3)
    baseline_holdout: Optional[EvalSummary] = None
    best_holdout: Optional[EvalSummary] = None
    if holdout_samples:
        with EngineManager() as mgr:
            mgr.load(
                config.engine_path,
                uci_options={"Threads": 1, "Hash": config.hash_mb_per_worker},
                priority=config.priority,
            )
            # Holdout always uses fixed raw-cp scale (normalize_by_weight_scale=False)
            # so baseline vs. tuned holdout comparisons are strictly apples-to-apples.
            baseline_holdout = evaluate_fen_batch(
                evaluator=mgr,
                samples=holdout_samples,
                weights=baseline_weights,
                depth=config.search_depth,
                early_stop_enabled=False,
                mate_cp=config.mate_cp,
                missing_pv_penalty_cp=config.missing_pv_penalty_cp,
                check_top3=True,
                clear_hash=True,
                normalize_by_weight_scale=False,
            )
            best_holdout = evaluate_fen_batch(
                evaluator=mgr,
                samples=holdout_samples,
                weights=best_weights,
                depth=config.search_depth,
                early_stop_enabled=False,
                mate_cp=config.mate_cp,
                missing_pv_penalty_cp=config.missing_pv_penalty_cp,
                check_top3=True,
                clear_hash=True,
                normalize_by_weight_scale=False,
            )

    result = TuningResult(
        study_name=config.study_name,
        engine_path=str(config.engine_path),
        n_trials_completed=n_completed,
        baseline_trial_number=baseline_num,
        baseline_train_loss_cp=baseline_loss,
        best_trial_number=best_num,
        best_train_loss_cp=best_loss,
        best_weights=best_weights,
        baseline_holdout=baseline_holdout,
        best_holdout=best_holdout,
        journal_path=str(journal_path),
        queue_path=str(queue_path),
    )

    if on_event is not None:
        on_event({"type": "tuner_finished", "best_train_loss_cp": best_loss, "best_trial": best_num})

    return result


def build_custom_engine_profile(
    player_name: str,
    engine_path: Path,
    tuned_weights: Dict[str, int],
    target_elo: Optional[int] = None,
    mode: str = "emulator",
    style_summary: Optional[str] = None,
    threads: int = 1,
    hash_mb: int = 128,
    contempt: Optional[int] = None,
    profile_id_override: Optional[str] = None,
    display_name_override: Optional[str] = None,
    icon_override: Optional[str] = None,
    book_path: Optional[str] = None,
    move_style: Optional[str] = None,
    cat_and_mouse: bool = False,
) -> CustomEngineProfile:
    """
    Build a DeepScout UserData/custom_engines.json-compatible profile.

    Applies native UCI_LimitStrength + UCI_Elo AFTER style tuning when target_elo is provided.
    """
    slug = re.sub(r"[^a-z0-9]+", "_", player_name.strip().lower()).strip("_") or "player"
    if mode == "anti_emulator":
        prefix = "anti"
    elif mode == "persona":
        prefix = "persona"
    else:
        prefix = "mimic"
    profile_id = profile_id_override or f"{prefix}_{slug}"

    options: Dict[str, Any] = {"Threads": int(threads), "Hash": int(hash_mb)}
    for k, v in sorted(tuned_weights.items()):
        options[k] = int(v)
    if contempt is not None:
        # SF_classical ucioption.cpp:62 declares Contempt min=-100, max=100
        options["Contempt"] = int(max(-100, min(100, contempt)))

    if target_elo is not None:
        clamped_elo = int(max(1350, min(2850, target_elo)))
        options["UCI_LimitStrength"] = True
        options["UCI_Elo"] = clamped_elo
        elo_str = str(clamped_elo)
    else:
        options["UCI_LimitStrength"] = False
        elo_str = "2850"

    options = enforce_komodo_mutex(options)
    label = "Anti-Player" if mode == "anti_emulator" else ("Persona" if mode == "persona" else "Mimic")
    default_icon = "🛡️" if mode == "anti_emulator" else "🎭"
    return CustomEngineProfile(
        id=profile_id,
        name=display_name_override or f"SF Classical ({player_name} {label})",
        path=str(Path(engine_path).resolve()),
        elo=elo_str,
        style=style_summary or f"{label} HCE sparring profile for {player_name}",
        icon=icon_override or default_icon,
        supports_elo=True,
        options=options,
        is_custom=True,
        book_path=book_path,
        move_style=move_style,
        cat_and_mouse=cat_and_mouse,
    )
