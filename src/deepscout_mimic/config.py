"""Headless analysis and resource configuration for deepscout_mimic."""

from dataclasses import dataclass, field
from enum import Enum
import os
from pathlib import Path
from typing import Any, Dict, Optional

import psutil


class Perspective(Enum):
    WHITE = "white"
    BLACK = "black"


class Preset(Enum):
    QUICK_SCAN = "Quick Scan"
    DEEP_PREP = "Deep Prep"
    BLITZ_REPERTOIRE = "Blitz Repertoire"
    CUSTOM = "Custom"


class Priority(Enum):
    LOW = "Low"
    BELOW_NORMAL = "Below Normal"
    NORMAL = "Normal"


# (skip, increment, max_move, extension, candidates, tolerance, depth_limit, time_limit)
PRESET_VALUES = {
    Preset.QUICK_SCAN: (0, 10, 20, 3, 1, 200, 12, 1.0),
    Preset.DEEP_PREP: (0, 5, 30, 8, 2, 75, 20, 5.0),
    Preset.BLITZ_REPERTOIRE: (0, 7, 24, 5, 1, 150, 16, 2.0),
}


@dataclass
class SystemResources:
    """Detected hardware resources using DeepScout's 2-thread OS/UI safety ceiling."""

    total_cores: int = 4
    total_ram_gb: float = 8.0
    available_cores: int = 2
    available_ram_gb: float = 4.0
    recommended_workers: int = 1
    threads_per_worker: int = 1
    hash_per_worker: int = 128

    @classmethod
    def detect(
        cls,
        reserve_cores: int = 2,
        reserve_ram_gb: float = 4.0,
        max_workers: Optional[int] = None,
    ) -> "SystemResources":
        total_cores = os.cpu_count() or 4
        total_ram_gb = psutil.virtual_memory().total / (1024**3)

        available_cores = max(1, total_cores - reserve_cores)
        available_ram_gb = max(1.0, total_ram_gb - reserve_ram_gb)

        max_workers_by_ram = max(1, int(available_ram_gb / 0.25))
        recommended_workers = min(available_cores, max_workers_by_ram)
        if max_workers is not None and max_workers > 0:
            recommended_workers = min(recommended_workers, max_workers)
        recommended_workers = max(1, recommended_workers)

        # Single-threaded workers scale linearly across independent FENs/games.
        threads_per_worker = 1
        hash_per_worker = max(64, int((available_ram_gb * 1024) / recommended_workers * 0.5))
        hash_per_worker = min(hash_per_worker, 1024)

        return cls(
            total_cores=total_cores,
            total_ram_gb=round(total_ram_gb, 1),
            available_cores=available_cores,
            available_ram_gb=round(available_ram_gb, 1),
            recommended_workers=recommended_workers,
            threads_per_worker=threads_per_worker,
            hash_per_worker=hash_per_worker,
        )

    def summary(self) -> str:
        return f"{self.total_cores} cores, {self.total_ram_gb}GB RAM"


@dataclass
class AnalysisConfig:
    """Configuration for headless interval/tabiya repertoire analysis."""

    engine_path: Path = field(default_factory=Path)
    engine_name: str = "Unknown Engine"
    uci_options: Dict[str, Any] = field(default_factory=dict)

    input_pgn: Path = field(default_factory=Path)
    output_pgn: Optional[Path] = None
    output_bin: Optional[Path] = None
    pgn_enabled: bool = True
    bin_enabled: bool = True
    split_size_mb: int = 10

    perspective: Perspective = Perspective.WHITE

    skip_first: int = 0
    increment: int = 7
    max_move: int = 24
    extension: int = 5

    candidates: int = 1
    tolerance: int = 150
    depth_limit: int = 16
    time_limit: float = 2.0

    num_workers: int = 0
    priority: Priority = Priority.BELOW_NORMAL
    preset: Preset = Preset.BLITZ_REPERTOIRE

    CONSTRAINTS = {
        "skip_first": (0, 20),
        "increment": (1, 15),
        "max_move": (2, 60),
        "extension": (1, 12),
        "candidates": (1, 5),
        "tolerance": (0, 500),
        "depth_limit": (0, 30),
        "time_limit": (0.0, 30.0),
        "split_size_mb": (1, 50),
        "num_workers": (0, 32),
    }

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        for param, (min_val, max_val) in self.CONSTRAINTS.items():
            value = getattr(self, param)
            clamped = max(min_val, min(max_val, value))
            setattr(self, param, type(value)(clamped))

        if not self.pgn_enabled and not self.bin_enabled:
            self.pgn_enabled = True

        if self.depth_limit == 0 and self.time_limit == 0.0:
            self.depth_limit = 16

    def get_effective_workers(self, resources: SystemResources) -> int:
        if self.num_workers <= 0:
            return resources.recommended_workers
        return self.num_workers

    def get_worker_uci_options(self, resources: SystemResources) -> Dict[str, Any]:
        workers = self.get_effective_workers(resources)
        options = self.uci_options.copy()
        if "Hash" in options:
            options["Hash"] = max(16, int(options["Hash"]) // workers)
        else:
            options["Hash"] = resources.hash_per_worker

        if "Threads" in options:
            options["Threads"] = max(1, int(options["Threads"]) // workers)
        else:
            options["Threads"] = resources.threads_per_worker
        return options

    def get_search_limit_display(self) -> str:
        parts = []
        if self.depth_limit > 0:
            parts.append(f"d{self.depth_limit}")
        if self.time_limit > 0:
            parts.append(f"{self.time_limit}s")
        if len(parts) == 2:
            return f"{parts[0]} or {parts[1]}"
        if len(parts) == 1:
            return parts[0]
        return "unlimited"

    def apply_preset(self, preset: Preset) -> None:
        if preset == Preset.CUSTOM:
            self.preset = preset
            return
        values = PRESET_VALUES.get(preset)
        if values:
            (
                self.skip_first,
                self.increment,
                self.max_move,
                self.extension,
                self.candidates,
                self.tolerance,
                self.depth_limit,
                self.time_limit,
            ) = values
            self.preset = preset
            self.validate()
