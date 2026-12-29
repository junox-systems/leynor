"""Built-in workflow Block primitives."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from apps.sandbox import ExecLimits, ExecSpec
from apps.sandbox import run as run_sandbox
from apps.workflows.registry import BlockSpec, StepContext, StepResult, register_block


class SandboxBlockConfig(BaseModel):
    """Configuration for executing Python logic inside Monty."""

    code: str = Field(..., min_length=1, description="Python snippet executed in Monty sandbox")
    max_duration_s: float = Field(default=5.0, gt=0, le=30.0)
    max_memory_bytes: int = Field(default=32 * 1024 * 1024, gt=0, le=128 * 1024 * 1024)
    wall_timeout_s: float = Field(default=15.0, gt=0, le=60.0)


class SandboxBlockOutput(BaseModel):
    value: Any = None
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0


def _sandbox_handler(ctx: StepContext) -> StepResult:
    cfg: SandboxBlockConfig = ctx.config  # type: ignore[assignment]
    inputs: dict[str, Any] = {
        "workflow_input": ctx.inputs,
        **ctx.bound_inputs,
    }
    res = run_sandbox(
        ExecSpec(
            code=cfg.code,
            inputs=inputs,
            limits=ExecLimits(
                max_duration_s=cfg.max_duration_s,
                max_memory_bytes=cfg.max_memory_bytes,
                wall_timeout_s=cfg.wall_timeout_s,
            ),
        )
    )
    if not res.ok:
        raise RuntimeError(f"Sandbox ({res.error_kind}): {res.error}")
    return StepResult(
        output={
            "value": res.value,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "duration_ms": res.duration_ms,
        }
    )


class HumanGateConfig(BaseModel):
    """Configuration for pausing a workflow for human review/approval."""

    prompt: str = Field(..., min_length=1, description="Question or review prompt shown to user")
    require_note: bool = Field(default=False, description="Require reviewer note on resume")


class HumanGateOutput(BaseModel):
    approved: bool
    note: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


def _human_gate_handler(ctx: StepContext) -> StepResult:
    cfg: HumanGateConfig = ctx.config  # type: ignore[assignment]
    return StepResult(
        status="waiting_human",
        output={"prompt": cfg.prompt, "require_note": cfg.require_note},
    )


def register_builtin_blocks() -> None:
    """Register core built-in Blocks (idempotent)."""
    register_block(
        BlockSpec(
            kind="sandbox",
            label="Python Sandbox (Monty)",
            description=(
                "Run safe Python logic, data transforms, filtering, scoring, and JSON shaping "
                "in an isolated Monty sandbox. Bound inputs are available as top-level variables "
                "plus `workflow_input`. Returns `value`, `stdout`, `stderr`, `duration_ms`."
            ),
            category="compute",
            config_schema=SandboxBlockConfig,
            output_schema=SandboxBlockOutput,
            handler=_sandbox_handler,
        ),
        replace=False,
    )
    register_block(
        BlockSpec(
            kind="human_gate",
            label="Human Approval Gate",
            description=(
                "Pause the workflow and wait for human approval or input before downstream "
                "steps run. Returns `approved`, `note`, `payload` once resumed."
            ),
            category="control",
            config_schema=HumanGateConfig,
            output_schema=HumanGateOutput,
            handler=_human_gate_handler,
        ),
        replace=False,
    )
