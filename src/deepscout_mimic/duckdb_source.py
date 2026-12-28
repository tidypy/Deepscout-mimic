"""DuckDB read-only SQLite + PGN data source for EAS profiling, tabiyas, and middlegame FEN extraction (ISS-07)."""

from collections import defaultdict
import io
import math
from pathlib import Path
import random
import re
from typing import Any, Dict, List, Literal, Optional, Sequence, Set, Tuple

import chess
import chess.pgn
import chess.polyglot
import duckdb
from pydantic import BaseModel, Field

from deepscout_mimic.engine_manager import EngineManager

STANDARD_START_FEN = chess.STARTING_FEN

_PIECE_MATERIAL_VALUES: Dict[int, int] = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}

_WIN_RESULTS = frozenset({"1-0", "1:0"})
_LOSS_RESULTS = frozenset({"0-1", "0:1"})
_DRAW_RESULTS = frozenset({"1/2-1/2", "1/2", "0.5-0.5", "=", "0.5", "\u00bd-\u00bd", "\u00bd"})


def _quote_ident(name: str) -> str:
    """Safely quote a SQL identifier, escaping any embedded double quotes."""
    return '"' + str(name).replace('"', '""') + '"'

_RE_SETUP_TAG = re.compile(r'\[SetUp\s+"([^"]*)"\]', re.IGNORECASE)
_RE_FEN_TAG = re.compile(r'\[FEN\s+"([^"]*)"\]', re.IGNORECASE)


class GameRecord(BaseModel):
    """Normalized game record parsed from DeepScout SQLite/DuckDB or PGN."""

    game_id: str
    white: str
    black: str
    result: str
    player_color: Literal["white", "black"]
    player_score: Optional[float] = None  # 1.0, 0.5, 0.0, or None for unknown/'*'
    player_elo: Optional[int] = None
    opponent_elo: Optional[int] = None
    ply_count: int = 0
    eco: str = ""
    start_fen: str = STANDARD_START_FEN
    moves_uci: List[str] = Field(default_factory=list)


class EASStyleVector(BaseModel):
    """
    Zero-engine behavioral fingerprint combining Stefan-style pure EAS with
    three orthogonal style axes and sample-size/consistency confidence.
    """

    player_name: str
    games_analyzed: int
    games_with_valid_result: int
    wins: int
    draws: int
    losses: int
    total_sacs: int
    early_sacs: int
    short_wins: int
    bad_draws: int
    avg_win_length: Optional[float] = None
    trade_rate: float = 0.0
    equal_trade_rate: float = 0.0
    sac_rate_per_game: float = 0.0
    short_win_rate: float = 0.0
    # Pure Stefan-style outcome + material-sacrifice score (0..100, uncontaminated by trade_rate)
    eas_score: float = 50.0
    # Orthogonal zero-engine behavioral axes (0..100, 50 = neutral) + confidence (0..1)
    sac_appetite: float = 50.0
    positional_pressure: float = 50.0
    trade_appetite: float = 50.0
    sample_confidence: float = 0.0

    def _damped_axes(self) -> Tuple[float, float, float]:
        """Return confidence-damped [-1.0, +1.0] deltas for (sac, positional, trade)."""
        conf = max(0.10, min(1.0, self.sample_confidence)) if self.games_analyzed > 0 else 0.0
        d_sac = max(-1.0, min(1.0, conf * (self.sac_appetite - 50.0) / 50.0))
        d_pos = max(-1.0, min(1.0, conf * (self.positional_pressure - 50.0) / 50.0))
        d_trd = max(-1.0, min(1.0, conf * (self.trade_appetite - 50.0) / 50.0))
        return d_sac, d_pos, d_trd

    def suggested_mimic_weights(
        self,
        weight_min: int = 40,
        weight_max: int = 170,
        step: int = 5,
    ) -> Dict[str, int]:
        """
        Mode 1 helper: map the 3 confidence-damped behavioral axes into a Trial #1
        warm-start Weight_* prior (snapped to step so it matches Rustuna's grid).
        """
        d_sac, d_pos, d_trd = self._damped_axes()

        def _snap(val: float) -> int:
            snapped = int(round(val / max(1, step)) * max(1, step))
            return int(max(weight_min, min(weight_max, snapped)))

        return {
            "Weight_Pawns": _snap(100 - 20 * d_sac + 15 * d_trd + 5 * d_pos),
            "Weight_Mobility": _snap(100 + 30 * d_pos + 15 * d_sac - 10 * d_trd),
            "Weight_Space": _snap(100 + 35 * d_pos - 10 * d_trd),
            "Weight_Threats": _snap(100 + 30 * d_sac + 20 * d_pos - 10 * d_trd),
            "Weight_Passed": _snap(100 + 20 * d_pos + 10 * d_trd),
            "Weight_Initiative": _snap(100 + 30 * d_pos + 20 * d_sac - 15 * d_trd),
            "Weight_KingAttack": _snap(100 + 40 * d_sac + 20 * d_pos - 15 * d_trd),
            "Weight_KingDefense": _snap(100 - 25 * d_sac + 20 * d_trd),
            "Weight_Knights": _snap(100 + 15 * d_trd - 10 * d_pos),
            "Weight_Bishops": _snap(100 + 20 * d_pos + 10 * d_sac - 10 * d_trd),
            "Weight_Trades": _snap(100 + 45 * d_trd - 25 * d_sac - 10 * d_pos),
        }

    def suggested_anti_weights(self) -> Dict[str, int]:
        """
        Mode 4 helper: multi-axis behavioral inversion damped by sample_confidence.

        - High sac_appetite -> fortify KingDefense, simplify (Trades up), lower KingAttack.
        - High positional_pressure -> resilient Pawns & Knights blockade, curb Space overreach.
        - High trade_appetite (simplifier) -> refuse trades (Trades down), raise Initiative & KingAttack.
        """
        d_sac, d_pos, d_trd = self._damped_axes()

        def _clamp(val: float, lo: int = 40, hi: int = 165) -> int:
            return int(max(lo, min(hi, round(val))))

        return {
            "Weight_Pawns": _clamp(100 + 25 * d_sac + 20 * d_pos - 10 * d_trd),
            "Weight_Mobility": _clamp(100 - 20 * d_sac - 15 * d_pos + 25 * d_trd),
            "Weight_Space": _clamp(100 - 15 * d_pos + 25 * d_trd),
            "Weight_Threats": _clamp(100 - 20 * d_sac + 25 * d_trd),
            "Weight_Passed": _clamp(100 + 20 * d_sac + 15 * d_pos),
            "Weight_Initiative": _clamp(100 - 25 * d_sac - 15 * d_pos + 35 * d_trd),
            "Weight_KingAttack": _clamp(100 - 35 * d_sac - 15 * d_pos + 35 * d_trd),
            "Weight_KingDefense": _clamp(100 + 40 * d_sac + 25 * d_pos - 15 * d_trd),
            "Weight_Knights": _clamp(100 + 20 * d_pos + 10 * d_sac - 15 * d_trd),
            "Weight_Bishops": _clamp(100 - 15 * d_pos + 25 * d_trd),
            "Weight_Trades": _clamp(100 + 40 * d_sac + 20 * d_pos - 45 * d_trd),
            # SF_classical ucioption.cpp:62 declares Contempt min=-100, max=100
            "Contempt": int(max(-50, min(50, round(-18 * d_sac - 10 * d_pos + 22 * d_trd)))),
        }


