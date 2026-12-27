"""deepscout_mimic — Companion HCE engine-tuning and repertoire module for DeepScout Chess."""

from deepscout_mimic.config import AnalysisConfig, Perspective, Preset, Priority, SystemResources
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
    "EngineManager",
    "EngineUCISchema",
    "PGNWriter",
    "Perspective",
    "PolyglotWriter",
    "Preset",
    "Priority",
    "RepertoireWorker",
    "SystemResources",
    "UCIOptionSpec",
    "WorkerResult",
    "enforce_komodo_mutex",
    "format_ply_for_display",
    "generate_analysis_plies",
    "inspect_engine",
    "inspect_loaded_engine",
    "move_to_ply",
    "parse_uci_option_line",
    "ply_to_move",
    "should_analyze_position",
]
