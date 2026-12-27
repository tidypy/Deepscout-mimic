"""ISO PGN writer with RAV (variation) and file-splitting support."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import chess.pgn


@dataclass
class AnalyzedGame:
    """Container for a PGN game with analyzed RAV variations."""

    root_game: chess.pgn.Game = field(default_factory=chess.pgn.Game)

    def set_headers(
        self,
        event: str = "Interval Analysis",
        site: str = "Localhost",
        date: str = "????.??.??",
        round_: str = "-",
        white: str = "Engine",
        black: str = "Repertoire",
        result: str = "*",
    ) -> None:
        self.root_game.headers["Event"] = event
        self.root_game.headers["Site"] = site
        self.root_game.headers["Date"] = date
        self.root_game.headers["Round"] = round_
        self.root_game.headers["White"] = white
        self.root_game.headers["Black"] = black
        self.root_game.headers["Result"] = result


class PGNWriter:
    """Writes UTF-8 PGN files with standard headers, RAV variations, and size splits."""

    def __init__(self, base_path: Path, split_size_mb: int = 10) -> None:
        self.base_path = Path(base_path)
        self.split_size_bytes = max(1, split_size_mb) * 1024 * 1024
        self.current_file_index = 0
        self.current_size = 0
        self.games_written = 0
        self._current_path: Optional[Path] = None

    def _get_current_path(self) -> Path:
        if self.current_file_index == 0:
            return self.base_path
        stem = self.base_path.stem
        suffix = self.base_path.suffix
        return self.base_path.parent / f"{stem}_{self.current_file_index}{suffix}"

    def _check_split(self) -> None:
        current_path = self._get_current_path()
        if current_path.exists():
            self.current_size = current_path.stat().st_size
            if self.current_size >= self.split_size_bytes:
                self.current_file_index += 1
                self.current_size = 0

    def write_game(self, game: chess.pgn.Game) -> Path:
        self._check_split()
        current_path = self._get_current_path()
        current_path.parent.mkdir(parents=True, exist_ok=True)

        exporter = chess.pgn.StringExporter(headers=True, variations=True, comments=True)
        pgn_string = game.accept(exporter)

        result = game.headers.get("Result", "*")
        if not pgn_string.rstrip().endswith(result):
            pgn_string = pgn_string.rstrip() + " " + result

        with open(current_path, "a", encoding="utf-8") as f:
            f.write(pgn_string)
            f.write("\n\n")

        self.games_written += 1
        self._current_path = current_path
        return current_path

    def create_game(
        self,
        engine_name: str = "Stockfish",
        perspective: str = "White",
        config_summary: str = "",
    ) -> chess.pgn.Game:
        game = chess.pgn.Game()
        game.headers["Event"] = "Interval Analysis"
        game.headers["Site"] = "Localhost"
        game.headers["Date"] = "????.??.??"
        game.headers["Round"] = "-"
        game.headers["White"] = engine_name
        suffix = f" - {config_summary}" if config_summary else ""
        game.headers["Black"] = f"{perspective} Repertoire{suffix}"
        game.headers["Result"] = "*"
        return game

    def get_files_written(self) -> List[Path]:
        files: List[Path] = []
        for idx in range(self.current_file_index + 1):
            path = (
                self.base_path
                if idx == 0
                else self.base_path.parent / f"{self.base_path.stem}_{idx}{self.base_path.suffix}"
            )
            if path.exists():
                files.append(path)
        return files

    @property
    def last_written_path(self) -> Optional[Path]:
        return self._current_path

    @staticmethod
    def merge_files(input_paths: List[Path], output_path: Path) -> int:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        games_written = 0

        with open(output_path, "w", encoding="utf-8") as out_f:
            for raw_path in input_paths:
                input_path = Path(raw_path)
                if not input_path.exists():
                    continue
                with open(input_path, "r", encoding="utf-8", errors="replace") as in_f:
                    while True:
                        game = chess.pgn.read_game(in_f)
                        if game is None:
                            break
                        exporter = chess.pgn.StringExporter(
                            headers=True, variations=True, comments=True
                        )
                        out_f.write(game.accept(exporter))
                        out_f.write("\n\n")
                        games_written += 1

        return games_written