class TabiyaStat(BaseModel):
    """Zobrist-deduplicated opening position & move statistics for Mode 2 & Mode 3."""

    zobrist_hash: int
    fen: str
    ply: int
    move_uci: str
    count: int
    wins: int = 0
    draws: int = 0
    losses: int = 0
    win_rate: Optional[float] = None


class MiddlegameSample(BaseModel):
    """Single middlegame decision position for Rustuna HCE tuning."""

    game_id: str
    fen: str
    player_move_uci: str
    fullmove_number: int
    piece_count: int
    zobrist_hash: int
    best_move_uci: Optional[str] = None
    best_cp: Optional[int] = None
    player_move_cp: Optional[int] = None
    candidate_count: Optional[int] = None


class DatasetSplit(BaseModel):
    """Game-grouped train/holdout split with transparent exclusion counters."""

    player_name: str
    train: List[MiddlegameSample] = Field(default_factory=list)
    holdout: List[MiddlegameSample] = Field(default_factory=list)
    total_candidates_seen: int = 0
    filtered_out_reasons: Dict[str, int] = Field(default_factory=dict)


def _optional_positive_int(value: Any) -> Optional[int]:
    """Parse positive Elo/integer truthfully; never inject fake 1500 defaults (P1-1)."""
    if value is None:
        return None
    try:
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


def _decode_text_or_blob(value: Any) -> str:
    """Safely decode SQLite BLOB bytes or str without raising TypeError (B27)."""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="ignore")
    return str(value)


def _parse_player_score(result: str, is_white: bool) -> Optional[float]:
    """Convert normalized result string to player score; '*' returns None (CR-3)."""
    res = (result or "").strip()
    if res in _WIN_RESULTS:
        return 1.0 if is_white else 0.0
    if res in _LOSS_RESULTS:
        return 0.0 if is_white else 1.0
    if res in _DRAW_RESULTS:
        return 0.5
    return None


