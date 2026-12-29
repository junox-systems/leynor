"""Sandbox execution backends behind a single protocol."""

from __future__ import annotations

import asyncio
import atexit
import functools
import inspect
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import pydantic_monty

from apps.sandbox.types import MONTY, ErrorKind, ExecLimits, ExecResult, ExecSpec, Runtime


@runtime_checkable
class SandboxBackend(Protocol):
    """Pluggable isolation backend for `apps.sandbox.services`."""

    name: str
    supported_runtimes: frozenset[Runtime]

    def run(self, spec: ExecSpec) -> ExecResult: ...

    async def arun(self, spec: ExecSpec) -> ExecResult: ...


def _monty_limits(limits: ExecLimits) -> pydantic_monty.ResourceLimits:
    return {
        "max_feed_duration_secs": limits.max_duration_s,
        "max_turn_duration_secs": limits.max_duration_s,
        "max_memory": limits.max_memory_bytes,
        "max_recursion_depth": limits.max_recursion_depth,
        "max_suspensions": limits.max_suspensions,
        "max_total_sleep_secs": limits.max_sleep_s,
    }


def _classify_monty_error(exc: Exception) -> ErrorKind:
    if isinstance(exc, (pydantic_monty.MontySyntaxError, pydantic_monty.MontyTypingError)):
        return "syntax"
    if isinstance(exc, pydantic_monty.MontyConversionError):
        return "capability"
    if isinstance(
        exc,
        (
            pydantic_monty.MontyCrashedError,
            pydantic_monty.MontyDisconnectError,
            pydantic_monty.MontyRefusedError,
            pydantic_monty.MontyConfigurationError,
            pydantic_monty.MontyConnectError,
        ),
    ):
        return "backend"
    msg = str(exc)
    if msg.startswith("TimeoutError:") or "time limit exceeded" in msg:
        return "timeout"
    if msg.startswith("MemoryError:") or "memory limit exceeded" in msg:
        return "memory"
    if msg.startswith("PermissionError:"):
        return "capability"
    if "suspension" in msg.lower() or "recursion" in msg.lower():
        return "limit"
    return "runtime"


def _wrap_sync_host_fns(
    host_fns: dict[str, Callable[..., Any]],
    deadline: float,
) -> dict[str, Callable[..., Any]]:
    wrapped: dict[str, Callable[..., Any]] = {}
    for name, fn in host_fns.items():
        if not callable(fn):
            raise TypeError(f"host_fns[{name!r}] must be callable")

        @functools.wraps(fn)
        def _guarded(*args: Any, _fn: Callable[..., Any] = fn, **kwargs: Any) -> Any:
            if time.monotonic() > deadline:
                raise TimeoutError("sandbox wall_timeout_s exceeded")
            return _fn(*args, **kwargs)

        wrapped[name] = _guarded
    return wrapped


def _wrap_async_host_fns(
    host_fns: dict[str, Callable[..., Any]],
    deadline: float,
) -> dict[str, Callable[..., Any]]:
    wrapped: dict[str, Callable[..., Any]] = {}
    for name, fn in host_fns.items():
        if not callable(fn):
            raise TypeError(f"host_fns[{name!r}] must be callable")
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def _aguarded(*args: Any, _fn: Callable[..., Any] = fn, **kwargs: Any) -> Any:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("sandbox wall_timeout_s exceeded")
                return await asyncio.wait_for(_fn(*args, **kwargs), timeout=remaining)

            wrapped[name] = _aguarded
        else:

            @functools.wraps(fn)
            def _sguarded(*args: Any, _fn: Callable[..., Any] = fn, **kwargs: Any) -> Any:
                if time.monotonic() > deadline:
                    raise TimeoutError("sandbox wall_timeout_s exceeded")
                return _fn(*args, **kwargs)

            wrapped[name] = _sguarded
    return wrapped


