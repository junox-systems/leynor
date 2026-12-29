"""AI Chat Workflow Creator using pydantic-ai with bounded self-correction."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from pydantic_ai import Agent, ModelRetry, RunContext

from apps.ai.services import llm
from apps.workflows.registry import block_catalog_payload
from apps.workflows.schemas import WorkflowDraft, WorkflowGraph

WORKFLOW_CREATOR_PURPOSE = "workflow.create"

_SYSTEM_PROMPT = """You are Leynor's Workflow Creator assistant.
Given the user's requirements, desired outcomes, and the available Blocks catalog,
design a valid, minimal, deterministic workflow DAG (`WorkflowDraft`).

Rules:
- Use ONLY `kind` values present in the Blocks catalog.
- Keep `step_key` concise lowercase snake_case (e.g. `score_items`, `approve_draft`).
- Wire dependencies via `depends_on` (acyclic DAG).
- Bind data explicitly via `input_bindings` using `input.<field>` or `steps.<ancestor>.output.<field>`.
- For `sandbox` blocks, remember Monty runs a safe Python subset (no network/FS/pip); bound inputs
  appear as top-level variables plus `workflow_input`.
- Always produce a best-effort runnable `graph` from the user's description using reasonable defaults.
  Only set `graph` to null if the user has not described any workflow action at all.
- In `reply`, write 1-2 plain-text sentences explaining the workflow you drafted or what you changed (no special tags).
"""

_CONTROL_TAG_RE = re.compile(r"<\|[^|]+\|>")


def _build_prompt(
    messages: list[dict[str, str]],
    current_graph: dict[str, Any] | None,
) -> str:
    catalog = json.dumps(block_catalog_payload(), indent=2)
    history_lines = [
        f"{m.get('role', 'user').upper()}: {m.get('content', '')}"
        for m in messages[-12:]
    ]
    parts = [
        "Available Blocks catalog:",
        catalog,
    ]
    if current_graph:
        parts.extend(
            [
                "Current workflow draft JSON (modify or refine this if asked):",
                json.dumps(current_graph, indent=2),
            ]
        )
    parts.extend(["Conversation:", "\n".join(history_lines)])
    return "\n\n".join(parts)


def generate_workflow_draft(
    messages: list[dict[str, str]],
    *,
    current_graph: dict[str, Any] | None = None,
    model: Any = None,
) -> WorkflowDraft:
    """Run one turn of the Workflow Creator chat with Pydantic self-correction."""
    if model is None:
        resolved_model, model_settings = llm(WORKFLOW_CREATOR_PURPOSE)
    else:
        resolved_model, model_settings = model, None
    agent: Agent[None, WorkflowDraft] = Agent(
        resolved_model,
        output_type=WorkflowDraft,
        system_prompt=_SYSTEM_PROMPT,
        model_settings=model_settings,
        retries=3,
    )

    @agent.output_validator
    def _validate_draft(ctx: RunContext[None], draft: WorkflowDraft) -> WorkflowDraft:
        cleaned_reply = _CONTROL_TAG_RE.sub("", draft.reply).strip()
        if not cleaned_reply or cleaned_reply in {"...", "Concise"}:
            raise ModelRetry("reply must be a real 1-2 sentence explanation for the user.")
        if "<|" in draft.suggested_name or len(draft.suggested_name) > 80:
            raise ModelRetry(
                "suggested_name must be a clean short title (<=80 chars) with no special tags or reasoning."
            )
        if draft.graph is not None:
            try:
                WorkflowGraph.model_validate(draft.graph.model_dump())
            except Exception as exc:
                raise ModelRetry(f"WorkflowGraph validation failed: {exc}") from exc
        return draft

    prompt = _build_prompt(messages, current_graph)
    result = asyncio.run(agent.run(prompt))
    draft = result.output
    cleaned_reply = _CONTROL_TAG_RE.sub("", draft.reply).strip()
    cleaned_name = (
        ""
        if (draft.graph is None or "<|" in draft.suggested_name or len(draft.suggested_name) > 80)
        else draft.suggested_name.strip()
    )
    cleaned_desc = (
        ""
        if (draft.graph is None or "<|" in draft.suggested_description)
        else draft.suggested_description.strip()
    )
    return draft.model_copy(
        update={
            "reply": cleaned_reply or "Updated workflow draft.",
            "suggested_name": cleaned_name,
            "suggested_description": cleaned_desc,
        }
    )