def decode_xpv_to_moves(xpv_str: str, fallback_fen: str = "") -> Tuple[str, List[str]]:
    """Decode Lucas Chess / DeepScout compact 2-byte-per-move XPV string into (start_fen, uci_moves)."""
    if not xpv_str or not isinstance(xpv_str, str):
        return fallback_fen or STANDARD_START_FEN, []

    fen = fallback_fen
    xpv = xpv_str
    if xpv_str.startswith("|"):
        parts = xpv_str.split("|")
        if len(parts) >= 3:
            fen = parts[1].strip() or fen
            xpv = parts[2]
        elif len(parts) == 2:
            xpv = parts[1]

    start_fen = fen or STANDARD_START_FEN
    try:
        board = chess.Board(start_fen)
    except ValueError:
        return STANDARD_START_FEN, []

    moves_uci: List[str] = []
    idx = 0
    while idx < len(xpv) - 1:
        from_idx = ord(xpv[idx]) - 58
        to_idx = ord(xpv[idx + 1]) - 58
        idx += 2
        if not (0 <= from_idx <= 63 and 0 <= to_idx <= 63):
            break
        from_sq = chess.square(from_idx % 8, from_idx // 8)
        to_sq = chess.square(to_idx % 8, to_idx // 8)
        move = chess.Move(from_sq, to_sq)
        if move not in board.legal_moves:
            matched: Optional[chess.Move] = None
            for promo in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT):
                cand = chess.Move(from_sq, to_sq, promotion=promo)
                if cand in board.legal_moves:
                    matched = cand
                    break
            if matched is None:
                break
            move = matched
        moves_uci.append(move.uci())
        board.push(move)

    return start_fen, moves_uci


def _parse_moves_from_pgn_text(pgn_text: str, fallback_fen: str = "") -> Tuple[str, List[str]]:
    """Parse PGN text honoring [SetUp '1'] and [FEN '...'] headers (DSD-43)."""
    text = (pgn_text or "").strip()
    if not text:
        return fallback_fen or STANDARD_START_FEN, []

    # Inject FEN header if the caller supplied one from the SQL FEN column and PGN omits it
    if fallback_fen and not _RE_FEN_TAG.search(text):
        text = f'[SetUp "1"]\n[FEN "{fallback_fen}"]\n\n{text}'

    try:
        game = chess.pgn.read_game(io.StringIO(text))
    except Exception:
        return fallback_fen or STANDARD_START_FEN, []

    if game is None:
        return fallback_fen or STANDARD_START_FEN, []

    board = game.board()
    start_fen = board.fen()
    moves_uci: List[str] = []
    for move in game.mainline_moves():
        if move not in board.legal_moves:
            break
        moves_uci.append(move.uci())
        board.push(move)

    return start_fen, moves_uci


def _non_pawn_material_balance(board: chess.Board, color: chess.Color) -> int:
    """Return non-pawn material sum for color using standard 3/3/5/9 units."""
    total = 0
    for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        total += len(board.pieces(pt, color)) * _PIECE_MATERIAL_VALUES[pt]
    return total


def _total_material_balance(board: chess.Board, color: chess.Color) -> int:
    """Return full material sum (including pawns) for color using 1/3/3/5/9 units."""
    total = 0
    for pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        total += len(board.pieces(pt, color)) * _PIECE_MATERIAL_VALUES[pt]
    return total


def _total_piece_count(board: chess.Board) -> int:
    return bin(board.occupied).count("1")


def load_player_games_from_sqlite(
    db_path: Path,
    player_name: str,
    min_tier: int = 0,
    max_games: Optional[int] = None,
) -> List[GameRecord]:
    """
    Query player games from a copied DeepScout SQLite/.lcdb fixture via DuckDB READ_ONLY attach (ISS-07).

    Enforces:
    - ATTACH '...' AS db (TYPE SQLITE, READ_ONLY) inside try/finally: con.close() (B9).
    - Zero _DATA_ BLOB regex casts in DuckDB SQL (B9); _DATA_/pgn/XPV decoded on-demand in Python (B27).
    - Parameterized LOWER(TRIM(...)) SQL with parenthesized OR clauses (B4, CR-8, M-5).
    - Keyed on persistent GAME_ID UUID4 when available (P2-1), optional DERIVED_TIER gating (P3-1).
    - Truthful None for missing Elos (P1-1) and '*' results (CR-3).
    """
    resolved = Path(db_path)
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite database fixture not found: {resolved}")

    target = player_name.strip().lower()
    if not target:
        raise ValueError("player_name must be non-empty")

    con = duckdb.connect(database=":memory:")
    try:
        try:
            con.execute("LOAD sqlite;")
        except duckdb.Error:
            con.execute("INSTALL sqlite; LOAD sqlite;")

        escaped_path = str(resolved.resolve()).replace("'", "''")
        con.execute(f"ATTACH '{escaped_path}' AS db (TYPE SQLITE, READ_ONLY);")

        tables_rows = con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_catalog = 'db';"
        ).fetchall()
        table_lookup = {str(r[0]).lower(): str(r[0]) for r in tables_rows}

        games_table = table_lookup.get("games")
        if games_table is None:
            raise ValueError(f"No 'Games' table found in {resolved}")

        cols_rows = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_catalog = 'db' AND table_name = ?;",
            [games_table],
        ).fetchall()
        col_map = {str(r[0]).lower(): str(r[0]) for r in cols_rows}

        def _col_expr(alias_key: str, table_alias: str = "g") -> str:
            actual = col_map.get(alias_key)
            return f"{table_alias}.{_quote_ident(actual)}" if actual else "NULL"

        white_col = col_map.get("white")
        black_col = col_map.get("black")
        if not white_col or not black_col:
            raise ValueError(f"Table '{games_table}' is missing WHITE/BLACK columns")

        game_id_col = col_map.get("game_id")
        join_sql = ""
        where_clauses = [
            f"(LOWER(TRIM(g.{_quote_ident(white_col)})) = ? OR LOWER(TRIM(g.{_quote_ident(black_col)})) = ?)"
        ]
        params: List[Any] = [target, target]

        quality_table = table_lookup.get("gamequality")
        if min_tier > 0:
            if quality_table is None or game_id_col is None:
                raise ValueError(
                    f"min_tier={min_tier} requested, but {resolved} lacks GameQuality table or GAME_ID column"
                )
            q_cols = {
                str(r[0]).lower(): str(r[0])
                for r in con.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_catalog = 'db' AND table_name = ?;",
                    [quality_table],
                ).fetchall()
            }
            q_gid = q_cols.get("game_id")
            q_tier = q_cols.get("derived_tier")
            if not q_gid or not q_tier:
                raise ValueError(
                    f"min_tier={min_tier} requested, but GameQuality lacks GAME_ID or DERIVED_TIER columns"
                )
            join_sql = (
                f"INNER JOIN db.{_quote_ident(quality_table)} AS gq "
                f"ON g.{_quote_ident(game_id_col)} = gq.{_quote_ident(q_gid)}"
            )
            where_clauses.append(f"(gq.{_quote_ident(q_tier)} >= ?)")
            params.append(int(min_tier))

        limit_sql = f"LIMIT {int(max_games)}" if max_games is not None and max_games > 0 else ""

        def _build_query(include_rowid: bool) -> str:
            rowid_expr = "g.rowid AS _rowid" if include_rowid else "NULL AS _rowid"
            return f"""
                SELECT
                    {rowid_expr},
                    {_col_expr("game_id")} AS game_id,
                    {_col_expr("white")} AS white,
                    {_col_expr("black")} AS black,
                    {_col_expr("result")} AS result,
                    {_col_expr("whiteelo")} AS whiteelo,
                    {_col_expr("blackelo")} AS blackelo,
                    {_col_expr("plycount")} AS plycount,
                    {_col_expr("eco")} AS eco,
                    {_col_expr("fen")} AS fen,
                    {_col_expr("pgn")} AS pgn,
                    {_col_expr("_data_")} AS data_blob,
                    {_col_expr("xpv")} AS xpv
                FROM db.{_quote_ident(games_table)} AS g
                {join_sql}
                WHERE {" AND ".join(where_clauses)}
                {limit_sql}
            """

        try:
            rows = con.execute(_build_query(include_rowid=(game_id_col is None)), params).fetchall()
        except duckdb.BinderException:
            # WITHOUT ROWID SQLite table fallback
            rows = con.execute(_build_query(include_rowid=False), params).fetchall()
    finally:
        con.close()

    records: List[GameRecord] = []
    for row in rows:
        (
            rowid,
            raw_gid,
            raw_white,
            raw_black,
            raw_result,
            raw_w_elo,
            raw_b_elo,
            raw_plycount,
            raw_eco,
            raw_fen,
            raw_pgn,
            raw_data,
            raw_xpv,
        ) = row

        white = str(raw_white or "").strip()
        black = str(raw_black or "").strip()
        is_white = white.lower() == target
        is_black = black.lower() == target
        if not is_white and not is_black:
            continue

        player_color: Literal["white", "black"] = "white" if is_white else "black"
        result = str(raw_result or "*").strip()
        player_score = _parse_player_score(result, is_white=is_white)

        w_elo = _optional_positive_int(raw_w_elo)
        b_elo = _optional_positive_int(raw_b_elo)
        player_elo = w_elo if is_white else b_elo
        opponent_elo = b_elo if is_white else w_elo

        fallback_fen = str(raw_fen or "").strip()
        pgn_str = _decode_text_or_blob(raw_pgn).strip()
        data_str = _decode_text_or_blob(raw_data).strip()
        xpv_str = _decode_text_or_blob(raw_xpv).strip()

        start_fen = fallback_fen or STANDARD_START_FEN
        moves_uci: List[str] = []

        if pgn_str:
            start_fen, moves_uci = _parse_moves_from_pgn_text(pgn_str, fallback_fen=fallback_fen)
        if not moves_uci and data_str:
            start_fen, moves_uci = _parse_moves_from_pgn_text(data_str, fallback_fen=fallback_fen)
        if not moves_uci and xpv_str:
            start_fen, moves_uci = decode_xpv_to_moves(xpv_str, fallback_fen=fallback_fen)

        game_id = str(raw_gid).strip() if raw_gid else (f"rowid:{rowid}" if rowid is not None else f"row:{len(records)}")
        ply_count = len(moves_uci) if moves_uci else (_optional_positive_int(raw_plycount) or 0)

        records.append(
            GameRecord(
                game_id=game_id,
                white=white,
                black=black,
                result=result,
                player_color=player_color,
                player_score=player_score,
                player_elo=player_elo,
                opponent_elo=opponent_elo,
                ply_count=ply_count,
                eco=str(raw_eco or "").strip(),
                start_fen=start_fen,
                moves_uci=moves_uci,
            )
        )

    return records


