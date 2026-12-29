"""Block registry: single source of truth for Workflow Creator and DAG Engine."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel


@dataclass(frozen=True, slots=True)
class StepContext:
    """Runtime context passed to every Block handler."""

    run_id: str
    org_id: str
    step_key: str
    attempt: int
    idempotency_key: str
    inputs: dict[str, Any]
    config: BaseModel
    bound_inputs: dict[str, Any]
    upstream: dict[str, dict[str, Any]]


@dataclass(frozen=True, slots=True)
class StepResult:
    """Outcome returned by a Block handler."""

    output: dict[str, Any] = field(default_factory=dict)
    status: Literal["succeeded", "waiting_human"] = "succeeded"


@dataclass(frozen=True, slots=True)
class BlockSpec:
    """Metadata, schemas, and handler for one workflow Block primitive."""

    kind: str
    label: str
    description: str
    config_schema: type[BaseModel]
    handler: Callable[[StepContext], StepResult]
    output_schema: type[BaseModel] | None = None
    category: str = "core"


_LOCK = threading.Lock()
_BLOCKS: dict[str, BlockSpec] = {}


def register_block(spec: BlockSpec, *, replace: bool = True) -> None:
    """Register a BlockSpec by `spec.kind`."""
    with _LOCK:
        if not replace and spec.kind in _BLOCKS:
            return
        _BLOCKS[spec.kind] = spec


def unregister_block(kind: str) -> None:
    """Remove a BlockSpec (primarily for tests)."""
    with _LOCK:
        _BLOCKS.pop(kind, None)


def get_block(kind: str) -> BlockSpec:
    """Return the registered BlockSpec for `kind` or raise KeyError."""
    with _LOCK:
        if kind not in _BLOCKS:
            raise KeyError(f"Unknown block kind: {kind!r}")
        return _BLOCKS[kind]


def list_blocks() -> list[BlockSpec]:
    """Return all registered BlockSpecs sorted by category and kind."""
    with _LOCK:
        return sorted(_BLOCKS.values(), key=lambda b: (b.category, b.kind))


def block_catalog_payload() -> list[dict[str, Any]]:
    """JSON-safe Block catalog for DMR API, Svelte Creator, and AI Creator."""
    items: list[dict[str, Any]] = []
    for block in list_blocks():
        items.append(
            {
                "kind": block.kind,
                "label": block.label,
                "description": block.description,
                "category": block.category,
                "config_schema": block.config_schema.model_json_schema(),
                "output_schema": (
                    block.output_schema.model_json_schema()
                    if block.output_schema is not None
                    else None
                ),
            }
        )
    return items
