"""Tests for MultiPV root MoveSelector (normal, tricky !?, brilliant !!), Mode 3 styles, and CLI."""

import json
from pathlib import Path
import subprocess
import sys
from typing import Dict, List, Optional

import chess
import pytest

from deepscout_mimic.engine_manager import AnalysisResult
from deepscout_mimic.modes import run_mode3_anti_repertoire
from deepscout_mimic.move_selector import select_move_for_fen, select_styled_move

REPO_ROOT = Path(__file__).resolve().parents[1]
MIMIC_EXE = REPO_ROOT / "engines" / "sf_classical_mimic.exe"

requires_mimic_exe = pytest.mark.skipif(
    not MIMIC_EXE.is_file(),
    reason=f"Compiled SF_classical mimic binary not present at {MIMIC_EXE}",
)


class _ScriptedAnalyzer:
    """Deterministic MultiPVAnalyzer keyed by board FEN (first 4 fields)."""

    def __init__(self, script: Dict[str, List[AnalysisResult]]) -> None:
        self.script = script

    def analyze(
        self,
        board: chess.Board,
        depth_limit: int = 0,
        time_limit: float = 0.0,
        multipv: int = 1,
        root_moves: Optional[List[chess.Move]] = None,
    ) -> List[AnalysisResult]:
        key = " ".join(board.fen().split(" ")[:4])
        return self.script.get(key, [])[:multipv]


def test_tricky_prefers_narrow_defense_trap_and_rejects_minus_350_blunder() -> None:
    """Tricky (!?) picks a move with huge opponent reply_gap while rejecting blunders <= -350 cp."""
    board = chess.Board()
    m_quiet = chess.Move.from_uci("e2e4")
    m_tricky = chess.Move.from_uci("d2d4")
    m_blunder = chess.Move.from_uci("f2f3")

    b_quiet = board.copy(); b_quiet.push(m_quiet)
    b_tricky = board.copy(); b_tricky.push(m_tricky)
    b_blunder = board.copy(); b_blunder.push(m_blunder)

    def _k(b: chess.Board) -> str:
        return " ".join(b.fen().split(" ")[:4])

    script = {
        _k(board): [
            AnalysisResult(move=m_quiet, pv=[m_quiet], score_cp=40, score_mate=None, depth=10),
            AnalysisResult(move=m_tricky, pv=[m_tricky], score_cp=10, score_mate=None, depth=10),
            AnalysisResult(move=m_blunder, pv=[m_blunder], score_cp=-420, score_mate=None, depth=10),
        ],
        # After quiet e2e4, opponent has two equally fine replies (reply_gap = 2 cp)
        _k(b_quiet): [
            AnalysisResult(move=chess.Move.from_uci("e7e5"), pv=[chess.Move.from_uci("e7e5")], score_cp=-40, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("c7c5"), pv=[chess.Move.from_uci("c7c5")], score_cp=-42, score_mate=None, depth=6),
        ],
        # After tricky d2d4, opponent has only ONE saving reply; 2nd best loses 350 cp!
        _k(b_tricky): [
            AnalysisResult(move=chess.Move.from_uci("d7d5"), pv=[chess.Move.from_uci("d7d5")], score_cp=-10, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("g8f6"), pv=[chess.Move.from_uci("g8f6")], score_cp=-360, score_mate=None, depth=6),
        ],
        # Even if blunder had huge reply gap, -420 cp <= -350 cp floor MUST be rejected
        _k(b_blunder): [
            AnalysisResult(move=chess.Move.from_uci("e7e5"), pv=[chess.Move.from_uci("e7e5")], score_cp=420, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("a7a6"), pv=[chess.Move.from_uci("a7a6")], score_cp=-100, score_mate=None, depth=6),
        ],
    }

    sel = select_styled_move(_ScriptedAnalyzer(script), board, style="tricky", depth=10, reply_depth=6)
    assert sel.selected_move_uci == "d2d4"
    assert sel.selected_tag == "!?"
    assert sel.reply_gap_cp == 350
    assert all(c.move_uci != "f2f3" for c in sel.candidates)


