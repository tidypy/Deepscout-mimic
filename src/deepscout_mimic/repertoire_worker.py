"""Headless interval/tabiya repertoire worker (refactored from worker.py with zero Qt, ISS-06)."""

from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

import chess
import chess.pgn

from deepscout_mimic.config import AnalysisConfig, Perspective, Priority
from deepscout_mimic.engine_manager import AnalysisResult, EngineManager
from deepscout_mimic.pgn_writer import PGNWriter
from deepscout_mimic.ply_utils import generate_analysis_plies, ply_to_move
from deepscout_mimic.polyglot_writer import PolyglotWriter

EventCallback = Callable[[Dict[str, Any]], None]


def iterate_games_with_index(path: Path) -> Iterator[Tuple[int, chess.pgn.Game]]:
    """Stream (0-based index, chess.pgn.Game) pairs from a UTF-8 PGN file."""
    with open(Path(path), "r", encoding="utf-8", errors="replace") as f:
        index = 0
        while True:
            game = chess.pgn.read_game(f)
            if game is None:
                break
            yield index, game
            index += 1


def count_games(path: Path) -> int:
    """Count total parseable games in a PGN file."""
    return sum(1 for _ in iterate_games_with_index(path))


def distribute_games(total_games: int, num_workers: int) -> List[List[int]]:
    """Round-robin distribute 0-based game indices across num_workers."""
    workers = max(1, num_workers)
    buckets: List[List[int]] = [[] for _ in range(workers)]
    for idx in range(max(0, total_games)):
        buckets[idx % workers].append(idx)
    return buckets


@dataclass
class WorkerResult:
    """Summary returned when a RepertoireWorker finishes."""

    worker_id: int
    success: bool
    message: str
    games_processed: int
    positions_analyzed: int
    book_entries_written: int = 0