class _BoundedOutput:
    """Capture stdout/stderr up to `max_bytes` UTF-8 bytes without aborting."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._stdout_chunks: list[bytes] = []
        self._stderr_chunks: list[bytes] = []
        self._stdout_len = 0
        self._stderr_len = 0

    def __call__(self, stream: str, text: str) -> None:
        data = text.encode("utf-8")
        if stream == "stderr":
            remaining = self._max_bytes - self._stderr_len
            if remaining > 0:
                chunk = data[:remaining]
                self._stderr_chunks.append(chunk)
                self._stderr_len += len(chunk)
            return
        remaining = self._max_bytes - self._stdout_len
        if remaining > 0:
            chunk = data[:remaining]
            self._stdout_chunks.append(chunk)
            self._stdout_len += len(chunk)

    @property
    def stdout(self) -> str:
        return b"".join(self._stdout_chunks).decode("utf-8", errors="ignore")

    @property
    def stderr(self) -> str:
        return b"".join(self._stderr_chunks).decode("utf-8", errors="ignore")


class MontyBackend:
    """In-process Rust Python-subset sandbox backed by `pydantic-monty`."""

    name = "monty"
    supported_runtimes = frozenset({MONTY})

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sync_pool: pydantic_monty.Monty | None = None
        atexit.register(self.close)

    def _get_sync_pool(self) -> pydantic_monty.Monty:
        with self._lock:
            if self._sync_pool is None:
                pool = pydantic_monty.Monty()
                pool.__enter__()
                self._sync_pool = pool
            return self._sync_pool

    def _reset_sync_pool(self) -> None:
        with self._lock:
            pool, self._sync_pool = self._sync_pool, None
        if pool is not None:
            try:
                pool.__exit__(None, None, None)
            except Exception:
                pass

    def close(self) -> None:
        self._reset_sync_pool()

    def _precheck(self, spec: ExecSpec, start: float) -> ExecResult | None:
        if spec.runtime not in self.supported_runtimes:
            return ExecResult(
                ok=False,
                error=f"Unsupported runtime for MontyBackend: {spec.runtime!r}",
                error_kind="capability",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        if spec.files_in:
            return ExecResult(
                ok=False,
                error="MontyBackend does not support files_in; use explicit inputs or host_fns",
                error_kind="capability",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        return None

    def run(self, spec: ExecSpec) -> ExecResult:
        start = time.monotonic()
        if rejected := self._precheck(spec, start):
            return rejected

        deadline = start + spec.limits.wall_timeout_s
        collector = _BoundedOutput(spec.limits.max_stdout_bytes)
        try:
            host_fns = _wrap_sync_host_fns(dict(spec.host_fns), deadline)
            pool = self._get_sync_pool()
            with pool.checkout(limits=_monty_limits(spec.limits)) as session:
                value = session.feed_run(
                    spec.code,
                    inputs=dict(spec.inputs) if spec.inputs else None,
                    external_lookup=host_fns or None,
                    print_callback=collector,
                )
            return ExecResult(
                ok=True,
                value=value,
                stdout=collector.stdout,
                stderr=collector.stderr,
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except (pydantic_monty.MontyCrashedError, pydantic_monty.MontyDisconnectError) as exc:
            self._reset_sync_pool()
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc),
                error_kind="backend",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except TimeoutError as exc:
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc),
                error_kind="timeout",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except pydantic_monty.MontyError as exc:
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc),
                error_kind=_classify_monty_error(exc),
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except Exception as exc:
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc),
                error_kind="capability",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )

    async def arun(self, spec: ExecSpec) -> ExecResult:
        start = time.monotonic()
        if rejected := self._precheck(spec, start):
            return rejected

        deadline = start + spec.limits.wall_timeout_s
        collector = _BoundedOutput(spec.limits.max_stdout_bytes)
        try:
            host_fns = _wrap_async_host_fns(dict(spec.host_fns), deadline)

            async def _exec() -> Any:
                async with pydantic_monty.AsyncMonty() as pool:
                    async with pool.checkout(limits=_monty_limits(spec.limits)) as session:
                        return await session.feed_run(
                            spec.code,
                            inputs=dict(spec.inputs) if spec.inputs else None,
                            external_lookup=host_fns or None,
                            print_callback=collector,
                        )

            value = await asyncio.wait_for(_exec(), timeout=spec.limits.wall_timeout_s)
            return ExecResult(
                ok=True,
                value=value,
                stdout=collector.stdout,
                stderr=collector.stderr,
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except TimeoutError as exc:
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc) or "sandbox wall_timeout_s exceeded",
                error_kind="timeout",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except pydantic_monty.MontyError as exc:
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc),
                error_kind=_classify_monty_error(exc),
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
        except Exception as exc:
            return ExecResult(
                ok=False,
                stdout=collector.stdout,
                stderr=collector.stderr,
                error=str(exc),
                error_kind="capability",
                duration_ms=(time.monotonic() - start) * 1000,
                backend=self.name,
            )
