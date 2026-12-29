import assert from "node:assert/strict";
import test from "node:test";
import {
  flowToGraph,
  graphToFlow,
  nextStepKey,
  renameStepKey,
  validAncestors,
  validateGraphLocal,
} from "./graph.js";

const blocksByKind = {
  sandbox: {
    kind: "sandbox",
    config_schema: { required: ["code"] },
  },
  human_gate: {
    kind: "human_gate",
    config_schema: { required: ["prompt"] },
  },
};

test("graphToFlow and flowToGraph roundtrip preserves config and bindings", () => {
  const graph = {
    nodes: [
      {
        step_key: "a",
        kind: "sandbox",
        label: "A",
        depends_on: [],
        config: { code: "x + 1" },
        input_bindings: { x: "input.x" },
        max_attempts: 3,
        timeout_s: 120,
      },
      {
        step_key: "b",
        kind: "human_gate",
        label: "B",
        depends_on: ["a"],
        config: { prompt: "Approve?", require_note: true },
        input_bindings: { val: "steps.a.output.value" },
        max_attempts: 2,
        timeout_s: 60,
      },
    ],
  };

  const { nodes, edges } = graphToFlow(graph, { blocksByKind });
  assert.equal(nodes.length, 2);
  assert.equal(edges.length, 1);
  assert.equal(edges[0].source, "a");
  assert.equal(edges[0].target, "b");
  assert.ok(nodes[1].position.x > nodes[0].position.x);

  const roundtrip = flowToGraph(nodes, edges);
  assert.deepEqual(roundtrip, graph);
});

test("validAncestors excludes self and descendants to prevent cycles", () => {
  const graph = {
    nodes: [
      { step_key: "root", depends_on: [] },
      { step_key: "mid", depends_on: ["root"] },
      { step_key: "leaf", depends_on: ["mid"] },
      { step_key: "branch", depends_on: [] },
    ],
  };
  const allowed = validAncestors("mid", graph).map((n) => n.step_key);
  assert.deepEqual(allowed, ["root", "branch"]);
});

test("renameStepKey updates step_key, depends_on, and bindings atomically", () => {
  const graph = {
    nodes: [
      { step_key: "s1", depends_on: [], input_bindings: {} },
      {
        step_key: "s2",
        depends_on: ["s1"],
        input_bindings: {
          a: "steps.s1.output.value",
          b: "steps.s10.output.value",
        },
      },
    ],
  };
  const renamed = renameStepKey(graph, "s1", "score");
  assert.equal(renamed.nodes[0].step_key, "score");
  assert.deepEqual(renamed.nodes[1].depends_on, ["score"]);
  assert.equal(renamed.nodes[1].input_bindings.a, "steps.score.output.value");
  assert.equal(renamed.nodes[1].input_bindings.b, "steps.s10.output.value");
});

test("validateGraphLocal catches cycles, duplicates, and missing required config", () => {
  const cyclic = {
    nodes: [
      { step_key: "a", kind: "sandbox", depends_on: ["b"], config: {} },
      { step_key: "b", kind: "sandbox", depends_on: ["a"], config: { code: "1" } },
    ],
  };
  const res = validateGraphLocal(cyclic, blocksByKind);
  assert.ok(res.graphErrors.some((e) => e.includes("cycle")));
  assert.ok(res.stepErrors.a.some((e) => e.includes("code")));

  const dup = {
    nodes: [
      { step_key: "a", kind: "sandbox", depends_on: [], config: { code: "1" } },
      { step_key: "a", kind: "sandbox", depends_on: [], config: { code: "2" } },
    ],
  };
  const dupRes = validateGraphLocal(dup, blocksByKind);
  assert.ok(dupRes.stepErrors.a.some((e) => e.includes("Duplicate")));
});

test("nextStepKey avoids collisions and normalizes invalid prefixes within 64 chars", () => {
  const nodes = [{ step_key: "sandbox_1" }, { step_key: "sandbox_2" }];
  assert.equal(nextStepKey("sandbox", nodes), "sandbox_3");
  const normalized = nextStepKey("123-MyVeryLongKindName_" + "x".repeat(60), []);
  assert.match(normalized, /^[a-z][a-z0-9_]{0,63}$/);
});

test("validateGraphLocal handles non-array depends_on without throwing", () => {
  const bad = {
    nodes: [{ step_key: "a", kind: "sandbox", depends_on: 123, config: { code: "1" } }],
  };
  const res = validateGraphLocal(bad, blocksByKind);
  assert.ok(res.stepErrors.a.some((e) => e.includes("array")));
});
