"""Headless UCI engine lifecycle, in-place reconfiguration, and root_moves scoring."""

from dataclasses import dataclass
import math
from pathlib import Path
import time
from typing import Any, Dict, List, Optional

import chess
import chess.engine
import psutil

from deepscout_mimic.config import Priority

# Options managed automatically by python-chess SimpleEngine per search call.
_MANAGED_UCI_OPTIONS = frozenset({"MultiPV", "Ponder", "UCI_AnalyseMode", "UCI_Chess960"})

PRIORITY_MAP = {
    Priority.LOW: "idle",
    Priority.BELOW_NORMAL: "below_normal",
    Priority.NORMAL: "normal",
}


@dataclass
class AnalysisResult:
    """Result from UCI engine analysis (scores relative to side to move)."""

    move: chess.Move
    pv: List[chess.Move]
    score_cp: Optional[int]
    score_mate: Optional[int]
    depth: int = 0

    @property
    def is_mate(self) -> bool:
        return self.score_mate is not None

    def clamped_cp(self, mate_cp: int = 10000, missing_penalty: int = -10000) -> int:
        """
        Return a guaranteed-finite integer centipawn evaluation (ISS-03).

        Mate in +N maps near +mate_cp (preferring shorter mates: mate_cp - abs(N));
        mate in -N maps near -mate_cp; missing scores return missing_penalty.
        """
        if self.score_mate is not None:
            if self.score_mate > 0:
                val = max(1, mate_cp - min(abs(self.score_mate), 999))
            elif self.score_mate < 0:
                val = -max(1, mate_cp - min(abs(self.score_mate), 999))
            else:
                # Mate in 0 means side to move is already checkmated.
                val = -mate_cp
            return int(val)
        if self.score_cp is not None and math.isfinite(self.score_cp):
            return int(max(-mate_cp, min(mate_cp, self.score_cp)))
        return int(missing_penalty)

    def score_display(self) -> str:
        if self.score_mate is not None:
            return f"M{self.score_mate}"
        if self.score_cp is not None:
            return f"{self.score_cp / 100:+.2f}"
        return "?"

    def pv_san(self, board: chess.Board, max_moves: int = 5) -> str:
        pv_board = board.copy()
        san_moves: List[str] = []
        for move in self.pv[:max_moves]:
            if move in pv_board.legal_moves:
                san_moves.append(pv_board.san(move))
                pv_board.push(move)
            else:
                break
        return " ".join(san_moves)


