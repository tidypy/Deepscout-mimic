"""Headless UCI option schema introspection and Komodo mutex guardrails (zero Qt)."""

from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Set

import chess.engine
from pydantic import BaseModel, Field

SKIP_OPTIONS: Set[str] = {"Ponder", "UCI_Chess960", "UCI_ShowWDL"}
RESOURCE_OPTIONS: Set[str] = {
    "Hash",
    "Threads",
    "SyzygyPath",
    "SyzygyProbeDepth",
    "Syzygy50MoveRule",
    "SyzygyProbeLimit",
}


class UCIOptionSpec(BaseModel):
    """Normalized UCI option metadata."""

    name: str
    type: Literal["spin", "check", "combo", "string", "button"]
    default: Any = None
    min: Optional[int] = None
    max: Optional[int] = None
    var: List[str] = Field(default_factory=list)

    @property
    def is_tunable_weight(self) -> bool:
        return self.type == "spin" and self.name.startswith("Weight_")


class EngineUCISchema(BaseModel):
    """Complete introspected UCI schema for an engine binary."""

    engine_name: str
    engine_author: str = ""
    engine_path: Optional[str] = None
    options: Dict[str, UCIOptionSpec] = Field(default_factory=dict)

    def tunable_weight_options(self) -> Dict[str, UCIOptionSpec]:
        """Return all Weight_* spin options exposed for style tuning."""
        return {k: v for k, v in self.options.items() if v.is_tunable_weight}

    def resource_options(self) -> Dict[str, UCIOptionSpec]:
        return {
            k: v
            for k, v in self.options.items()
            if k in RESOURCE_OPTIONS and v.type != "button"
        }

    def behavior_options(self) -> Dict[str, UCIOptionSpec]:
        return {
            k: v
            for k, v in self.options.items()
            if k not in RESOURCE_OPTIONS
            and k not in SKIP_OPTIONS
            and v.type != "button"
        }


def parse_uci_option_line(line: str) -> Optional[UCIOptionSpec]:
    """Fault-tolerantly parse a raw 'option name ... type ...' UCI line."""
    text = line.strip()
    if not text.startswith("option name ") or " type " not in text:
        return None

    name_part, rest_part = text.split(" type ", 1)
    name = name_part[len("option name ") :].strip()
    if not name:
        return None

    parts = rest_part.split()
    if not parts:
        return None

    opt_type = parts[0].lower()
    if opt_type not in {"spin", "check", "combo", "string", "button"}:
        return None

    default_raw: Optional[str] = None
    min_val: Optional[int] = None
    max_val: Optional[int] = None
    var_list: List[str] = []

    tokens = parts[1:]
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx].lower()
        if tok == "default" and idx + 1 <= len(tokens):
            default_parts: List[str] = []
            idx += 1
            while idx < len(tokens) and tokens[idx].lower() not in {"min", "max", "var"}:
                default_parts.append(tokens[idx])
                idx += 1
            default_raw = " ".join(default_parts) if default_parts else ""
            if default_raw == "<empty>":
                default_raw = ""
            continue
        if tok == "min" and idx + 1 < len(tokens):
            try:
                min_val = int(tokens[idx + 1])
            except ValueError:
                pass
            idx += 2
            continue
        if tok == "max" and idx + 1 < len(tokens):
            try:
                max_val = int(tokens[idx + 1])
            except ValueError:
                pass
            idx += 2
            continue
        if tok == "var" and idx + 1 < len(tokens):
            var_parts: List[str] = []
            idx += 1
            while idx < len(tokens) and tokens[idx].lower() != "var":
                var_parts.append(tokens[idx])
                idx += 1
            if var_parts:
                var_list.append(" ".join(var_parts))
            continue
        idx += 1

    default_val: Any = default_raw
    if opt_type == "spin":
        if default_raw is not None:
            try:
                default_val = int(float(default_raw))
            except ValueError:
                default_val = 0
        else:
            default_val = 0
    elif opt_type == "check":
        if default_raw is not None:
            default_val = default_raw.lower() in {"true", "1", "yes", "on"}
        else:
            default_val = False
    elif opt_type == "button":
        default_val = None

    return UCIOptionSpec(
        name=name,
        type=opt_type,  # type: ignore[arg-type]
        default=default_val,
        min=min_val,
        max=max_val,
        var=var_list,
    )


