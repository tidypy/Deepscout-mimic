"""Trap-Bait & Gambit-Acceptor Polyglot (.bin) book builder for You're Welcome and Swindler bots.

Combines:
1. 20 famous curated gambit-acceptance & opening-trap walk-in lines (QGA, Jobava & Classic London
   Nc7+ rook-fork traps, King's Gambit Muzio, Fried Liver, Evans, Danish, Smith-Morra Bxf7+,
   Vienna, Caro-Kann Ne6, Göring, Englund, Stafford, Budapest, Benko, Albin, Blackburne-Shilling,
   Traxler, Icelandic-Palme) covering both White and Black bot perspectives.
2. Zero-engine DuckDB READ_ONLY / PGN "Comeback & Gambit Miner" extracting real opening lines
   where a side fell behind >= 1-2 material units (or accepted an opening gambit) and STILL won/drew.
"""

from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

import chess
import chess.pgn
import duckdb
from pydantic import BaseModel

from deepscout_mimic.duckdb_source import (
    STANDARD_START_FEN,
    GameRecord,
    _decode_text_or_blob,
    _optional_positive_int,
    _parse_moves_from_pgn_text,
    _parse_player_score,
    _quote_ident,
    decode_xpv_to_moves,
    load_player_games,
)
from deepscout_mimic.pgn_writer import PGNWriter
from deepscout_mimic.polyglot_writer import PolyglotWriter

BotColorFilter = Literal["white", "black", "both"]
PersonaKind = Literal["youre_welcome", "swindler", "both"]

_MAT_VALUES: Dict[int, int] = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
}


class CuratedBaitLine(BaseModel):
    """Named opening gambit-acceptance or trap-allowing line for Phase 1 ('gift') book play."""

    slug: str
    title: str
    bot_color: Literal["white", "black"]
    persona: PersonaKind = "both"
    weight: int = 500
    moves_san: List[str]


class TrapBookOutput(BaseModel):
    """Summary returned by build_trap_bait_book()."""

    persona: PersonaKind
    bot_color: BotColorFilter
    curated_lines_included: int
    comeback_games_mined: int
    book_entries_written: int
    book_path: str
    pgn_path: Optional[str] = None


