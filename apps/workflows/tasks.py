"""django-q2 background tasks for workflow step execution and lease reaping."""

from __future__ import annotations

from apps.workflows import engine


def run_step(step_id: str, expected_attempt: int | None = None) -> None:
    engine.execute_step(step_id, expected_attempt=expected_attempt)


def reap_stuck_steps() -> int:
    return engine.reap_stuck_steps()
