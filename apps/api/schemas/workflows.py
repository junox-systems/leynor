# apps/api/schemas/workflows.py

import uuid
from typing import Any

import msgspec


class WorkflowSlugPathParams(msgspec.Struct):
    slug: str


class WorkflowRunPathParams(msgspec.Struct):
    run_id: uuid.UUID


class WorkflowStepPathParams(msgspec.Struct):
    run_id: uuid.UUID
    step_key: str


class BlockSchema(msgspec.Struct):
    kind: str
    label: str
    description: str
    category: str
    config_schema: dict[str, Any]
    output_schema: dict[str, Any] | None = None


class WorkflowSaveBody(msgspec.Struct):
    name: str
    graph: dict[str, Any]
    slug: str = ""
    description: str = ""
    is_active: bool = True


class WorkflowSchema(msgspec.Struct):
    id: str
    name: str
    slug: str
    description: str
    version: int
    is_active: bool
    graph: dict[str, Any]
    created_at: str
    updated_at: str


class WorkflowChatMessage(msgspec.Struct):
    role: str
    content: str


class WorkflowChatBody(msgspec.Struct):
    messages: list[WorkflowChatMessage]
    current_graph: dict[str, Any] | None = None


class WorkflowChatResponseSchema(msgspec.Struct):
    reply: str
    suggested_name: str
    suggested_description: str
    graph: dict[str, Any] | None = None


class WorkflowRunStartBody(msgspec.Struct):
    inputs: dict[str, Any] = msgspec.field(default_factory=dict)
    title: str = ""
    idempotency_key: str = ""


class StepResumeBody(msgspec.Struct):
    approved: bool = True
    note: str = ""
    payload: dict[str, Any] = msgspec.field(default_factory=dict)


class StepRunSchema(msgspec.Struct):
    id: str
    step_key: str
    kind: str
    depends_on: list[str]
    status: str
    attempt: int
    max_attempts: int
    output: dict[str, Any]
    error: str
    started_at: str | None = None
    finished_at: str | None = None


class WorkflowRunProgressSchema(msgspec.Struct):
    done: int
    total: int


class WorkflowRunSchema(msgspec.Struct):
    id: str
    workflow_id: str | None
    workflow_version: int
    definition_key: str
    title: str
    status: str
    progress: WorkflowRunProgressSchema
    input: dict[str, Any]
    output: dict[str, Any]
    error: str
    started_at: str | None
    finished_at: str | None
    created_at: str
    steps: list[StepRunSchema]