CURATED_BAIT_LINES: Tuple[CuratedBaitLine, ...] = (
    # --- Bot as BLACK (lets White play favourite gambits & traps) ---
    CuratedBaitLine(
        slug="qga_classic_b5",
        title="Queen's Gambit Accepted (Greedy ...b5 Pawn-Keep)",
        bot_color="black",
        moves_san=["d4", "d5", "c4", "dxc4", "Nf3", "Nf6", "e3", "b5", "a4", "c6", "axb5", "cxb5", "b3", "Bb7"],
    ),
    CuratedBaitLine(
        slug="qga_e4_rook_trap",
        title="Queen's Gambit Accepted (3.e4 ...b5 Nxb5 Pin Trap)",
        bot_color="black",
        moves_san=["d4", "d5", "c4", "dxc4", "e4", "b5", "a4", "c6", "axb5", "cxb5", "Nc3", "a6"],
    ),
    CuratedBaitLine(
        slug="london_jobava_nc7_fork",
        title="Jobava London Nb5 -> Nxc7+ Fork & Nxa8 Rook Capture",
        bot_color="black",
        weight=650,
        moves_san=["d4", "Nf6", "Nc3", "d5", "Bf4", "Bf5", "Nb5", "e6", "Nxc7+", "Kd7", "Nxa8", "Na6", "e3", "Qxa8"],
    ),
    CuratedBaitLine(
        slug="london_d5_first_nc7_fork",
        title="London System 1...d5 2.Bf4 Bf5 3.Nc3 Nb5 -> Nxc7+ Rook Fork",
        bot_color="black",
        weight=650,
        moves_san=["d4", "d5", "Bf4", "Bf5", "Nc3", "Nf6", "Nb5", "e6", "Nxc7+", "Kd7", "Nxa8", "Na6"],
    ),
    CuratedBaitLine(
        slug="london_classic_qxb2_nc7_fork",
        title="Classic London Poisoned ...Qxb2 -> Nb5 -> Nc7+ Fork & Nxa8",
        bot_color="black",
        weight=650,
        moves_san=["d4", "d5", "Bf4", "c5", "e3", "Nc6", "Nf3", "Qb6", "Nc3", "Qxb2", "Nb5", "c4", "Nc7+", "Kd8", "Nxa8"],
    ),
    CuratedBaitLine(
        slug="kings_gambit_muzio_accepted",
        title="King's Gambit Accepted (Muzio Piece-Sacrifice Walk-In)",
        bot_color="black",
        moves_san=["e4", "e5", "f4", "exf4", "Nf3", "g5", "Bc4", "g4", "O-O", "gxf3", "Qxf3", "Qf6"],
    ),
    CuratedBaitLine(
        slug="fried_liver_walk_in",
        title="Two Knights Fried Liver Attack Allowed (6.Nxf7 Kxf7 7.Qf3+ Ke6)",
        bot_color="black",
        weight=600,
        moves_san=["e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "Ng5", "d5", "exd5", "Nxd5", "Nxf7", "Kxf7", "Qf3+", "Ke6", "Nc3", "Nb4"],
    ),
    CuratedBaitLine(
        slug="evans_gambit_compromised",
        title="Evans Gambit Compromised Defense (All 3 Pawns Accepted)",
        bot_color="black",
        moves_san=["e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5", "b4", "Bxb4", "c3", "Ba5", "d4", "exd4", "O-O", "dxc3", "Qb3", "Qf6"],
    ),
    CuratedBaitLine(
        slug="danish_gambit_double_accepted",
        title="Danish Gambit Double-Accepted (...exd4 ...dxc3 ...cxb2)",
        bot_color="black",
        moves_san=["e4", "e5", "d4", "exd4", "c3", "dxc3", "Bc4", "cxb2", "Bxb2", "d6"],
    ),
    CuratedBaitLine(
        slug="smith_morra_bxf7_trap",
        title="Smith-Morra Gambit Accepted (...Bg4 -> Bxf7+ & Qxg4 Trap)",
        bot_color="black",
        moves_san=["e4", "c5", "d4", "cxd4", "c3", "dxc3", "Nxc3", "Nc6", "Nf3", "d6", "Bc4", "Bg4", "Bxf7+", "Kxf7", "Ng5+", "Ke8", "Qxg4", "Nf6"],
    ),
    CuratedBaitLine(
        slug="vienna_gambit_accepted",
        title="Vienna Gambit Accepted (3...exf4 4.e5 Qe7 ...Ng8 Retreat)",
        bot_color="black",
        moves_san=["e4", "e5", "Nc3", "Nf6", "f4", "exf4", "e5", "Qe7", "Qe2", "Ng8"],
    ),
    CuratedBaitLine(
        slug="caro_kann_ne6_trap",
        title="Caro-Kann Two Knights / Classical 6...h6 7.Ne6 Trap",
        bot_color="black",
        moves_san=["e4", "c6", "d4", "d5", "Nc3", "dxe4", "Nxe4", "Nd7", "Ng5", "Ngf6", "Bd3", "h6", "Ne6", "Qa5+", "Bd2", "Qb6"],
    ),
    CuratedBaitLine(
        slug="scotch_goring_double_accepted",
        title="Scotch Göring Gambit Double-Accepted",
        bot_color="black",
        moves_san=["e4", "e5", "Nf3", "Nc6", "d4", "exd4", "c3", "dxc3", "Bc4", "cxb2", "Bxb2", "d6"],
    ),
    # --- Bot as WHITE (lets Black play Stafford, Englund, Traxler, Benko, Budapest, Albin, etc.) ---
    CuratedBaitLine(
        slug="englund_gambit_walk_in",
        title="Englund Gambit Accepted (...Qb4+ & ...Qxb2 Allowed)",
        bot_color="white",
        moves_san=["d4", "e5", "dxe5", "Nc6", "Nf3", "Qe7", "Bf4", "Qb4+", "Bd2", "Qxb2", "Nc3", "Bb4", "Rb1", "Qa3"],
    ),
    CuratedBaitLine(
        slug="stafford_gambit_walk_in",
        title="Stafford Gambit Accepted (...Ng4/...Qh4/...Nxf2/...Nxh3+ Double-Check Allowed)",
        bot_color="white",
        weight=650,
        moves_san=["e4", "e5", "Nf3", "Nf6", "Nxe5", "Nc6", "Nxc6", "dxc6", "Nc3", "Bc5", "Bc4", "Ng4", "O-O", "Qh4", "h3", "Nxf2", "Qf3", "Nxh3+", "Kh1"],
    ),
    CuratedBaitLine(
        slug="budapest_gambit_accepted",
        title="Budapest Gambit Accepted (3.dxe5 Pawn Hold)",
        bot_color="white",
        moves_san=["d4", "Nf6", "c4", "e5", "dxe5", "Ng4", "Bf4", "Nc6", "Nf3", "Bb4+", "Nbd2", "Qe7", "a3", "Ngxe5", "Nxe5", "Nxe5", "e3"],
    ),
    CuratedBaitLine(
        slug="benko_gambit_fully_accepted",
        title="Benko Gambit Fully Accepted (cxb5 & bxa6)",
        bot_color="white",
        moves_san=["d4", "Nf6", "c4", "c5", "d5", "b5", "cxb5", "a6", "bxa6", "Bxa6", "Nc3", "d6", "e4", "Bxf1", "Kxf1", "g6"],
    ),
    CuratedBaitLine(
        slug="albin_countergambit_accepted",
        title="Albin Countergambit Accepted (...Bb4+ & ...Qh4+/...Qe4 Double Attack)",
        bot_color="white",
        moves_san=["d4", "d5", "c4", "e5", "dxe5", "d4", "e3", "Bb4+", "Bd2", "dxe3", "fxe3", "Qh4+", "g3", "Qe4", "Nf3"],
    ),
    CuratedBaitLine(
        slug="blackburne_shilling_walk_in",
        title="Blackburne-Shilling Gambit Walk-In (4.Nxe5 Qg5 5.Nxf7 Qxg2)",
        bot_color="white",
        moves_san=["e4", "e5", "Nf3", "Nc6", "Bc4", "Nd4", "Nxe5", "Qg5", "Nxf7", "Qxg2", "Rf1", "Qxe4+", "Qe2", "Nxe2", "Bxe2"],
    ),
    CuratedBaitLine(
        slug="traxler_counterattack_walk_in",
        title="Traxler Counterattack Walk-In (5.Nxf7 Bxf2+ 6.Kf1 Qe7 7.Nxh8)",
        bot_color="white",
        weight=600,
        moves_san=["e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "Ng5", "Bc5", "Nxf7", "Bxf2+", "Kf1", "Qe7", "Nxh8", "d5", "exd5", "Nd4"],
    ),
    CuratedBaitLine(
        slug="scandinavian_icelandic_accepted",
        title="Scandinavian Icelandic-Palme Gambit Accepted",
        bot_color="white",
        moves_san=["e4", "d5", "exd5", "Nf6", "c4", "e6", "dxe6", "Bxe6", "d4", "Bb4+", "Nc3", "Ne4"],
    ),
)


def validate_curated_bait_lines(
    lines: Sequence[CuratedBaitLine] = CURATED_BAIT_LINES,
) -> Dict[str, List[str]]:
    """Verify every CuratedBaitLine parses strictly as legal SAN from the initial chess position."""
    parsed_uci: Dict[str, List[str]] = {}
    for line in lines:
        board = chess.Board()
        uci_seq: List[str] = []
        for ply_idx, san_token in enumerate(line.moves_san, start=1):
            try:
                mv = board.parse_san(san_token)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid SAN '{san_token}' at ply {ply_idx} in curated line '{line.slug}'"
                ) from exc
            uci_seq.append(mv.uci())
            board.push(mv)
        parsed_uci[line.slug] = uci_seq
    return parsed_uci


def _material_balance(board: chess.Board, color: chess.Color) -> int:
    total = 0
    for pt, val in _MAT_VALUES.items():
        total += (len(board.pieces(pt, color)) - len(board.pieces(pt, not color))) * val
    return total


def _load_all_games_for_mining(
    source_path: Path,
    player_name: Optional[str] = None,
    min_tier: int = 0,
    max_games: int = 2000,
) -> List[Tuple[str, List[str], Optional[float], Optional[float]]]:
    """
    Load (start_fen, moves_uci, white_score, black_score) tuples from a copied .sqlite/.lcdb or .pgn.
    """
    resolved = Path(source_path)
    if not resolved.is_file():
        raise FileNotFoundError(f"Source database/PGN not found: {resolved}")

    if player_name:
        recs: Sequence[GameRecord] = load_player_games(
            source_path=resolved,
            player_name=player_name,
            min_tier=min_tier,
            max_games=max_games,
        )
        out: List[Tuple[str, List[str], Optional[float], Optional[float]]] = []
        for r in recs:
            if not r.moves_uci or r.player_score is None:
                continue
            if r.player_color == "white":
                w_sc, b_sc = r.player_score, 1.0 - r.player_score
            else:
                b_sc, w_sc = r.player_score, 1.0 - r.player_score
            out.append((r.start_fen, r.moves_uci, w_sc, b_sc))
        return out

    ext = resolved.suffix.lower()
    if ext == ".pgn":
        pgn_out: List[Tuple[str, List[str], Optional[float], Optional[float]]] = []
        with open(resolved, "r", encoding="utf-8", errors="replace") as f:
            while len(pgn_out) < max_games:
                game = chess.pgn.read_game(f)
                if game is None:
                    break
                res_str = game.headers.get("Result", "*").strip()
                w_sc = _parse_player_score(res_str, is_white=True)
                if w_sc is None:
                    continue
                board = game.board()
                s_fen = board.fen()
                m_uci: List[str] = []
                for mv in game.mainline_moves():
                    if mv not in board.legal_moves:
                        break
                    m_uci.append(mv.uci())
                    board.push(mv)
                if m_uci:
                    pgn_out.append((s_fen, m_uci, w_sc, 1.0 - w_sc))
        return pgn_out

    # SQLite / .lcdb read-only DuckDB scan
    con = duckdb.connect(database=":memory:")
    try:
        try:
            con.execute("LOAD sqlite;")
        except duckdb.Error:
            con.execute("INSTALL sqlite; LOAD sqlite;")

        escaped = str(resolved.resolve()).replace("'", "''")
        con.execute(f"ATTACH '{escaped}' AS db (TYPE SQLITE, READ_ONLY);")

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

        def _col_expr(alias_key: str) -> str:
            actual = col_map.get(alias_key)
            return f"g.{_quote_ident(actual)}" if actual else "NULL"

        join_sql = ""
        where_sql = ""
        params: List[Any] = []
        if min_tier > 0:
            quality_table = table_lookup.get("gamequality")
            game_id_col = col_map.get("game_id")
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
                raise ValueError("GameQuality lacks GAME_ID or DERIVED_TIER")
            join_sql = (
                f"INNER JOIN db.{_quote_ident(quality_table)} AS gq "
                f"ON g.{_quote_ident(game_id_col)} = gq.{_quote_ident(q_gid)}"
            )
            where_sql = f"WHERE gq.{_quote_ident(q_tier)} >= ?"
            params.append(int(min_tier))

        limit_sql = f"LIMIT {max(1, int(max_games))}"
        query = f"""
            SELECT
                {_col_expr("result")} AS result,
                {_col_expr("fen")} AS fen,
                {_col_expr("pgn")} AS pgn,
                {_col_expr("_data_")} AS data_blob,
                {_col_expr("xpv")} AS xpv
            FROM db.{_quote_ident(games_table)} AS g
            {join_sql}
            {where_sql}
            {limit_sql}
        """
        rows = con.execute(query, params).fetchall()
    finally:
        con.close()

    db_out: List[Tuple[str, List[str], Optional[float], Optional[float]]] = []
    for raw_res, raw_fen, raw_pgn, raw_data, raw_xpv in rows:
        res_str = str(raw_res or "*").strip()
        w_sc = _parse_player_score(res_str, is_white=True)
        if w_sc is None:
            continue
        fallback_fen = str(raw_fen or "").strip()
        pgn_str = _decode_text_or_blob(raw_pgn).strip()
        data_str = _decode_text_or_blob(raw_data).strip()
        xpv_str = _decode_text_or_blob(raw_xpv).strip()

        s_fen = fallback_fen or STANDARD_START_FEN
        m_uci = []
        if pgn_str:
            s_fen, m_uci = _parse_moves_from_pgn_text(pgn_str, fallback_fen=fallback_fen)
        if not m_uci and data_str:
            s_fen, m_uci = _parse_moves_from_pgn_text(data_str, fallback_fen=fallback_fen)
        if not m_uci and xpv_str:
            s_fen, m_uci = decode_xpv_to_moves(xpv_str, fallback_fen=fallback_fen)

        if m_uci and _optional_positive_int(len(m_uci)):
            db_out.append((s_fen, m_uci, w_sc, 1.0 - w_sc))
    return db_out


def build_trap_bait_book(
    output_bin: Path,
    output_pgn: Optional[Path] = None,
    persona: PersonaKind = "both",
    bot_color: BotColorFilter = "both",
    include_curated: bool = True,
    source_path: Optional[Path] = None,
    player_name: Optional[str] = None,
    min_tier: int = 0,
    max_games: int = 2000,
    max_opening_ply: int = 20,
    min_comeback_deficit: int = 2,
    min_gambit_grab: int = 1,
    min_material_swing: Optional[int] = None,
) -> TrapBookOutput:
    """
    Compile a Polyglot (.bin) Trap-Bait & Gambit-Acceptor book for You're Welcome / Swindler bots.

    - Adds curated famous traps & gambit acceptances (recording the bot side's moves).
    - Optionally mines a copied .sqlite/.pgn for real opening comeback/gambit lines:
      * Comeback arm requires >= min_comeback_deficit (default 2 units: piece/exchange/2 pawns)
        so ordinary 1-pawn fluctuations do not dilute curated trap lines.
      * Gambit-accept arm (youre_welcome / both) requires >= min_gambit_grab (default 1 pawn).
    """
    comeback_thresh = (
        max(1, int(min_material_swing))
        if min_material_swing is not None
        else max(1, int(min_comeback_deficit))
    )
    gambit_thresh = (
        max(1, int(min_material_swing))
        if min_material_swing is not None
        else max(1, int(min_gambit_grab))
    )

    writer = PolyglotWriter()
    pgn_writer = PGNWriter(Path(output_pgn)) if output_pgn is not None else None

    curated_count = 0
    if include_curated:
        for line in CURATED_BAIT_LINES:
            if bot_color != "both" and line.bot_color != bot_color:
                continue
            if persona != "both" and line.persona not in ("both", persona):
                continue

            board = chess.Board()
            target_turn = chess.WHITE if line.bot_color == "white" else chess.BLACK
            parsed_moves: List[Tuple[chess.Board, chess.Move, int]] = []
            try:
                for ply_idx, san_token in enumerate(line.moves_san, start=1):
                    move = board.parse_san(san_token)
                    parsed_moves.append((board.copy(), move, ply_idx))
                    board.push(move)
            except ValueError:
                continue

            pgn_game = chess.pgn.Game() if pgn_writer is not None else None
            pgn_node: Any = pgn_game
            if pgn_game is not None:
                pgn_game.headers["Event"] = f"Curated Trap-Bait: {line.title}"
                pgn_game.headers["Site"] = "DeepScout Mimic"
                pgn_game.headers["White"] = "Bot (Gift/Swindle)" if line.bot_color == "white" else "Human Challenger"
                pgn_game.headers["Black"] = "Bot (Gift/Swindle)" if line.bot_color == "black" else "Human Challenger"
                pgn_game.headers["Result"] = "*"

            for pre_board, move, ply_idx in parsed_moves:
                if pre_board.turn == target_turn:
                    ply_weight = max(100, line.weight - ply_idx * 5)
                    writer.add_entry(pre_board, move, weight=ply_weight)
                if pgn_node is not None:
                    pgn_node = pgn_node.add_variation(move)

            if pgn_writer is not None and pgn_game is not None:
                pgn_writer.write_game(pgn_game)
            curated_count += 1

    comeback_games = 0
    if source_path is not None:
        loaded = _load_all_games_for_mining(
            source_path=Path(source_path),
            player_name=player_name,
            min_tier=min_tier,
            max_games=max_games,
        )
        for s_fen, moves_uci, w_sc, b_sc in loaded:
            try:
                board = chess.Board(s_fen)
            except ValueError:
                continue

            history: List[Tuple[chess.Board, chess.Move]] = []
            min_bal_white = 0
            max_bal_white = 0
            sustained_white_deficit = 0
            sustained_black_deficit = 0
            white_comeback_ply = 0
            black_comeback_ply = 0

            sim = board.copy()
            for ply_idx, uci in enumerate(moves_uci[:max_opening_ply], start=1):
                mv = chess.Move.from_uci(uci)
                if mv not in sim.legal_moves:
                    break
                history.append((sim.copy(), mv))
                sim.push(mv)
                w_bal = _material_balance(sim, chess.WHITE)
                min_bal_white = min(min_bal_white, w_bal)
                max_bal_white = max(max_bal_white, w_bal)

                if w_bal <= -comeback_thresh:
                    sustained_white_deficit += 1
                    if sustained_white_deficit >= 2:
                        white_comeback_ply = ply_idx
                else:
                    sustained_white_deficit = 0

                if w_bal >= comeback_thresh:
                    sustained_black_deficit += 1
                    if sustained_black_deficit >= 2:
                        black_comeback_ply = ply_idx
                else:
                    sustained_black_deficit = 0

            recorded_this_game = False
            for side_color, side_name, side_score, comeback_ply, gambit_grabbed in (
                (chess.WHITE, "white", w_sc, white_comeback_ply, max_bal_white >= gambit_thresh),
                (chess.BLACK, "black", b_sc, black_comeback_ply, min_bal_white <= -gambit_thresh),
            ):
                if bot_color != "both" and bot_color != side_name:
                    continue
                if side_score is None or side_score < 0.5:
                    continue

                qualifies_comeback = comeback_ply > 0
                qualifies_gambit_accept = persona in ("youre_welcome", "both") and gambit_grabbed
                if not qualifies_comeback and not qualifies_gambit_accept:
                    continue

                cutoff = min(len(history), max(comeback_ply + 2, 12))
                base_w = 160 if side_score == 1.0 else 80
                for pre_board, mv in history[:cutoff]:
                    if pre_board.turn == side_color:
                        writer.add_entry(pre_board, mv, weight=base_w)
                recorded_this_game = True

            if recorded_this_game:
                comeback_games += 1

    bin_path = Path(output_bin)
    entries_written = writer.write(bin_path)

    return TrapBookOutput(
        persona=persona,
        bot_color=bot_color,
        curated_lines_included=curated_count,
        comeback_games_mined=comeback_games,
        book_entries_written=entries_written,
        book_path=str(bin_path),
        pgn_path=str(Path(output_pgn)) if output_pgn is not None else None,
    )
