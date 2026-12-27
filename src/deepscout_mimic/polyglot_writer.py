"""Polyglot (.bin) opening book writer supporting frequency, uniform, and rank weights."""

from pathlib import Path
import struct
from typing import Dict, List, Optional, Tuple

import chess
import chess.polyglot

ENTRY_STRUCT = struct.Struct(">QHHI")

CANDIDATE_WEIGHTS: Dict[int, int] = {
    0: 100,
    1: 50,
    2: 25,
}

_PROMOTION_MAP: Dict[int, int] = {
    chess.KNIGHT: 1,
    chess.BISHOP: 2,
    chess.ROOK: 3,
    chess.QUEEN: 4,
}


class PolyglotWriter:
    """Accumulates Zobrist-keyed book moves and writes sorted Polyglot .bin files."""

    def __init__(self) -> None:
        self.entries: List[Tuple[int, int, int]] = []

    def add_entry(
        self,
        board: chess.Board,
        move: chess.Move,
        candidate_rank: int = 0,
        weight: Optional[int] = None,
    ) -> None:
        """
        Record a position/move pair into the book.

        Args:
            board: Position BEFORE the move is made.
            move: Legal move to record.
            candidate_rank: Fallback rank (0=100, 1=50, 2=25) when weight is None.
            weight: Explicit Polyglot weight (1..65535) for frequency or uniform books.
        """
        resolved_weight = CANDIDATE_WEIGHTS.get(candidate_rank, 25) if weight is None else int(weight)
        if resolved_weight <= 0:
            return
        resolved_weight = min(65535, resolved_weight)

        pos_hash = chess.polyglot.zobrist_hash(board)
        encoded_move = self.encode_move(board, move)
        self.entries.append((pos_hash, encoded_move, resolved_weight))

    @staticmethod
    def encode_move(board: chess.Board, move: chess.Move) -> int:
        """
        Encode a chess.Move into 16-bit Polyglot format.

        Per Polyglot specification, standard castling moves (e1g1, e1c1, e8g8, e8c8)
        are encoded as king-captures-rook (e1h1, e1a1, e8h8, e8a8).
        """
        from_sq = move.from_square
        to_sq = move.to_square

        if board.is_castling(move) and not board.chess960:
            if board.turn == chess.WHITE:
                to_sq = chess.H1 if board.is_kingside_castling(move) else chess.A1
            else:
                to_sq = chess.H8 if board.is_kingside_castling(move) else chess.A8

        to_file = chess.square_file(to_sq)
        to_rank = chess.square_rank(to_sq)
        from_file = chess.square_file(from_sq)
        from_rank = chess.square_rank(from_sq)
        promotion = _PROMOTION_MAP.get(move.promotion, 0) if move.promotion else 0

        return (
            to_file
            | (to_rank << 3)
            | (from_file << 6)
            | (from_rank << 9)
            | (promotion << 12)
        )

    def write(self, path: Path) -> int:
        """
        Write deduplicated, Zobrist-sorted entries to a Polyglot .bin file.

        Entries sharing a Zobrist key are ordered by descending weight so Polyglot
        readers encounter the highest-weight move first.
        """
        path = Path(path)
        if not self.entries:
            return 0

        merged = self._merge_duplicates()
        merged.sort(key=lambda item: (item[0], -item[2], item[1]))

        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            for pos_hash, encoded_move, weight in merged:
                f.write(ENTRY_STRUCT.pack(pos_hash, encoded_move, weight, 0))

        return len(merged)

    def _merge_duplicates(self) -> List[Tuple[int, int, int]]:
        merged_dict: Dict[Tuple[int, int], int] = {}
        for pos_hash, encoded_move, weight in self.entries:
            key = (pos_hash, encoded_move)
            merged_dict[key] = min(65535, merged_dict.get(key, 0) + weight)
        return [(h, m, w) for (h, m), w in merged_dict.items() if w > 0]

    def clear(self) -> None:
        self.entries.clear()

    def entry_count(self) -> int:
        return len(self.entries)

    @staticmethod
    def merge_files(input_paths: List[Path], output_path: Path) -> int:
        """Merge multiple Polyglot .bin shards into one sorted book."""
        all_entries: Dict[Tuple[int, int], int] = {}
        for raw_path in input_paths:
            input_path = Path(raw_path)
            if not input_path.exists():
                continue
            with open(input_path, "rb") as f:
                while True:
                    data = f.read(ENTRY_STRUCT.size)
                    if len(data) < ENTRY_STRUCT.size:
                        break
                    pos_hash, encoded_move, weight, _ = ENTRY_STRUCT.unpack(data)
                    if weight <= 0:
                        continue
                    key = (pos_hash, encoded_move)
                    all_entries[key] = min(65535, all_entries.get(key, 0) + weight)

        if not all_entries:
            return 0

        sorted_entries = sorted(
            ((h, m, w) for (h, m), w in all_entries.items()),
            key=lambda item: (item[0], -item[2], item[1]),
        )

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "wb") as f:
            for pos_hash, encoded_move, weight in sorted_entries:
                f.write(ENTRY_STRUCT.pack(pos_hash, encoded_move, weight, 0))

        return len(sorted_entries)
