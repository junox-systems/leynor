"""Value objects and error types for sandboxed execution."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

MONTY = "monty"

Runtime = str

ErrorKind = Literal[
    "syntax",
    "runtime",
    "timeout",
    "memory",
    "limit",
    "capability",
    "backend",
]


class UnsupportedRuntime(ValueError):
    """Raised when no backend is configured for the requested runtime."""


@dataclass(frozen=True, slots=True)
class ExecLimits:
    """Resource and wall-clock caps enforced on every sandbox execution."""

    max_duration_s: float = 5.0
    max_memory_bytes: int = 32 * 1024 * 1024
    max_suspensions: int = 200
    max_recursion_depth: int = 200
    max_stdout_bytes: int = 64 * 1024
    max_sleep_s: float = 0.0
    wall_timeout_s: float = 30.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_duration_s) or self.max_duration_s <= 0:
            raise ValueError("max_duration_s must be finite and positive")
        if self.max_memory_bytes <= 0:
            raise ValueError("max_memory_bytes must be positive")
        if self.max_suspensions < 0:
            raise ValueError("max_suspensions must be >= 0")
        if self.max_recursion_depth <= 0:
            raise ValueError("max_recursion_depth must be positive")
        if self.max_stdout_bytes < 0:
            raise ValueError("max_stdout_bytes must be >= 0")
        if not math.isfinite(self.max_sleep_s) or self.max_sleep_s < 0:
            raise ValueError("max_sleep_s must be finite and >= 0")
        if not math.isfinite(self.wall_timeout_s) or self.wall_timeout_s <= 0:
            raise ValueError("wall_timeout_s must be finite and positive")


@dataclass(frozen=True, slots=True)
class ExecSpec:
    """Input specification for a single sandboxed execution."""

    code: str
    runtime: Runtime = MONTY
    inputs: Mapping[str, Any] = field(default_factory=dict)
    host_fns: Mapping[str, Callable[..., Any]] = field(default_factory=dict)
    files_in: Mapping[str, bytes] = field(default_factory=dict)
    limits: ExecLimits = field(default_factory=ExecLimits)


@dataclass(frozen=True, slots=True)
class ExecResult:
    """Structured outcome from a sandboxed execution."""

    ok: bool
    value: Any = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    error_kind: ErrorKind | None = None
    duration_ms: float = 0.0
    backend: str = ""
