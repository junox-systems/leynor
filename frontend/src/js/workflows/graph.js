const STEP_KEY_RE = /^[a-z][a-z0-9_]{0,63}$/;
const BINDING_RE = /^(input|steps\.[a-z][a-z0-9_]{0,63}\.output)(?:\.[a-zA-Z0-9_]+)*$/;

export function statusBadgeVariant(status) {
  if (status === "failed" || status === "cancelled") return "destructive";
  if (status === "succeeded") return "primary";
  if (status === "waiting_human" || status === "running") return "secondary";
  return "outline";
}

export function readCookie(cookieName) {
  const match = document.cookie
    .split("; ")
    .find((row) => row.startsWith(`${cookieName}=`));
  return match ? decodeURIComponent(match.split("=").slice(1).join("=")) : "";
}

/**
 * Dispatch a Basecoat toast with static client-authored strings only (never server/LLM data).
 */
export function notify(title, category = "info") {
  document.dispatchEvent(
    new CustomEvent("basecoat:toast", {
      detail: { config: { category, title } },
    }),
  );
}

export function nextStepKey(kind, nodes) {
  let prefix = String(kind || "step")
    .toLowerCase()
    .replace(/[^a-z0-9_]/g, "_")
    .replace(/^[^a-z]+/, "");
  if (!prefix) prefix = "step";
  const used = new Set((nodes ?? []).map((n) => n.step_key));
  let idx = (nodes?.length ?? 0) + 1;
  const maxPrefixLen = Math.max(1, 64 - String(idx).length - 1);
  let candidate = `${prefix.slice(0, maxPrefixLen)}_${idx}`;
  while (used.has(candidate)) {
    idx += 1;
    const len = Math.max(1, 64 - String(idx).length - 1);
    candidate = `${prefix.slice(0, len)}_${idx}`;
  }
  return candidate;
}

/**
 * Compute deterministic left-to-right topological positions for a WorkflowGraph.
 */
export function computeTopologicalPositions(nodes, existingPositions = null) {
  const nodeMap = new Map(nodes.map((n) => [n.step_key, n]));
  const depth = new Map();

  function getDepth(key, visiting = new Set()) {
    if (depth.has(key)) return depth.get(key);
    if (visiting.has(key)) return 0;
    visiting.add(key);
    const node = nodeMap.get(key);
    const deps = Array.isArray(node?.depends_on) ? node.depends_on : [];
    let maxParent = -1;
    for (const dep of deps) {
      if (nodeMap.has(dep)) {
        maxParent = Math.max(maxParent, getDepth(dep, visiting));
      }
    }
    visiting.delete(key);
    const d = maxParent + 1;
    depth.set(key, d);
    return d;
  }

  for (const n of nodes) getDepth(n.step_key);

  const occupied = [...(existingPositions?.values() ?? [])];
  const overlaps = (x, y) =>
    occupied.some((p) => Math.abs(p.x - x) < 220 && Math.abs(p.y - y) < 100);

  const rowCounts = new Map();
  const positions = new Map();
  for (const n of nodes) {
    if (existingPositions?.has(n.step_key)) {
      positions.set(n.step_key, existingPositions.get(n.step_key));
      continue;
    }
    const col = depth.get(n.step_key) ?? 0;
    let row = rowCounts.get(col) ?? 0;
    let x = col * 290 + 40;
    let y = row * 140 + 40;
    while (overlaps(x, y)) {
      row += 1;
      y = row * 140 + 40;
    }
    rowCounts.set(col, row + 1);
    const pos = { x, y };
    occupied.push(pos);
    positions.set(n.step_key, pos);
  }
  return positions;
}

export function graphToFlow(
  graph,
  {
    existingPositions = null,
    blocksByKind = {},
    stepStates = null,
    errorsByStep = {},
    selectedKey = null,
  } = {},
) {
  const rawNodes = Array.isArray(graph?.nodes) ? graph.nodes : [];
  const autoPositions = computeTopologicalPositions(rawNodes, existingPositions);

  const flowNodes = rawNodes.map((node) => {
    const pos = existingPositions?.get(node.step_key) ??
      autoPositions.get(node.step_key) ?? { x: 40, y: 40 };
    const stepState = stepStates?.[node.step_key] ?? null;
    return {
      id: node.step_key,
      type: "block",
      position: pos,
      selected: selectedKey === node.step_key,
      data: {
        node,
        block: blocksByKind[node.kind] ?? null,
        stepState,
        errors: errorsByStep[node.step_key] ?? [],
        bindingCount: Object.keys(node.input_bindings ?? {}).length,
      },
    };
  });

  const knownKeys = new Set(rawNodes.map((n) => n.step_key));
  const flowEdges = [];
  for (const node of rawNodes) {
    const deps = Array.isArray(node.depends_on) ? node.depends_on : [];
    for (const dep of deps) {
      if (!knownKeys.has(dep)) continue;
      const targetState = stepStates?.[node.step_key]?.status;
      flowEdges.push({
        id: `${dep}->${node.step_key}`,
        source: dep,
        target: node.step_key,
        animated: targetState === "running",
      });
    }
  }

  return { nodes: flowNodes, edges: flowEdges };
}

export function flowToGraph(flowNodes, flowEdges) {
  const depsByTarget = new Map();
  for (const edge of flowEdges ?? []) {
    if (!edge?.source || !edge?.target || edge.source === edge.target) continue;
    const list = depsByTarget.get(edge.target) ?? [];
    if (!list.includes(edge.source)) list.push(edge.source);
    depsByTarget.set(edge.target, list);
  }

  return {
    nodes: (flowNodes ?? []).map((fn) => {
      const base = fn.data?.node ?? {};
      return {
        ...base,
        step_key: fn.id,
        depends_on: depsByTarget.get(fn.id) ?? [],
      };
    }),
  };
}