def load_player_games_from_pgn(
    pgn_path: Path,
    player_name: str,
    max_games: Optional[int] = None,
) -> List[GameRecord]:
    """PGN fallback loader producing identical GameRecord objects."""
    resolved = Path(pgn_path)
    if not resolved.is_file():
        raise FileNotFoundError(f"PGN file not found: {resolved}")

    target = player_name.strip().lower()
    if not target:
        raise ValueError("player_name must be non-empty")

    records: List[GameRecord] = []
    with open(resolved, "r", encoding="utf-8", errors="replace") as f:
        idx = 0
        while True:
            game = chess.pgn.read_game(f)
            if game is None:
                break
            idx += 1

            white = game.headers.get("White", "").strip()
            black = game.headers.get("Black", "").strip()
            is_white = white.lower() == target
            is_black = black.lower() == target
            if not is_white and not is_black:
                continue

            board = game.board()
            start_fen = board.fen()
            moves_uci: List[str] = []
            for move in game.mainline_moves():
                if move not in board.legal_moves:
                    break
                moves_uci.append(move.uci())
                board.push(move)

            result = game.headers.get("Result", "*").strip()
            w_elo = _optional_positive_int(game.headers.get("WhiteElo"))
            b_elo = _optional_positive_int(game.headers.get("BlackElo"))
            gid = game.headers.get("GameId", "").strip() or f"pgn:{idx}"

            records.append(
                GameRecord(
                    game_id=gid,
                    white=white,
                    black=black,
                    result=result,
                    player_color="white" if is_white else "black",
                    player_score=_parse_player_score(result, is_white=is_white),
                    player_elo=w_elo if is_white else b_elo,
                    opponent_elo=b_elo if is_white else w_elo,
                    ply_count=len(moves_uci),
                    eco=game.headers.get("ECO", "").strip(),
                    start_fen=start_fen,
                    moves_uci=moves_uci,
                )
            )
            if max_games is not None and len(records) >= max_games:
                break

    return records


