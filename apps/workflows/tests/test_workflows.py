from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from apps.orgs.models import Organization
from apps.workflows import engine, services
from apps.workflows.models import StepRun, WorkflowRun
from apps.workflows.schemas import WorkflowGraph


def _sandbox_graph():
    return {
        "nodes": [
            {
                "step_key": "double_input",
                "kind": "sandbox",
                "label": "Double input",
                "config": {"code": "n * 2"},
                "input_bindings": {"n": "input.value"},
            },
            {
                "step_key": "add_ten",
                "kind": "sandbox",
                "label": "Add ten",
                "depends_on": ["double_input"],
                "config": {"code": "prev + 10"},
                "input_bindings": {"prev": "steps.double_input.output.value"},
            },
        ]
    }


class BlockAndGraphValidationTests(TestCase):
    def test_builtin_blocks_registered(self):
        kinds = {b["kind"] for b in services.list_blocks()}
        assert {"sandbox", "human_gate"}.issubset(kinds)

    def test_cycle_rejected(self):
        bad = {
            "nodes": [
                {"step_key": "a", "kind": "sandbox", "depends_on": ["b"], "config": {"code": "1"}},
                {"step_key": "b", "kind": "sandbox", "depends_on": ["a"], "config": {"code": "1"}},
            ]
        }
        with pytest.raises(ValidationError, match="Cycle"):
            services.validate_graph(bad)

    def test_non_ancestor_binding_rejected(self):
        bad = {
            "nodes": [
                {"step_key": "a", "kind": "sandbox", "config": {"code": "1"}},
                {
                    "step_key": "b",
                    "kind": "sandbox",
                    "config": {"code": "x"},
                    "input_bindings": {"x": "steps.a.output.value"},
                },
            ]
        }
        with pytest.raises(ValidationError, match="ancestor"):
            services.validate_graph(bad)

    def test_unknown_block_rejected(self):
        bad = {"nodes": [{"step_key": "a", "kind": "nope", "config": {}}]}
        with pytest.raises(ValidationError, match="Unknown block"):
            services.validate_graph(bad)


class WorkflowExecutionTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme")

    def test_save_workflow_bumps_version_and_snapshots_run(self):
        wf = services.save_workflow(
            self.org,
            name="Math Flow",
            graph=_sandbox_graph(),
        )
        assert wf.version == 1

        with self.captureOnCommitCallbacks(execute=True):
            run = services.start_run(self.org, workflow=wf, inputs={"value": 7})
        run.refresh_from_db()
        assert run.status == WorkflowRun.Status.SUCCEEDED
        assert run.workflow_version == 1
        assert run.output_json["add_ten"]["value"] == 24

        # Updating workflow bumps version without mutating past run snapshot.
        wf2 = services.save_workflow(
            self.org,
            name="Math Flow",
            slug=wf.slug,
            graph={
                "nodes": [
                    {
                        "step_key": "only",
                        "kind": "sandbox",
                        "config": {"code": "99"},
                    }
                ]
            },
        )
        assert wf2.version == 2
        run.refresh_from_db()
        assert len(run.graph_json["nodes"]) == 2

    def test_idempotency_key_deduplicates_start_run(self):
        wf = services.save_workflow(self.org, name="Flow", graph=_sandbox_graph())
        r1 = services.start_run(self.org, workflow=wf, inputs={"value": 3}, idempotency_key="req-1")
        r2 = services.start_run(self.org, workflow=wf, inputs={"value": 99}, idempotency_key="req-1")
        assert r1.id == r2.id

    def test_human_gate_pause_and_resume_approve_and_reject(self):
        graph = {
            "nodes": [
                {
                    "step_key": "prep",
                    "kind": "sandbox",
                    "config": {"code": "x + 1"},
                    "input_bindings": {"x": "input.x"},
                },
                {
                    "step_key": "gate",
                    "kind": "human_gate",
                    "depends_on": ["prep"],
                    "config": {"prompt": "Approve?", "require_note": True},
                },
                {
                    "step_key": "finish",
                    "kind": "sandbox",
                    "depends_on": ["gate"],
                    "config": {"code": "note.upper()"},
                    "input_bindings": {"note": "steps.gate.output.note"},
                },
            ]
        }
        with self.captureOnCommitCallbacks(execute=True):
            run = services.start_run(self.org, graph=graph, inputs={"x": 4})
        run.refresh_from_db()
        assert run.status == WorkflowRun.Status.WAITING_HUMAN

        with pytest.raises(ValidationError, match="note"):
            services.resume_step(run, "gate", approved=True, note="")

        with self.captureOnCommitCallbacks(execute=True):
            services.resume_step(run, "gate", approved=True, note="ship it")
        run.refresh_from_db()
        assert run.status == WorkflowRun.Status.SUCCEEDED
        assert run.output_json["finish"]["value"] == "SHIP IT"

        # Rejection fails the run and cancels downstream.
        with self.captureOnCommitCallbacks(execute=True):
            run2 = services.start_run(self.org, graph=graph, inputs={"x": 4})
        with self.captureOnCommitCallbacks(execute=True):
            services.resume_step(run2, "gate", approved=False, note="no")
        run2.refresh_from_db()
        assert run2.status == WorkflowRun.Status.FAILED
        assert run2.steps.get(step_key="finish").status == StepRun.Status.CANCELLED

    def test_reap_stuck_steps_recovers_expired_lease(self):
        wf = services.save_workflow(
            self.org,
            name="Reap",
            graph={"nodes": [{"step_key": "s1", "kind": "sandbox", "config": {"code": "42"}}]},
        )
        run = WorkflowRun.objects.create(
            organization=self.org,
            workflow=wf,
            status=WorkflowRun.Status.RUNNING,
            graph_json=wf.graph_json,
        )
        step = StepRun.objects.create(
            run=run,
            step_key="s1",
            kind="sandbox",
            config_json={"code": "42"},
            status=StepRun.Status.RUNNING,
            attempt=1,
            max_attempts=3,
            lease_until=timezone.now() - timedelta(minutes=1),
        )
        with self.captureOnCommitCallbacks(execute=True):
            reaped = engine.reap_stuck_steps()
        assert reaped == 1
        run.refresh_from_db()
        step.refresh_from_db()
        assert run.status == WorkflowRun.Status.SUCCEEDED
        assert step.output_json["value"] == 42

    def test_cancel_run_stops_waiting_steps(self):
        with self.captureOnCommitCallbacks(execute=True):
            run = services.start_run(
                self.org,
                graph={"nodes": [{"step_key": "g", "kind": "human_gate", "config": {"prompt": "Wait"}}]},
            )
        services.cancel_run(run)
        run.refresh_from_db()
        assert run.status == WorkflowRun.Status.CANCELLED
        assert run.steps.get(step_key="g").status == StepRun.Status.CANCELLED

    def test_large_step_output_offloads_to_artifact_store(self):
        with self.captureOnCommitCallbacks(execute=True):
            run = services.start_run(
                self.org,
                graph={
                    "nodes": [
                        {
                            "step_key": "big",
                            "kind": "sandbox",
                            "config": {"code": "'x' * 70000"},
                        }
                    ]
                },
            )
        run.refresh_from_db()
        assert run.status == WorkflowRun.Status.SUCCEEDED
        out = run.output_json["big"]
        assert out["truncated"] is True
        assert out["artifact_key"].startswith(f"workflows/{run.id}/big/")


