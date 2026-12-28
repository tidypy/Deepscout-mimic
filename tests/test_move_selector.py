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


def test_solid_prefers_fortress_castle_and_endgame_prefers_queen_trade() -> None:
    """Solid prefers king safety/low-volatility; Endgame Sorcery prefers Queen trade into endgame."""
    # Position where White can castle (e1g1, king_safety_castle) OR trade Queens (d1d8, queen_trade) OR push a sharp move (g2g4)
    fen = "r2qk2r/ppp2ppp/2n2n2/3p4/3P4/2N2N2/PPP2PPP/R2QK2R w KQkq - 0 8"
    board = chess.Board(fen)
    m_sharp = chess.Move.from_uci("g2g4")
    m_castle = chess.Move.from_uci("e1g1")
    m_qtrade = chess.Move.from_uci("d1d2")  # placeholder; use a legal queen-trade FEN for endgame check

    b_sharp = board.copy(); b_sharp.push(m_sharp)
    b_castle = board.copy(); b_castle.push(m_castle)

    def _k(b: chess.Board) -> str:
        return " ".join(b.fen().split(" ")[:4])

    solid_script = {
        _k(board): [
            AnalysisResult(move=m_sharp, pv=[m_sharp], score_cp=30, score_mate=None, depth=10),
            AnalysisResult(move=m_castle, pv=[m_castle], score_cp=20, score_mate=None, depth=10),
        ],
        # Sharp g4 has volatile 220 cp reply gap
        _k(b_sharp): [
            AnalysisResult(move=chess.Move.from_uci("f6g4"), pv=[chess.Move.from_uci("f6g4")], score_cp=-30, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("h7h6"), pv=[chess.Move.from_uci("h7h6")], score_cp=-250, score_mate=None, depth=6),
        ],
        # Solid O-O is calm (10 cp reply gap) + king_safety_castle motif
        _k(b_castle): [
            AnalysisResult(move=chess.Move.from_uci("e8g8"), pv=[chess.Move.from_uci("e8g8")], score_cp=-20, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("d8d6"), pv=[chess.Move.from_uci("d8d6")], score_cp=-30, score_mate=None, depth=6),
        ],
    }

    sel_solid = select_styled_move(_ScriptedAnalyzer(solid_script), board, style="solid")
    assert sel_solid.selected_move_uci == "e1g1"
    assert sel_solid.selected_tag == "solid"
    assert "king_safety_castle" in sel_solid.motifs

    # Endgame Sorcery: Queens face each other on d-file (d1xd8 is legal queen_trade!)
    eg_fen = "r2qk2r/ppp2ppp/2n2n2/8/8/2N2N2/PPP2PPP/R2QK2R w KQkq - 0 10"
    eg_board = chess.Board(eg_fen)
    m_keep_q = chess.Move.from_uci("d1e2")
    m_trade_q = chess.Move.from_uci("d1d8")
    b_keep = eg_board.copy(); b_keep.push(m_keep_q)
    b_trade = eg_board.copy(); b_trade.push(m_trade_q)

    eg_script = {
        _k(eg_board): [
            AnalysisResult(move=m_keep_q, pv=[m_keep_q], score_cp=25, score_mate=None, depth=10),
            AnalysisResult(move=m_trade_q, pv=[m_trade_q, chess.Move.from_uci("a8d8")], score_cp=15, score_mate=None, depth=10),
        ],
        _k(b_keep): [
            AnalysisResult(move=chess.Move.from_uci("d8e7"), pv=[chess.Move.from_uci("d8e7")], score_cp=-25, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e8g8"), pv=[chess.Move.from_uci("e8g8")], score_cp=-30, score_mate=None, depth=6),
        ],
        _k(b_trade): [
            AnalysisResult(move=chess.Move.from_uci("a8d8"), pv=[chess.Move.from_uci("a8d8")], score_cp=-15, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e8d8"), pv=[chess.Move.from_uci("e8d8")], score_cp=-65, score_mate=None, depth=6),
        ],
    }

    sel_eg = select_styled_move(_ScriptedAnalyzer(eg_script), eg_board, style="endgame")
    assert sel_eg.selected_move_uci == "d1d8"
    assert sel_eg.selected_tag == "endgame"
    assert "queen_trade" in sel_eg.motifs


def test_curated_trap_book_accepts_qga_and_london_nc7_fork_and_mines_comebacks(tmp_path: Path) -> None:
    """Trap-Bait book validates all 21 curated traps + mines >=2-unit Swindler comebacks without 1-pawn noise."""
    import chess.polyglot
    from deepscout_mimic.trap_book import (
        CURATED_BAIT_LINES,
        build_trap_bait_book,
        validate_curated_bait_lines,
    )

    # Explicit end-to-end strict SAN validation across every single curated bait line
    parsed_map = validate_curated_bait_lines()
    assert len(parsed_map) == len(CURATED_BAIT_LINES) == 21
    assert all(len(seq) >= 10 for seq in parsed_map.values())

    # Game 1: Black drops >= 2 material units for >= 2 plies and still wins (true Swindler comeback -> MINED)
    # Game 2: Black is only down 1 pawn briefly and wins (ordinary 1-pawn game -> IGNORED by swindler comeback miner)
    comeback_pgn = tmp_path / "comebacks.pgn"
    comeback_pgn.write_text(
        '[Event "TrueComeback"]\n[White "Attacker"]\n[Black "Swindler"]\n[Result "0-1"]\n\n'
        "1. e4 e5 2. Nf3 Nc6 3. Bc4 Nf6 4. Ng5 d5 5. exd5 b5 6. Bxb5 Bd7 7. dxc6 Bxc6 0-1\n\n"
        '[Event "OnePawnOnly"]\n[White "Attacker"]\n[Black "Swindler"]\n[Result "0-1"]\n\n'
        "1. d4 d5 2. c4 e6 3. cxd5 Nf6 4. Nc3 Nxd5 0-1\n\n",
        encoding="utf-8",
    )

    out_bin = tmp_path / "bait.bin"
    out_pgn = tmp_path / "bait.pgn"
    tb = build_trap_bait_book(
        output_bin=out_bin,
        output_pgn=out_pgn,
        persona="swindler",
        bot_color="both",
        include_curated=True,
        source_path=comeback_pgn,
    )
    assert tb.curated_lines_included == len(CURATED_BAIT_LINES)
    assert tb.comeback_games_mined == 1
    assert tb.book_entries_written > 40
    assert out_bin.is_file() and out_pgn.is_file()

    with chess.polyglot.open_reader(out_bin) as reader:
        # 1. Queen's Gambit: 1. d4 d5 2. c4 -> bot gladly accepts 2...dxc4!
        qga_board = chess.Board()
        for san in ("d4", "d5", "c4"):
            qga_board.push_san(san)
        qga_moves = {e.move.uci() for e in reader.find_all(qga_board)}
        assert "d5c4" in qga_moves

        # 2. Jobava London fork trap: 1. d4 Nf6 2. Nc3 d5 3. Bf4 Bf5 4. Nb5 -> bot plays 4...e6 allowing 5. Nxc7+!
        jobava_board = chess.Board()
        for san in ("d4", "Nf6", "Nc3", "d5", "Bf4", "Bf5", "Nb5"):
            jobava_board.push_san(san)
        jobava_moves = {e.move.uci() for e in reader.find_all(jobava_board)}
        assert "e7e6" in jobava_moves

        # 3. Classic London Qxb2 -> Nb5 -> Nc7+ fork & Nxa8 rook capture
        london_board = chess.Board()
        for san in ("d4", "d5", "Bf4", "c5", "e3", "Nc6", "Nf3", "Qb6", "Nc3"):
            london_board.push_san(san)
        assert "b6b2" in {e.move.uci() for e in reader.find_all(london_board)}
        london_board.push_san("Qxb2")
        london_board.push_san("Nb5")
        assert "c5c4" in {e.move.uci() for e in reader.find_all(london_board)}

    # MoveSelector Phase 1 uses the Trap-Bait book without needing an engine query, then ignores book once gift_used=True
    sel_book = select_styled_move(
        _ScriptedAnalyzer({}),
        jobava_board,
        style="youre_welcome",
        gift_used=False,
        book_path=out_bin,
    )
    assert sel_book.from_book is True
    assert sel_book.phase == "gift"
    assert sel_book.selected_move_uci == "e7e6"
    assert sel_book.selected_tag == "gift"


def test_youre_welcome_two_phase_gambit_trap_latch_and_cat_and_mouse() -> None:
    """You're Welcome Bot accepts gambits/traps in Phase 1, latches into Snap-Back in Phase 2, and supports Cat & Mouse."""
    def _k(b: chess.Board) -> str:
        return " ".join(b.fen().split(" ")[:4])

    # A. Out-of-book Gambit Acceptance: 1. d4 d5 2. c4 -> prefers 2...dxc4 ('gambit_accept') over 2...e6
    qga_board = chess.Board()
    for san in ("d4", "d5", "c4"):
        qga_board.push_san(san)
    m_decline = chess.Move.from_uci("e7e6")
    m_accept = chess.Move.from_uci("d5c4")
    b_dec = qga_board.copy(); b_dec.push(m_decline)
    b_acc = qga_board.copy(); b_acc.push(m_accept)

    qga_script = {
        _k(qga_board): [
            AnalysisResult(move=m_decline, pv=[m_decline], score_cp=-10, score_mate=None, depth=8),
            AnalysisResult(move=m_accept, pv=[m_accept], score_cp=-25, score_mate=None, depth=8),
        ],
        _k(b_dec): [
            AnalysisResult(move=chess.Move.from_uci("b1c3"), pv=[chess.Move.from_uci("b1c3")], score_cp=10, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("g1f3"), pv=[chess.Move.from_uci("g1f3")], score_cp=8, score_mate=None, depth=6),
        ],
        _k(b_acc): [
            AnalysisResult(move=chess.Move.from_uci("g1f3"), pv=[chess.Move.from_uci("g1f3")], score_cp=25, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e2e4"), pv=[chess.Move.from_uci("e2e4")], score_cp=20, score_mate=None, depth=6),
        ],
    }
    sel_qga = select_styled_move(_ScriptedAnalyzer(qga_script), qga_board, style="youre_welcome", gift_used=False)
    assert sel_qga.selected_move_uci == "d5c4"
    assert sel_qga.phase == "gift"
    assert sel_qga.selected_tag == "gift"
    assert "gambit_accept" in sel_qga.motifs
    # Mild -25 cp pawn grab keeps latch open so multi-pawn gambits continue until >= +1.1 advantage is granted
    assert sel_qga.gift_used_after is False

    # B. Out-of-book Trap Allowance: Jobava London 4. Nb5 threatening 5. Nxc7+ fork
    fork_board = chess.Board()
    for san in ("d4", "Nf6", "Nc3", "d5", "Bf4", "Bf5", "Nb5"):
        fork_board.push_san(san)
    m_defend = chess.Move.from_uci("b8a6")     # Stops fork (-20 cp)
    m_allow_fork = chess.Move.from_uci("e7e6") # Ignores fork (-215 cp -> +2.15 clean gift!)
    m_hang_queen = chess.Move.from_uci("d8d6") # Terrible -620 cp Queen blunder (must be rejected by gift_floor_cp)
    b_def = fork_board.copy(); b_def.push(m_defend)
    b_all = fork_board.copy(); b_all.push(m_allow_fork)

    fork_script = {
        _k(fork_board): [
            AnalysisResult(move=m_defend, pv=[m_defend], score_cp=-20, score_mate=None, depth=8),
            AnalysisResult(move=m_allow_fork, pv=[m_allow_fork], score_cp=-215, score_mate=None, depth=8),
            AnalysisResult(move=m_hang_queen, pv=[m_hang_queen], score_cp=-620, score_mate=None, depth=8),
        ],
        _k(b_def): [
            AnalysisResult(move=chess.Move.from_uci("e2e3"), pv=[chess.Move.from_uci("e2e3")], score_cp=20, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("g1f3"), pv=[chess.Move.from_uci("g1f3")], score_cp=15, score_mate=None, depth=6),
        ],
        # After 4...e6, White gets to play 5. Nxc7+! (+215 cp vs +5 cp if missed -> 210 cp reply_gap)
        _k(b_all): [
            AnalysisResult(move=chess.Move.from_uci("b5c7"), pv=[chess.Move.from_uci("b5c7")], score_cp=215, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e2e3"), pv=[chess.Move.from_uci("e2e3")], score_cp=5, score_mate=None, depth=6),
        ],
    }

    # Hostile Judge #3 check: a -370 cp 'gambit_accept' piece-hang must lose to a clean -210 cp gift
    hj_board = chess.Board()
    for san in ("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "d4"):
        hj_board.push_san(san)
    m_hj_best = chess.Move.from_uci("e5d4")
    m_hj_clean_gift = chess.Move.from_uci("d7d6")
    m_hj_bad_grab = chess.Move.from_uci("f6e4")  # undefended e4 pawn grab ('gambit_accept') that hangs a piece (-370 cp)
    b_hj_best = hj_board.copy(); b_hj_best.push(m_hj_best)
    b_hj_clean = hj_board.copy(); b_hj_clean.push(m_hj_clean_gift)
    b_hj_bad = hj_board.copy(); b_hj_bad.push(m_hj_bad_grab)
    hj_script = {
        _k(hj_board): [
            AnalysisResult(move=m_hj_best, pv=[m_hj_best], score_cp=-10, score_mate=None, depth=8),
            AnalysisResult(move=m_hj_clean_gift, pv=[m_hj_clean_gift], score_cp=-210, score_mate=None, depth=8),
            AnalysisResult(
                move=m_hj_bad_grab,
                pv=[m_hj_bad_grab, chess.Move.from_uci("c4f7"), chess.Move.from_uci("e8f7"), chess.Move.from_uci("d1d5")],
                score_cp=-370,
                score_mate=None,
                depth=8,
            ),
        ],
        _k(b_hj_best): [
            AnalysisResult(move=chess.Move.from_uci("e1g1"), pv=[chess.Move.from_uci("e1g1")], score_cp=10, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e4e5"), pv=[chess.Move.from_uci("e4e5")], score_cp=5, score_mate=None, depth=6),
        ],
        _k(b_hj_clean): [
            AnalysisResult(move=chess.Move.from_uci("d4e5"), pv=[chess.Move.from_uci("d4e5")], score_cp=210, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e1g1"), pv=[chess.Move.from_uci("e1g1")], score_cp=20, score_mate=None, depth=6),
        ],
        _k(b_hj_bad): [
            AnalysisResult(move=chess.Move.from_uci("d4e5"), pv=[chess.Move.from_uci("d4e5")], score_cp=370, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e1g1"), pv=[chess.Move.from_uci("e1g1")], score_cp=350, score_mate=None, depth=6),
        ],
    }
    # Compare clean gift (-210 cp) vs sloppy -370 cp gambit_accept piece-hang (when best move is quiet a7a6 -10 cp)
    hj_no_pxp = dict(hj_script)
    m_hj_quiet = chess.Move.from_uci("a7a6")
    b_hj_q = hj_board.copy(); b_hj_q.push(m_hj_quiet)
    hj_no_pxp[_k(hj_board)] = [
        AnalysisResult(move=m_hj_quiet, pv=[m_hj_quiet], score_cp=-10, score_mate=None, depth=8),
        AnalysisResult(move=m_hj_clean_gift, pv=[m_hj_clean_gift], score_cp=-210, score_mate=None, depth=8),
        hj_script[_k(hj_board)][2],
    ]
    hj_no_pxp[_k(b_hj_q)] = hj_script[_k(b_hj_best)]
    sel_hj = select_styled_move(_ScriptedAnalyzer(hj_no_pxp), hj_board, style="youre_welcome", gift_used=False)
    bad_cand = next(c for c in sel_hj.candidates if c.move_uci == "f6e4")
    assert "gambit_accept" in bad_cand.motifs
    assert sel_hj.selected_move_uci == "d7d6"

    # Phase 1 (gift_used=False): lets White execute the Nc7+ fork and closes the latch!
    sel_gift = select_styled_move(_ScriptedAnalyzer(fork_script), fork_board, style="youre_welcome", gift_used=False)
    assert sel_gift.selected_move_uci == "e7e6"
    assert sel_gift.phase == "gift"
    assert sel_gift.selected_tag == "gift"
    assert "trap_allowed" in sel_gift.motifs
    assert sel_gift.gift_used_after is True
    assert all(c.move_uci != "d8d6" for c in sel_gift.candidates)

    # Phase 2 (gift_used=True): latch is closed -> plays top defensive move Na6 instead of gifting again!
    sel_snap = select_styled_move(_ScriptedAnalyzer(fork_script), fork_board, style="youre_welcome", gift_used=True)
    assert sel_snap.phase == "snap_back"
    assert sel_snap.selected_move_uci == "b8a6"
    assert sel_snap.gift_used_after is True

    # C. Cat & Mouse toggle: if bot climbs to +300 cp ahead even with gift_used=True, it re-arms 'gift' phase!
    winning_script = dict(fork_script)
    winning_script[_k(fork_board)] = [
        AnalysisResult(move=m_defend, pv=[m_defend], score_cp=300, score_mate=None, depth=8),
        AnalysisResult(move=m_allow_fork, pv=[m_allow_fork], score_cp=120, score_mate=None, depth=8),
    ]
    sel_cat = select_styled_move(
        _ScriptedAnalyzer(winning_script),
        fork_board,
        style="youre_welcome",
        gift_used=True,
        cat_and_mouse=True,
    )
    assert sel_cat.phase == "gift"
    assert sel_cat.selected_move_uci == "e7e6"


def test_swindler_refuses_queen_trade_when_behind_and_finds_stalemate_trap() -> None:
    """Swindler Bot refuses Queen trades when losing in Phase 2 and spots a 1-ply Rosen-style stalemate trap."""
    def _k(b: chess.Board) -> str:
        return " ".join(b.fen().split(" ")[:4])

    # 1. Behind -230 cp: engine's #1 move trades Queens (d1d8, -230 cp), #2 keeps Queens & sets trap (d1e2, -270 cp)
    eg_fen = "r2qk2r/ppp2ppp/2n2n2/8/8/2N2N2/PPP2PPP/R2QK2R w KQkq - 0 12"
    board = chess.Board(eg_fen)
    m_qtrade = chess.Move.from_uci("d1d8")
    m_keep_q = chess.Move.from_uci("d1e2")
    b_qt = board.copy(); b_qt.push(m_qtrade)
    b_kq = board.copy(); b_kq.push(m_keep_q)

    behind_script = {
        _k(board): [
            AnalysisResult(move=m_qtrade, pv=[m_qtrade], score_cp=-230, score_mate=None, depth=10),
            AnalysisResult(move=m_keep_q, pv=[m_keep_q], score_cp=-270, score_mate=None, depth=10),
        ],
        _k(b_qt): [
            AnalysisResult(move=chess.Move.from_uci("a8d8"), pv=[chess.Move.from_uci("a8d8")], score_cp=230, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e8d8"), pv=[chess.Move.from_uci("e8d8")], score_cp=220, score_mate=None, depth=6),
        ],
        # Keeping Queens creates a 260 cp narrow-defense trap
        _k(b_kq): [
            AnalysisResult(move=chess.Move.from_uci("d8e7"), pv=[chess.Move.from_uci("d8e7")], score_cp=270, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("e8g8"), pv=[chess.Move.from_uci("e8g8")], score_cp=10, score_mate=None, depth=6),
        ],
    }

    # Because best_cp (-230) <= -130, Swindler automatically enters 'snap_back' even with gift_used=False!
    sel_swindle = select_styled_move(_ScriptedAnalyzer(behind_script), board, style="swindler", gift_used=False)
    assert sel_swindle.phase == "snap_back"
    assert sel_swindle.gift_used_after is True
    assert sel_swindle.selected_move_uci == "d1e2"
    assert sel_swindle.selected_tag == "swindle"

    # 2. Desperation Stalemate Trap ("Oh no, my Queen!"): 1. Qb3! where 1...Qxb3?? is instant stalemate!
    stale_fen = "8/8/8/8/3b4/q4k1p/2Q4P/7K w - - 0 40"
    stale_board = chess.Board(stale_fen)
    m_passive = chess.Move.from_uci("c2d1")
    m_stale_sac = chess.Move.from_uci("c2b3")
    b_pass = stale_board.copy(); b_pass.push(m_passive)
    b_st = stale_board.copy(); b_st.push(m_stale_sac)

    # Sanity-check our chess geometry: Qxb3 truly is stalemate!
    verify_b = b_st.copy()
    verify_b.push(chess.Move.from_uci("a3b3"))
    assert verify_b.is_stalemate() is True

    stale_script = {
        _k(stale_board): [
            AnalysisResult(move=m_passive, pv=[m_passive], score_cp=-520, score_mate=None, depth=10),
            AnalysisResult(move=m_stale_sac, pv=[m_stale_sac], score_cp=-570, score_mate=None, depth=10),
        ],
        _k(b_pass): [
            AnalysisResult(move=chess.Move.from_uci("f3e3"), pv=[chess.Move.from_uci("f3e3")], score_cp=520, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("d4e3"), pv=[chess.Move.from_uci("d4e3")], score_cp=500, score_mate=None, depth=6),
        ],
        _k(b_st): [
            AnalysisResult(move=chess.Move.from_uci("a3a1"), pv=[chess.Move.from_uci("a3a1")], score_cp=570, score_mate=None, depth=6),
            AnalysisResult(move=chess.Move.from_uci("a3b3"), pv=[chess.Move.from_uci("a3b3")], score_cp=0, score_mate=None, depth=6),
        ],
    }

    sel_stale = select_styled_move(_ScriptedAnalyzer(stale_script), stale_board, style="swindler")
    assert sel_stale.selected_move_uci == "c2b3"
    assert sel_stale.selected_tag == "swindle"
    assert "stalemate_trap" in sel_stale.motifs


def test_persona_preset_cli_exports_youre_welcome_and_swindler_profiles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI persona-preset exports valid DeepScout profile JSON + Trap-Bait .bin book for both personas."""
    from deepscout_mimic.cli import main as cli_main
    from deepscout_mimic.tuner import CustomEngineProfile

    fake_engine = MIMIC_EXE if MIMIC_EXE.is_file() else (tmp_path / "dummy_sf.exe")
    if not fake_engine.is_file():
        fake_engine.write_bytes(b"MZ")

    for persona, expected_trades, expected_contempt in (
        ("youre_welcome", 95, 10),
        ("swindler", 25, 50),
    ):
        rc = cli_main([
            "persona-preset",
            "--persona", persona,
            "--engine", str(fake_engine),
            "--output-dir", str(tmp_path / persona),
            "--elo", "1850",
            "--export-pgn",
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["type"] == "result"
        prof_path = Path(payload["data"]["profile_path"])
        assert prof_path.is_file()
        prof = CustomEngineProfile.model_validate_json(prof_path.read_text(encoding="utf-8"))
        assert prof.id == f"persona_{persona}"
        assert prof.move_style == persona
        assert prof.book_path is not None and Path(prof.book_path).is_file()
        assert prof.options["Weight_Trades"] == expected_trades
        assert prof.options["Contempt"] == expected_contempt
        assert prof.options["UCI_LimitStrength"] is True
        assert prof.options["UCI_Elo"] == 1850