def load_player_games(
    source_path: Path,
    player_name: str,
    min_tier: int = 0,
    max_games: Optional[int] = None,
) -> List[GameRecord]:
    """Unified loader accepting either a DeepScout SQLite/.lcdb fixture or a .pgn file."""
    resolved = Path(source_path)
    if resolved.suffix.lower() == ".pgn":
        return load_player_games_from_pgn(resolved, player_name, max_games=max_games)
    return load_player_games_from_sqlite(
        resolved, player_name, min_tier=min_tier, max_games=max_games
    )


def compute_eas_vector(player_name: str, games: Sequence[GameRecord]) -> EASStyleVector:
    """
    Zero-engine single-pass behavioral fingerprint:
    - Pure Stefan-style eas_score (outcome + material sacrifices, uncontaminated by trade_rate).
    - Three orthogonal style axes: sac_appetite, positional_pressure, trade_appetite (equal-material).
    - sample_confidence combining game-count saturation and cross-game behavioral consistency.
    """
    wins = draws = losses = valid_result_games = 0
    total_sacs = early_sacs = short_wins = bad_draws = gambit_events = 0
    win_lengths: List[int] = []
    middlegame_player_moves = 0
    middlegame_trades = 0
    equal_mg_player_moves = 0
    equal_mg_trades = 0

    pressure_moves_total = 0
    pawn_storm_pushes = 0
    enemy_camp_incursions = 0
    checks_delivered = 0
    per_game_pressure_rates: List[float] = []

    for rec in games:
        full_moves = (rec.ply_count + 1) // 2
        if rec.player_score is not None:
            valid_result_games += 1
            if rec.player_score == 1.0:
                wins += 1
                win_lengths.append(full_moves)
                if full_moves <= 49:
                    short_wins += 1
            elif rec.player_score == 0.0:
                losses += 1
            else:
                draws += 1
                is_short_draw = full_moves <= 25
                is_lower_rated_draw = (
                    rec.player_elo is not None
                    and rec.opponent_elo is not None
                    and rec.opponent_elo <= rec.player_elo - 50
                )
                if is_short_draw or is_lower_rated_draw:
                    bad_draws += 1

        if not rec.moves_uci:
            continue

        try:
            board = chess.Board(rec.start_fen)
        except ValueError:
            continue

        player_col = chess.WHITE if rec.player_color == "white" else chess.BLACK
        opp_col = not player_col

        mat_diffs: List[int] = [
            _non_pawn_material_balance(board, player_col)
            - _non_pawn_material_balance(board, opp_col)
        ]
        full_mat_diffs: List[int] = [
            _total_material_balance(board, player_col)
            - _total_material_balance(board, opp_col)
        ]
        player_move_plies: List[Tuple[int, int]] = []
        pending_player_piece_capture = False
        pending_capture_was_equal = False

        game_p_moves = 0
        game_p_actions = 0

        for move_uci in rec.moves_uci:
            move = chess.Move.from_uci(move_uci)
            if move not in board.legal_moves:
                break

            is_player_turn = board.turn == player_col
            fullmove = board.fullmove_number
            captured_piece = board.piece_at(move.to_square)
            moving_piece = board.piece_at(move.from_square)
            is_non_pawn_capture = (
                captured_piece is not None
                and captured_piece.piece_type != chess.PAWN
                and moving_piece is not None
                and moving_piece.piece_type != chess.PAWN
            )
            current_np_diff = mat_diffs[-1]

            # Positional pressure tracking across opening-to-middlegame transition (moves 6..32)
            if is_player_turn and 6 <= fullmove <= 32 and moving_piece is not None:
                pressure_moves_total += 1
                game_p_moves += 1
                to_rank_rel = (
                    chess.square_rank(move.to_square)
                    if player_col == chess.WHITE
                    else 7 - chess.square_rank(move.to_square)
                )
                from_rank_rel = (
                    chess.square_rank(move.from_square)
                    if player_col == chess.WHITE
                    else 7 - chess.square_rank(move.from_square)
                )
                action_hit = False
                if moving_piece.piece_type == chess.PAWN and to_rank_rel >= 3 and to_rank_rel > from_rank_rel:
                    pawn_storm_pushes += 1
                    action_hit = True
                elif (
                    moving_piece.piece_type not in (chess.PAWN, chess.KING)
                    and to_rank_rel >= 4
                    and from_rank_rel < 4
                ):
                    enemy_camp_incursions += 1
                    action_hit = True

                gives_chk = board.gives_check(move)
                if gives_chk:
                    checks_delivered += 1
                    action_hit = True
                if action_hit:
                    game_p_actions += 1

            if is_player_turn:
                pending_player_piece_capture = False
                pending_capture_was_equal = False
                if 10 <= fullmove <= 35:
                    middlegame_player_moves += 1
                    is_equal_mat = abs(current_np_diff) <= 1
                    if is_equal_mat:
                        equal_mg_player_moves += 1
                    if is_non_pawn_capture:
                        pending_player_piece_capture = True
                        pending_capture_was_equal = is_equal_mat
            else:
                if (
                    pending_player_piece_capture
                    and captured_piece is not None
                    and captured_piece.piece_type != chess.PAWN
                ):
                    middlegame_trades += 1
                    if pending_capture_was_equal:
                        equal_mg_trades += 1
                pending_player_piece_capture = False
                pending_capture_was_equal = False

            board.push(move)
            mat_diffs.append(
                _non_pawn_material_balance(board, player_col)
                - _non_pawn_material_balance(board, opp_col)
            )
            full_mat_diffs.append(
                _total_material_balance(board, player_col)
                - _total_material_balance(board, opp_col)
            )
            if is_player_turn:
                player_move_plies.append((len(mat_diffs) - 1, fullmove))

        if game_p_moves >= 4:
            per_game_pressure_rates.append(game_p_actions / game_p_moves)

        # Zero-engine EAS sacrifice & pawn-gambit heuristics: outcome-gated to non-lost games
        if rec.player_score in (1.0, 0.5):
            last_sac_ply = -10
            last_gambit_ply = -10
            for ply_idx, fullmove in player_move_plies:
                if ply_idx + 4 >= len(mat_diffs):
                    continue
                if ply_idx - last_sac_ply >= 6:
                    baseline = mat_diffs[ply_idx - 1]
                    if (baseline - mat_diffs[ply_idx + 1]) >= 2 and (baseline - mat_diffs[ply_idx + 4]) >= 2:
                        total_sacs += 1
                        if fullmove <= 39:
                            early_sacs += 1
                        last_sac_ply = ply_idx
                        last_gambit_ply = ply_idx
                        continue
                if fullmove <= 30 and ply_idx - last_gambit_ply >= 8:
                    f_base = full_mat_diffs[ply_idx - 1]
                    if (f_base - full_mat_diffs[ply_idx + 1]) >= 1 and (f_base - full_mat_diffs[ply_idx + 4]) >= 1:
                        gambit_events += 1
                        last_gambit_ply = ply_idx

    n_games = len(games)
    sac_rate = (total_sacs / n_games) if n_games > 0 else 0.0
    early_sac_rate = (early_sacs / n_games) if n_games > 0 else 0.0
    gambit_rate = (gambit_events / n_games) if n_games > 0 else 0.0
    short_win_rate = (short_wins / wins) if wins > 0 else 0.0
    bad_draw_rate = (bad_draws / valid_result_games) if valid_result_games > 0 else 0.0
    decisive_rate = ((wins + losses) / valid_result_games) if valid_result_games > 0 else 0.5
    trade_rate = (
        middlegame_trades / middlegame_player_moves if middlegame_player_moves > 0 else 0.0
    )
    equal_trade_rate = (
        equal_mg_trades / equal_mg_player_moves if equal_mg_player_moves > 0 else trade_rate
    )
    avg_win_len = (sum(win_lengths) / len(win_lengths)) if win_lengths else None

    # 1. Pure Stefan-style EAS (outcome + material sacrifices; uncontaminated by trade_rate)
    raw_eas = (
        50.0
        + min(28.0, sac_rate * 34.0)
        + min(12.0, early_sac_rate * 16.0)
        + (short_win_rate - 0.50) * 20.0
        - bad_draw_rate * 25.0
    )
    eas_score = round(max(0.0, min(100.0, raw_eas)), 2)

    # 2. Orthogonal Axis A: sac_appetite (material-risk & pawn-gambit propensity)
    raw_sac_app = 38.0 + min(42.0, sac_rate * 45.0) + min(20.0, gambit_rate * 28.0)
    sac_appetite = round(max(0.0, min(100.0, raw_sac_app)), 2)

    # 3. Orthogonal Axis B: positional_pressure (board-space pawn advances, enemy-camp piece incursions, checks, and decisiveness)
    if pressure_moves_total > 0:
        storm_r = pawn_storm_pushes / pressure_moves_total
        incur_r = enemy_camp_incursions / pressure_moves_total
        check_r = checks_delivered / pressure_moves_total
    else:
        storm_r, incur_r, check_r = 0.145, 0.145, 0.055

    raw_pos_press = (
        50.0
        + (storm_r - 0.145) * 140.0
        + (incur_r - 0.145) * 145.0
        + (check_r - 0.055) * 170.0
        + (decisive_rate - 0.65) * 28.0
        + (short_win_rate - 0.50) * 14.0
    )
    positional_pressure = round(max(0.0, min(100.0, raw_pos_press)), 2)

    # 4. Orthogonal Axis C: trade_appetite (equal non-pawn material middlegame trade selectivity)
    raw_trade_app = 50.0 + (equal_trade_rate - 0.060) * 550.0
    trade_appetite = round(max(0.0, min(100.0, raw_trade_app)), 2)

    # 5. Sample & consistency confidence (0..1)
    if n_games == 0:
        sample_confidence = 0.0
    else:
        size_conf = n_games / (n_games + 18.0)
        if len(per_game_pressure_rates) >= 2:
            mean_p = sum(per_game_pressure_rates) / len(per_game_pressure_rates)
            var_p = sum((x - mean_p) ** 2 for x in per_game_pressure_rates) / len(per_game_pressure_rates)
            stability = 1.0 / (1.0 + 3.0 * math.sqrt(var_p))
        else:
            stability = 0.5
        sample_confidence = round(min(1.0, size_conf * (0.65 + 0.35 * stability)), 4)

    return EASStyleVector(
        player_name=player_name,
        games_analyzed=n_games,
        games_with_valid_result=valid_result_games,
        wins=wins,
        draws=draws,
        losses=losses,
        total_sacs=total_sacs,
        early_sacs=early_sacs,
        short_wins=short_wins,
        bad_draws=bad_draws,
        avg_win_length=round(avg_win_len, 2) if avg_win_len is not None else None,
        trade_rate=round(trade_rate, 4),
        equal_trade_rate=round(equal_trade_rate, 4),
        sac_rate_per_game=round(sac_rate, 4),
        short_win_rate=round(short_win_rate, 4),
        eas_score=eas_score,
        sac_appetite=sac_appetite,
        positional_pressure=positional_pressure,
        trade_appetite=trade_appetite,
        sample_confidence=sample_confidence,
    )


