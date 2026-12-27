"""Milestone 2 binary acceptance tests (ISS-04, ISS-05, ISS-06, UCI inspector, Polyglot, PGN)."""

import ast
import json
import math
from pathlib import Path

import chess
import chess.engine
import chess.pgn
import chess.polyglot
import pytest

from deepscout_mimic.config import AnalysisConfig, Perspective
from deepscout_mimic.engine_manager import AnalysisResult, EngineManager
from deepscout_mimic.pgn_writer import PGNWriter
from deepscout_mimic.ply_utils import format_ply_for_display, generate_analysis_plies, move_to_ply, ply_to_move
from deepscout_mimic.polyglot_writer import PolyglotWriter
from deepscout_mimic.repertoire_worker import RepertoireWorker, distribute_games
from deepscout_mimic.uci_inspector import (
    EngineUCISchema,
    UCIOptionSpec,
    enforce_komodo_mutex,
    inspect_engine,
    parse_uci_option_line,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src" / "deepscout_mimic"
MIMIC_EXE = REPO_ROOT / "engines" / "sf_classical_mimic.exe"

requires_mimic_exe = pytest.mark.skipif(
    not MIMIC_EXE.is_file(),
    reason=f"Compiled SF_classical mimic binary not present at {MIMIC_EXE}",
)


def test_iss06_zero_forbidden_gui_or_web_imports() -> None:
    """ISS-06: Zero PyQt6, PySide6, qt_material, or fastapi imports anywhere in src/deepscout_mimic/."""
    forbidden = {"PyQt6", "PyQt5", "PySide6", "PySide2", "qt_material", "fastapi"}
    py_files = list(SRC_DIR.rglob("*.py"))
    assert len(py_files) >= 7

    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden, f"Forbidden import {alias.name} in {path}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden, f"Forbidden import from {node.module} in {path}"


def test_iss04_robust_ping_retry_without_is_ready() -> None:
    """ISS-04: Slow-init engine succeeds via ping() retry loop and never calls non-existent is_ready()."""

    class SlowMockEngine:
        def __init__(self) -> None:
            self.calls = 0

        def ping(self) -> None:
            self.calls += 1
            if self.calls < 3:
                raise chess.engine.EngineError("still warming up")

    mgr = EngineManager(ping_retries=3, ping_retry_delay=0.01)
    mock = SlowMockEngine()
    mgr.engine = mock  # type: ignore[assignment]
    assert not hasattr(mock, "is_ready")
    assert mgr._robust_ping() is True
    assert mock.calls == 3


def test_iss04_terminated_engine_ping_and_missing_binary() -> None:
    """ISS-04 / ISS-07: Terminated engine returns False immediately; missing binary raises RuntimeError."""

    class DeadMockEngine:
        def ping(self) -> None:
            raise chess.engine.EngineTerminatedError("died")

        def quit(self) -> None:
            pass

    mgr = EngineManager(ping_retries=3, ping_retry_delay=0.0)
    mgr.engine = DeadMockEngine()  # type: ignore[assignment]
    assert mgr._robust_ping() is False

    with pytest.raises(RuntimeError, match="not found"):
        mgr.load(REPO_ROOT / "engines" / "does_not_exist_12345.exe")


def test_iss03_clamped_cp_finite_guards() -> None:
    """ISS-03 helper check: mate, None, and extreme scores always clamp to finite ints."""
    m = chess.Move.from_uci("e2e4")
    for res in (
        AnalysisResult(move=m, pv=[m], score_cp=None, score_mate=1, depth=8),
        AnalysisResult(move=m, pv=[m], score_cp=None, score_mate=-3, depth=8),
        AnalysisResult(move=m, pv=[m], score_cp=None, score_mate=0, depth=8),
        AnalysisResult(move=m, pv=[m], score_cp=None, score_mate=None, depth=8),
        AnalysisResult(move=m, pv=[m], score_cp=999999, score_mate=None, depth=8),
    ):
        cp = res.clamped_cp(mate_cp=10000)
        assert isinstance(cp, int)
        assert math.isfinite(cp)
        assert -10000 <= cp <= 10000


@requires_mimic_exe
def test_iss05_reconfigure_preserves_pid_and_scores_root_moves() -> None:
    """ISS-05: reconfigure() updates options without respawning PID; analyze(root_moves=...) scores any legal move."""
    board = chess.Board("r1bq1rk1/pp2bppp/2n1pn2/2pp4/2PP4/2N1PN2/PPQ1BPPP/R1B2RK1 w - - 4 9")

    with EngineManager() as mgr:
        assert mgr.load(MIMIC_EXE, {"Threads": 1, "Hash": 16}) is True
        pid_initial = mgr.pid
        assert pid_initial is not None and pid_initial > 0

        base_res = mgr.analyze(board, depth_limit=7)[0]

        mgr.reconfigure(
            {"Weight_Mobility": 185, "Weight_KingAttack": 185, "Weight_Trades": 35},
            clear_hash=True,
        )
        assert mgr.pid == pid_initial

        styled_res = mgr.analyze(board, depth_limit=7)[0]
        assert base_res.score_cp != styled_res.score_cp

        # Score a specific human candidate move via root_moves (UCI searchmoves)
        human_move = chess.Move.from_uci("d4c5")
        forced = mgr.analyze(board, depth_limit=6, root_moves=[human_move])
        assert len(forced) == 1
        assert forced[0].move == human_move
        assert forced[0].score_cp is not None

        # Reset back to baseline without respawning
        mgr.reconfigure(
            {"Weight_Mobility": 100, "Weight_KingAttack": 100, "Weight_Trades": 100},
            clear_hash=True,
        )
        assert mgr.pid == pid_initial
        reset_res = mgr.analyze(board, depth_limit=7)[0]
        assert reset_res.score_cp == base_res.score_cp

        # Illegal root_moves must raise ValueError cleanly
        with pytest.raises(ValueError, match="Illegal root_moves"):
            mgr.analyze(board, depth_limit=4, root_moves=[chess.Move.from_uci("e1e8")])


@requires_mimic_exe
def test_uci_inspector_discovers_11_weights_and_komodo_mutex() -> None:
    """UCI Inspector discovers all 11 Weight_* spin options and enforces Komodo mutex rules."""
    schema = inspect_engine(MIMIC_EXE)
    weights = schema.tunable_weight_options()
    assert len(weights) == 11
    assert set(weights.keys()) == {
        "Weight_Pawns",
        "Weight_Mobility",
        "Weight_Space",
        "Weight_Threats",
        "Weight_Passed",
        "Weight_Initiative",
        "Weight_KingAttack",
        "Weight_KingDefense",
        "Weight_Knights",
        "Weight_Bishops",
        "Weight_Trades",
    }
    for spec in weights.values():
        assert (spec.type, spec.default, spec.min, spec.max) == ("spin", 100, 0, 200)

    # Komodo mutex rules ("Larry's Rules") + spin clamping
    komodo_schema = EngineUCISchema(
        engine_name="Dragon",
        options={
            "Use MCTS": UCIOptionSpec(name="Use MCTS", type="check", default=False),
            "Armageddon": UCIOptionSpec(
                name="Armageddon", type="combo", default="Off", var=["Off", "White", "Black"]
            ),
            "Personality": UCIOptionSpec(
                name="Personality", type="combo", default="Default", var=["Default", "Aggressive"]
            ),
            "Contempt": UCIOptionSpec(name="Contempt", type="spin", default=0, min=-100, max=100),
        },
    )
    sanitized_arma = enforce_komodo_mutex(
        {"Use MCTS": True, "Armageddon": "White", "Personality": "Aggressive", "Contempt": 999},
        schema=komodo_schema,
        priority_rule="armageddon",
    )
    assert sanitized_arma["Armageddon"] == "White"
    assert sanitized_arma["Use MCTS"] is False
    assert sanitized_arma["Personality"] == "Default"
    assert sanitized_arma["Contempt"] == 100

    sanitized_mcts = enforce_komodo_mutex(
        {"Use MCTS": True, "Armageddon": "Black", "Personality": "Aggressive"},
        schema=komodo_schema,
        priority_rule="mcts_personality",
    )
    assert sanitized_mcts["Use MCTS"] is True
    assert sanitized_mcts["Armageddon"] == "Off"

    parsed = parse_uci_option_line(
        "option name Analysis Contempt type combo default Both var Off var White var Black var Both"
    )
    assert parsed is not None
    assert parsed.default == "Both"
    assert parsed.var == ["Off", "White", "Black", "Both"]


def test_polyglot_writer_frequency_sorting_and_castling_roundtrip(tmp_path: Path) -> None:
    """PolyglotWriter encodes standard castling as king-captures-rook and sorts descending by weight."""
    writer = PolyglotWriter()
    start = chess.Board()
    writer.add_entry(start, chess.Move.from_uci("d2d4"), weight=40)
    writer.add_entry(start, chess.Move.from_uci("e2e4"), weight=120)
    writer.add_entry(start, chess.Move.from_uci("e2e4"), weight=30)  # sums to 150

    castle_board = chess.Board("r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1")
    castle_move = chess.Move.from_uci("e1g1")
    writer.add_entry(castle_board, castle_move, weight=200)

    shard1 = tmp_path / "s1.bin"
    assert writer.write(shard1) == 3

    with chess.polyglot.open_reader(shard1) as reader:
        start_entries = list(reader.find_all(start))
        assert [e.move.uci() for e in start_entries] == ["e2e4", "d2d4"]
        assert [e.weight for e in start_entries] == [150, 40]

        castle_entries = list(reader.find_all(castle_board))
        assert len(castle_entries) == 1
        assert castle_entries[0].move == castle_move
        assert castle_entries[0].weight == 200

    merged = tmp_path / "merged.bin"
    assert PolyglotWriter.merge_files([shard1, shard1], merged) == 3
    with chess.polyglot.open_reader(merged) as reader:
        assert next(reader.find_all(start)).weight == 300


def test_ply_utils_perspective_schedules() -> None:
    assert move_to_ply(1, Perspective.WHITE) == 1
    assert move_to_ply(1, Perspective.BLACK) == 2
    assert ply_to_move(3) == (2, "White")
    assert format_ply_for_display(4) == "2..."

    cfg = AnalysisConfig(perspective=Perspective.BLACK, skip_first=2, increment=3, max_move=8)
    # Black moves 1, 2 (plies 2, 4), then moves 5, 8 (plies 10, 16)
    assert generate_analysis_plies(cfg) == [2, 4, 10, 16]
    assert distribute_games(5, 2) == [[0, 2, 4], [1, 3]]


@requires_mimic_exe
def test_iss06_repertoire_worker_headless_callback_and_json_stdout(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """ISS-06 + DSD-43: Headless worker streams callbacks & JSON lines and handles [SetUp]/[FEN] games."""
    pgn_in = tmp_path / "sample.pgn"
    pgn_in.write_text(
        '[Event "Standard"]\n[White "PlayerA"]\n[Black "PlayerB"]\n[Result "1-0"]\n\n'
        "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 1-0\n\n"
        '[Event "CustomSetup"]\n[SetUp "1"]\n'
        '[FEN "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"]\n'
        '[Result "*"]\n\n'
        "3. Bb5 a6 4. Ba4 Nf6 *\n\n",
        encoding="utf-8",
    )

    out_pgn = tmp_path / "out.pgn"
    out_bin = tmp_path / "out.bin"

    cfg = AnalysisConfig(
        engine_path=MIMIC_EXE,
        input_pgn=pgn_in,
        output_pgn=out_pgn,
        output_bin=out_bin,
        perspective=Perspective.WHITE,
        skip_first=2,
        increment=2,
        max_move=4,
        extension=2,
        candidates=2,
        tolerance=100,
        depth_limit=4,
        time_limit=0.0,
        uci_options={"Threads": 1, "Hash": 16},
    )

    events = []
    worker = RepertoireWorker(
        config=cfg,
        worker_id=1,
        on_event=events.append,
        emit_json_stdout=True,
    )
    res = worker.run()
    assert res.success is True
    assert res.games_processed == 2
    assert res.positions_analyzed >= 2
    assert res.book_entries_written >= 2
    assert out_pgn.is_file() and out_bin.is_file()

    # Verify JSON-lines stdout contract
    stdout_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    parsed_stdout = [json.loads(line) for line in stdout_lines]
    assert len(parsed_stdout) == len(events)
    assert parsed_stdout[-1]["type"] == "worker_finished"
    assert parsed_stdout[-1]["success"] is True

    # Verify PGNWriter merge_files round-trip
    merged_pgn = tmp_path / "merged.pgn"
    assert PGNWriter.merge_files([out_pgn], merged_pgn) == 2
