"""deepscout_mimic — Companion HCE engine-tuning and repertoire module for DeepScout Chess."""

from deepscout_mimic.config import AnalysisConfig, Perspective, Preset, Priority, SystemResources
from deepscout_mimic.duckdb_source import (
    DatasetSplit,
    EASStyleVector,
    GameRecord,
    MiddlegameSample,
    TabiyaStat,
    compute_eas_vector,
    decode_xpv_to_moves,
    extract_middlegame_fens,
    extract_tabiya_stats,
    load_player_games,
    load_player_games_from_pgn,
    load_player_games_from_sqlite,
)
from deepscout_mimic.engine_manager import AnalysisResult, EngineManager
from deepscout_mimic.pgn_writer import AnalyzedGame, PGNWriter
from deepscout_mimic.ply_utils import (
    format_ply_for_display,
    generate_analysis_plies,
    move_to_ply,
    ply_to_move,
    should_analyze_position,
)
from deepscout_mimic.polyglot_writer import PolyglotWriter
from deepscout_mimic.repertoire_worker import RepertoireWorker, WorkerResult
from deepscout_mimic.tuner import (
    CustomEngineProfile,
    EvalSummary,
    TunerConfig,
    TuningResult,
    build_custom_engine_profile,
    clamp_score_cp,
    compute_position_gap_cp,
    ensure_finite_float,
    evaluate_fen_batch,
    run_tuning,
    sanitize_user_attrs,
)
from deepscout_mimic.uci_inspector import (
    EngineUCISchema,
    UCIOptionSpec,
    enforce_komodo_mutex,
    inspect_engine,
    inspect_loaded_engine,
    parse_uci_option_line,
)

__version__ = "0.1.0"

__all__ = [
    "AnalysisConfig",
    "AnalysisResult",
    "AnalyzedGame",
    "CustomEngineProfile",
    "DatasetSplit",
    "EASStyleVector",
    "EngineManager",
    "EngineUCISchema",
    "EvalSummary",
    "GameRecord",
    "MiddlegameSample",
    "PGNWriter",
    "Perspective",
    "PolyglotWriter",
    "Preset",
    "Priority",
    "RepertoireWorker",
    "SystemResources",
    "TabiyaStat",
    "TunerConfig",
    "TuningResult",
    "UCIOptionSpec",
    "WorkerResult",
    "build_custom_engine_profile",
    "clamp_score_cp",
    "compute_eas_vector",
    "compute_position_gap_cp",
    "decode_xpv_to_moves",
    "enforce_komodo_mutex",
    "ensure_finite_float",
    "evaluate_fen_batch",
    "extract_middlegame_fens",
    "extract_tabiya_stats",
    "format_ply_for_display",
    "generate_analysis_plies",
    "inspect_engine",
    "inspect_loaded_engine",
    "load_player_games",
    "load_player_games_from_pgn",
    "load_player_games_from_sqlite",
    "move_to_ply",
    "parse_uci_option_line",
    "ply_to_move",
    "run_tuning",
    "sanitize_user_attrs",
    "should_analyze_position",
]