class RepertoireWorker:
    """
    Pure-Python headless worker for interval/tabiya repertoire building (ISS-06).

    Emits structured dict events to an optional Python callback and/or JSON lines on stdout.
    """

    def __init__(
        self,
        config: AnalysisConfig,
        worker_id: int = 0,
        game_indices: Optional[List[int]] = None,
        uci_options: Optional[Dict[str, Any]] = None,
        priority: Priority = Priority.BELOW_NORMAL,
        temp_pgn_path: Optional[Path] = None,
        temp_bin_path: Optional[Path] = None,
        on_event: Optional[EventCallback] = None,
        emit_json_stdout: bool = False,
    ) -> None:
        self.config = config
        self.worker_id = worker_id
        self.game_indices: Optional[Set[int]] = set(game_indices) if game_indices is not None else None
        self.uci_options = dict(uci_options) if uci_options is not None else dict(config.uci_options)
        self.priority = priority
        self.temp_pgn_path = Path(temp_pgn_path) if temp_pgn_path else config.output_pgn
        self.temp_bin_path = Path(temp_bin_path) if temp_bin_path else config.output_bin
        self.on_event = on_event
        self.emit_json_stdout = emit_json_stdout
        self._stop_requested = False
        self.engine: Optional[EngineManager] = None

    def request_stop(self) -> None:
        self._stop_requested = True
        self._emit("log", message="Stop requested - finishing current game...")

    def _emit(self, event_type: str, **payload: Any) -> None:
        event: Dict[str, Any] = {"type": event_type, "worker_id": self.worker_id, **payload}
        if self.on_event is not None:
            self.on_event(event)
        if self.emit_json_stdout:
            sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    def run(self) -> WorkerResult:
        """Execute the repertoire analysis workflow synchronously and return WorkerResult."""
        try:
            return self._run_analysis()
        except Exception as exc:
            msg = f"Error: {exc}"
            self._emit(
                "worker_finished",
                success=False,
                message=msg,
                games=0,
                positions=0,
                book_entries=0,
            )
            return WorkerResult(self.worker_id, False, msg, 0, 0, 0)

    def _run_analysis(self) -> WorkerResult:
        self._emit("log", message=f"Loading engine: {self.config.engine_path.name}")
        self.engine = EngineManager()
        try:
            self.engine.load(self.config.engine_path, self.uci_options, self.priority)
        except Exception as exc:
            msg = f"Failed to load engine: {exc}"
            self._emit(
                "worker_finished",
                success=False,
                message=msg,
                games=0,
                positions=0,
                book_entries=0,
            )
            return WorkerResult(self.worker_id, False, msg, 0, 0, 0)

        try:
            hash_mb = self.uci_options.get("Hash", "?")
            threads = self.uci_options.get("Threads", "?")
            self._emit(
                "log",
                message=f"Engine ready: {self.engine.engine_name} (Hash={hash_mb}MB, Threads={threads})",
            )

            pgn_writer = (
                PGNWriter(self.temp_pgn_path, self.config.split_size_mb)
                if self.config.pgn_enabled and self.temp_pgn_path
                else None
            )
            polyglot_writer = (
                PolyglotWriter() if self.config.bin_enabled and self.temp_bin_path else None
            )

            if self.game_indices is not None and len(self.game_indices) == 0:
                msg = "No games assigned"
                self._emit(
                    "worker_finished",
                    success=True,
                    message=msg,
                    games=0,
                    positions=0,
                    book_entries=0,
                )
                return WorkerResult(self.worker_id, True, msg, 0, 0, 0)

            total_assigned = (
                len(self.game_indices)
                if self.game_indices is not None
                else count_games(self.config.input_pgn)
            )
            analysis_plies = generate_analysis_plies(self.config)

            games_processed = 0
            total_positions = 0

            for game_index, game in iterate_games_with_index(self.config.input_pgn):
                if self._stop_requested:
                    self._emit("log", message="Stopping...")
                    break
                if self.game_indices is not None and game_index not in self.game_indices:
                    continue

                games_processed += 1
                self._emit("progress", current_game=games_processed, total_games=total_assigned)

                white = game.headers.get("White", "?")
                black = game.headers.get("Black", "?")
                self._emit("log", message=f"Game {games_processed}/{total_assigned}: {white} vs {black}")

                analyzed_game, positions = self._analyze_game(game, analysis_plies, polyglot_writer)
                total_positions += positions

                if pgn_writer is not None and analyzed_game is not None:
                    out_path = pgn_writer.write_game(analyzed_game)
                    self._emit("game_completed", filename=str(out_path))

            book_entries = 0
            if polyglot_writer is not None and self.temp_bin_path is not None:
                book_entries = polyglot_writer.write(self.temp_bin_path)
                self._emit("log", message=f"Wrote {book_entries} book entries")

            prefix = "Stopped" if self._stop_requested else "Complete"
            msg = f"{prefix}: {games_processed} games, {total_positions} positions"
            self._emit(
                "worker_finished",
                success=True,
                message=msg,
                games=games_processed,
                positions=total_positions,
                book_entries=book_entries,
            )
            return WorkerResult(
                worker_id=self.worker_id,
                success=True,
                message=msg,
                games_processed=games_processed,
                positions_analyzed=total_positions,
                book_entries_written=book_entries,
            )
        finally:
            self.engine.close()

    def _analyze_game(
        self,
        game: chess.pgn.Game,
        analysis_plies: List[int],
        polyglot_writer: Optional[PolyglotWriter],
    ) -> Tuple[chess.pgn.Game, int]:
        output_game = chess.pgn.Game()
        for key, value in game.headers.items():
            output_game.headers[key] = value
        output_game.headers["Event"] = "Interval Analysis"
        output_game.headers["Site"] = "Localhost"
        output_game.headers["Result"] = "*"
        if self.engine is not None:
            output_game.headers["Annotator"] = self.engine.engine_name

        # game.board() natively honors [SetUp "1"] and [FEN "..."] headers (DSD-43).
        board = game.board()
        node: chess.pgn.GameNode = game
        output_node: chess.pgn.GameNode = output_game
        current_ply = 0
        positions_analyzed = 0

        while node.variations:
            move = node.variation(0).move
            current_ply += 1

            if current_ply in analysis_plies:
                is_white_turn = board.turn == chess.WHITE
                should_analyze = (
                    (self.config.perspective == Perspective.WHITE and is_white_turn)
                    or (self.config.perspective == Perspective.BLACK and not is_white_turn)
                )
                if should_analyze:
                    results = self._analyze_position(board, current_ply)
                    positions_analyzed += 1
                    if results:
                        if polyglot_writer is not None:
                            for rank, res in enumerate(results):
                                polyglot_writer.add_entry(board, res.move, candidate_rank=rank)
                        for idx, res in enumerate(results):
                            if idx == 0:
                                self._add_pv_to_node(output_node, board.copy(), res.pv)
                            else:
                                self._add_variation(output_node, board.copy(), res.pv)

            board.push(move)
            node = node.variation(0)
            output_node = output_node.add_variation(move)

        return output_game, positions_analyzed

    def _analyze_position(self, board: chess.Board, ply: int) -> List[AnalysisResult]:
        if not self.engine:
            return []

        results = self.engine.analyze(
            board,
            depth_limit=self.config.depth_limit,
            time_limit=self.config.time_limit,
            multipv=self.config.candidates,
        )
        if not results:
            return []

        move_num, side = ply_to_move(ply)
        pos_str = f"{move_num}." if side == "White" else f"{move_num}..."

        best_score = results[0].score_cp
        accepted: List[AnalysisResult] = []

        for idx, res in enumerate(results):
            if res.is_mate:
                accepted.append(res)
                self._emit_position(pos_str, idx + 1, board.san(res.move), res, board)
                continue
            if best_score is None or res.score_cp is None:
                continue
            if abs(best_score - res.score_cp) <= self.config.tolerance:
                accepted.append(res)
                self._emit_position(pos_str, idx + 1, board.san(res.move), res, board)

        return accepted

    def _emit_position(
        self,
        pos_str: str,
        candidate: int,
        move_san: str,
        res: AnalysisResult,
        board: chess.Board,
    ) -> None:
        prefix = "->" if candidate == 1 else f"  {candidate})"
        pv_str = res.pv_san(board, 5)
        line = f"  {pos_str} {prefix} {move_san} [{res.score_display()}] d{res.depth} | {pv_str}"
        self._emit("position_analyzed", line=line, move=move_san, depth=res.depth)

    def _add_pv_to_node(
        self,
        node: chess.pgn.GameNode,
        board: chess.Board,
        pv: List[chess.Move],
    ) -> None:
        current = node
        moves_added = 0
        for move in pv:
            if moves_added >= self.config.extension or move not in board.legal_moves:
                break
            current = current.add_variation(move)
            board.push(move)
            moves_added += 1

    def _add_variation(
        self,
        node: chess.pgn.GameNode,
        board: chess.Board,
        pv: List[chess.Move],
    ) -> None:
        if not pv or pv[0] not in board.legal_moves:
            return
        var_node = node.add_variation(pv[0])
        board.push(pv[0])
        moves_added = 1
        for move in pv[1:]:
            if moves_added >= self.config.extension or move not in board.legal_moves:
                break
            var_node = var_node.add_variation(move)
            board.push(move)
            moves_added += 1