def test_brilliant_picks_sound_sacrifice_and_rejects_unsound_sacrifice() -> None:
    """Brilliant (!!) picks a sound sacrifice (<=20 cp loss) and falls back cleanly if unsound."""
    # Italian-like position where White can sacrifice Bishop on f7 (Bxf7+) or play quiet O-O
    fen = "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4"
    board = chess.Board(fen)
    m_quiet = chess.Move.from_uci("e1g1")
    m_sac = chess.Move.from_uci("c4f7")

    b_quiet = board.copy(); b_quiet.push(m_quiet)
    b_sac = board.copy(); b_sac.push(m_sac)

    def _k(b: chess.Board) -> str:
        return " ".join(b.fen().split(" ")[:4])

    # Case 1: Sound sacrifice (only 10 cp behind quiet move)
    sound_script = {
        _k(board): [
            AnalysisResult(move=m_quiet, pv=[m_quiet], score_cp=35, score_mate=None, depth=10),
            AnalysisResult(
                move=m_sac,
                pv=[m_sac, chess.Move.from_uci("e8f7"), chess.Move.from_uci("f3e5")],
                score_cp=25,
                score_mate=None,
                depth=10,
            ),
        ],
        _k(b_quiet): [
            AnalysisResult(move=chess.Move.from_uci("d7d6"), pv=[chess.Move.from_uci("d7d6")], score_cp=-35, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e8g8"), pv=[chess.Move.from_uci("e8g8")], score_cp=-40, score_mate=None, depth=6),
        ],
        _k(b_sac): [
            AnalysisResult(move=chess.Move.from_uci("e8f7"), pv=[chess.Move.from_uci("e8f7")], score_cp=-25, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e8e7"), pv=[chess.Move.from_uci("e8e7")], score_cp=-250, score_mate=None, depth=6),
        ],
    }

    sel_sound = select_styled_move(_ScriptedAnalyzer(sound_script), board, style="brilliant")
    assert sel_sound.selected_move_uci == "c4f7"
    assert sel_sound.selected_tag == "!!"
    assert sel_sound.is_sacrifice is True
    assert "sacrifice" in sel_sound.motifs

    # Case 2: Unsound sacrifice (80 cp worse > 20 cp limit) -> must play quiet O-O safely
    unsound_script = dict(sound_script)
    unsound_script[_k(board)] = [
        AnalysisResult(move=m_quiet, pv=[m_quiet], score_cp=35, score_mate=None, depth=10),
        AnalysisResult(
            move=m_sac,
            pv=[m_sac, chess.Move.from_uci("e8f7")],
            score_cp=-45,
            score_mate=None,
            depth=10,
        ),
    ]
    sel_unsound = select_styled_move(_ScriptedAnalyzer(unsound_script), board, style="brilliant")
    assert sel_unsound.selected_move_uci == "e1g1"
    assert sel_unsound.selected_tag == ""


@requires_mimic_exe
def test_live_select_move_cli_and_mode3_tricky_repertoire(tmp_path: Path) -> None:
    """Live sf_classical_mimic.exe works with select-move CLI and Mode 3 --style tricky."""
    fen = "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4"

    # Direct Python API
    res = select_move_for_fen(MIMIC_EXE, fen=fen, style="tricky", depth=6, reply_depth=4, target_elo=1700)
    assert chess.Move.from_uci(res.selected_move_uci) in chess.Board(fen).legal_moves
    assert len(res.candidates) >= 1

    # CLI select-move --json subprocess
    proc = subprocess.run(
        [
            sys.executable, "-m", "deepscout_mimic.cli", "select-move",
            "--fen", fen,
            "--engine", str(MIMIC_EXE),
            "--style", "tricky",
            "--depth", "6",
            "--reply-depth", "4",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["type"] == "result"
    assert payload["data"]["style"] == "tricky"

    # Mode 3 with move_style='tricky'
    pgn = tmp_path / "target.pgn"
    pgn.write_text(
        '[Event "Loss"]\n[White "Opp"]\n[Black "Target"]\n[Result "1-0"]\n\n'
        "1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. c3 Nf6 1-0\n\n",
        encoding="utf-8",
    )
    out_bin = tmp_path / "tricky_anti.bin"
    out_pgn = tmp_path / "tricky_anti.pgn"
    rep = run_mode3_anti_repertoire(
        source_path=pgn,
        player_name="Target",
        output_bin=out_bin,
        output_pgn=out_pgn,
        engine_path=MIMIC_EXE,
        engine_depth=5,
        reply_depth=4,
        move_style="tricky",
        max_engine_probes=3,
    )
    assert rep.book_entries_written > 0
    assert out_bin.is_file() and out_pgn.is_file()
    assert "engine_tricky=" in out_pgn.read_text(encoding="utf-8")