/**
 * Return step_keys that can safely be parents of `stepKey` without creating a cycle.
 */
export function validAncestors(stepKey, graph) {
  const nodes = Array.isArray(graph?.nodes) ? graph.nodes : [];
  const children = new Map(nodes.map((n) => [n.step_key, []]));
  for (const n of nodes) {
    const deps = Array.isArray(n.depends_on) ? n.depends_on : [];
    for (const dep of deps) {
      if (children.has(dep)) children.get(dep).push(n.step_key);
    }
  }

  const descendants = new Set([stepKey]);
  const stack = [stepKey];
  while (stack.length) {
    const cur = stack.pop();
    for (const child of children.get(cur) ?? []) {
      if (!descendants.has(child)) {
        descendants.add(child);
        stack.push(child);
      }
    }
  }

  return nodes.filter((n) => !descendants.has(n.step_key));
}

export function renameStepKey(graph, oldKey, newKey) {
  const nodes = (graph?.nodes ?? []).map((n) => {
    const nextKey = n.step_key === oldKey ? newKey : n.step_key;
    const nextDeps = (Array.isArray(n.depends_on) ? n.depends_on : []).map((d) =>
      d === oldKey ? newKey : d,
    );
    const nextBindings = {};
    for (const [k, expr] of Object.entries(n.input_bindings ?? {})) {
      const prefix = `steps.${oldKey}.output`;
      if (typeof expr === "string" && (expr === prefix || expr.startsWith(`${prefix}.`))) {
        nextBindings[k] = `steps.${newKey}.output${expr.slice(prefix.length)}`;
      } else {
        nextBindings[k] = expr;
      }
    }
    return {
      ...n,
      step_key: nextKey,
      depends_on: nextDeps,
      input_bindings: nextBindings,
    };
  });
  return { ...graph, nodes };
}

export function validateGraphLocal(graph, blocksByKind = {}) {
  const graphErrors = [];
  const stepErrors = {};
  const addStepErr = (key, msg) => {
    if (!stepErrors[key]) stepErrors[key] = [];
    stepErrors[key].push(msg);
  };

  const nodes = Array.isArray(graph?.nodes) ? graph.nodes : [];
  if (!nodes.length) {
    graphErrors.push("Workflow must have at least one step.");
    return { graphErrors, stepErrors };
  }

  const counts = new Map();
  for (const n of nodes) {
    counts.set(n.step_key, (counts.get(n.step_key) ?? 0) + 1);
  }

  const keySet = new Set(nodes.map((n) => n.step_key));
  for (const n of nodes) {
    if (!STEP_KEY_RE.test(n.step_key ?? "")) {
      addStepErr(n.step_key, "step_key must be lowercase snake_case.");
    }
    if ((counts.get(n.step_key) ?? 0) > 1) {
      addStepErr(n.step_key, "Duplicate step_key.");
    }
    const deps = Array.isArray(n.depends_on) ? n.depends_on : [];
    if (n.depends_on !== undefined && !Array.isArray(n.depends_on)) {
      addStepErr(n.step_key, "depends_on must be an array.");
    }
    for (const dep of deps) {
      if (!keySet.has(dep)) addStepErr(n.step_key, `Unknown dependency: ${dep}`);
      if (dep === n.step_key) addStepErr(n.step_key, "Step cannot depend on itself.");
    }
    const block = blocksByKind[n.kind];
    if (!block) {
      addStepErr(n.step_key, `Unknown block kind: ${n.kind}`);
    } else {
      const required = block.config_schema?.required ?? [];
      for (const reqField of required) {
        const val = n.config?.[reqField];
        if (val === undefined || val === null || val === "") {
          addStepErr(n.step_key, `Missing required config: ${reqField}`);
        }
      }
    }
    for (const [varName, expr] of Object.entries(n.input_bindings ?? {})) {
      if (!STEP_KEY_RE.test(varName)) {
        addStepErr(n.step_key, `Invalid binding variable: ${varName}`);
      }
      if (!BINDING_RE.test(expr)) {
        addStepErr(n.step_key, `Invalid binding path for ${varName}`);
      }
    }
  }

  // Kahn's topological sort for cycle detection.
  const inDegree = new Map(nodes.map((n) => [n.step_key, 0]));
  const adj = new Map(nodes.map((n) => [n.step_key, []]));
  for (const n of nodes) {
    const deps = Array.isArray(n.depends_on) ? n.depends_on : [];
    for (const dep of deps) {
      if (keySet.has(dep) && dep !== n.step_key) {
        adj.get(dep).push(n.step_key);
        inDegree.set(n.step_key, (inDegree.get(n.step_key) ?? 0) + 1);
      }
    }
  }
  const queue = [];
  for (const [k, deg] of inDegree) {
    if (deg === 0) queue.push(k);
  }
  let visited = 0;
  while (queue.length) {
    const cur = queue.shift();
    visited += 1;
    for (const nxt of adj.get(cur) ?? []) {
      const nextDeg = inDegree.get(nxt) - 1;
      inDegree.set(nxt, nextDeg);
      if (nextDeg === 0) queue.push(nxt);
    }
  }
  if (visited < keySet.size) {
    graphErrors.push("Workflow graph contains a dependency cycle.");
  }

  return { graphErrors, stepErrors };
}