def extract_tabiya_stats(
    games: Sequence[GameRecord],
    max_opening_ply: int = 24,
    min_count: int = 1,
) -> List[TabiyaStat]:
    """
    Deduplicate a player's opening moves by Zobrist hash with W/D/L counts (Mode 2 & Mode 3).

    Games with '*' results increment frequency count but are excluded from win_rate (CR-3).
    """
    buckets: Dict[Tuple[int, str], Dict[str, Any]] = {}

    for rec in games:
        if not rec.moves_uci:
            continue
        try:
            board = chess.Board(rec.start_fen)
        except ValueError:
            continue

        player_col = chess.WHITE if rec.player_color == "white" else chess.BLACK

        for ply_idx, move_uci in enumerate(rec.moves_uci, start=1):
            if ply_idx > max_opening_ply:
                break
            move = chess.Move.from_uci(move_uci)
            if move not in board.legal_moves:
                break

            if board.turn == player_col:
                zhash = chess.polyglot.zobrist_hash(board)
                key = (zhash, move_uci)
                entry = buckets.get(key)
                if entry is None:
                    entry = {
                        "zobrist_hash": zhash,
                        "fen": board.fen(),
                        "ply": ply_idx,
                        "move_uci": move_uci,
                        "count": 0,
                        "wins": 0,
                        "draws": 0,
                        "losses": 0,
                    }
                    buckets[key] = entry

                entry["count"] += 1
                if rec.player_score == 1.0:
                    entry["wins"] += 1
                elif rec.player_score == 0.5:
                    entry["draws"] += 1
                elif rec.player_score == 0.0:
                    entry["losses"] += 1

            board.push(move)

    stats: List[TabiyaStat] = []
    for entry in buckets.values():
        if entry["count"] < min_count:
            continue
        scored = entry["wins"] + entry["draws"] + entry["losses"]
        win_rate = (
            round((entry["wins"] + 0.5 * entry["draws"]) / scored, 4) if scored > 0 else None
        )
        stats.append(TabiyaStat(win_rate=win_rate, **entry))

    stats.sort(key=lambda s: (-s.count, s.ply, s.zobrist_hash))
    return stats


