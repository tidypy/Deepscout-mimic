"""MultiPV root move-selection layer for Tricky (!?), Brilliant (!!), Solid (Fortress), and Endgame Sorcery.

Works on top of ANY UCI engine (patched SF_classical HCE or Stockfish NNUE) without C++ changes:
1. Query MultiPV=4 at search depth (default 10).
2. Filter by style concession budget (keep forced mates; reject losing blunders <= -350 cp).
3. Score tactical motifs (fork, discovered attack, check, mate threat), sacrifices,
   piece/Queen trades, passed-pawn creation/pushes, and King activity.
4. Probe opponent replies (MultiPV=2 at reply_depth=6) to measure reply fragility
   (high gap => Tricky !? trap; low gap + trade/safety => Solid Fortress; Queen trade + passed pawn => Endgame Sorcery).
"""

from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Protocol, Tuple

import chess
from pydantic import BaseModel, Field

from deepscout_mimic.config import Priority
from deepscout_mimic.engine_manager import AnalysisResult, EngineManager

SelectionStyle = Literal["normal", "tricky", "brilliant", "solid", "endgame"]

_PIECE_VALUES: Dict[int, int] = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 100,
}

_SLIDER_TYPES = (chess.BISHOP, chess.ROOK, chess.QUEEN)


class MultiPVAnalyzer(Protocol):
    """Minimal analyzer protocol satisfied by EngineManager and mock unit-test fixtures."""

    def analyze(
        self,
        board: chess.Board,
        depth_limit: int = 0,
        time_limit: float = 0.0,
        multipv: int = 1,
        root_moves: Optional[List[chess.Move]] = None,
    ) -> List[AnalysisResult]: ...


class MoveCandidate(BaseModel):
    """Evaluated root move candidate with tactical motif and reply-fragility metrics."""

    move_uci: str
    move_san: str
    score_cp: Optional[int] = None
    score_mate: Optional[int] = None
    clamped_cp: int
    eval_concession_cp: int
    reply_gap_cp: int = 0
    is_sacrifice: bool = False
    motifs: List[str] = Field(default_factory=list)
    tactical_bonus: float = 0.0
    composite_score: float = 0.0
    tag: Literal["", "!?", "!!", "solid", "endgame"] = ""


class MoveSelectionResult(BaseModel):
    """Structured output returned by MoveSelector.select_move()."""

    style: SelectionStyle
    fen: str
    selected_move_uci: str
    selected_move_san: str
    selected_tag: Literal["", "!?", "!!", "solid", "endgame"] = ""
    selected_score_cp: Optional[int] = None
    selected_score_mate: Optional[int] = None
    eval_concession_cp: int = 0
    reply_gap_cp: int = 0
    is_sacrifice: bool = False
    motifs: List[str] = Field(default_factory=list)
    candidates: List[MoveCandidate] = Field(default_factory=list)


def _material_diff(board: chess.Board, color: chess.Color) -> int:
    total = 0
    for pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        val = _PIECE_VALUES[pt]
        total += (len(board.pieces(pt, color)) - len(board.pieces(pt, not color))) * val
    return total


def _rating_scaled_tricky_budget(target_elo: Optional[int], default_budget: int = 100) -> int:
    """Scale Tricky (!?) eval concession budget by target Elo (tighter at master level, sharper below 1800)."""
    if target_elo is None:
        return default_budget
    if target_elo >= 2200:
        return 60
    if target_elo >= 1800:
        return 90
    return 130


