"""Org-scoped Django views for Workflows, Creator, and Run Monitor."""

from __future__ import annotations

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.orgs import rbac
from apps.orgs.rbac import current_session
from apps.workflows import panels, services
from apps.workflows.models import Workflow, WorkflowRun


def _require_org(request, perm: str):
    session = current_session(request)
    org = session.membership.organization if session else None
    if org is None or not rbac.check_access(request, perm, org):
        raise PermissionDenied
    return org


@login_required
def index(request):
    org = _require_org(request, "orgs.view_organization")
    can_manage = rbac.check_access(request, "orgs.change_organization", org)
    can_delete = rbac.check_access(request, "orgs.delete_organization", org)
    workflows = list(Workflow.objects.filter(organization=org))
    runs = list(
        WorkflowRun.objects.filter(organization=org)
        .prefetch_related("steps")[:20]
    )
    return render(
        request,
        "workflows/index.html",
        {
            "workflows": workflows,
            "runs": [services.serialize_run(r) for r in runs],
            "can_manage": can_manage,
            "can_delete": can_delete,
        },
    )


@login_required
def creator_view(request, slug: str | None = None):
    org = _require_org(request, "orgs.change_organization")
    workflow = None
    if slug is not None:
        workflow = get_object_or_404(Workflow, organization=org, slug=slug)
    return render(
        request,
        "workflows/creator.html",
        {
            "workflow": workflow,
            "creator_payload": panels.creator_payload(workflow),
        },
    )


@login_required
@require_POST
def start_run_view(request, slug: str):
    org = _require_org(request, "orgs.change_organization")
    workflow = get_object_or_404(Workflow, organization=org, slug=slug)
    raw_inputs = request.POST.get("inputs_json", "").strip()
    inputs = {}
    if raw_inputs:
        try:
            parsed = json.loads(raw_inputs)
            if not isinstance(parsed, dict):
                raise ValueError("Inputs must be a JSON object.")
            inputs = parsed
        except (json.JSONDecodeError, ValueError) as exc:
            messages.error(request, f"Invalid inputs JSON: {exc}")
            return redirect("workflows")
    try:
        run = services.start_run(
            org,
            workflow=workflow,
            inputs=inputs,
            created_by=request.user,
        )
    except ValidationError as exc:
        messages.error(request, str(exc))
        return redirect("workflows")
    return redirect("workflow_run_detail", run_id=run.id)


@login_required
@require_POST
def delete_workflow_view(request, slug: str):
    org = _require_org(request, "orgs.delete_organization")
    workflow = get_object_or_404(Workflow, organization=org, slug=slug)
    name = workflow.name
    services.delete_workflow(workflow)
    messages.success(request, f"Deleted workflow {name}.")
    return redirect("workflows")


@login_required
def run_detail_view(request, run_id):
    org = _require_org(request, "orgs.view_organization")
    run = (
        WorkflowRun.objects.prefetch_related("steps")
        .filter(organization=org, id=run_id)
        .first()
    )
    if run is None:
        raise Http404("Workflow run not found.")
    can_manage = rbac.check_access(request, "orgs.change_organization", org)
    return render(
        request,
        "workflows/run_detail.html",
        {
            "run": run,
            "monitor_payload": panels.run_monitor_payload(run, can_manage=can_manage),
        },
    )
