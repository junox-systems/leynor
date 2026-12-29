"""Public facade for Blocks, Workflows, AI Creator chat, and WorkflowRuns."""

from __future__ import annotations

import uuid
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.workflows import creator, engine
from apps.workflows.models import StepRun, Workflow, WorkflowRun
from apps.workflows.registry import block_catalog_payload
from apps.workflows.schemas import WorkflowDraft, WorkflowGraph


def list_blocks() -> list[dict[str, Any]]:
    """Return JSON-safe Block catalog for UI, CLI, and AI Creator."""
    return block_catalog_payload()


def validate_graph(graph_data: dict[str, Any]) -> WorkflowGraph:
    """Validate raw graph dict against Block schemas and DAG invariants."""
    try:
        return WorkflowGraph.model_validate(graph_data)
    except Exception as exc:
        raise ValidationError({"graph": str(exc)}) from exc


@transaction.atomic
def save_workflow(
    organization,
    *,
    name: str,
    graph: dict[str, Any],
    slug: str = "",
    description: str = "",
    is_active: bool = True,
    created_by=None,
) -> Workflow:
    """Create or update a saved Workflow (validating Blocks + DAG first)."""
    parsed = validate_graph(graph)
    normalized_slug = slugify(slug or name)[:120]
    if not normalized_slug:
        raise ValidationError({"slug": "Workflow slug cannot be empty."})

    existing = Workflow.objects.select_for_update().filter(
        organization=organization, slug=normalized_slug
    ).first()
    if existing is not None:
        existing.name = name
        existing.description = description
        existing.graph_json = parsed.model_dump()
        existing.is_active = is_active
        existing.version += 1
        existing.save(
            update_fields=["name", "description", "graph_json", "is_active", "version", "updated_at"]
        )
        return existing

    return Workflow.objects.create(
        organization=organization,
        created_by=created_by,
        name=name,
        slug=normalized_slug,
        description=description,
        graph_json=parsed.model_dump(),
        is_active=is_active,
    )


def delete_workflow(workflow: Workflow) -> None:
    workflow.delete()


@transaction.atomic
def start_run(
    organization,
    *,
    workflow: Workflow | None = None,
    graph: dict[str, Any] | None = None,
    inputs: dict[str, Any] | None = None,
    definition_key: str = "ad_hoc",
    title: str = "",
    created_by=None,
    idempotency_key: str = "",
) -> WorkflowRun:
    """Snapshot a Workflow (or validated ad-hoc graph), create StepRuns, and dispatch."""
    if idempotency_key:
        existing = WorkflowRun.objects.filter(
            organization=organization, idempotency_key=idempotency_key
        ).first()
        if existing is not None:
            return existing

    if workflow is not None:
        if workflow.organization_id != organization.id:
            raise ValidationError({"workflow": "Workflow belongs to another organization."})
        raw_graph = workflow.graph_json
        def_key = workflow.slug
        wf_version = workflow.version
        run_title = title or workflow.name
    elif graph is not None:
        raw_graph = graph
        def_key = definition_key
        wf_version = 1
        run_title = title or definition_key
    else:
        raise ValidationError({"workflow": "Provide either workflow or graph."})

    parsed = validate_graph(raw_graph)
    try:
        with transaction.atomic():
            run = WorkflowRun.objects.create(
                organization=organization,
                workflow=workflow,
                workflow_version=wf_version,
                created_by=created_by,
                definition_key=def_key,
                title=run_title,
                status=WorkflowRun.Status.PENDING,
                graph_json=parsed.model_dump(),
                input_json=inputs or {},
                idempotency_key=idempotency_key,
            )
    except IntegrityError:
        if idempotency_key:
            existing = WorkflowRun.objects.filter(
                organization=organization, idempotency_key=idempotency_key
            ).first()
            if existing is not None:
                return existing
        raise
    StepRun.objects.bulk_create(
        [
            StepRun(
                run=run,
                step_key=node.step_key,
                kind=node.kind,
                depends_on=node.depends_on,
                config_json=node.config,
                input_bindings=node.input_bindings,
                max_attempts=node.max_attempts,
                timeout_s=node.timeout_s,
            )
            for node in parsed.nodes
        ]
    )
    transaction.on_commit(lambda rid=run.id: engine.dispatch_ready_steps(rid))
    return run