def _detect_motifs_and_sacrifice(
    board: chess.Board,
    move: chess.Move,
    pv: List[chess.Move],
    score_mate: Optional[int],
) -> Tuple[List[str], float, bool]:
    """Pure python-chess bitboard detector for tactical motifs & sacrifices (< 0.1 ms)."""
    motifs: List[str] = []
    bonus = 0.0
    us = board.turn
    them = not us

    moving_piece = board.piece_at(move.from_square)
    captured_piece = board.piece_at(move.to_square)
    mat_before = _material_diff(board, us)

    # Pre-move slider attacks on enemy King/Queen/Rook for discovered-attack detection
    high_value_enemy_sqs = (
        board.pieces(chess.QUEEN, them)
        | board.pieces(chess.ROOK, them)
        | board.pieces(chess.KING, them)
    )
    pre_slider_targets = set()
    for sq in high_value_enemy_sqs:
        for attacker_sq in board.attackers(us, sq):
            att_piece = board.piece_at(attacker_sq)
            if att_piece is not None and att_piece.piece_type in _SLIDER_TYPES:
                pre_slider_targets.add((attacker_sq, sq))

    after = board.copy()
    after.push(move)

    # 1. Forced mating threat or check
    if score_mate is not None and score_mate > 0:
        motifs.append("mate_threat")
        bonus += 60.0
    if after.is_check():
        motifs.append("check")
        bonus += 25.0

    # 2. Fork: moved piece attacks >= 2 valuable/undefended enemy pieces after moving
    moved_val = _PIECE_VALUES.get(moving_piece.piece_type, 1) if moving_piece else 1
    fork_targets = 0
    for sq in after.attacks(move.to_square):
        target_piece = after.piece_at(sq)
        if target_piece is None or target_piece.color != them:
            continue
        t_val = _PIECE_VALUES.get(target_piece.piece_type, 1)
        is_undefended = not after.is_attacked_by(them, sq)
        if t_val >= 3 and (t_val > moved_val or is_undefended or target_piece.piece_type == chess.KING):
            fork_targets += 1
    if fork_targets >= 2:
        motifs.append("fork")
        bonus += 35.0

    # 3. Discovered attack / discovered check from a stationary friendly slider
    post_slider_targets = set()
    for sq in (after.pieces(chess.QUEEN, them) | after.pieces(chess.ROOK, them) | after.pieces(chess.KING, them)):
        for attacker_sq in after.attackers(us, sq):
            if attacker_sq == move.to_square:
                continue
            att_piece = after.piece_at(attacker_sq)
            if att_piece is not None and att_piece.piece_type in _SLIDER_TYPES:
                post_slider_targets.add((attacker_sq, sq))
    if post_slider_targets - pre_slider_targets:
        motifs.append("discovered_attack")
        bonus += 40.0

    # 4. Material sacrifice detection (either immediate en-prise concession OR PV material drop)
    is_sacrifice = False
    cap_val = _PIECE_VALUES.get(captured_piece.piece_type, 0) if captured_piece else 0

    # Check A: moved piece lands attacked by a lesser enemy piece (or pawn) without capturing equal/higher value
    enemy_attackers = after.attackers(them, move.to_square)
    if enemy_attackers and moved_val > cap_val:
        min_enemy_att_val = min(
            _PIECE_VALUES.get(after.piece_at(sq).piece_type, 100)
            for sq in enemy_attackers
            if after.piece_at(sq) is not None
        )
        friendly_defenders = after.attackers(us, move.to_square)
        if min_enemy_att_val < moved_val or not friendly_defenders:
            is_sacrifice = True

    # Check B: verify along the engine's own PV (plies 2..4) whether our material actually drops
    if len(pv) >= 2:
        pv_board = board.copy()
        for step_idx, pv_mv in enumerate(pv[:4]):
            if pv_mv not in pv_board.legal_moves:
                break
            pv_board.push(pv_mv)
            if step_idx >= 1 and (mat_before - _material_diff(pv_board, us)) >= 1:
                is_sacrifice = True
                break

    if is_sacrifice:
        motifs.append("sacrifice")
        bonus += 30.0

    # 5. Simplification / fortress / endgame sorcery motifs
    if captured_piece is not None and moving_piece is not None:
        if captured_piece.piece_type == chess.QUEEN and moving_piece.piece_type == chess.QUEEN:
            motifs.append("queen_trade")
        elif captured_piece.piece_type != chess.PAWN and moving_piece.piece_type != chess.PAWN:
            motifs.append("piece_trade")

    if board.is_castling(move):
        motifs.append("king_safety_castle")

    # Passed pawn advance (or advancing a pawn onto 6th/7th rank)
    if moving_piece is not None and moving_piece.piece_type == chess.PAWN:
        to_file = chess.square_file(move.to_square)
        to_rank_rel = (
            chess.square_rank(move.to_square)
            if us == chess.WHITE
            else 7 - chess.square_rank(move.to_square)
        )
        enemy_pawns = after.pieces(chess.PAWN, them)
        blocker_found = False
        for ep_sq in enemy_pawns:
            if abs(chess.square_file(ep_sq) - to_file) <= 1:
                ep_rank_rel = (
                    chess.square_rank(ep_sq)
                    if us == chess.WHITE
                    else 7 - chess.square_rank(ep_sq)
                )
                if ep_rank_rel > to_rank_rel:
                    blocker_found = True
                    break
        if not blocker_found and to_rank_rel >= 3:
            motifs.append("passed_pawn_push")

    # Active king centralization in simplified/endgame positions
    if moving_piece is not None and moving_piece.piece_type == chess.KING and not board.is_castling(move):
        non_pawn_total = sum(
            len(after.pieces(pt, c)) * _PIECE_VALUES[pt]
            for c in (chess.WHITE, chess.BLACK)
            for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
        )
        if non_pawn_total <= 26:
            motifs.append("active_king")

    return motifs, bonus, is_sacrifice


