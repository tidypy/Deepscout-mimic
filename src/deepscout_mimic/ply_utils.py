"""Ply conversion utilities for perspective-aware analysis."""

from typing import List, Tuple

from deepscout_mimic.config import AnalysisConfig, Perspective


def move_to_ply(move_number: int, perspective: Perspective) -> int:
    """Convert 1-based full-move number to 1-based ply for the given perspective."""
    if move_number < 1:
        raise ValueError(f"move_number must be >= 1, got {move_number}")
    base_ply = (move_number - 1) * 2 + 1
    if perspective == Perspective.BLACK:
        base_ply += 1
    return base_ply


def ply_to_move(ply: int) -> Tuple[int, str]:
    """Convert 1-based ply to (move_number, 'White' | 'Black')."""
    if ply < 1:
        raise ValueError(f"ply must be >= 1, got {ply}")
    move_number = (ply + 1) // 2
    side = "White" if ply % 2 == 1 else "Black"
    return move_number, side


def generate_analysis_plies(config: AnalysisConfig) -> List[int]:
    """
    Generate sorted 1-based plies to analyze for the configured perspective.

    Phase A (Opening): Every move from move 1 through skip_first.
    Phase B (Intervals): Jump by increment moves until max_move.
    """
    plies: List[int] = []
    start_ply = 1 if config.perspective == Perspective.WHITE else 2
    max_ply = move_to_ply(config.max_move, config.perspective)

    if config.skip_first > 0:
        skip_ply = move_to_ply(config.skip_first, config.perspective)
        current = start_ply
        while current <= skip_ply and current <= max_ply:
            plies.append(current)
            current += 2

    if config.skip_first > 0:
        interval_start_move = config.skip_first + config.increment
    else:
        interval_start_move = config.increment

    interval_start_ply = move_to_ply(interval_start_move, config.perspective)
    ply_step = config.increment * 2

    current = interval_start_ply
    while current <= max_ply:
        if current not in plies:
            plies.append(current)
        current += ply_step

    return sorted(plies)


def should_analyze_position(ply: int, analysis_plies: List[int]) -> bool:
    """Return True if a position at 1-based ply is scheduled for analysis."""
    return ply in analysis_plies


def format_ply_for_display(ply: int) -> str:
    """Format 1-based ply as standard chess move prefix ('1.' or '1...')."""
    move_num, side = ply_to_move(ply)
    return f"{move_num}." if side == "White" else f"{move_num}..."