@transaction.atomic
def resume_step(
    run: WorkflowRun,
    step_key: str,
    *,
    approved: bool = True,
    note: str = "",
    payload: dict[str, Any] | None = None,
) -> WorkflowRun:
    """Resume a `waiting_human` step and advance or fail the run."""
    locked_run = WorkflowRun.objects.select_for_update().get(id=run.id)
    if locked_run.status in WorkflowRun.TERMINAL_STATUSES:
        raise ValidationError({"status": "Workflow run is already finished."})

    step = StepRun.objects.select_for_update().filter(
        run=locked_run, step_key=step_key
    ).first()
    if step is None or step.status != StepRun.Status.WAITING_HUMAN:
        raise ValidationError({"step_key": "Step is not waiting for human approval."})

    if step.config_json.get("require_note") and not note.strip():
        raise ValidationError({"note": "A reviewer note is required to resume this step."})

    now = timezone.now()
    step.output_json = {
        "approved": approved,
        "note": note,
        "payload": payload or {},
    }
    step.finished_at = now
    if approved:
        step.status = StepRun.Status.SUCCEEDED
    else:
        step.status = StepRun.Status.FAILED
        step.error = note or "Rejected at human gate"
    step.save(update_fields=["status", "output_json", "error", "finished_at", "updated_at"])

    transaction.on_commit(lambda rid=locked_run.id: engine.dispatch_ready_steps(rid))
    return locked_run


@transaction.atomic
def cancel_run(run: WorkflowRun) -> WorkflowRun:
    """Cancel an in-flight WorkflowRun and its pending/queued/waiting steps."""
    locked_run = WorkflowRun.objects.select_for_update().get(id=run.id)
    if locked_run.status in WorkflowRun.TERMINAL_STATUSES:
        return locked_run

    now = timezone.now()
    StepRun.objects.filter(
        run=locked_run,
        status__in=[
            StepRun.Status.PENDING,
            StepRun.Status.QUEUED,
            StepRun.Status.WAITING_HUMAN,
        ],
    ).update(status=StepRun.Status.CANCELLED, finished_at=now, updated_at=now)
    locked_run.status = WorkflowRun.Status.CANCELLED
    locked_run.finished_at = now
    locked_run.save(update_fields=["status", "finished_at", "updated_at"])
    return locked_run


def serialize_workflow(workflow: Workflow) -> dict[str, Any]:
    return {
        "id": str(workflow.id),
        "name": workflow.name,
        "slug": workflow.slug,
        "description": workflow.description,
        "version": workflow.version,
        "is_active": workflow.is_active,
        "graph": workflow.graph_json,
        "created_at": workflow.created_at.isoformat(),
        "updated_at": workflow.updated_at.isoformat(),
    }


def serialize_run(run: WorkflowRun) -> dict[str, Any]:
    steps = list(run.steps.order_by("created_at"))
    total = len(steps)
    done = sum(
        1 for s in steps if s.status in {StepRun.Status.SUCCEEDED, StepRun.Status.SKIPPED}
    )
    return {
        "id": str(run.id),
        "workflow_id": str(run.workflow_id) if run.workflow_id else None,
        "workflow_version": run.workflow_version,
        "definition_key": run.definition_key,
        "title": run.title,
        "status": run.status,
        "progress": {"done": done, "total": total},
        "input": run.input_json,
        "output": run.output_json,
        "error": run.error,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "created_at": run.created_at.isoformat(),
        "steps": [
            {
                "id": str(s.id),
                "step_key": s.step_key,
                "kind": s.kind,
                "depends_on": s.depends_on,
                "status": s.status,
                "attempt": s.attempt,
                "max_attempts": s.max_attempts,
                "output": s.output_json,
                "error": s.error,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "finished_at": s.finished_at.isoformat() if s.finished_at else None,
            }
            for s in steps
        ],
    }


def get_run_status(organization, run_id: str | uuid.UUID) -> dict[str, Any]:
    run = WorkflowRun.objects.prefetch_related("steps").get(
        id=run_id, organization=organization
    )
    return serialize_run(run)


def chat_draft_workflow(
    messages: list[dict[str, str]],
    *,
    current_graph: dict[str, Any] | None = None,
    model: Any = None,
) -> WorkflowDraft:
    validated_graph = (
        validate_graph(current_graph).model_dump() if current_graph is not None else None
    )
    return creator.generate_workflow_draft(
        messages,
        current_graph=validated_graph,
        model=model,
    )