def inspect_loaded_engine(
    engine: chess.engine.SimpleEngine,
    engine_path: Optional[Path] = None,
) -> EngineUCISchema:
    """Extract EngineUCISchema directly from an open SimpleEngine instance."""
    options: Dict[str, UCIOptionSpec] = {}
    for opt in engine.options.values():
        opt_type = opt.type.lower()
        if opt_type not in {"spin", "check", "combo", "string", "button"}:
            continue
        default_val = "" if opt.default == "<empty>" else opt.default
        options[opt.name] = UCIOptionSpec(
            name=opt.name,
            type=opt_type,  # type: ignore[arg-type]
            default=default_val,
            min=int(opt.min) if opt.min is not None else None,
            max=int(opt.max) if opt.max is not None else None,
            var=list(opt.var) if opt.var else [],
        )

    fallback_name = Path(engine_path).stem if engine_path else "Unknown Engine"
    return EngineUCISchema(
        engine_name=engine.id.get("name", fallback_name),
        engine_author=engine.id.get("author", ""),
        engine_path=str(engine_path) if engine_path else None,
        options=options,
    )


def inspect_engine(engine_path: Path) -> EngineUCISchema:
    """Spawn an engine binary, introspect its full UCI option schema, and close cleanly."""
    resolved = Path(engine_path)
    if not resolved.is_file():
        raise FileNotFoundError(f"Engine binary not found: {resolved}")

    engine = chess.engine.SimpleEngine.popen_uci(str(resolved))
    try:
        return inspect_loaded_engine(engine, engine_path=resolved)
    finally:
        try:
            engine.quit()
        except (chess.engine.EngineError, chess.engine.EngineTerminatedError, OSError):
            pass


def enforce_komodo_mutex(
    options: Dict[str, Any],
    schema: Optional[EngineUCISchema] = None,
    priority_rule: Literal["armageddon", "mcts_personality"] = "armageddon",
) -> Dict[str, Any]:
    """
    Sanitize UCI options and enforce Komodo Dragon's mutually exclusive 'Larry's Rules'.

    Rules:
    - If 'Armageddon' != 'Off' and priority_rule == 'armageddon':
      forces 'Use MCTS' = False and 'Personality' = 'Default'.
    - If 'Use MCTS' is True or 'Personality' != 'Default' (and priority_rule == 'mcts_personality'
      or 'Armageddon' == 'Off'):
      forces 'Armageddon' = 'Off'.
    - When schema is provided, clamps spin values to [min, max] and validates combo choices.
    """
    cleaned: Dict[str, Any] = dict(options)

    if schema is not None:
        for name in list(cleaned.keys()):
            spec = schema.options.get(name)
            if spec is None:
                continue
            val = cleaned[name]
            if spec.type == "spin":
                int_val = int(val)
                if spec.min is not None:
                    int_val = max(spec.min, int_val)
                if spec.max is not None:
                    int_val = min(spec.max, int_val)
                cleaned[name] = int_val
            elif spec.type == "check":
                if isinstance(val, str):
                    cleaned[name] = val.lower() in {"true", "1", "yes", "on"}
                else:
                    cleaned[name] = bool(val)
            elif spec.type == "combo" and spec.var:
                if str(val) not in spec.var and spec.default in spec.var:
                    cleaned[name] = spec.default

    has_komodo_triad = (
        {"Use MCTS", "Armageddon", "Personality"}.issubset(cleaned.keys())
        or (
            schema is not None
            and {"Use MCTS", "Armageddon", "Personality"}.issubset(schema.options.keys())
        )
    )

    if has_komodo_triad:
        mcts_raw = cleaned.get("Use MCTS", False)
        mcts_on = (
            mcts_raw.lower() in {"true", "1", "yes", "on"}
            if isinstance(mcts_raw, str)
            else bool(mcts_raw)
        )
        arma_text = str(cleaned.get("Armageddon", "Off"))
        pers_text = str(cleaned.get("Personality", "Default"))

        if priority_rule == "armageddon" and arma_text != "Off":
            if mcts_on or "Use MCTS" in cleaned:
                cleaned["Use MCTS"] = False
            if pers_text != "Default" or "Personality" in cleaned:
                cleaned["Personality"] = "Default"
        elif mcts_on or pers_text != "Default":
            if arma_text != "Off" or "Armageddon" in cleaned:
                cleaned["Armageddon"] = "Off"

    return cleaned
