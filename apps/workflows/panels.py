"""JSON-safe payload builders for Workflow Creator and Run Monitor islands."""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from apps.workflows import services
from apps.workflows.models import Workflow, WorkflowRun


def creator_payload(workflow: Workflow | None = None) -> dict[str, Any]:
    return {
        "blocks": services.list_blocks(),
        "workflow": services.serialize_workflow(workflow) if workflow is not None else None,
        "urls": {
            "chat": reverse("api-workflow-chat"),
            "save": reverse("api-workflow-list"),
            "index": reverse("workflows"),
            "run_start_template": reverse(
                "api-workflow-run-start", kwargs={"slug": "__SLUG__"}
            ),
            "run_detail_template": reverse(
                "workflow_run_detail",
                kwargs={"run_id": "00000000-0000-0000-0000-000000000000"},
            ),
        },
    }


def run_monitor_payload(run: WorkflowRun, *, can_manage: bool) -> dict[str, Any]:
    resume_urls = {
        step.step_key: reverse(
            "api-workflow-step-resume",
            kwargs={"run_id": run.id, "step_key": step.step_key},
        )
        for step in run.steps.all()
    }
    return {
        "run": services.serialize_run(run),
        "can_manage": can_manage,
        "urls": {
            "poll": reverse("api-workflow-run-detail", kwargs={"run_id": run.id}),
            "cancel": reverse("api-workflow-run-cancel", kwargs={"run_id": run.id}),
            "resume": resume_urls,
            "index": reverse("workflows"),
            "edit": (
                reverse("workflow_edit", kwargs={"slug": run.workflow.slug})
                if run.workflow_id and can_manage
                else None
            ),
        },
    }
