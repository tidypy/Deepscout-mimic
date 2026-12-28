"""High-level 4-mode pipelines: Player Emulator, Player Repertoire, Anti-Player Repertoire, Anti-Player Emulator."""

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

import chess
import chess.pgn
import chess.polyglot
from pydantic import BaseModel, Field

from deepscout_mimic.config import Priority
from deepscout_mimic.duckdb_source import (
    DatasetSplit,
    EASStyleVector,
    GameRecord,
    TabiyaStat,
    compute_eas_vector,
    extract_middlegame_fens,
    extract_tabiya_stats,
    load_player_games,
)
from deepscout_mimic.engine_manager import EngineManager
from deepscout_mimic.move_selector import SelectionStyle, select_styled_move
from deepscout_mimic.pgn_writer import PGNWriter
from deepscout_mimic.polyglot_writer import PolyglotWriter
from deepscout_mimic.trap_book import BotColorFilter, TrapBookOutput, build_trap_bait_book
from deepscout_mimic.tuner import (
    CustomEngineProfile,
    TunerConfig,
    TuningResult,
    build_custom_engine_profile,
    run_tuning,
)


class EmulatorOutput(BaseModel):
    """Mode 1 output: tuned HCE profile + EAS vector + tuning summary."""

    mode: str = "player_emulator"
    player_name: str
    eas_vector: EASStyleVector
    dataset_train_count: int
    dataset_holdout_count: int
    tuning_result: TuningResult
    profile: CustomEngineProfile
    profile_path: Optional[str] = None


class RepertoireOutput(BaseModel):
    """Mode 2 / Mode 3 output: Polyglot .bin book + optional PGN + tabiya stats."""

    mode: str
    player_name: str
    games_analyzed: int
    tabiyas_selected: int
    book_entries_written: int
    book_path: str
    pgn_path: Optional[str] = None
    top_tabiyas: List[TabiyaStat] = Field(default_factory=list)


class AntiEmulatorOutput(BaseModel):
    """Mode 4 output: inverted EAS style vector + neutralizing DeepScout profile."""

    mode: str = "anti_player_emulator"
    player_name: str
    eas_vector: EASStyleVector
    inverted_weights: Dict[str, int]
    profile: CustomEngineProfile
    profile_path: Optional[str] = None


class PersonaPresetOutput(BaseModel):
    """Turn-key You're Welcome / Swindler sparring bot preset (DeepScout profile JSON + Trap-Bait .bin)."""

    mode: str = "persona_preset"
    persona: Literal["youre_welcome", "swindler"]
    trap_book: TrapBookOutput
    profile: CustomEngineProfile
    profile_path: str


