"""Durable Postgres + django-q2 DAG execution engine."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from functools import partial
from typing import Any

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Coalesce
from django.utils import timezone
from django_q.tasks import async_task

from apps.runs.artifacts import ArtifactStore
from apps.workflows.models import StepRun, WorkflowRun
from apps.workflows.registry import StepContext, get_block

_MAX_INLINE_OUTPUT_BYTES = 64 * 1024


def _resolve_dotted(root: Any, parts: list[str]) -> Any:
    cur = root
    for part in parts:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(f"Missing binding path segment {part!r}")
    return cur


def _resolve_bindings(
    bindings: dict[str, str],
    run_inputs: dict[str, Any],
    upstream: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for var_name, expr in bindings.items():
        if expr == "input":
            resolved[var_name] = run_inputs
        elif expr.startswith("input."):
            resolved[var_name] = _resolve_dotted(run_inputs, expr.split(".")[1:])
        elif expr.startswith("steps."):
            # steps.<step_key>.output or steps.<step_key>.output.<path>
            parts = expr.split(".")
            step_key = parts[1]
            if step_key not in upstream:
                raise KeyError(f"Upstream step {step_key!r} output not available")
            base = upstream[step_key]
            resolved[var_name] = base if len(parts) == 3 else _resolve_dotted(base, parts[3:])
        else:
            raise ValueError(f"Unsupported binding expression: {expr!r}")
    return resolved


def _persist_output_payload(
    run_id: str,
    step_key: str,
    attempt: int,
    output: dict[str, Any],
) -> dict[str, Any]:
    encoded = json.dumps(output, default=str).encode("utf-8")
    if len(encoded) <= _MAX_INLINE_OUTPUT_BYTES:
        return json.loads(encoded.decode("utf-8"))
    key = f"workflows/{run_id}/{step_key}/attempt-{attempt}.json"
    ArtifactStore().put(key, encoded, content_type="application/json")
    return {"artifact_key": key, "size_bytes": len(encoded), "truncated": True}


def _enqueue_step(step_id: str, expected_attempt: int) -> None:
    async_task("apps.workflows.tasks.run_step", step_id, expected_attempt)


def dispatch_ready_steps(run_id: str | uuid.UUID) -> list[str]:
    """Advance `WorkflowRun` state and enqueue any steps whose dependencies succeeded."""
    to_enqueue: list[tuple[str, int]] = []
    with transaction.atomic():
        run = WorkflowRun.objects.select_for_update().get(id=run_id)
        if run.status in WorkflowRun.TERMINAL_STATUSES:
            return []

        steps = list(run.steps.select_for_update().order_by("created_at"))
        by_key = {s.step_key: s for s in steps}

        if any(s.status == StepRun.Status.FAILED for s in steps):
            first_err = next((s.error for s in steps if s.status == StepRun.Status.FAILED), "")
            StepRun.objects.filter(
                run=run,
                status__in=[StepRun.Status.PENDING, StepRun.Status.QUEUED],
            ).update(status=StepRun.Status.CANCELLED, finished_at=timezone.now())
            run.status = WorkflowRun.Status.FAILED
            run.error = first_err or "Step failed"
            run.finished_at = timezone.now()
            run.save(update_fields=["status", "error", "finished_at", "updated_at"])
            return []

        if any(s.status == StepRun.Status.WAITING_HUMAN for s in steps):
            if run.status != WorkflowRun.Status.WAITING_HUMAN:
                run.status = WorkflowRun.Status.WAITING_HUMAN
                run.save(update_fields=["status", "updated_at"])
            return []

        if steps and all(
            s.status in {StepRun.Status.SUCCEEDED, StepRun.Status.SKIPPED} for s in steps
        ):
            run.status = WorkflowRun.Status.SUCCEEDED
            run.output_json = {s.step_key: s.output_json for s in steps}
            run.finished_at = timezone.now()
            run.save(update_fields=["status", "output_json", "finished_at", "updated_at"])
            return []

        now = timezone.now()
        for step in steps:
            if step.status != StepRun.Status.PENDING:
                continue
            deps_ok = all(
                by_key[dep].status == StepRun.Status.SUCCEEDED for dep in step.depends_on
            )
            if deps_ok:
                step.status = StepRun.Status.QUEUED
                step.save(update_fields=["status", "updated_at"])
                to_enqueue.append((str(step.id), step.attempt))

        if run.status in {WorkflowRun.Status.PENDING, WorkflowRun.Status.WAITING_HUMAN}:
            run.status = WorkflowRun.Status.RUNNING
            if run.started_at is None:
                run.started_at = now
            run.save(update_fields=["status", "started_at", "updated_at"])

        for sid, att in to_enqueue:
            transaction.on_commit(partial(_enqueue_step, sid, att))

    return [sid for sid, _ in to_enqueue]


def execute_step(step_id: str | uuid.UUID, expected_attempt: int | None = None) -> None:
    """Claim and run one `StepRun`, fenced by `worker_token`."""
    token = uuid.uuid4()
    now = timezone.now()

    qs = StepRun.objects.filter(
        id=step_id,
        status__in=[StepRun.Status.PENDING, StepRun.Status.QUEUED],
    ).exclude(run__status__in=WorkflowRun.TERMINAL_STATUSES)
    if expected_attempt is not None:
        qs = qs.filter(attempt=expected_attempt)

    # Read timeout first to compute lease_until; fallback 120s if missing.
    step_meta = qs.values("timeout_s", "run_id").first()
    if step_meta is None:
        return

    lease = now + timedelta(seconds=step_meta["timeout_s"])
    claimed = qs.update(
        status=StepRun.Status.RUNNING,
        attempt=F("attempt") + 1,
        worker_token=token,
        lease_until=lease,
        started_at=Coalesce("started_at", now),
        updated_at=now,
    )
    if claimed == 0:
        return

    step = StepRun.objects.select_related("run").get(id=step_id)
    run = step.run
    upstream = {
        s.step_key: s.output_json
        for s in StepRun.objects.filter(run=run, status=StepRun.Status.SUCCEEDED)
    }

    try:
        block = get_block(step.kind)
        parsed_cfg = block.config_schema.model_validate(step.config_json)
        bound = _resolve_bindings(step.input_bindings, run.input_json, upstream)
        ctx = StepContext(
            run_id=str(run.id),
            org_id=str(run.organization_id),
            step_key=step.step_key,
            attempt=step.attempt,
            idempotency_key=f"{run.id}:{step.step_key}:{step.attempt}",
            inputs=run.input_json,
            config=parsed_cfg,
            bound_inputs=bound,
            upstream=upstream,
        )
        result = block.handler(ctx)
        stored_output = _persist_output_payload(str(run.id), step.step_key, step.attempt, result.output)
        next_status = (
            StepRun.Status.WAITING_HUMAN
            if result.status == "waiting_human"
            else StepRun.Status.SUCCEEDED
        )
        finished = None if next_status == StepRun.Status.WAITING_HUMAN else timezone.now()
        updated = StepRun.objects.filter(
            id=step.id,
            status=StepRun.Status.RUNNING,
            worker_token=token,
        ).update(
            status=next_status,
            output_json=stored_output,
            error="",
            worker_token=None,
            lease_until=None,
            finished_at=finished,
            updated_at=timezone.now(),
        )
        if updated:
            dispatch_ready_steps(run.id)
    except Exception as exc:
        err_text = f"{type(exc).__name__}: {exc}"
        exhausted = step.attempt >= step.max_attempts
        next_status = StepRun.Status.FAILED if exhausted else StepRun.Status.PENDING
        updated = StepRun.objects.filter(
            id=step.id,
            status=StepRun.Status.RUNNING,
            worker_token=token,
        ).update(
            status=next_status,
            error=err_text,
            worker_token=None,
            lease_until=None,
            finished_at=timezone.now() if exhausted else None,
            updated_at=timezone.now(),
        )
        if updated:
            dispatch_ready_steps(run.id)


def reap_stuck_steps() -> int:
    """Recover or fail `StepRun`s whose `lease_until` expired."""
    now = timezone.now()
    expired = list(
        StepRun.objects.filter(status=StepRun.Status.RUNNING, lease_until__lt=now).values(
            "id", "run_id", "attempt", "max_attempts"
        )
    )
    if not expired:
        return 0

    touched_runs: set[uuid.UUID] = set()
    reaped = 0
    for row in expired:
        exhausted = row["attempt"] >= row["max_attempts"]
        updated = StepRun.objects.filter(
            id=row["id"],
            status=StepRun.Status.RUNNING,
            lease_until__lt=now,
        ).update(
            status=StepRun.Status.FAILED if exhausted else StepRun.Status.PENDING,
            error="Step lease expired (worker crashed or timed out)",
            worker_token=None,
            lease_until=None,
            finished_at=now if exhausted else None,
            updated_at=now,
        )
        if updated:
            reaped += 1
            touched_runs.add(row["run_id"])

    for run_id in touched_runs:
        dispatch_ready_steps(run_id)
    return reaped