def extract_middlegame_fens(
    player_name: str,
    games: Sequence[GameRecord],
    min_move: int = 12,
    max_move: int = 32,
    min_pieces: int = 14,
    max_train: int = 250,
    max_holdout: int = 50,
    holdout_ratio: float = 0.2,
    seed: int = 42,
    engine_manager: Optional[EngineManager] = None,
    filter_depth: int = 6,
    ambiguity_window_cp: int = 60,
    min_candidates: int = 2,
    max_candidates: int = 4,
    max_blunder_cp: int = 100,
    allow_single_game_split: bool = False,
) -> DatasetSplit:
    """
    Extract stylistic middlegame decision FENs and perform a game-grouped train/holdout split.

    Stage 1 (zero-engine): filters by move window, piece count, non-check, >= 3 legal moves,
    skipping immediate forced recaptures, and deduplicating by Zobrist hash.
    Stage 2 (optional when engine_manager is provided): keeps positions where 2-4 candidate
    moves lie within ambiguity_window_cp and the player's move is non-blunder.
    """
    reasons: Dict[str, int] = defaultdict(int)
    seen_zobrist: Set[int] = set()
    candidates: List[MiddlegameSample] = []

    for rec in games:
        if not rec.moves_uci:
            continue
        try:
            board = chess.Board(rec.start_fen)
        except ValueError:
            reasons["invalid_start_fen"] += 1
            continue

        player_col = chess.WHITE if rec.player_color == "white" else chess.BLACK
        last_capture_sq: Optional[int] = None

        for move_uci in rec.moves_uci:
            move = chess.Move.from_uci(move_uci)
            if move not in board.legal_moves:
                break

            is_capture_now = board.is_capture(move)
            is_player_turn = board.turn == player_col
            fullmove = board.fullmove_number

            if is_player_turn and min_move <= fullmove <= max_move:
                piece_count = _total_piece_count(board)
                if piece_count < min_pieces:
                    reasons["low_piece_count"] += 1
                elif board.is_check():
                    reasons["in_check"] += 1
                elif board.legal_moves.count() < 3:
                    reasons["few_legal_moves"] += 1
                elif is_capture_now and last_capture_sq is not None and move.to_square == last_capture_sq:
                    reasons["immediate_recapture"] += 1
                else:
                    zhash = chess.polyglot.zobrist_hash(board)
                    if zhash in seen_zobrist:
                        reasons["duplicate_zobrist"] += 1
                    else:
                        seen_zobrist.add(zhash)
                        candidates.append(
                            MiddlegameSample(
                                game_id=rec.game_id,
                                fen=board.fen(),
                                player_move_uci=move_uci,
                                fullmove_number=fullmove,
                                piece_count=piece_count,
                                zobrist_hash=zhash,
                            )
                        )

            last_capture_sq = move.to_square if is_capture_now else None
            board.push(move)

    total_candidates_seen = len(candidates)

    if engine_manager is not None and candidates:
        filtered: List[MiddlegameSample] = []
        for sample in candidates:
            board = chess.Board(sample.fen)
            player_move = chess.Move.from_uci(sample.player_move_uci)
            pv_results = engine_manager.analyze(
                board, depth_limit=filter_depth, multipv=max(4, max_candidates)
            )
            if not pv_results:
                reasons["engine_empty_pv"] += 1
                continue

            best_res = pv_results[0]
            if best_res.is_mate or best_res.score_cp is None:
                reasons["tactical_mate"] += 1
                continue

            best_cp = best_res.clamped_cp()
            close_moves = [
                r
                for r in pv_results
                if (r.score_cp is not None or r.score_mate is not None)
                and (best_cp - r.clamped_cp()) <= ambiguity_window_cp
            ]
            if not (min_candidates <= len(close_moves) <= max_candidates):
                reasons["not_ambiguous"] += 1
                continue

            player_cp: Optional[int] = None
            for r in pv_results:
                if r.move == player_move:
                    player_cp = r.clamped_cp()
                    break
            if player_cp is None:
                forced = engine_manager.analyze(
                    board, depth_limit=filter_depth, root_moves=[player_move]
                )
                if not forced:
                    reasons["player_move_unscored"] += 1
                    continue
                player_cp = forced[0].clamped_cp()

            if (best_cp - player_cp) > max_blunder_cp:
                reasons["human_blunder"] += 1
                continue

            filtered.append(
                sample.model_copy(
                    update={
                        "best_move_uci": best_res.move.uci(),
                        "best_cp": best_cp,
                        "player_move_cp": player_cp,
                        "candidate_count": len(close_moves),
                    }
                )
            )
        candidates = filtered

    # Game-grouped deterministic split so train and holdout never share positions from the same game
    by_game: Dict[str, List[MiddlegameSample]] = defaultdict(list)
    for sample in candidates:
        by_game[sample.game_id].append(sample)

    rng = random.Random(seed)
    game_ids = sorted(by_game.keys())
    rng.shuffle(game_ids)

    holdout: List[MiddlegameSample] = []
    train: List[MiddlegameSample] = []

    if len(game_ids) == 1:
        only_samples = list(by_game[game_ids[0]])
        rng.shuffle(only_samples)
        if allow_single_game_split and len(only_samples) > 1:
            n_hold = min(max_holdout, max(1, int(len(only_samples) * holdout_ratio)))
            holdout = only_samples[:n_hold]
            train = only_samples[n_hold : n_hold + max_train]
        else:
            # Strict zero-game-leakage default: do not split a single game across train & holdout
            holdout = []
            train = only_samples[:max_train]
    else:
        target_holdout = min(max_holdout, max(1, int(len(candidates) * holdout_ratio))) if len(candidates) > 1 else 0
        for gid in game_ids:
            group = list(by_game[gid])
            rng.shuffle(group)
            if len(holdout) < target_holdout and (len(train) > 0 or len(game_ids) > 1):
                if len(holdout) + len(group) <= target_holdout or not holdout:
                    holdout.extend(group[: max(0, max_holdout - len(holdout))])
                    continue
            train.extend(group)
        rng.shuffle(train)
        train = train[:max_train]
        holdout = holdout[:max_holdout]

    return DatasetSplit(
        player_name=player_name,
        train=train,
        holdout=holdout,
        total_candidates_seen=total_candidates_seen,
        filtered_out_reasons=dict(reasons),
    )
