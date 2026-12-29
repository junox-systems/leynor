from django.contrib import admin

from apps.workflows.models import StepRun, Workflow, WorkflowRun


@admin.register(Workflow)
class WorkflowAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "organization", "version", "is_active", "updated_at")
    list_filter = ("is_active", "organization")
    search_fields = ("name", "slug")


@admin.register(WorkflowRun)
class WorkflowRunAdmin(admin.ModelAdmin):
    list_display = ("definition_key", "organization", "status", "workflow_version", "created_at")
    list_filter = ("status", "organization")
    search_fields = ("definition_key", "title", "idempotency_key")


@admin.register(StepRun)
class StepRunAdmin(admin.ModelAdmin):
    list_display = ("step_key", "kind", "run", "status", "attempt", "lease_until")
    list_filter = ("status", "kind")
    search_fields = ("step_key", "run__definition_key")