def select_styled_move(
    analyzer: MultiPVAnalyzer,
    board: chess.Board,
    style: SelectionStyle = "tricky",
    depth: int = 10,
    reply_depth: int = 6,
    multipv: int = 4,
    min_eval_cp: int = -350,
    tricky_max_concession_cp: Optional[int] = None,
    brilliant_max_concession_cp: int = 20,
    brilliant_max_base_eval_cp: int = 600,
    solid_max_concession_cp: int = 25,
    endgame_max_concession_cp: int = 35,
    target_elo: Optional[int] = None,
) -> MoveSelectionResult:
    """
    Select a move from board using a MultiPV root-selection layer (normal, tricky, or brilliant).

    Raises ValueError if no legal moves exist and RuntimeError if engine returns no PV (ISS-07).
    """
    if board.is_game_over() or board.legal_moves.count() == 0:
        raise ValueError(f"No legal moves available for position: {board.fen()}")

    effective_multipv = 1 if style == "normal" else max(2, min(multipv, board.legal_moves.count()))
    raw_results = analyzer.analyze(board, depth_limit=depth, multipv=effective_multipv)
    if not raw_results:
        raise RuntimeError(f"Engine returned empty PV for position: {board.fen()}")

    best_res = raw_results[0]
    best_cp = best_res.clamped_cp()

    if style == "normal":
        san = board.san(best_res.move)
        cand = MoveCandidate(
            move_uci=best_res.move.uci(),
            move_san=san,
            score_cp=best_res.score_cp,
            score_mate=best_res.score_mate,
            clamped_cp=best_cp,
            eval_concession_cp=0,
            composite_score=float(best_cp),
            tag="",
        )
        return MoveSelectionResult(
            style="normal",
            fen=board.fen(),
            selected_move_uci=cand.move_uci,
            selected_move_san=cand.move_san,
            selected_tag="",
            selected_score_cp=cand.score_cp,
            selected_score_mate=cand.score_mate,
            candidates=[cand],
        )

    max_concession = (
        tricky_max_concession_cp
        if tricky_max_concession_cp is not None
        else _rating_scaled_tricky_budget(target_elo, default_budget=100)
    )
    if style == "brilliant":
        concession_limit = brilliant_max_concession_cp
    elif style == "solid":
        concession_limit = solid_max_concession_cp
    elif style == "endgame":
        concession_limit = endgame_max_concession_cp
    else:
        concession_limit = max_concession

    # Step 2: Filter candidates by eval concession & blunder floor (keep forced winning mates)
    filtered: List[AnalysisResult] = []
    for res in raw_results:
        cand_cp = res.clamped_cp()
        is_winning_mate = res.score_mate is not None and res.score_mate > 0
        concession = max(0, best_cp - cand_cp)
        if is_winning_mate:
            filtered.append(res)
            continue
        if cand_cp <= min_eval_cp:
            continue
        if concession <= concession_limit:
            filtered.append(res)

    # Always keep at least the engine's top move so we never crash in already-lost positions
    if not filtered:
        filtered = [best_res]

    # Step 3 & 4: Score tactical motifs, sacrifices, and opponent reply fragility (MultiPV=2 at reply_depth)
    scored_candidates: List[MoveCandidate] = []
    for res in filtered:
        cand_cp = res.clamped_cp()
        concession = max(0, best_cp - cand_cp)
        san = board.san(res.move)
        motifs, tactical_bonus, is_sac = _detect_motifs_and_sacrifice(
            board, res.move, res.pv, res.score_mate
        )

        # Reply-fragility probe: how much does the opponent lose if they miss their best defense?
        after = board.copy()
        after.push(res.move)
        reply_gap_cp = 0
        if after.is_checkmate():
            reply_gap_cp = 600
        elif after.is_game_over():
            # Stalemate / draw when ahead is penalized
            if best_cp > 50:
                tactical_bonus -= 200.0
        elif after.legal_moves.count() >= 2:
            replies = analyzer.analyze(after, depth_limit=reply_depth, multipv=2)
            if len(replies) >= 2:
                r0 = replies[0].clamped_cp()
                r1 = replies[1].clamped_cp()
                reply_gap_cp = max(0, min(600, r0 - r1))

        tag: Literal["", "!?", "!!", "solid", "endgame"] = ""
        if style == "tricky":
            # Reward large narrow-defense reply gap + tactical motifs, penalize eval concession
            composite = 0.55 * reply_gap_cp + tactical_bonus - 1.2 * concession
            if reply_gap_cp >= 80 or (tactical_bonus >= 30.0 and concession <= max_concession):
                tag = "!?"
        elif style == "brilliant":
            # Brilliant (!!): strictly sound sacrifice (concession <= 20 cp) in non-trivial position
            is_winning_mate = res.score_mate is not None and res.score_mate > 0
            qualifies_brilliant = (
                is_sac
                and concession <= brilliant_max_concession_cp
                and (best_cp < brilliant_max_base_eval_cp or is_winning_mate)
            )
            if qualifies_brilliant:
                tag = "!!"
                composite = 500.0 + 0.45 * reply_gap_cp + tactical_bonus - 2.0 * concession
            else:
                composite = -2.0 * concession + 0.05 * reply_gap_cp
        elif style == "solid":
            # Rock-Solid Defensive Fortress: minimize volatility/reply swings, avoid sacrifices,
            # reward castling/king safety and clean piece simplification.
            solid_bonus = 0.0
            if "king_safety_castle" in motifs:
                solid_bonus += 55.0
            if "queen_trade" in motifs:
                solid_bonus += 45.0
            elif "piece_trade" in motifs:
                solid_bonus += 25.0
            if is_sac:
                solid_bonus -= 80.0
            # Penalize sharp tactical variance (high reply_gap) and eval concession
            composite = solid_bonus - 0.30 * reply_gap_cp - 2.5 * concession
            if not is_sac and concession <= solid_max_concession_cp and reply_gap_cp <= 120:
                tag = "solid"
        else:
            # Endgame Sorcery: steer toward technical endgames (Queen trades, piece liquidation,
            # passed pawn creation/advances, active king) while keeping practical squeeze pressure.
            eg_bonus = 0.0
            if "queen_trade" in motifs:
                eg_bonus += 80.0
            elif "piece_trade" in motifs:
                eg_bonus += 35.0
            if "passed_pawn_push" in motifs:
                eg_bonus += 55.0
            if "active_king" in motifs:
                eg_bonus += 40.0
            if is_sac:
                eg_bonus -= 30.0
            # Reward subtle practical squeeze (capped at 150 cp so we don't chase wild traps)
            squeeze = min(150, reply_gap_cp) * 0.20
            composite = eg_bonus + squeeze - 1.8 * concession
            if eg_bonus >= 35.0 and concession <= endgame_max_concession_cp:
                tag = "endgame"

        scored_candidates.append(
            MoveCandidate(
                move_uci=res.move.uci(),
                move_san=san,
                score_cp=res.score_cp,
                score_mate=res.score_mate,
                clamped_cp=cand_cp,
                eval_concession_cp=concession,
                reply_gap_cp=reply_gap_cp,
                is_sacrifice=is_sac,
                motifs=motifs,
                tactical_bonus=round(tactical_bonus, 2),
                composite_score=round(composite, 2),
                tag=tag,
            )
        )

    scored_candidates.sort(key=lambda c: (-c.composite_score, c.eval_concession_cp))
    winner = scored_candidates[0]

    return MoveSelectionResult(
        style=style,
        fen=board.fen(),
        selected_move_uci=winner.move_uci,
        selected_move_san=winner.move_san,
        selected_tag=winner.tag,
        selected_score_cp=winner.score_cp,
        selected_score_mate=winner.score_mate,
        eval_concession_cp=winner.eval_concession_cp,
        reply_gap_cp=winner.reply_gap_cp,
        is_sacrifice=winner.is_sacrifice,
        motifs=winner.motifs,
        candidates=scored_candidates,
    )


def select_move_for_fen(
    engine_path: Path,
    fen: str,
    style: SelectionStyle = "tricky",
    depth: int = 10,
    reply_depth: int = 6,
    multipv: int = 4,
    target_elo: Optional[int] = None,
    uci_options: Optional[Dict[str, Any]] = None,
    priority: Priority = Priority.BELOW_NORMAL,
) -> MoveSelectionResult:
    """Convenience one-shot wrapper spawning EngineManager, selecting a styled move, and closing cleanly."""
    board = chess.Board(fen)
    opts: Dict[str, Any] = {"Threads": 1, "Hash": 32}
    if uci_options:
        opts.update(uci_options)

    with EngineManager() as mgr:
        mgr.load(Path(engine_path), opts, priority=priority)
        return select_styled_move(
            analyzer=mgr,
            board=board,
            style=style,
            depth=depth,
            reply_depth=reply_depth,
            multipv=multipv,
            target_elo=target_elo,
        )
