"""Milestone 3 binary acceptance tests (ISS-01, ISS-02, ISS-03, ISS-07, DuckDB + Rustuna)."""

import gc
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional
import uuid

import chess
import chess.polyglot
import pytest
import rustuna
from rustuna.storages import JournalFileStorage
from rustuna.trial import TrialState
from rustuna.trial_queue import SQLite3TrialQueue

from deepscout_mimic.duckdb_source import (
    MiddlegameSample,
    compute_eas_vector,
    extract_middlegame_fens,
    extract_tabiya_stats,
    load_player_games,
    load_player_games_from_sqlite,
)
from deepscout_mimic.engine_manager import AnalysisResult, EngineManager
from deepscout_mimic.tuner import (
    TunerConfig,
    build_custom_engine_profile,
    clamp_score_cp,
    compute_position_gap_cp,
    ensure_finite_float,
    evaluate_fen_batch,
    run_tuning,
    sanitize_user_attrs,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MIMIC_EXE = REPO_ROOT / "engines" / "sf_classical_mimic.exe"

requires_mimic_exe = pytest.mark.skipif(
    not MIMIC_EXE.is_file(),
    reason=f"Compiled SF_classical mimic binary not present at {MIMIC_EXE}",
)

# Real middlegame PGNs (16+ full moves, rich middlegame piece count >= 14)
_SAMPLE_GAMES_PGN = [
    (
        "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 "
        "8. c3 O-O 9. h3 Na5 10. Bc2 c5 11. d4 Qc7 12. Nbd2 cxd4 13. cxd4 Nc6 "
        "14. Nb3 a5 15. Be3 a4 16. Nbd2 Bd7 17. Rc1 Qb7 18. Nf1 Rfc8 19. Ng3 g6 1-0"
    ),
    (
        "1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. Bg5 Be7 5. e3 O-O 6. Nf3 h6 7. Bh4 b6 "
        "8. cxd5 Nxd5 9. Bxe7 Qxe7 10. Nxd5 exd5 11. Rc1 Be6 12. Qa4 c5 13. Qa3 Rc8 "
        "14. Bb5 a6 15. dxc5 bxc5 16. O-O Ra7 17. Be2 Nd7 18. Nd4 Qf8 19. Nxe6 fxe6 1/2-1/2"
    ),
    (
        "1. e4 c5 2. Nf3 d6 3. d4 cxd4 4. Nxd4 Nf6 5. Nc3 a6 6. Be3 e5 7. Nb3 Be6 "
        "8. f3 Be7 9. Qd2 O-O 10. O-O-O Nbd7 11. g4 b5 12. g5 b4 13. Ne2 Ne8 "
        "14. f4 a5 15. f5 a4 16. Nbd4 exd4 17. Nxd4 Bxa2 18. Nc6 Qc7 19. Nxe7+ Kh8 1-0"
    ),
]


def _make_20_middlegame_samples() -> List[MiddlegameSample]:
    """Generate 20 distinct legal middlegame samples for deterministic tuner unit tests."""
    board = chess.Board()
    uci_seq = [
        "e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6",
        "e1g1", "f8e7", "f1e1", "b7b5", "a4b3", "d7d6", "c2c3", "e8g8",
        "h2h3", "c6a5", "b3c2", "c7c5", "d2d4", "d8c7", "b1d2",
    ]
    for u in uci_seq:
        board.push_uci(u)

    samples: List[MiddlegameSample] = []
    # Collect 20 distinct legal positions by walking one ply per legal move
    legal_moves = list(board.legal_moves)[:20]
    for idx, mv in enumerate(legal_moves):
        b2 = board.copy()
        b2.push(mv)
        reply = next(iter(b2.legal_moves))
        samples.append(
            MiddlegameSample(
                game_id=f"g{idx // 4}",
                fen=b2.fen(),
                player_move_uci=reply.uci(),
                fullmove_number=12 + (idx % 5),
                piece_count=bin(b2.occupied).count("1"),
                zobrist_hash=chess.polyglot.zobrist_hash(b2),
            )
        )
    assert len(samples) == 20
    return samples


class _MockEvaluator:
    """Deterministic mock PositionEvaluator for ISS-01 and ISS-03 unit tests."""

    def __init__(self, gap_cp: int = 200, mode: str = "fixed_gap") -> None:
        self.gap_cp = gap_cp
        self.mode = mode
        self.analyze_calls = 0
        self.reconfigure_calls = 0

    def reconfigure(self, options: Dict[str, Any], clear_hash: bool = True) -> None:
        self.reconfigure_calls += 1

    def analyze(
        self,
        board: chess.Board,
        depth_limit: int = 0,
        time_limit: float = 0.0,
        multipv: int = 1,
        root_moves: Optional[List[chess.Move]] = None,
    ) -> List[AnalysisResult]:
        self.analyze_calls += 1
        legal = list(board.legal_moves)
        if not legal:
            return []

        if self.mode == "empty_pv":
            return []
        if self.mode == "none_score":
            mv = root_moves[0] if root_moves else legal[0]
            return [AnalysisResult(move=mv, pv=[mv], score_cp=None, score_mate=None, depth=6)]
        if self.mode == "mate_scores":
            if root_moves:
                return [AnalysisResult(move=root_moves[0], pv=[root_moves[0]], score_cp=None, score_mate=-3, depth=6)]
            other = next((m for m in legal if m != legal[0]), legal[0])
            return [AnalysisResult(move=other, pv=[other], score_cp=None, score_mate=1, depth=6)]

        # fixed_gap mode: best move is always different from root_moves[0], with exact gap_cp
        if root_moves:
            return [
                AnalysisResult(
                    move=root_moves[0],
                    pv=[root_moves[0]],
                    score_cp=100 - self.gap_cp,
                    score_mate=None,
                    depth=6,
                )
            ]
        # Return a move that isn't the first legal move (our sample uses first legal move)
        best_mv = legal[1] if len(legal) > 1 else legal[0]
        return [AnalysisResult(move=best_mv, pv=[best_mv], score_cp=100, score_mate=None, depth=6)]


def test_iss01_manual_early_stopping_aborts_under_25_percent() -> None:
    """ISS-01: Aborted trials evaluate strictly < 25% of FENs and return a finite penalized score."""
    samples = _make_20_middlegame_samples()

    # Bad trial (200 cp gap vs best_loss=30 cp) MUST abort at checkpoint (< 25% of 20 = 4 FENs)
    bad_eval = _MockEvaluator(gap_cp=200)
    bad_summary = evaluate_fen_batch(
        evaluator=bad_eval,
        samples=samples,
        weights={"Weight_Pawns": 180},
        depth=6,
        best_loss_so_far=30.0,
        early_stop_enabled=True,
        checkpoint_fraction=0.20,
        early_stop_threshold=1.25,
        early_stop_penalty_cp=50.0,
    )
    assert bad_summary.early_stopped is True
    assert bad_summary.fens_evaluated < len(samples) * 0.25
    assert bad_summary.fens_evaluated == 4
    assert math.isfinite(bad_summary.mean_gap_cp)
    assert bad_summary.mean_gap_cp == pytest.approx(250.0)

    # Good trial (20 cp gap vs best_loss=30 cp) MUST complete 100% of FENs
    good_eval = _MockEvaluator(gap_cp=20)
    good_summary = evaluate_fen_batch(
        evaluator=good_eval,
        samples=samples,
        weights={"Weight_Pawns": 105},
        depth=6,
        best_loss_so_far=30.0,
        early_stop_enabled=True,
        checkpoint_fraction=0.20,
        early_stop_threshold=1.25,
    )
    assert good_summary.early_stopped is False
    assert good_summary.fens_evaluated == len(samples)
    assert good_summary.mean_gap_cp == pytest.approx(20.0)


def test_iss03_strict_json_finite_guards_mate_none_empty_pv(tmp_path: Path) -> None:
    """ISS-03: Mate, None, empty-PV, NaN, and Infinity map to finite values accepted by JournalFileStorage."""
    sample = _make_20_middlegame_samples()[0]

    assert clamp_score_cp(None, 1, mate_cp=10000) == 9999
    assert clamp_score_cp(None, -3, mate_cp=10000) == -9997
    assert clamp_score_cp(None, 0, mate_cp=10000) == -10000
    assert clamp_score_cp(None, None, mate_cp=10000) == -10000
    assert math.isfinite(ensure_finite_float(float("nan"), fallback=500.0))
    assert math.isfinite(ensure_finite_float(float("inf"), fallback=500.0))
    assert math.isfinite(ensure_finite_float(float("-inf"), fallback=500.0))

    for mode in ("empty_pv", "none_score", "mate_scores"):
        ev = _MockEvaluator(mode=mode)
        gap, _, _ = compute_position_gap_cp(ev, sample, depth=6, mate_cp=10000, missing_pv_penalty_cp=500.0)
        assert math.isfinite(gap)
        assert 0.0 <= gap <= 20000.0
        if mode in ("empty_pv", "none_score"):
            # Missing engine score must be penalized (500.0), never collapsed to 0.0
            assert gap == pytest.approx(500.0)

    # Verify JournalFileStorage accepts sanitized attributes without rejecting NaN/Inf
    dirty_attrs = {
        "nan_val": float("nan"),
        "inf_val": float("inf"),
        "ninf_val": float("-inf"),
        "ok": 12.5,
        "flag": True,
    }
    clean = sanitize_user_attrs(dirty_attrs)
    serialized = json.dumps(clean, allow_nan=False)
    assert "NaN" not in serialized and "Infinity" not in serialized

    jpath = tmp_path / "iss03.journal.log"
    qpath = tmp_path / "iss03.queue.sqlite3"
    st = JournalFileStorage(str(jpath))
    q = SQLite3TrialQueue(str(qpath), namespace="iss03_ns")
    study = rustuna.create_study(
        study_name="iss03_ns", storage=st, trial_queue=q, direction="minimize", load_if_exists=True
    )
    try:
        def obj(trial: rustuna.Trial) -> float:
            trial.suggest_int("Weight_Pawns", 0, 200)
            for k, v in clean.items():
                trial.set_user_attr(k, v)
            return ensure_finite_float(float("nan"), fallback=500.0)

        study.optimize(obj, n_trials=1)
        assert len(study.trials) == 1
        assert study.trials[0].values == [500.0]
    finally:
        del study, q, st
        gc.collect()


def test_iss07_duckdb_sqlite_fixture_guardrails_and_zero_leakage_split(tmp_path: Path) -> None:
    """ISS-07: DuckDB READ_ONLY SQLite attach, GAME_ID tier join, bytes _DATA_, '*' & Elo gating, game-grouped split."""
    # Include a single quote in the path to prove SQL path escaping (B9)
    quoted_dir = tmp_path / "O'Brien's Fixture"
    quoted_dir.mkdir(parents=True)
    db_path = quoted_dir / "deepscout_sample.sqlite"

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE Games (
                WHITE TEXT, BLACK TEXT, RESULT TEXT, WHITEELO INTEGER, BLACKELO INTEGER,
                PLYCOUNT INTEGER, ECO TEXT, FEN TEXT, pgn TEXT, _DATA_ BLOB, game_id TEXT
            )
            """
        )
        conn.execute("CREATE TABLE GameQuality (GAME_ID TEXT PRIMARY KEY, DERIVED_TIER INTEGER)")

        gids = [str(uuid.uuid4()) for _ in range(5)]

        # Game 0: Tier 3, stored in _DATA_ as raw UTF-8 bytes (B27), player has single quote & mixed case (B4)
        pgn0 = (
            '[Event "T1"]\n[White "  O\'Connor, Gary  "]\n[Black "OpponentA"]\n'
            f'[Result "1-0"]\n[WhiteElo "2450"]\n[BlackElo "2400"]\n\n{_SAMPLE_GAMES_PGN[0]}'
        ).encode("utf-8")
        conn.execute(
            "INSERT INTO Games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("  O'Connor, Gary  ", "OpponentA", "1-0", 2450, 2400, 37, "C92", "", None, pgn0, gids[0]),
        )
        conn.execute("INSERT INTO GameQuality VALUES (?, ?)", (gids[0], 3))

        # Game 1: Tier 3, missing Elo (must stay None, NEVER 1500 per P1-1), Black perspective
        pgn1 = (
            '[Event "T2"]\n[White "OpponentB"]\n[Black "o\'connor, gary"]\n'
            f'[Result "1/2-1/2"]\n\n{_SAMPLE_GAMES_PGN[1]}'
        )
        conn.execute(
            "INSERT INTO Games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("OpponentB", "o'connor, gary", "1/2-1/2", None, 0, 38, "D58", "", pgn1, None, gids[1]),
        )
        conn.execute("INSERT INTO GameQuality VALUES (?, ?)", (gids[1], 3))

        # Game 2: Tier 3, unfinished '*' result (must NOT count as draw per CR-3)
        pgn2 = (
            '[Event "T3"]\n[White "O\'Connor, Gary"]\n[Black "OpponentC"]\n'
            f'[Result "*"]\n\n{_SAMPLE_GAMES_PGN[2].replace("1-0", "*")}'
        )
        conn.execute(
            "INSERT INTO Games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("O'Connor, Gary", "OpponentC", "*", 2450, 2380, 37, "B90", "", pgn2, None, gids[2]),
        )
        conn.execute("INSERT INTO GameQuality VALUES (?, ?)", (gids[2], 3))

        # Game 3: Tier 1 (excluded when min_tier=3 per P3-1)
        conn.execute(
            "INSERT INTO Games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("O'Connor, Gary", "OpponentD", "1-0", 2450, 2200, 10, "C50", "", "1. e4 e5 2. Nf3 Nc6 1-0", None, gids[3]),
        )
        conn.execute("INSERT INTO GameQuality VALUES (?, ?)", (gids[3], 1))

        # Game 4: Tier 3, custom [SetUp "1"] / [FEN "..."] mid-game start (DSD-43)
        setup_fen = "r1bq1rk1/pp2bppp/2n1pn2/2pp4/2PP4/2N1PN2/PPQ1BPPP/R1B2RK1 w - - 4 12"
        pgn4 = (
            f'[Event "Setup"]\n[SetUp "1"]\n[FEN "{setup_fen}"]\n'
            '[White "O\'Connor, Gary"]\n[Black "OpponentE"]\n[Result "1-0"]\n\n'
            "12. Rd1 cxd4 13. Nxd4 Nxd4 14. Rxd4 Bc5 15. Rd1 Qe7 1-0"
        )
        conn.execute(
            "INSERT INTO Games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("O'Connor, Gary", "OpponentE", "1-0", 2450, 2410, 8, "D35", setup_fen, pgn4, None, gids[4]),
        )
        conn.execute("INSERT INTO GameQuality VALUES (?, ?)", (gids[4], 3))
        conn.commit()
    finally:
        conn.close()

    # Tier-gated load (min_tier=3) must return 4 games (excluding Tier 1 gids[3])
    tier3_games = load_player_games_from_sqlite(db_path, "O'Connor, Gary", min_tier=3)
    assert len(tier3_games) == 4
    returned_ids = {g.game_id for g in tier3_games}
    assert gids[3] not in returned_ids
    assert returned_ids == {gids[0], gids[1], gids[2], gids[4]}

    # Check bytes _DATA_ decoded cleanly (gids[0]), missing Elo is None (gids[1]), '*' score is None (gids[2])
    by_id = {g.game_id: g for g in tier3_games}
    assert len(by_id[gids[0]].moves_uci) >= 35
    assert by_id[gids[1]].player_elo is None and by_id[gids[1]].opponent_elo is None
    assert by_id[gids[2]].player_score is None
    assert by_id[gids[4]].start_fen == setup_fen and len(by_id[gids[4]].moves_uci) == 8

    # EAS vector must not count '*' as a draw
    eas = compute_eas_vector("O'Connor, Gary", tier3_games)
    assert eas.games_analyzed == 4
    assert eas.games_with_valid_result == 3
    assert eas.wins == 2 and eas.draws == 1 and eas.losses == 0
    anti = eas.suggested_anti_weights()
    assert "Weight_KingDefense" in anti and "Weight_Trades" in anti

    # Tabiya Zobrist stats
    tabiyas = extract_tabiya_stats(tier3_games, max_opening_ply=16)
    assert len(tabiyas) > 0
    assert any(t.move_uci == "e2e4" and t.count == 2 for t in tabiyas)

    # Game-grouped middlegame FEN split must have ZERO game_id leakage between train and holdout
    split = extract_middlegame_fens(
        "O'Connor, Gary", tier3_games, min_move=12, max_move=25, min_pieces=14, seed=7
    )
    assert len(split.train) > 0 and len(split.holdout) > 0
    train_gids = {s.game_id for s in split.train}
    holdout_gids = {s.game_id for s in split.holdout}
    assert train_gids.isdisjoint(holdout_gids), f"Game leakage: {train_gids & holdout_gids}"

    # Verify PGN fallback loader also works cleanly
    pgn_file = tmp_path / "fallback.pgn"
    pgn_file.write_text(pgn1 + "\n\n", encoding="utf-8")
    pgn_records = load_player_games(pgn_file, "O'Connor, Gary")
    assert len(pgn_records) == 1 and pgn_records[0].player_elo is None


@requires_mimic_exe
def test_iss02_two_worker_sqlite_queue_executes_trial0_exactly_once(tmp_path: Path) -> None:
    """ISS-02: 2 spawned workers share SQLite3TrialQueue and execute Trial #0 (all 100s) exactly once."""
    all_samples = _make_20_middlegame_samples()
    train = all_samples[:4]
    holdout = all_samples[4:6]
    subset_weights = ["Weight_Pawns", "Weight_Mobility", "Weight_Trades"]

    cfg = TunerConfig(
        engine_path=MIMIC_EXE,
        study_name="iss02_two_worker_check",
        work_dir=tmp_path / "study_run",
        n_trials=4,
        n_workers=2,
        search_depth=4,
        hash_mb_per_worker=16,
        weight_names=subset_weights,
        early_stop_enabled=False,
    )

    result = run_tuning(cfg, train_samples=train, holdout_samples=holdout)
    assert result.n_trials_completed == 4
    assert result.baseline_trial_number == 0
    assert result.baseline_train_loss_cp is not None and math.isfinite(result.baseline_train_loss_cp)
    assert math.isfinite(result.best_train_loss_cp)
    assert result.best_train_loss_cp <= result.baseline_train_loss_cp
    assert result.baseline_holdout is not None and result.best_holdout is not None
    assert result.best_holdout.top3_agreement is not None

    # Inspect JournalFileStorage directly: Trial #0 (all 100s) must exist once, strict JSON throughout
    journal_text = Path(result.journal_path).read_text(encoding="utf-8")
    for line in journal_text.splitlines():
        if line.strip():
            obj = json.loads(line)
            json.dumps(obj, allow_nan=False)

    st = JournalFileStorage(result.journal_path)
    q = SQLite3TrialQueue(result.queue_path, namespace=cfg.study_name)
    study = rustuna.create_study(
        study_name=cfg.study_name, storage=st, trial_queue=q, direction="minimize", load_if_exists=True
    )
    try:
        completed = [t for t in study.trials if t.state == TrialState.COMPLETE]
        assert len(completed) == 4
        t0_trials = [t for t in completed if t.number == 0]
        assert len(t0_trials) == 1
        assert t0_trials[0].params == {w: 100 for w in subset_weights}
        # Confirm both workers participated
        worker_ids = {t.user_attrs.get("worker_id") for t in completed}
        assert worker_ids == {0, 1}
    finally:
        del study, q, st
        gc.collect()

    # Verify DeepScout custom_engines.json profile generation
    profile = build_custom_engine_profile(
        player_name="Kasparov",
        engine_path=MIMIC_EXE,
        tuned_weights=result.best_weights,
        target_elo=2750,
    )
    dumped = profile.model_dump()
    assert dumped["id"] == "mimic_kasparov"
    assert dumped["is_custom"] is True
    assert dumped["options"]["UCI_LimitStrength"] is True
    assert dumped["options"]["UCI_Elo"] == 2750


def test_hostile_judge_regressions(tmp_path: Path) -> None:
    """Verify Hostile Judge v1 fixes: min_tier error, single-game zero-leakage, cross-handle journal sync."""
    # 1. min_tier > 0 on DB lacking GameQuality raises ValueError (no silent degradation)
    no_qual_db = tmp_path / "no_quality.sqlite"
    conn = sqlite3.connect(str(no_qual_db))
    try:
        conn.execute("CREATE TABLE Games (WHITE TEXT, BLACK TEXT, RESULT TEXT, pgn TEXT)")
        conn.execute("INSERT INTO Games VALUES ('Alice', 'Bob', '1-0', '1. e4 e5 1-0')")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(ValueError, match="GameQuality"):
        load_player_games_from_sqlite(no_qual_db, "Alice", min_tier=3)

    # 2. Single-game split preserves strict zero-leakage (holdout=[]) by default
    pgn_one = tmp_path / "single.pgn"
    pgn_one.write_text(
        f'[Event "One"]\n[White "Alice"]\n[Black "Bob"]\n[Result "1-0"]\n\n{_SAMPLE_GAMES_PGN[0]}\n\n',
        encoding="utf-8",
    )
    one_games = load_player_games(pgn_one, "Alice")
    strict_split = extract_middlegame_fens("Alice", one_games, min_move=12, max_move=20, min_pieces=14)
    assert len(strict_split.train) > 0 and len(strict_split.holdout) == 0

    opt_in_split = extract_middlegame_fens(
        "Alice", one_games, min_move=12, max_move=20, min_pieces=14, allow_single_game_split=True
    )
    assert len(opt_in_split.train) > 0 and len(opt_in_split.holdout) > 0

    # 3. Cross-handle JournalFileStorage visibility (verifies rustuna 0.3.1 multi-worker sync)
    jpath = tmp_path / "sync.journal.log"
    qpath = tmp_path / "sync.queue.sqlite3"
    s1 = rustuna.create_study(
        study_name="sync_ns",
        storage=JournalFileStorage(str(jpath)),
        trial_queue=SQLite3TrialQueue(str(qpath), namespace="sync_ns"),
        direction="minimize",
        load_if_exists=True,
    )
    s2 = rustuna.create_study(
        study_name="sync_ns",
        storage=JournalFileStorage(str(jpath)),
        trial_queue=SQLite3TrialQueue(str(qpath), namespace="sync_ns"),
        direction="minimize",
        load_if_exists=True,
    )
    try:
        t0 = s1.ask()
        t0.suggest_int("Weight_Pawns", 0, 200)
        s1.tell(t0.number, 12.5)
        assert len(s2.trials) == 1
        assert s2.trials[0].values == [12.5]
    finally:
        del s1, s2
        gc.collect()