def run_mode1_player_emulator(
    source_path: Path,
    player_name: str,
    engine_path: Path,
    output_dir: Path,
    study_name: Optional[str] = None,
    min_tier: int = 0,
    max_games: Optional[int] = None,
    n_trials: int = 40,
    n_workers: int = 0,
    search_depth: int = 7,
    target_elo: Optional[int] = None,
    weight_names: Optional[List[str]] = None,
    use_engine_ambiguity_filter: bool = False,
    use_eas_warm_start: bool = True,
    allow_single_game_split: bool = False,
    seed: int = 42,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> EmulatorOutput:
    """Mode 1: Extract middlegame FENs, tune SF_classical HCE weights via Rustuna, export profile JSON."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    games = load_player_games(
        source_path=source_path,
        player_name=player_name,
        min_tier=min_tier,
        max_games=max_games,
    )
    if not games:
        raise ValueError(f"No games found for player '{player_name}' in {source_path}")

    eas = compute_eas_vector(player_name, games)

    split: DatasetSplit
    if use_engine_ambiguity_filter:
        with EngineManager() as filter_mgr:
            filter_mgr.load(engine_path, {"Threads": 1, "Hash": 32}, Priority.BELOW_NORMAL)
            split = extract_middlegame_fens(
                player_name=player_name,
                games=games,
                seed=seed,
                engine_manager=filter_mgr,
                allow_single_game_split=allow_single_game_split,
            )
    else:
        split = extract_middlegame_fens(
            player_name=player_name,
            games=games,
            seed=seed,
            allow_single_game_split=allow_single_game_split,
        )

    if not split.train:
        raise ValueError(f"No eligible middlegame FENs extracted for '{player_name}'")

    resolved_study = study_name or f"mimic_{player_name.strip().lower().replace(' ', '_')}"
    warm_prior = eas.suggested_mimic_weights() if use_eas_warm_start else None
    tuner_cfg = TunerConfig(
        engine_path=Path(engine_path),
        study_name=resolved_study,
        work_dir=out_dir / "tuner_work",
        n_trials=n_trials,
        n_workers=n_workers,
        search_depth=search_depth,
        weight_names=weight_names,
        warm_start_weights=warm_prior,
        seed=seed,
    )

    tuning_res = run_tuning(
        config=tuner_cfg,
        train_samples=split.train,
        holdout_samples=split.holdout or None,
        on_event=on_event,
    )

    style_desc = (
        f"Emulated {player_name} (EAS={eas.eas_score:.1f}, "
        f"train_gap={tuning_res.best_train_loss_cp:.1f}cp)"
    )
    profile = build_custom_engine_profile(
        player_name=player_name,
        engine_path=engine_path,
        tuned_weights=tuning_res.best_weights,
        target_elo=target_elo,
        mode="emulator",
        style_summary=style_desc,
    )

    profile_path = out_dir / f"{profile.id}_profile.json"
    profile_path.write_text(
        json.dumps(profile.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return EmulatorOutput(
        player_name=player_name,
        eas_vector=eas,
        dataset_train_count=len(split.train),
        dataset_holdout_count=len(split.holdout),
        tuning_result=tuning_res,
        profile=profile,
        profile_path=str(profile_path),
    )


def run_mode2_player_repertoire(
    source_path: Path,
    player_name: str,
    output_bin: Path,
    output_pgn: Optional[Path] = None,
    min_tier: int = 0,
    max_games: Optional[int] = None,
    max_opening_ply: int = 24,
    min_count: int = 1,
    weight_scale: int = 10,
) -> RepertoireOutput:
    """Mode 2: Deduplicate player's opening lines by Zobrist hash and export frequency-weighted .bin book."""
    games = load_player_games(
        source_path=source_path,
        player_name=player_name,
        min_tier=min_tier,
        max_games=max_games,
    )
    if not games:
        raise ValueError(f"No games found for player '{player_name}' in {source_path}")

    tabiyas = extract_tabiya_stats(games, max_opening_ply=max_opening_ply, min_count=min_count)
    if not tabiyas:
        raise ValueError(f"No opening moves found for '{player_name}' within ply {max_opening_ply}")

    writer = PolyglotWriter()
    for stat in tabiyas:
        board = chess.Board(stat.fen)
        move = chess.Move.from_uci(stat.move_uci)
        if move in board.legal_moves:
            freq_weight = max(1, min(65535, stat.count * max(1, weight_scale)))
            writer.add_entry(board, move, weight=freq_weight)

    bin_path = Path(output_bin)
    entries_written = writer.write(bin_path)

    pgn_out_str: Optional[str] = None
    if output_pgn is not None:
        pgn_writer = PGNWriter(Path(output_pgn))
        for stat in tabiyas[:200]:
            game = chess.pgn.Game()
            game.headers["Event"] = f"{player_name} Player Repertoire"
            game.headers["Site"] = "DeepScout Mimic"
            game.headers["White"] = player_name
            game.headers["Black"] = "Repertoire Tabiya"
            game.headers["Result"] = "*"
            game.headers["SetUp"] = "1"
            game.headers["FEN"] = stat.fen
            board = chess.Board(stat.fen)
            move = chess.Move.from_uci(stat.move_uci)
            if move in board.legal_moves:
                node = game.add_variation(move)
                wr = f"{stat.win_rate * 100:.1f}%" if stat.win_rate is not None else "n/a"
                node.comment = f"count={stat.count} W/D/L={stat.wins}/{stat.draws}/{stat.losses} score={wr}"
                pgn_writer.write_game(game)
        pgn_out_str = str(Path(output_pgn))

    return RepertoireOutput(
        mode="player_repertoire",
        player_name=player_name,
        games_analyzed=len(games),
        tabiyas_selected=len(tabiyas),
        book_entries_written=entries_written,
        book_path=str(bin_path),
        pgn_path=pgn_out_str,
        top_tabiyas=tabiyas[:25],
    )


def _extract_opponent_counter_tabiyas(
    games: Sequence[GameRecord],
    max_opening_ply: int = 24,
    min_count: int = 1,
) -> List[TabiyaStat]:
    """
    Collect opponent-turn opening moves facing the target player, tracking the target
    player's win_rate so lowest win_rate entries identify the player's weakest tabiyas.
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

            # Opponent's turn = counter-repertoire move against the target player
            if board.turn != player_col:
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
        target_wr = (
            round((entry["wins"] + 0.5 * entry["draws"]) / scored, 4) if scored > 0 else None
        )
        stats.append(TabiyaStat(win_rate=target_wr, **entry))

    # Lowest target-player win rate first (best counter lines), breaking ties by higher count
    stats.sort(key=lambda s: (s.win_rate if s.win_rate is not None else 1.0, -s.count, s.ply))
    return stats


def run_mode3_anti_repertoire(
    source_path: Path,
    player_name: str,
    output_bin: Path,
    output_pgn: Optional[Path] = None,
    engine_path: Optional[Path] = None,
    engine_depth: int = 8,
    reply_depth: int = 6,
    move_style: SelectionStyle = "normal",
    target_elo: Optional[int] = None,
    min_tier: int = 0,
    max_games: Optional[int] = None,
    max_opening_ply: int = 24,
    min_count: int = 1,
    max_target_win_rate: float = 0.50,
    max_engine_probes: int = 50,
) -> RepertoireOutput:
    """
    Mode 3: Build a counter-repertoire targeting the player's lowest win-rate tabiyas.

    When engine_path is supplied, validates/enhances weak tabiyas using MoveSelector
    in 'normal', 'tricky' (!? narrow-defense traps), or 'brilliant' (!! sound sacrifices) style.
    """
    games = load_player_games(
        source_path=source_path,
        player_name=player_name,
        min_tier=min_tier,
        max_games=max_games,
    )
    if not games:
        raise ValueError(f"No games found for player '{player_name}' in {source_path}")

    all_counters = _extract_opponent_counter_tabiyas(
        games, max_opening_ply=max_opening_ply, min_count=min_count
    )
    weak_tabiyas = [
        t for t in all_counters if t.win_rate is not None and t.win_rate <= max_target_win_rate
    ]
    # If player won > max_target_win_rate in every scored line, fall back to lowest-scoring lines
    selected = weak_tabiyas if weak_tabiyas else all_counters[:max_engine_probes]
    if not selected:
        raise ValueError(f"No counter-repertoire tabiyas found for '{player_name}'")

    writer = PolyglotWriter()
    pgn_writer = PGNWriter(Path(output_pgn)) if output_pgn is not None else None

    mgr: Optional[EngineManager] = None
    if engine_path is not None:
        mgr = EngineManager()
        mgr.load(engine_path, {"Threads": 1, "Hash": 32}, Priority.BELOW_NORMAL)

    try:
        probed = 0
        for stat in selected:
            board = chess.Board(stat.fen)
            counter_move = chess.Move.from_uci(stat.move_uci)
            if counter_move not in board.legal_moves:
                continue

            # Weight inversely proportional to target player's win rate (lower target win rate -> higher book weight)
            wr = stat.win_rate if stat.win_rate is not None else 0.5
            anti_weight = max(10, min(65535, int(round((1.0 - wr) * 100.0 * stat.count))))
            writer.add_entry(board, counter_move, weight=anti_weight)

            engine_note = ""
            if mgr is not None and probed < max_engine_probes:
                probed += 1
                sel = select_styled_move(
                    analyzer=mgr,
                    board=board,
                    style=move_style,
                    depth=engine_depth,
                    reply_depth=reply_depth,
                    target_elo=target_elo,
                )
                eng_move = chess.Move.from_uci(sel.selected_move_uci)
                if eng_move in board.legal_moves:
                    boost = (
                        1.25
                        if sel.selected_tag in ("!?", "!!", "solid", "endgame", "gift", "swindle")
                        else 0.5
                    )
                    writer.add_entry(board, eng_move, weight=max(50, int(anti_weight * boost)))
                    tag_str = f" {sel.selected_tag}" if sel.selected_tag else ""
                    gap_str = f" reply_gap={sel.reply_gap_cp}cp" if sel.reply_gap_cp > 0 else ""
                    motif_str = f" motifs={','.join(sel.motifs)}" if sel.motifs else ""
                    engine_note = f" engine_{move_style}={sel.selected_move_san}{tag_str}{gap_str}{motif_str}"

            if pgn_writer is not None:
                game = chess.pgn.Game()
                game.headers["Event"] = f"Anti-{player_name} Counter-Repertoire"
                game.headers["Site"] = "DeepScout Mimic"
                game.headers["White"] = "Counter-Repertoire"
                game.headers["Black"] = player_name
                game.headers["Result"] = "*"
                game.headers["SetUp"] = "1"
                game.headers["FEN"] = stat.fen
                node = game.add_variation(counter_move)
                node.comment = (
                    f"target_win_rate={wr * 100:.1f}% count={stat.count}{engine_note}"
                )
                pgn_writer.write_game(game)
    finally:
        if mgr is not None:
            mgr.close()

    bin_path = Path(output_bin)
    entries_written = writer.write(bin_path)

    return RepertoireOutput(
        mode="anti_player_repertoire",
        player_name=player_name,
        games_analyzed=len(games),
        tabiyas_selected=len(selected),
        book_entries_written=entries_written,
        book_path=str(bin_path),
        pgn_path=str(Path(output_pgn)) if output_pgn is not None else None,
        top_tabiyas=selected[:25],
    )


def run_mode4_anti_emulator(
    source_path: Path,
    player_name: str,
    engine_path: Path,
    output_dir: Path,
    min_tier: int = 0,
    max_games: Optional[int] = None,
    target_elo: Optional[int] = None,
) -> AntiEmulatorOutput:
    """Mode 4: Invert target player's EAS style vector to build a neutralizing sparring profile."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    games = load_player_games(
        source_path=source_path,
        player_name=player_name,
        min_tier=min_tier,
        max_games=max_games,
    )
    if not games:
        raise ValueError(f"No games found for player '{player_name}' in {source_path}")

    eas = compute_eas_vector(player_name, games)
    inverted_all = eas.suggested_anti_weights()
    contempt = inverted_all.pop("Contempt", None)

    if eas.sac_appetite >= 55.0 or eas.positional_pressure >= 58.0:
        archetype = "Prophylactic Grinder"
    elif eas.trade_appetite >= 56.0 or eas.positional_pressure <= 45.0:
        archetype = "Sharp Attacking Challenger"
    else:
        archetype = "Balanced Counter-Puncher"
    style_desc = (
        f"Anti-{player_name} {archetype} "
        f"(EAS={eas.eas_score:.1f}, sac={eas.sac_appetite:.0f}, "
        f"press={eas.positional_pressure:.0f}, trade={eas.trade_appetite:.0f}, "
        f"conf={eas.sample_confidence:.2f})"
    )

    profile = build_custom_engine_profile(
        player_name=player_name,
        engine_path=engine_path,
        tuned_weights=inverted_all,
        target_elo=target_elo,
        mode="anti_emulator",
        style_summary=style_desc,
        contempt=contempt,
    )

    profile_path = out_dir / f"{profile.id}_profile.json"
    profile_path.write_text(
        json.dumps(profile.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return AntiEmulatorOutput(
        player_name=player_name,
        eas_vector=eas,
        inverted_weights=inverted_all,
        profile=profile,
        profile_path=str(profile_path),
    )


_YOURE_WELCOME_WEIGHTS: Dict[str, int] = {
    "Weight_Pawns": 100,
    "Weight_Mobility": 105,
    "Weight_Space": 100,
    "Weight_Threats": 105,
    "Weight_Passed": 105,
    "Weight_Initiative": 105,
    "Weight_KingAttack": 105,
    "Weight_KingDefense": 105,
    "Weight_Knights": 100,
    "Weight_Bishops": 100,
    "Weight_Trades": 95,
}

_SWINDLER_WEIGHTS: Dict[str, int] = {
    "Weight_Pawns": 90,
    "Weight_Mobility": 135,
    "Weight_Space": 115,
    "Weight_Threats": 160,
    "Weight_Passed": 130,
    "Weight_Initiative": 170,
    "Weight_KingAttack": 170,
    "Weight_KingDefense": 85,
    "Weight_Knights": 115,
    "Weight_Bishops": 125,
    "Weight_Trades": 25,
}


def run_persona_bot_preset(
    persona: Literal["youre_welcome", "swindler"],
    engine_path: Path,
    output_dir: Path,
    bot_color: BotColorFilter = "both",
    target_elo: Optional[int] = None,
    cat_and_mouse: bool = False,
    include_curated_book: bool = True,
    source_path: Optional[Path] = None,
    player_name: Optional[str] = None,
    min_tier: int = 0,
    max_games: int = 2000,
    export_pgn: bool = False,
) -> PersonaPresetOutput:
    """
    Build a ready-to-play 'You're Welcome Bot' or 'Swindler Bot' preset for DeepScout:
    1. Compiles a Trap-Bait & Gambit-Acceptor Polyglot .bin book (curated traps + optional DB comebacks).
    2. Exports a DeepScout custom_engines.json profile pairing SF_classical HCE weights, book_path, and move_style.
    """
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    book_bin = out_dir / f"{persona}_bait.bin"
    book_pgn = (out_dir / f"{persona}_bait.pgn") if export_pgn else None
    trap_book = build_trap_bait_book(
        output_bin=book_bin,
        output_pgn=book_pgn,
        persona=persona,
        bot_color=bot_color,
        include_curated=include_curated_book,
        source_path=source_path,
        player_name=player_name,
        min_tier=min_tier,
        max_games=max_games,
    )

    if persona == "youre_welcome":
        weights = dict(_YOURE_WELCOME_WEIGHTS)
        contempt = 10
        display_name = "SF Classical (You're Welcome Bot)"
        icon = "🎁"
        desc = (
            "Accepts gambits & walks into your opening traps (+1.3 to +3.5), "
            "then latches into tough resistance so you must earn the win"
        )
    else:
        weights = dict(_SWINDLER_WEIGHTS)
        contempt = 50
        display_name = "SF Classical (Swindler Bot)"
        icon = "🎩"
        desc = (
            "Grants poisoned, queens-on advantages, then refuses trades (Weight_Trades=25) "
            "and hunts narrow-defense traps & stalemate swindles"
        )
    if cat_and_mouse:
        desc += " [Cat & Mouse re-arm enabled]"

    profile = build_custom_engine_profile(
        player_name=persona,
        engine_path=engine_path,
        tuned_weights=weights,
        target_elo=target_elo,
        mode="persona",
        style_summary=desc,
        contempt=contempt,
        profile_id_override=f"persona_{persona}",
        display_name_override=display_name,
        icon_override=icon,
        book_path=str(book_bin.resolve()),
        move_style=persona,
        cat_and_mouse=cat_and_mouse,
    )

    profile_path = out_dir / f"{profile.id}_profile.json"
    profile_path.write_text(
        json.dumps(profile.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return PersonaPresetOutput(
        persona=persona,
        trap_book=trap_book,
        profile=profile,
        profile_path=str(profile_path),
    )
