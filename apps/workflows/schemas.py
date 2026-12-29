"""Pydantic schemas for Workflow DAG definitions and AI chat drafts."""

from __future__ import annotations

import re
from collections import deque
from typing import Any

from pydantic import BaseModel, Field, ValidationError, model_validator

from apps.workflows.registry import get_block

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_BINDING_RE = re.compile(r"^(input|steps\.[a-z][a-z0-9_]{0,63}\.output)(?:\.[a-zA-Z0-9_]+)*$")


def _ancestors_of(
    step_key: str,
    deps_map: dict[str, list[str]],
) -> set[str]:
    seen: set[str] = set()
    stack = list(deps_map.get(step_key, []))
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(deps_map.get(cur, []))
    return seen


class WorkflowNodeSpec(BaseModel):
    """One Block step inside a WorkflowGraph."""

    step_key: str = Field(..., description="Unique snake_case identifier, e.g. 'score_chunks'")
    kind: str = Field(..., description="Registered Block kind, e.g. 'sandbox', 'human_gate'")
    label: str = Field(default="", description="Short human-readable step title")
    depends_on: list[str] = Field(
        default_factory=list,
        description="Upstream step_keys that must succeed before this step runs",
    )
    config: dict[str, Any] = Field(
        default_factory=dict,
        description="Block-specific configuration matching the Block's config_schema",
    )
    input_bindings: dict[str, str] = Field(
        default_factory=dict,
        description="Map of input variable name -> 'input.<field>' or 'steps.<ancestor>.output.<field>'",
    )
    max_attempts: int = Field(default=3, ge=1, le=10)
    timeout_s: int = Field(default=120, ge=5, le=1800)

    @model_validator(mode="after")
    def _validate_node(self) -> WorkflowNodeSpec:
        if not _KEY_RE.match(self.step_key):
            raise ValueError(
                f"step_key {self.step_key!r} must be lowercase snake_case (a-z, 0-9, _)"
            )
        try:
            block = get_block(self.kind)
        except KeyError:
            raise ValueError(f"Unknown block kind {self.kind!r} on step {self.step_key!r}") from None
        try:
            parsed = block.config_schema.model_validate(self.config)
            self.config = parsed.model_dump()
        except ValidationError as exc:
            raise ValueError(f"Invalid config for step {self.step_key!r} ({self.kind}): {exc}") from exc

        for var_name, expr in self.input_bindings.items():
            if not _KEY_RE.match(var_name):
                raise ValueError(
                    f"Binding key {var_name!r} on step {self.step_key!r} must be snake_case"
                )
            if not _BINDING_RE.match(expr):
                raise ValueError(
                    f"Invalid binding {expr!r} on step {self.step_key!r}; "
                    "expected 'input.<path>' or 'steps.<step_key>.output.<path>'"
                )
        return self


class WorkflowGraph(BaseModel):
    """Validated DAG of Block steps."""

    nodes: list[WorkflowNodeSpec] = Field(..., min_length=1, max_length=50)

    @model_validator(mode="after")
    def _validate_dag(self) -> WorkflowGraph:
        keys = [n.step_key for n in self.nodes]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate step_key in workflow graph")

        node_map = {n.step_key: n for n in self.nodes}
        deps_map = {n.step_key: list(n.depends_on) for n in self.nodes}

        for node in self.nodes:
            if len(set(node.depends_on)) != len(node.depends_on):
                raise ValueError(f"Duplicate depends_on entry on step {node.step_key!r}")
            for dep in node.depends_on:
                if dep not in node_map:
                    raise ValueError(
                        f"Step {node.step_key!r} depends_on unknown step {dep!r}"
                    )
                if dep == node.step_key:
                    raise ValueError(f"Step {node.step_key!r} cannot depend on itself")

        # Kahn's topological sort for cycle detection.
        in_degree = {k: len(deps_map[k]) for k in keys}
        children: dict[str, list[str]] = {k: [] for k in keys}
        for k, deps in deps_map.items():
            for d in deps:
                children[d].append(k)

        queue = deque([k for k in keys if in_degree[k] == 0])
        visited = 0
        while queue:
            cur = queue.popleft()
            visited += 1
            for nxt in children[cur]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    queue.append(nxt)

        if visited != len(keys):
            raise ValueError("Cycle detected in workflow graph; workflows must be acyclic")

        # Validate input_bindings reference ancestors in depends_on.
        for node in self.nodes:
            ancestors = _ancestors_of(node.step_key, deps_map)
            for var_name, expr in node.input_bindings.items():
                if expr.startswith("steps."):
                    ref_step = expr.split(".", 2)[1]
                    if ref_step not in ancestors:
                        raise ValueError(
                            f"Binding {var_name!r} on step {node.step_key!r} references "
                            f"{ref_step!r}, which is not an ancestor in depends_on"
                        )
        return self


class WorkflowDraft(BaseModel):
    """Structured output returned by the AI Workflow Creator chat."""

    reply: str = Field(..., description="Concise explanation of the workflow or question for the user")
    suggested_name: str = Field(default="", description="Short workflow name")
    suggested_description: str = Field(default="", description="One-sentence summary of outcome")
    graph: WorkflowGraph | None = Field(
        default=None,
        description="Validated workflow DAG when enough requirements are known, else null",
    )
