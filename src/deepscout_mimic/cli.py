"""Standalone CLI & JSON-lines sidecar entrypoint for deepscout-mimic Modes 1-4 & Persona Bots."""

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

from deepscout_mimic.modes import (
    run_mode1_player_emulator,
    run_mode2_player_repertoire,
    run_mode3_anti_repertoire,
    run_mode4_anti_emulator,
    run_persona_bot_preset,
)
from deepscout_mimic.move_selector import select_move_for_fen
from deepscout_mimic.trap_book import build_trap_bait_book
from deepscout_mimic.uci_inspector import inspect_engine

_ALL_STYLES = [
    "normal",
    "tricky",
    "brilliant",
    "solid",
    "endgame",
    "youre_welcome",
    "swindler",
]


def _emit_json_line(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, allow_nan=False, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deepscout-mimic",
        description="DeepScout Mimic: 4-mode HCE player emulator, repertoire builder, & persona sparring bots.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Mode 1: Player Emulator
    p1 = sub.add_parser("emulator", help="Mode 1: Tune SF_classical weights to mimic a player.")
    p1.add_argument("--source", type=Path, required=True, help="Copied DeepScout .sqlite/.lcdb or .pgn file.")
    p1.add_argument("--player", type=str, required=True, help="Target player name.")
    p1.add_argument("--engine", type=Path, required=True, help="Path to patched sf_classical_mimic.exe.")
    p1.add_argument("--output-dir", type=Path, required=True, help="Directory for profile JSON & tuner study.")
    p1.add_argument("--study-name", type=str, default=None)
    p1.add_argument("--min-tier", type=int, default=0)
    p1.add_argument("--max-games", type=int, default=None)
    p1.add_argument("--trials", type=int, default=40)
    p1.add_argument("--workers", type=int, default=0)
    p1.add_argument("--depth", type=int, default=7)
    p1.add_argument("--elo", type=int, default=None, help="Optional post-tuning UCI_Elo cap (1350-2850).")
    p1.add_argument("--weights", nargs="+", default=None, help="Optional subset of Weight_* options to tune.")
    p1.add_argument("--engine-filter", action="store_true", help="Enable shallow engine ambiguity FEN filter.")
    p1.add_argument("--seed", type=int, default=42)
    p1.add_argument("--json", action="store_true", help="Emit strict JSON output for IPC/sidecar callers.")

    # Mode 2: Player Repertoire
    p2 = sub.add_parser("repertoire", help="Mode 2: Export frequency-weighted Polyglot .bin player book.")
    p2.add_argument("--source", type=Path, required=True)
    p2.add_argument("--player", type=str, required=True)
    p2.add_argument("--output-bin", type=Path, required=True)
    p2.add_argument("--output-pgn", type=Path, default=None)
    p2.add_argument("--min-tier", type=int, default=0)
    p2.add_argument("--max-games", type=int, default=None)
    p2.add_argument("--max-ply", type=int, default=24)
    p2.add_argument("--min-count", type=int, default=1)
    p2.add_argument("--json", action="store_true")

    # Mode 3: Anti-Player Repertoire
    p3 = sub.add_parser("anti-repertoire", help="Mode 3: Export counter-repertoire targeting weak tabiyas.")
    p3.add_argument("--source", type=Path, required=True)
    p3.add_argument("--player", type=str, required=True)
    p3.add_argument("--output-bin", type=Path, required=True)
    p3.add_argument("--output-pgn", type=Path, default=None)
    p3.add_argument("--engine", type=Path, default=None, help="Optional UCI engine to reinforce counter lines.")
    p3.add_argument("--depth", type=int, default=8)
    p3.add_argument("--reply-depth", type=int, default=6)
    p3.add_argument("--style", choices=_ALL_STYLES, default="normal")
    p3.add_argument("--elo", type=int, default=None, help="Optional target Elo scaling for tricky concession budget.")
    p3.add_argument("--min-tier", type=int, default=0)
    p3.add_argument("--max-games", type=int, default=None)
    p3.add_argument("--max-ply", type=int, default=24)
    p3.add_argument("--min-count", type=int, default=1)
    p3.add_argument("--max-win-rate", type=float, default=0.50)
    p3.add_argument("--json", action="store_true")

    # Mode 4: Anti-Player Emulator
    p4 = sub.add_parser("anti-emulator", help="Mode 4: Invert player's EAS vector into neutralizing profile.")
    p4.add_argument("--source", type=Path, required=True)
    p4.add_argument("--player", type=str, required=True)
    p4.add_argument("--engine", type=Path, required=True)
    p4.add_argument("--output-dir", type=Path, required=True)
    p4.add_argument("--min-tier", type=int, default=0)
    p4.add_argument("--max-games", type=int, default=None)
    p4.add_argument("--elo", type=int, default=None)
    p4.add_argument("--json", action="store_true")

    # Utility: Inspect UCI
    p5 = sub.add_parser("inspect-uci", help="Introspect a UCI engine binary and list tunable Weight_* options.")
    p5.add_argument("--engine", type=Path, required=True)
    p5.add_argument("--json", action="store_true")

    # Utility: Styled Root Move Selector (7 styles including youre_welcome & swindler)
    p6 = sub.add_parser(
        "select-move",
        help="Select a normal, tricky (!?), brilliant (!!), solid, endgame, youre_welcome, or swindler move.",
    )
    p6.add_argument("--fen", type=str, required=True)
    p6.add_argument("--engine", type=Path, required=True)
    p6.add_argument("--style", choices=_ALL_STYLES, default="tricky")
    p6.add_argument("--depth", type=int, default=10)
    p6.add_argument("--reply-depth", type=int, default=6)
    p6.add_argument("--multipv", type=int, default=4)
    p6.add_argument("--elo", type=int, default=None)
    p6.add_argument("--gift-used", action="store_true", help="Indicate Phase 1 gift was already used (locks snap-back).")
    p6.add_argument("--cat-and-mouse", action="store_true", help="Re-arm gift phase if bot climbs >= +2.5 ahead.")
    p6.add_argument("--book", type=Path, default=None, help="Optional Trap-Bait Polyglot .bin book for Phase 1.")
    p6.add_argument("--json", action="store_true")

    # Utility: Trap-Bait & Comeback Book Builder
    p7 = sub.add_parser("trap-book", help="Build a Trap-Bait & Gambit-Acceptor Polyglot .bin book.")
    p7.add_argument("--output-bin", type=Path, required=True)
    p7.add_argument("--output-pgn", type=Path, default=None)
    p7.add_argument("--persona", choices=["youre_welcome", "swindler", "both"], default="both")
    p7.add_argument("--bot-color", choices=["white", "black", "both"], default="both")
    p7.add_argument("--no-curated", action="store_true", help="Disable built-in curated gambit/trap seed lines.")
    p7.add_argument("--source", type=Path, default=None, help="Optional .sqlite/.pgn to mine opening comeback lines.")
    p7.add_argument("--player", type=str, default=None)
    p7.add_argument("--min-tier", type=int, default=0)
    p7.add_argument("--max-games", type=int, default=2000)
    p7.add_argument("--json", action="store_true")

    # Turn-key Persona Bot Preset (You're Welcome Bot / Swindler Bot)
    p8 = sub.add_parser(
        "persona-preset",
        help="Export a complete 'You're Welcome Bot' or 'Swindler Bot' DeepScout profile + Trap-Bait .bin book.",
    )
    p8.add_argument("--persona", choices=["youre_welcome", "swindler"], required=True)
    p8.add_argument("--engine", type=Path, required=True)
    p8.add_argument("--output-dir", type=Path, required=True)
    p8.add_argument("--bot-color", choices=["white", "black", "both"], default="both")
    p8.add_argument("--elo", type=int, default=None)
    p8.add_argument("--cat-and-mouse", action="store_true")
    p8.add_argument("--no-curated", action="store_true")
    p8.add_argument("--source", type=Path, default=None, help="Optional .sqlite/.pgn to mine comeback lines into book.")
    p8.add_argument("--player", type=str, default=None)
    p8.add_argument("--min-tier", type=int, default=0)
    p8.add_argument("--max-games", type=int, default=2000)
    p8.add_argument("--export-pgn", action="store_true")
    p8.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "emulator":
        on_event = _emit_json_line if args.json else None
        out = run_mode1_player_emulator(
            source_path=args.source,
            player_name=args.player,
            engine_path=args.engine,
            output_dir=args.output_dir,
            study_name=args.study_name,
            min_tier=args.min_tier,
            max_games=args.max_games,
            n_trials=args.trials,
            n_workers=args.workers,
            search_depth=args.depth,
            target_elo=args.elo,
            weight_names=args.weights,
            use_engine_ambiguity_filter=args.engine_filter,
            seed=args.seed,
            on_event=on_event,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": out.model_dump(mode="json")})
        else:
            print(
                f"[Mode 1] {out.player_name} | EAS={out.eas_vector.eas_score:.1f} | "
                f"best_gap={out.tuning_result.best_train_loss_cp:.2f}cp -> {out.profile_path}"
            )
        return 0

    if args.command == "repertoire":
        out = run_mode2_player_repertoire(
            source_path=args.source,
            player_name=args.player,
            output_bin=args.output_bin,
            output_pgn=args.output_pgn,
            min_tier=args.min_tier,
            max_games=args.max_games,
            max_opening_ply=args.max_ply,
            min_count=args.min_count,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": out.model_dump(mode="json")})
        else:
            print(
                f"[Mode 2] {out.player_name} | {out.book_entries_written} entries -> {out.book_path}"
            )
        return 0

    if args.command == "anti-repertoire":
        out = run_mode3_anti_repertoire(
            source_path=args.source,
            player_name=args.player,
            output_bin=args.output_bin,
            output_pgn=args.output_pgn,
            engine_path=args.engine,
            engine_depth=args.depth,
            reply_depth=args.reply_depth,
            move_style=args.style,
            target_elo=args.elo,
            min_tier=args.min_tier,
            max_games=args.max_games,
            max_opening_ply=args.max_ply,
            min_count=args.min_count,
            max_target_win_rate=args.max_win_rate,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": out.model_dump(mode="json")})
        else:
            print(
                f"[Mode 3] Anti-{out.player_name} | {out.book_entries_written} entries -> {out.book_path}"
            )
        return 0

    if args.command == "anti-emulator":
        out = run_mode4_anti_emulator(
            source_path=args.source,
            player_name=args.player,
            engine_path=args.engine,
            output_dir=args.output_dir,
            min_tier=args.min_tier,
            max_games=args.max_games,
            target_elo=args.elo,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": out.model_dump(mode="json")})
        else:
            print(
                f"[Mode 4] Anti-{out.player_name} | target EAS={out.eas_vector.eas_score:.1f} -> {out.profile_path}"
            )
        return 0

    if args.command == "inspect-uci":
        schema = inspect_engine(args.engine)
        if args.json:
            _emit_json_line({"type": "result", "data": schema.model_dump(mode="json")})
        else:
            weights = sorted(schema.tunable_weight_options().keys())
            print(f"{schema.engine_name} | {len(weights)} tunable weights: {', '.join(weights)}")
        return 0

    if args.command == "select-move":
        sel = select_move_for_fen(
            engine_path=args.engine,
            fen=args.fen,
            style=args.style,
            depth=args.depth,
            reply_depth=args.reply_depth,
            multipv=args.multipv,
            target_elo=args.elo,
            gift_used=args.gift_used,
            cat_and_mouse=args.cat_and_mouse,
            book_path=args.book,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": sel.model_dump(mode="json")})
        else:
            tag = f" {sel.selected_tag}" if sel.selected_tag else ""
            print(
                f"[{sel.style}/{sel.phase}] {sel.selected_move_san}{tag} ({sel.selected_move_uci}) | "
                f"gift_used_after={sel.gift_used_after} | concession={sel.eval_concession_cp}cp | "
                f"reply_gap={sel.reply_gap_cp}cp | motifs={sel.motifs}"
            )
        return 0

    if args.command == "trap-book":
        tb = build_trap_bait_book(
            output_bin=args.output_bin,
            output_pgn=args.output_pgn,
            persona=args.persona,
            bot_color=args.bot_color,
            include_curated=not args.no_curated,
            source_path=args.source,
            player_name=args.player,
            min_tier=args.min_tier,
            max_games=args.max_games,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": tb.model_dump(mode="json")})
        else:
            print(
                f"[TrapBook:{tb.persona}] curated={tb.curated_lines_included} "
                f"mined={tb.comeback_games_mined} entries={tb.book_entries_written} -> {tb.book_path}"
            )
        return 0

    if args.command == "persona-preset":
        preset = run_persona_bot_preset(
            persona=args.persona,
            engine_path=args.engine,
            output_dir=args.output_dir,
            bot_color=args.bot_color,
            target_elo=args.elo,
            cat_and_mouse=args.cat_and_mouse,
            include_curated_book=not args.no_curated,
            source_path=args.source,
            player_name=args.player,
            min_tier=args.min_tier,
            max_games=args.max_games,
            export_pgn=args.export_pgn,
        )
        if args.json:
            _emit_json_line({"type": "result", "data": preset.model_dump(mode="json")})
        else:
            print(
                f"[Persona:{preset.persona}] {preset.profile.name} | "
                f"book_entries={preset.trap_book.book_entries_written} -> {preset.profile_path}"
            )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
