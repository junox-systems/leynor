"""Facade for running code inside a configured sandbox backend."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Any

from django.conf import settings
from django.utils.module_loading import import_string

from apps.sandbox.backends import SandboxBackend
from apps.sandbox.types import (
    MONTY,
    ExecLimits,
    ExecResult,
    ExecSpec,
    Runtime,
    UnsupportedRuntime,
)

DEFAULT_SANDBOX_BACKENDS: dict[str, str] = {
    MONTY: "apps.sandbox.backends.MontyBackend",
}

_CACHE_LOCK = threading.Lock()
_BACKEND_CACHE: dict[tuple[str, str], SandboxBackend] = {}


def get_backend(runtime: Runtime = MONTY) -> SandboxBackend:
    """Resolve and cache the configured backend for `runtime`."""
    configured = getattr(settings, "SANDBOX_BACKENDS", DEFAULT_SANDBOX_BACKENDS)
    dotted_path = configured.get(runtime)
    if not dotted_path:
        raise UnsupportedRuntime(f"No sandbox backend configured for runtime {runtime!r}.")
    cache_key = (runtime, dotted_path)
    with _CACHE_LOCK:
        backend = _BACKEND_CACHE.get(cache_key)
        if backend is None:
            cls = import_string(dotted_path)
            backend = cls()
            _BACKEND_CACHE[cache_key] = backend
        return backend


def clear_backend_cache() -> None:
    """Close and clear cached backend instances (primarily for tests)."""
    with _CACHE_LOCK:
        backends = list(_BACKEND_CACHE.values())
        _BACKEND_CACHE.clear()
    for backend in backends:
        close = getattr(backend, "close", None)
        if callable(close):
            close()


def run(spec: ExecSpec, *, backend: SandboxBackend | None = None) -> ExecResult:
    """Execute `spec` synchronously in the resolved or injected backend."""
    target = backend or get_backend(spec.runtime)
    return target.run(spec)


async def arun(spec: ExecSpec, *, backend: SandboxBackend | None = None) -> ExecResult:
    """Execute `spec` asynchronously in the resolved or injected backend."""
    target = backend or get_backend(spec.runtime)
    return await target.arun(spec)


def eval_code(
    code: str,
    *,
    inputs: Mapping[str, Any] | None = None,
    host_fns: Mapping[str, Callable[..., Any]] | None = None,
    limits: ExecLimits | None = None,
    runtime: Runtime = MONTY,
    backend: SandboxBackend | None = None,
) -> ExecResult:
    """Convenience wrapper around `run(ExecSpec(...))`."""
    spec = ExecSpec(
        code=code,
        runtime=runtime,
        inputs=inputs or {},
        host_fns=host_fns or {},
        limits=limits or ExecLimits(),
    )
    return run(spec, backend=backend)