class AICreatorTests(TestCase):
    def test_chat_draft_workflow_self_corrects_invalid_graph(self):
        calls = {"n": 0}

        def responder(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            calls["n"] += 1
            tool_name = info.output_tools[0].name
            if calls["n"] == 1:
                # Invalid: unknown block kind triggers ModelRetry.
                payload = {
                    "reply": "Drafting",
                    "suggested_name": "Bad",
                    "graph": {
                        "nodes": [{"step_key": "s1", "kind": "unknown_block", "config": {}}]
                    },
                }
            else:
                payload = {
                    "reply": "Fixed using sandbox block.",
                    "suggested_name": "Score Items",
                    "suggested_description": "Scores items in Monty.",
                    "graph": {
                        "nodes": [
                            {
                                "step_key": "score",
                                "kind": "sandbox",
                                "label": "Score",
                                "config": {"code": "len(items)"},
                                "input_bindings": {"items": "input.items"},
                            }
                        ]
                    },
                }
            return ModelResponse(parts=[ToolCallPart(tool_name=tool_name, args=payload)])

        draft = services.chat_draft_workflow(
            [{"role": "user", "content": "Count items in input"}],
            model=FunctionModel(responder),
        )
        assert calls["n"] == 2
        assert draft.graph is not None
        assert isinstance(draft.graph, WorkflowGraph)
        assert draft.graph.nodes[0].kind == "sandbox"

    def test_creator_chat_unpacks_llm_tuple_when_model_is_none(self):
        from unittest.mock import patch

        from pydantic_ai.messages import ModelResponse, ToolCallPart
        from pydantic_ai.models.function import FunctionModel

        calls = {"n": 0}

        def responder(messages, info):
            calls["n"] += 1
            tool_name = info.output_tools[0].name
            if calls["n"] == 1:
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name=tool_name,
                            args={
                                "reply": "<|message_model|><|content_thinking|>Clarify?",
                                "suggested_name": "<|content_thinking|>Leaked thinking",
                                "graph": None,
                            },
                        )
                    ]
                )
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name=tool_name,
                        args={
                            "reply": "<|message_model|>Clarify?",
                            "suggested_name": "Unused when graph is None",
                            "graph": None,
                        },
                    )
                ]
            )

        with patch(
            "apps.workflows.creator.llm",
            return_value=(FunctionModel(responder), {"temperature": 0.2}),
        ) as mock_llm:
            draft = services.chat_draft_workflow(
                [{"role": "user", "content": "Build a flow"}]
            )
        mock_llm.assert_called_once_with("workflow.create")
        assert calls["n"] == 2
        assert draft.reply == "Clarify?"
        assert draft.suggested_name == ""
        assert draft.graph is None
