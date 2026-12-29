"""Workflow definitions, snapshotted DAG runs, and per-step execution rows."""

from auditlog.registry import auditlog
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class Workflow(BaseModel):
    """Saved workflow definition composed of Blocks and validated DAG edges."""

    organization = models.ForeignKey(
        "orgs.Organization",
        on_delete=models.CASCADE,
        related_name="workflows",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_workflows",
    )
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120)
    description = models.TextField(blank=True)
    graph_json = models.JSONField(default=dict)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        ordering = ["name", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "slug"],
                name="workflows_org_slug_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} (v{self.version})"


class WorkflowRun(BaseModel):
    """One execution instance of a Workflow (or ad-hoc graph), snapshotted at start."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        WAITING_HUMAN = "waiting_human", "Waiting for approval"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    TERMINAL_STATUSES = frozenset({Status.SUCCEEDED, Status.FAILED, Status.CANCELLED})

    organization = models.ForeignKey(
        "orgs.Organization",
        on_delete=models.CASCADE,
        related_name="workflow_runs",
    )
    workflow = models.ForeignKey(
        Workflow,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="runs",
    )
    workflow_version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="workflow_runs",
    )
    definition_key = models.CharField(max_length=120, default="ad_hoc")
    title = models.CharField(max_length=160, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    graph_json = models.JSONField(default=dict)
    input_json = models.JSONField(default=dict)
    output_json = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    idempotency_key = models.CharField(max_length=160, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "idempotency_key"],
                condition=~models.Q(idempotency_key=""),
                name="workflows_run_org_idemp_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.definition_key} [{self.status}]"


class StepRun(BaseModel):
    """One node execution inside a WorkflowRun."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        WAITING_HUMAN = "waiting_human", "Waiting for approval"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"
        CANCELLED = "cancelled", "Cancelled"

    run = models.ForeignKey(
        WorkflowRun,
        on_delete=models.CASCADE,
        related_name="steps",
    )
    step_key = models.CharField(max_length=80)
    kind = models.CharField(max_length=80)
    depends_on = models.JSONField(default=list)
    config_json = models.JSONField(default=dict)
    input_bindings = models.JSONField(default=dict)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    attempt = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)
    timeout_s = models.PositiveIntegerField(default=120)
    worker_token = models.UUIDField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    output_json = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "step_key"],
                name="workflows_step_run_key_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["run", "status"], name="workflows_step_run_status_idx"),
            models.Index(
                fields=["lease_until"],
                condition=models.Q(status="running"),
                name="wf_step_run_lease_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.run_id}:{self.step_key} [{self.status}]"


auditlog.register(Workflow)
