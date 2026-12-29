import asyncio
import time

import pytest
from django.test import override_settings

from apps.sandbox import (
    MONTY,
    ExecLimits,
    ExecResult,
    ExecSpec,
    UnsupportedRuntime,
    arun,
    eval_code,
    run,
)
from apps.sandbox.services import clear_backend_cache


@pytest.fixture(autouse=True)
def _reset_sandbox_cache():
    clear_backend_cache()
    yield
    clear_backend_cache()


class TestMontyExecution:
    def test_eval_code_with_inputs_and_stdout(self):
        res = eval_code(
            "print('hi', name)\nx + y",
            inputs={"name": "leynor", "x": 4, "y": 5},
        )
        assert res.ok is True
        assert res.value == 9
        assert res.stdout == "hi leynor\n"
        assert res.error is None
        assert res.backend == "monty"

    def test_host_fns_capability_boundary(self):
        seen = []

        def double(n: int) -> int:
            seen.append(n)
            return n * 2

        res = eval_code("double(x) + 1", inputs={"x": 6}, host_fns={"double": double})
        assert res.ok is True
        assert res.value == 13
        assert seen == [6]

    def test_async_arun_supports_async_host_fns(self):
        from apps.sandbox.services import get_backend

        async def fetch_score(item: str) -> int:
            await asyncio.sleep(0.005)
            return len(item) * 10

        async def _run():
            backend = get_backend()
            try:
                return await arun(
                    ExecSpec(
                        code="await fetch_score(name)",
                        inputs={"name": "hook"},
                        host_fns={"fetch_score": fetch_score},
                    ),
                    backend=backend,
                )
            finally:
                await backend.aclose()

        res = asyncio.run(_run())
        assert res.ok is True
        assert res.value == 40


class TestMontySecurityAndLimits:
    @pytest.mark.parametrize(
        "code",
        [
            "import socket",
            "import subprocess",
            "import ctypes",
            "import pickle",
            "open('/etc/passwd').read()",
        ],
    )
    def test_dangerous_modules_and_fs_blocked(self, code):
        res = eval_code(code)
        assert res.ok is False
        assert res.error_kind in {"runtime", "capability"}

    def test_env_and_fs_not_exposed_via_os(self):
        res = eval_code("import os\n(os.getenv('PATH'), os.environ)")
        # Either blocked at runtime or returns empty/None — never leaks host PATH.
        if res.ok:
            env_val, environ_val = res.value
            assert env_val is None
            assert environ_val == {}
        else:
            assert res.error_kind in {"runtime", "capability"}

    def test_infinite_loop_hits_timeout(self):
        res = eval_code(
            "while True:\n    pass",
            limits=ExecLimits(max_duration_s=0.05),
        )
        assert res.ok is False
        assert res.error_kind == "timeout"

    def test_memory_bomb_hits_memory_limit(self):
        res = eval_code(
            "x = [1] * 10_000_000",
            limits=ExecLimits(max_memory_bytes=1_000_000),
        )
        assert res.ok is False
        assert res.error_kind == "memory"

    def test_suspension_storm_hits_limit(self):
        res = eval_code(
            "for i in range(50):\n    ping()",
            host_fns={"ping": lambda: 1},
            limits=ExecLimits(max_suspensions=5),
        )
        assert res.ok is False
        assert res.error_kind in {"limit", "runtime"}

    def test_wall_timeout_stops_slow_host_fn(self):
        def slow():
            time.sleep(0.08)
            return 1

        res = eval_code(
            "slow()\nslow()",
            host_fns={"slow": slow},
            limits=ExecLimits(max_duration_s=5.0, wall_timeout_s=0.05),
        )
        assert res.ok is False
        assert res.error_kind == "timeout"

    def test_stdout_is_truncated_to_max_stdout_bytes(self):
        res = eval_code(
            "print('a' * 500)",
            limits=ExecLimits(max_stdout_bytes=32),
        )
        assert res.ok is True
        assert len(res.stdout.encode("utf-8")) <= 32

    def test_files_in_rejected_fail_closed(self):
        res = run(ExecSpec(code="1 + 1", files_in={"data.txt": b"hello"}))
        assert res.ok is False
        assert res.error_kind == "capability"

    def test_syntax_error_classified(self):
        res = eval_code("def broken(:")
        assert res.ok is False
        assert res.error_kind == "syntax"

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"max_duration_s": float("nan")},
            {"max_duration_s": float("inf")},
            {"max_sleep_s": float("nan")},
            {"max_sleep_s": float("inf")},
            {"wall_timeout_s": float("nan")},
            {"wall_timeout_s": float("inf")},
        ],
    )
    def test_limits_reject_nan_and_inf(self, kwargs):
        with pytest.raises(ValueError):
            ExecLimits(**kwargs)

    def test_wall_timeout_caps_duration_without_host_fns(self):
        res = eval_code(
            "while True:\n    pass",
            limits=ExecLimits(max_duration_s=10.0, wall_timeout_s=0.05),
        )
        assert res.ok is False
        assert res.error_kind == "timeout"

    def test_arun_times_out_slow_async_host_fn(self):
        from apps.sandbox.services import get_backend

        async def blocking():
            await asyncio.sleep(0.2)
            return 1

        async def _run():
            backend = get_backend()
            try:
                return await arun(
                    ExecSpec(
                        code="await blocking()",
                        host_fns={"blocking": blocking},
                        limits=ExecLimits(max_duration_s=5.0, wall_timeout_s=0.05),
                    ),
                    backend=backend,
                )
            finally:
                await backend.aclose()

        res = asyncio.run(_run())
        assert res.ok is False
        assert res.error_kind == "timeout"

    def test_arun_reuses_pool_across_calls_and_closes(self):
        from apps.sandbox.services import get_backend

        async def _main():
            backend = get_backend()
            r1 = await arun(ExecSpec(code="x + 1", inputs={"x": 1}), backend=backend)
            r2 = await arun(ExecSpec(code="x + 2", inputs={"x": 2}), backend=backend)
            await backend.aclose()
            return r1, r2

        r1, r2 = asyncio.run(_main())
        assert r1.ok and r1.value == 2
        assert r2.ok and r2.value == 4


class TestFacadeAndCoupling:
    def test_unsupported_runtime_fails_closed(self):
        with pytest.raises(UnsupportedRuntime):
            run(ExecSpec(code="echo hi", runtime="bash"))

    def test_custom_backend_injection(self):
        class FakeBackend:
            name = "fake"
            supported_runtimes = frozenset({MONTY})

            def run(self, spec: ExecSpec) -> ExecResult:
                return ExecResult(ok=True, value=f"fake:{spec.code}", backend=self.name)

            async def arun(self, spec: ExecSpec) -> ExecResult:
                return self.run(spec)

        res = run(ExecSpec(code="hello"), backend=FakeBackend())
        assert res.ok is True
        assert res.value == "fake:hello"
        assert res.backend == "fake"

    @override_settings(SANDBOX_BACKENDS={})
    def test_empty_settings_fails_closed(self):
        with pytest.raises(UnsupportedRuntime):
            run(ExecSpec(code="1 + 1"))