class EngineManager:
    """Manages headless UCI engine lifecycle, live reconfigure(), and root_moves scoring."""

    def __init__(self, ping_retries: int = 3, ping_retry_delay: float = 0.25) -> None:
        self.engine: Optional[chess.engine.SimpleEngine] = None
        self.engine_path: Optional[Path] = None
        self.engine_name: str = "Unknown Engine"
        self.uci_options: Dict[str, Any] = {}
        self.ping_retries = max(1, ping_retries)
        self.ping_retry_delay = max(0.0, ping_retry_delay)

    @property
    def pid(self) -> Optional[int]:
        if self.engine and hasattr(self.engine, "transport") and hasattr(self.engine.transport, "get_pid"):
            return self.engine.transport.get_pid()
        return None

    def load(
        self,
        path: Path,
        uci_options: Optional[Dict[str, Any]] = None,
        priority: Priority = Priority.BELOW_NORMAL,
    ) -> bool:
        """
        Spawn UCI engine binary, verify real uciok + isready/readyok handshake, and configure options.

        Raises RuntimeError loudly if the binary is missing, non-UCI, or fails readiness ping (ISS-04, ISS-07).
        """
        self.close()
        resolved_path = Path(path)
        if not resolved_path.is_file():
            raise RuntimeError(f"Engine binary not found: {resolved_path}")

        try:
            self.engine = chess.engine.SimpleEngine.popen_uci(str(resolved_path))
            self.engine_path = resolved_path
            self.engine_name = self.engine.id.get("name", resolved_path.stem)

            if self.pid is not None:
                self._set_priority(self.pid, priority)

            self.uci_options = {}
            if uci_options:
                self._apply_options(uci_options)

            if not self._robust_ping():
                raise RuntimeError(f"Engine failed readiness ping after uciok: {resolved_path}")

            return True
        except Exception as exc:
            self.close()
            self.engine_path = None
            if isinstance(exc, RuntimeError):
                raise
            raise RuntimeError(f"Failed to load engine {resolved_path}: {exc}") from exc

    def _set_priority(self, pid: int, priority: Priority) -> None:
        try:
            proc = psutil.Process(pid)
            priority_name = PRIORITY_MAP.get(priority, "below_normal")
            if hasattr(psutil, "IDLE_PRIORITY_CLASS"):
                priority_classes = {
                    "idle": psutil.IDLE_PRIORITY_CLASS,
                    "below_normal": psutil.BELOW_NORMAL_PRIORITY_CLASS,
                    "normal": psutil.NORMAL_PRIORITY_CLASS,
                }
                proc.nice(priority_classes.get(priority_name, psutil.BELOW_NORMAL_PRIORITY_CLASS))
            else:
                nice_values = {"idle": 19, "below_normal": 10, "normal": 0}
                proc.nice(nice_values.get(priority_name, 10))
        except (psutil.Error, OSError):
            pass

    def _apply_options(self, options: Dict[str, Any]) -> None:
        if not self.engine:
            raise RuntimeError("Engine not loaded")

        to_configure: Dict[str, Any] = {}
        available = self.engine.options
        for name, value in options.items():
            if name in _MANAGED_UCI_OPTIONS:
                continue
            if name in available:
                to_configure[name] = value
                self.uci_options[name] = value

        if to_configure:
            self.engine.configure(to_configure)

    def reconfigure(self, options: Dict[str, Any], clear_hash: bool = True) -> None:
        """
        Update UCI options in-place on the live engine process without respawning its PID (ISS-05).

        Optionally clears the transposition table and confirms readiness via ping().
        """
        if not self.engine:
            raise RuntimeError("Engine not loaded")

        if options:
            self._apply_options(options)

        if clear_hash and "Clear Hash" in self.engine.options:
            self.engine.configure({"Clear Hash": None})

        if not self._robust_ping():
            raise RuntimeError("Engine failed readiness ping after reconfigure()")

    def _robust_ping(self) -> bool:
        """
        Ping the engine via python-chess's native ping() retry loop (ISS-04).

        Never calls non-existent SimpleEngine.is_ready() or raw protocol.send_line().
        """
        if not self.engine:
            return False

        for attempt in range(self.ping_retries):
            try:
                self.engine.ping()
                return True
            except chess.engine.EngineTerminatedError:
                return False
            except chess.engine.EngineError:
                if attempt + 1 < self.ping_retries and self.ping_retry_delay > 0:
                    time.sleep(self.ping_retry_delay)
        return False

    def close(self) -> None:
        if self.engine is not None:
            try:
                self.engine.quit()
            except (chess.engine.EngineError, chess.engine.EngineTerminatedError, OSError):
                pass
            finally:
                self.engine = None

    def is_loaded(self) -> bool:
        return self.engine is not None

    def analyze(
        self,
        board: chess.Board,
        depth_limit: int = 0,
        time_limit: float = 0.0,
        multipv: int = 1,
        root_moves: Optional[List[chess.Move]] = None,
    ) -> List[AnalysisResult]:
        """
        Analyze a position and return candidate moves (best first).

        Supports root_moves (UCI searchmoves) to evaluate specific human moves (ISS-05).
        """
        if not self.engine:
            raise RuntimeError("Engine not loaded")

        if root_moves is not None:
            if len(root_moves) == 0:
                return []
            legal = set(board.legal_moves)
            invalid = [m.uci() for m in root_moves if m not in legal]
            if invalid:
                raise ValueError(f"Illegal root_moves for position {board.fen()}: {invalid}")

        limit_kwargs: Dict[str, Any] = {}
        if depth_limit > 0:
            limit_kwargs["depth"] = depth_limit
        if time_limit > 0:
            limit_kwargs["time"] = time_limit
        if not limit_kwargs:
            limit_kwargs["depth"] = 16

        limit = chess.engine.Limit(**limit_kwargs)
        effective_multipv = max(1, multipv)
        if root_moves is not None:
            effective_multipv = min(effective_multipv, len(root_moves))

        try:
            infos = self.engine.analyse(
                board,
                limit,
                multipv=effective_multipv,
                root_moves=root_moves,
            )
        except chess.engine.EngineTerminatedError as exc:
            self.engine = None
            raise RuntimeError("Engine terminated unexpectedly during analyze()") from exc

        if not isinstance(infos, list):
            infos = [infos]

        results: List[AnalysisResult] = []
        for info in infos:
            pv = info.get("pv", [])
            if not pv:
                continue

            score = info.get("score")
            score_cp: Optional[int] = None
            score_mate: Optional[int] = None
            if score is not None:
                pov_score = score.relative
                if pov_score.is_mate():
                    score_mate = pov_score.mate()
                else:
                    score_cp = pov_score.score()

            results.append(
                AnalysisResult(
                    move=pv[0],
                    pv=list(pv),
                    score_cp=score_cp,
                    score_mate=score_mate,
                    depth=int(info.get("depth", 0)),
                )
            )

        return results

    def get_best_move(
        self,
        board: chess.Board,
        depth_limit: int = 0,
        time_limit: float = 0.0,
    ) -> Optional[chess.Move]:
        if not self.engine:
            raise RuntimeError("Engine not loaded")

        limit_kwargs: Dict[str, Any] = {}
        if depth_limit > 0:
            limit_kwargs["depth"] = depth_limit
        if time_limit > 0:
            limit_kwargs["time"] = time_limit
        if not limit_kwargs:
            limit_kwargs["depth"] = 16

        try:
            result = self.engine.play(board, chess.engine.Limit(**limit_kwargs))
            return result.move
        except chess.engine.EngineTerminatedError as exc:
            self.engine = None
            raise RuntimeError("Engine terminated unexpectedly during get_best_move()") from exc

    def get_config_summary(self) -> str:
        parts = [self.engine_name]
        if "Hash" in self.uci_options:
            parts.append(f"Hash={self.uci_options['Hash']}MB")
        if "Threads" in self.uci_options:
            parts.append(f"Threads={self.uci_options['Threads']}")
        return " | ".join(parts)

    def __enter__(self) -> "EngineManager":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self.close()
        return False
