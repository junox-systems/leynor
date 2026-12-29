<script>
  import { untrack } from "svelte";
  import WorkflowCanvas from "./WorkflowCanvas.svelte";
  import NodeInspector from "./NodeInspector.svelte";
  import {
    flowToGraph,
    graphToFlow,
    nextStepKey,
    readCookie,
    renameStepKey,
    validAncestors,
    validateGraphLocal,
  } from "../../workflows/graph.js";

  let { blocks = [], workflow = null, urls = {} } = $props();

  const initialGraph = untrack(
    () =>
      workflow?.graph ?? {
        nodes: [
          {
            step_key: "step_1",
            kind: "sandbox",
            label: "Compute",
            depends_on: [],
            config: { code: "workflow_input" },
            input_bindings: {},
            max_attempts: 3,
            timeout_s: 120,
          },
        ],
      },
  );

  const blocksByKind = $derived(Object.fromEntries(blocks.map((b) => [b.kind, b])));
  const blocksByCategory = $derived.by(() => {
    const groups = new Map();
    for (const b of blocks) {
      const cat = b.category || "core";
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat).push(b);
    }
    return [...groups.entries()];
  });

  let name = $state(untrack(() => workflow?.name ?? ""));
  let slug = $state(untrack(() => workflow?.slug ?? ""));
  let version = $state(untrack(() => workflow?.version ?? 0));
  let description = $state(untrack(() => workflow?.description ?? ""));
  let graph = $state(initialGraph);
  let graphText = $state(JSON.stringify(initialGraph, null, 2));
  let jsonError = $state("");

  let selectedStepKey = $state(null);
  let undoStack = $state([]);
  let redoStack = $state([]);
  let lastEditCoalesce = { key: null, at: 0 };
  let dirty = $state(false);
  let fitTrigger = $state(0);

  // Mobile navigation & overlays
  let mobileTab = $state("canvas"); // canvas | steps | chat | json
  let showDetails = $state(false);
  let showJsonDrawer = $state(false);
  let showChat = $state(true);
  let showBlockSheet = $state(false);
  let pendingEdgeSplit = $state(null);
  let showRunModal = $state(false);
  let runInputsText = $state("{}");

  // Chat + network state
  let messages = $state([]);
  let chatInput = $state("");
  let chatBusy = $state(false);
  let desktopChatEl = $state(null);
  let mobileChatEl = $state(null);
  let saveBusy = $state(false);

  $effect(() => {
    void messages.length;
    requestAnimationFrame(() => {
      if (desktopChatEl) desktopChatEl.scrollTop = desktopChatEl.scrollHeight;
      if (mobileChatEl) mobileChatEl.scrollTop = mobileChatEl.scrollHeight;
    });
  });
  let runBusy = $state(false);
  let errorMsg = $state("");
  let statusMsg = $state("");

  const validation = $derived(validateGraphLocal(graph, blocksByKind));
  const selectedNode = $derived(
    (graph.nodes ?? []).find((n) => n.step_key === selectedStepKey) ?? null,
  );

  // Keep xyflow nodes/edges synced from `graph`, preserving dragged positions.
  let positionCache = new Map();
  let flowNodes = $state.raw([]);
  let flowEdges = $state.raw([]);

  function syncFlowFromGraph(nextGraph, resetPositions = false) {
    if (resetPositions) positionCache = new Map();
    const { nodes, edges } = graphToFlow(nextGraph, {
      existingPositions: positionCache,
      blocksByKind,
      errorsByStep: validation.stepErrors,
      selectedKey: selectedStepKey,
    });
    for (const n of nodes) {
      positionCache.set(n.id, n.position);
    }
    flowNodes = nodes;
    flowEdges = edges;
    if (resetPositions) fitTrigger += 1;
  }

  $effect(() => {
    // Only update selection + validation badges in-place; untrack flowNodes to avoid effect loop.
    const stepErrs = validation.stepErrors;
    const sel = selectedStepKey;
    const current = untrack(() => flowNodes);
    if (!current.length) return;
    flowNodes = current.map((fn) => ({
      ...fn,
      selected: fn.id === sel,
      data: {
        ...fn.data,
        errors: stepErrs[fn.id] ?? [],
      },
    }));
  });

  $effect(() => {
    untrack(() => syncFlowFromGraph(initialGraph));
  });

  $effect(() => {
    const onBeforeUnload = (e) => {
      if (!dirty) return;
      e.preventDefault();
      e.returnValue = "";
    };
    const onHtmxLeave = (e) => {
      if (!dirty) return;
      if (!window.confirm("You have unsaved workflow changes. Leave anyway?")) {
        e.preventDefault();
      }
    };
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        if (showRunModal) {
          showRunModal = false;
          return;
        }
        if (showBlockSheet) {
          showBlockSheet = false;
          pendingEdgeSplit = null;
          return;
        }
        if (selectedStepKey) {
          selectedStepKey = null;
          return;
        }
      }
      if (!(e.metaKey || e.ctrlKey)) return;
      const k = e.key.toLowerCase();
      if (k === "s") {
        e.preventDefault();
        saveWorkflow();
      } else if (
        k === "d" &&
        selectedStepKey &&
        !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)
      ) {
        e.preventDefault();
        duplicateNode(selectedStepKey);
      } else if (
        k === "z" &&
        !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)
      ) {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
      }
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    document.addEventListener("htmx:before:request", onHtmxLeave);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("beforeunload", onBeforeUnload);
      document.removeEventListener("htmx:before:request", onHtmxLeave);
      window.removeEventListener("keydown", onKeyDown);
    };
  });

  function makeSnapshot() {
    return {
      graph: structuredClone($state.snapshot(graph)),
      selectedStepKey,
      positions: [...positionCache.entries()],
    };
  }

  function pushUndo(coalesceKey = null) {
    const now = Date.now();
    if (coalesceKey && lastEditCoalesce.key === coalesceKey && now - lastEditCoalesce.at < 600) {
      lastEditCoalesce.at = now;
      return;
    }
    lastEditCoalesce = { key: coalesceKey, at: now };
    undoStack = [...undoStack.slice(-19), makeSnapshot()];
    redoStack = [];
  }

  function applyGraph(
    nextGraph,
    { recordUndo = true, coalesceKey = null, resetPositions = false, preserveText = false } = {},
  ) {
    if (recordUndo) pushUndo(coalesceKey);
    graph = nextGraph;
    if (!preserveText) {
      graphText = JSON.stringify(nextGraph, null, 2);
    }
    jsonError = "";
    dirty = true;
    syncFlowFromGraph(nextGraph, resetPositions);
  }

  function undo() {
    if (!undoStack.length) return;
    const prev = undoStack[undoStack.length - 1];
    undoStack = undoStack.slice(0, -1);
    redoStack = [...redoStack.slice(-19), makeSnapshot()];
    lastEditCoalesce = { key: null, at: 0 };
    positionCache = new Map(prev.positions ?? []);
    selectedStepKey = prev.selectedStepKey ?? null;
    applyGraph(prev.graph, { recordUndo: false });
  }

  function redo() {
    if (!redoStack.length) return;
    const next = redoStack[redoStack.length - 1];
    redoStack = redoStack.slice(0, -1);
    undoStack = [...undoStack.slice(-19), makeSnapshot()];
    lastEditCoalesce = { key: null, at: 0 };
    positionCache = new Map(next.positions ?? []);
    selectedStepKey = next.selectedStepKey ?? null;
    applyGraph(next.graph, { recordUndo: false });
  }

  function addBlockNode(block) {
    errorMsg = "";
    const nodes = [...(graph.nodes ?? [])];
    const stepKey = nextStepKey(block.kind, nodes);
    const defaultConfig =
      block.kind === "sandbox"
        ? { code: "workflow_input" }
        : block.kind === "human_gate"
          ? { prompt: "Approve to continue?", require_note: false }
          : {};

    if (pendingEdgeSplit) {
      const { source, target } = pendingEdgeSplit;
      const newNode = {
        step_key: stepKey,
        kind: block.kind,
        label: block.label,
        depends_on: [source],
        config: defaultConfig,
        input_bindings: {},
        max_attempts: 3,
        timeout_s: 120,
      };
      const updatedNodes = nodes.map((n) =>
        n.step_key === target
          ? {
              ...n,
              depends_on: [...new Set((n.depends_on ?? []).filter((d) => d !== source).concat(stepKey))],
            }
          : n,
      );
      pendingEdgeSplit = null;
      applyGraph({ ...graph, nodes: [...updatedNodes, newNode] }, { resetPositions: true });
      selectedStepKey = stepKey;
      showBlockSheet = false;
      return;
    }

    const parentKey =
      selectedStepKey && nodes.some((n) => n.step_key === selectedStepKey)
        ? selectedStepKey
        : nodes.length
          ? nodes[nodes.length - 1].step_key
          : null;
    const newNode = {
      step_key: stepKey,
      kind: block.kind,
      label: block.label,
      depends_on: parentKey ? [parentKey] : [],
      config: defaultConfig,
      input_bindings: {},
      max_attempts: 3,
      timeout_s: 120,
    };
    applyGraph({ ...graph, nodes: [...nodes, newNode] });
    selectedStepKey = stepKey;
    showBlockSheet = false;
  }

  function updateNode(stepKey, patch) {
    const nextNodes = (graph.nodes ?? []).map((n) =>
      n.step_key === stepKey ? { ...n, ...patch } : n,
    );
    applyGraph({ ...graph, nodes: nextNodes }, { coalesceKey: stepKey });
  }

  function duplicateNode(stepKey) {
    const source = (graph.nodes ?? []).find((n) => n.step_key === stepKey);
    if (!source) return;
    const newKey = nextStepKey(source.kind, graph.nodes ?? []);
    const cloned = structuredClone($state.snapshot(source));
    cloned.step_key = newKey;
    cloned.label = `${source.label || source.step_key} (copy)`;
    const srcPos = positionCache.get(stepKey);
    if (srcPos) {
      positionCache.set(newKey, { x: srcPos.x + 40, y: srcPos.y + 40 });
    }
    applyGraph({ ...graph, nodes: [...(graph.nodes ?? []), cloned] });
    selectedStepKey = newKey;
  }

  function handleRename(oldKey, newKey) {
    if (!/^[a-z][a-z0-9_]{0,63}$/.test(newKey)) {
      errorMsg = "step_key must be lowercase snake_case (a-z, 0-9, _).";
      return false;
    }
    if ((graph.nodes ?? []).some((n) => n.step_key === newKey)) {
      errorMsg = `Step key "${newKey}" already exists.`;
      return false;
    }
    errorMsg = "";
    const pos = positionCache.get(oldKey);
    if (pos) {
      positionCache.delete(oldKey);
      positionCache.set(newKey, pos);
    }
    applyGraph(renameStepKey(graph, oldKey, newKey));
    if (selectedStepKey === oldKey) selectedStepKey = newKey;
    return true;
  }

  function deleteNode(stepKey) {
    const nextNodes = (graph.nodes ?? [])
      .filter((n) => n.step_key !== stepKey)
      .map((n) => ({
        ...n,
        depends_on: (n.depends_on ?? []).filter((d) => d !== stepKey),
      }));
    positionCache.delete(stepKey);
    applyGraph({ ...graph, nodes: nextNodes });
    if (selectedStepKey === stepKey) selectedStepKey = null;
  }

  function handleConnect(connection) {
    if (!connection?.source || !connection?.target || connection.source === connection.target) {
      return;
    }
    const targetNode = (graph.nodes ?? []).find((n) => n.step_key === connection.target);
    if (!targetNode) return;
    if ((targetNode.depends_on ?? []).includes(connection.source)) return;
    const allowed = validAncestors(connection.target, graph).some(
      (a) => a.step_key === connection.source,
    );
    if (!allowed) {
      errorMsg = `Cannot connect ${connection.source} -> ${connection.target}: would create a cycle.`;
      return;
    }
    errorMsg = "";
    updateNode(connection.target, {
      depends_on: [...(targetNode.depends_on ?? []), connection.source],
    });
  }

  function handleFlowDelete({ nodes: deletedNodes, edges: deletedEdges }) {
    if (!deletedNodes?.length && !deletedEdges?.length) return;
    const deletedNodeIds = new Set((deletedNodes ?? []).map((n) => n.id));
    const remainingNodes = flowNodes.filter((n) => !deletedNodeIds.has(n.id));
    const deletedEdgeIds = new Set((deletedEdges ?? []).map((e) => e.id));
    const remainingEdges = flowEdges.filter(
      (e) => !deletedEdgeIds.has(e.id) && !deletedNodeIds.has(e.source) && !deletedNodeIds.has(e.target),
    );
    for (const id of deletedNodeIds) positionCache.delete(id);
    applyGraph(flowToGraph(remainingNodes, remainingEdges));
    if (deletedNodeIds.has(selectedStepKey)) selectedStepKey = null;
  }

  function handleNodeDragStop({ nodes: dragged }) {
    for (const n of dragged ?? []) {
      positionCache.set(n.id, n.position);
    }
  }

  function handleJsonInput(text) {
    graphText = text;
    try {
      const parsed = JSON.parse(text);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || !Array.isArray(parsed.nodes)) {
        jsonError = "JSON must be an object with a nodes array.";
        return;
      }
      for (const n of parsed.nodes) {
        if (!n || typeof n !== "object" || Array.isArray(n) || typeof n.step_key !== "string" || !n.step_key) {
          jsonError = "Every node must be an object with a non-empty step_key.";
          return;
        }
        if (
          n.depends_on !== undefined &&
          (!Array.isArray(n.depends_on) || n.depends_on.some((d) => typeof d !== "string"))
        ) {
          jsonError = `Step "${n.step_key}": depends_on must be an array of strings.`;
          return;
        }
        if (n.config !== undefined && (!n.config || typeof n.config !== "object" || Array.isArray(n.config))) {
          jsonError = `Step "${n.step_key}": config must be an object.`;
          return;
        }
        if (
          n.input_bindings !== undefined &&
          (!n.input_bindings || typeof n.input_bindings !== "object" || Array.isArray(n.input_bindings))
        ) {
          jsonError = `Step "${n.step_key}": input_bindings must be an object.`;
          return;
        }
      }
      jsonError = "";
      applyGraph(parsed, { resetPositions: true, preserveText: true });
    } catch (err) {
      jsonError = String(err.message || err);
    }
  }

  async function sendChat(event) {
    event.preventDefault();
    const text = chatInput.trim();
    if (!text || chatBusy) return;
    errorMsg = "";
    statusMsg = "";
    const nextMessages = [...messages, { role: "user", content: text }];
    messages = nextMessages;
    chatInput = "";
    chatBusy = true;
    try {
      const resp = await fetch(urls.chat, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": readCookie("csrftoken"),
        },
        body: JSON.stringify({
          messages: nextMessages,
          current_graph: graph,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Chat request failed.";
        return;
      }
      const replyText = (data.reply || "").trim() || (data.graph ? "Updated workflow draft." : "No reply returned.");
      messages = [...nextMessages, { role: "assistant", content: replyText }];
      if (data.graph) {
        if (data.suggested_name && !name) name = data.suggested_name;
        if (data.suggested_description && !description) description = data.suggested_description;
        applyGraph(data.graph, { resetPositions: true });
        statusMsg = "Updated workflow draft from AI Creator (Undo available).";
      } else {
        showChat = true;
        statusMsg = "AI Creator replied in chat (no graph changes).";
      }
    } catch (err) {
      errorMsg = String(err);
    } finally {
      chatBusy = false;
    }
  }

  async function saveWorkflow() {
    if (saveBusy) return null;
    errorMsg = "";
    statusMsg = "";
    if (jsonError) {
      errorMsg = `Fix JSON error first: ${jsonError}`;
      return null;
    }
    if (!name.trim()) {
      errorMsg = "Workflow name is required.";
      return null;
    }
    saveBusy = true;
    try {
      const resp = await fetch(urls.save, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": readCookie("csrftoken"),
        },
        body: JSON.stringify({
          name,
          slug,
          description,
          graph,
          is_active: workflow?.is_active ?? true,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Could not save workflow.";
        return null;
      }
      slug = data.slug;
      version = data.version;
      dirty = false;
      statusMsg = `Saved ${data.name} (v${data.version}).`;
      return data;
    } catch (err) {
      errorMsg = String(err);
      return null;
    } finally {
      saveBusy = false;
    }
  }

  async function runWorkflow(event) {
    event.preventDefault();
    if (runBusy) return;
    errorMsg = "";
    let inputs = {};
    if (runInputsText.trim()) {
      try {
        const parsed = JSON.parse(runInputsText);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          errorMsg = "Run inputs must be a JSON object.";
          return;
        }
        inputs = parsed;
      } catch (err) {
        errorMsg = `Invalid run inputs JSON: ${err.message || err}`;
        return;
      }
    }

    runBusy = true;
    try {
      let activeSlug = slug;
      if (!activeSlug || dirty) {
        const saved = await saveWorkflow();
        if (!saved) return;
        activeSlug = saved.slug;
      }
      if (!urls.run_start_template || !urls.run_detail_template) {
        errorMsg = "Run endpoints are not configured.";
        return;
      }
      const runUrl = urls.run_start_template.replace("__SLUG__", encodeURIComponent(activeSlug));
      const resp = await fetch(runUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": readCookie("csrftoken"),
        },
        body: JSON.stringify({ inputs }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Could not start run.";
        return;
      }
      if (typeof data.id !== "string" || !/^[0-9a-f-]{36}$/i.test(data.id)) {
        errorMsg = "Unexpected run ID returned from server.";
        return;
      }
      const detailUrl = urls.run_detail_template.replace(
        "00000000-0000-0000-0000-000000000000",
        data.id,
      );
      window.location.assign(detailUrl);
    } catch (err) {
      errorMsg = String(err);
    } finally {
      runBusy = false;
    }
  }
</script>

<div class="flex h-full w-full flex-col overflow-hidden">
  <!-- Studio Top Bar -->
  <div class="border-border bg-card flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
    <div class="flex min-w-0 flex-1 items-center gap-2">
      <input
        type="text"
        class="input h-8 max-w-xs text-base font-semibold sm:text-sm"
        placeholder="Workflow name"
        aria-label="Workflow name"
        bind:value={name}
        oninput={() => {
          dirty = true;
        }}
      />
      {#if version > 0}
        <span class="badge shrink-0" data-variant="outline">v{version}</span>
      {/if}
      {#if dirty}
        <span class="badge shrink-0" data-variant="secondary">Unsaved</span>
      {/if}
      <button
        type="button"
        class="btn shrink-0"
        data-variant="ghost"
        data-size="sm"
        onclick={() => {
          showDetails = !showDetails;
        }}
      >
        {showDetails ? "Hide details" : "Details"}
      </button>
    </div>

    <div class="flex flex-wrap items-center gap-1.5">
      <button
        type="button"
        class="btn"
        data-variant="outline"
        data-size="sm"
        disabled={!undoStack.length}
        onclick={undo}
      >
        Undo
      </button>
      <button
        type="button"
        class="btn hidden sm:inline-flex"
        data-variant="outline"
        data-size="sm"
        disabled={!redoStack.length}
        onclick={redo}
      >
        Redo
      </button>
      <button
        type="button"
        class="btn hidden sm:inline-flex"
        data-variant="outline"
        data-size="sm"
        onclick={() => syncFlowFromGraph(graph, true)}
      >
        Auto-layout
      </button>
      <button
        type="button"
        class="btn hidden lg:inline-flex"
        data-variant={showJsonDrawer ? "secondary" : "outline"}
        data-size="sm"
        onclick={() => {
          showJsonDrawer = !showJsonDrawer;
        }}
      >
        JSON
      </button>
      <button
        type="button"
        class="btn"
        data-variant="outline"
        data-size="sm"
        onclick={() => {
          showRunModal = true;
        }}
      >
        Test Run
      </button>
      <button type="button" class="btn" data-size="sm" disabled={saveBusy} onclick={saveWorkflow}>
        {saveBusy ? "Saving..." : "Save"}
      </button>
      <a href={urls.index} class="btn hidden sm:inline-flex" data-variant="ghost" data-size="sm">
        Done
      </a>
    </div>
  </div>

  {#if showDetails}
    <div class="border-border bg-muted/30 grid gap-3 border-b px-3 py-2.5 sm:grid-cols-2">
      <div class="field">
        <label class="label" for="wf-slug">Slug {workflow?.slug ? "(locked)" : "(optional)"}</label>
        <input
          id="wf-slug"
          class="input h-8 text-base sm:text-sm"
          type="text"
          readonly={Boolean(workflow?.slug)}
          bind:value={slug}
          placeholder="auto-from-name"
          oninput={() => {
            dirty = true;
          }}
        />
      </div>
      <div class="field">
        <label class="label" for="wf-desc">Description</label>
        <input
          id="wf-desc"
          class="input h-8 text-base sm:text-sm"
          type="text"
          bind:value={description}
          placeholder="What does this workflow do?"
          oninput={() => {
            dirty = true;
          }}
        />
      </div>
    </div>
  {/if}

  {#if (!showRunModal && errorMsg) || statusMsg || validation.graphErrors.length}
    <div class="border-border border-b px-3 py-2">
      {#if !showRunModal && errorMsg}
        <div class="alert" data-variant="destructive" role="alert">
          <section class="text-xs">{errorMsg}</section>
        </div>
      {:else if validation.graphErrors.length}
        <div class="alert" data-variant="destructive" role="alert">
          <section class="text-xs">{validation.graphErrors[0]}</section>
        </div>
      {:else if statusMsg}
        <div class="alert" role="status">
          <section class="text-xs">{statusMsg}</section>
        </div>
      {/if}
    </div>
  {/if}

  <!-- Mobile Mode Switcher -->
  <div class="border-border bg-muted/20 flex items-center gap-1 border-b px-3 py-1.5 lg:hidden">
    {#each [["canvas", "Canvas"], ["steps", "Steps"], ["chat", "AI Chat"], ["json", "JSON"]] as [id, label]}
      <button
        type="button"
        class="btn flex-1"
        data-variant={mobileTab === id ? "primary" : "ghost"}
        data-size="sm"
        onclick={() => {
          mobileTab = id;
        }}
      >
        {label}
      </button>
    {/each}
  </div>

  <!-- Main Studio Workspace -->
  <div class="relative flex min-h-0 flex-1 overflow-hidden">
    <!-- Left Rail: Blocks + AI Chat (Desktop) -->
    <aside class="border-border bg-card hidden w-72 shrink-0 flex-col border-r lg:flex">
      <div class="flex-1 space-y-4 overflow-y-auto p-3">
        <div class="space-y-3">
          <h3 class="text-xs font-semibold uppercase tracking-wide">Blocks</h3>
          {#each blocksByCategory as [category, items]}
            <div class="space-y-1.5">
              <div class="text-muted-foreground text-[11px] font-medium uppercase">{category}</div>
              {#each items as block}
                <div class="border-border flex items-start justify-between gap-2 rounded-md border p-2.5">
                  <div class="min-w-0 space-y-0.5">
                    <div class="truncate text-xs font-semibold">{block.label}</div>
                    <p class="text-muted-foreground line-clamp-2 text-[11px]">{block.description}</p>
                  </div>
                  <button
                    type="button"
                    class="btn shrink-0"
                    data-variant="outline"
                    data-size="sm"
                    onclick={() => addBlockNode(block)}
                  >
                    +
                  </button>
                </div>
              {/each}
            </div>
          {/each}
        </div>
      </div>

      <div class="border-border border-t p-3">
        <div class="mb-2 flex items-center justify-between">
          <h3 class="text-xs font-semibold uppercase tracking-wide">AI Creator</h3>
          <button
            type="button"
            class="btn"
            data-variant="ghost"
            data-size="sm"
            onclick={() => {
              showChat = !showChat;
            }}
          >
            {showChat ? "Hide" : "Show"}
          </button>
        </div>
        {#if showChat}
          <div class="space-y-2">
            {#if messages.length}
              <div
                bind:this={desktopChatEl}
                class="max-h-36 space-y-1.5 overflow-y-auto rounded-md border p-2 text-xs"
              >
                {#each messages as msg}
                  <div>
                    <span class="font-semibold uppercase">{msg.role}:</span>
                    <span class="ml-1">{msg.content}</span>
                  </div>
                {/each}
              </div>
            {/if}
            <form class="space-y-2" onsubmit={sendChat}>
              <textarea
                class="textarea w-full text-xs"
                rows="2"
                bind:value={chatInput}
                placeholder="Describe workflow or changes..."
              ></textarea>
              <button type="submit" class="btn w-full" data-variant="secondary" data-size="sm" disabled={chatBusy}>
                {chatBusy ? "Drafting..." : "Generate / Refine"}
              </button>
            </form>
          </div>
        {/if}
      </div>
    </aside>

    <!-- Center: Canvas (Desktop always; Mobile when mobileTab === 'canvas') -->
    <div
      class="relative min-w-0 flex-1 {mobileTab === 'canvas' ? 'block' : 'hidden lg:block'}"
    >
      <WorkflowCanvas
        bind:nodes={flowNodes}
        bind:edges={flowEdges}
        {fitTrigger}
        onselect={(id) => {
          selectedStepKey = id;
        }}
        onconnect={handleConnect}
        ondelete={handleFlowDelete}
        oninsertedge={(edge) => {
          pendingEdgeSplit = edge;
          showBlockSheet = true;
        }}
        ondragstop={handleNodeDragStop}
      />

      <!-- Mobile Floating + Block -->
      <button
        type="button"
        class="btn absolute bottom-4 right-4 z-20 shadow-md lg:hidden"
        onclick={() => {
          showBlockSheet = true;
        }}
      >
        + Block
      </button>

      <!-- Desktop Raw JSON Drawer -->
      {#if showJsonDrawer}
        <div class="border-border bg-card absolute inset-y-0 right-0 z-20 flex w-96 flex-col border-l shadow-lg">
          <div class="border-border flex items-center justify-between border-b px-3 py-2">
            <div class="flex items-center gap-2">
              <span class="text-xs font-semibold">Graph JSON</span>
              <span class="badge text-[10px]" data-variant={jsonError ? "destructive" : "outline"}>
                {jsonError ? "Invalid" : "Valid"}
              </span>
            </div>
            <button
              type="button"
              class="btn"
              data-variant="ghost"
              data-size="sm"
              onclick={() => {
                showJsonDrawer = false;
              }}
            >
              Close
            </button>
          </div>
          {#if jsonError}
            <p class="text-destructive px-3 pt-2 text-xs">{jsonError}</p>
          {/if}
          <textarea
            class="textarea flex-1 rounded-none border-0 font-mono text-xs"
            value={graphText}
            oninput={(e) => handleJsonInput(e.currentTarget.value)}
          ></textarea>
        </div>
      {/if}
    </div>

    <!-- Mobile: Steps List Tab -->
    {#if mobileTab === "steps"}
      <div class="flex-1 space-y-2 overflow-y-auto p-3 lg:hidden">
        <div class="flex items-center justify-between">
          <h3 class="text-xs font-semibold uppercase tracking-wide">Steps ({graph.nodes?.length ?? 0})</h3>
          <button
            type="button"
            class="btn"
            data-size="sm"
            onclick={() => {
              showBlockSheet = true;
            }}
          >
            + Block
          </button>
        </div>
        {#each graph.nodes ?? [] as node}
          {@const stepErrs = validation.stepErrors[node.step_key] ?? []}
          <button
            type="button"
            class="border-border bg-card flex w-full items-center justify-between gap-2 rounded-lg border p-3 text-left"
            onclick={() => {
              selectedStepKey = node.step_key;
            }}
          >
            <div class="min-w-0">
              <div class="truncate text-sm font-semibold">{node.label || node.step_key}</div>
              <div class="text-muted-foreground truncate font-mono text-xs">
                {node.step_key} · {node.kind}
              </div>
            </div>
            {#if stepErrs.length}
              <span class="badge shrink-0" data-variant="destructive">{stepErrs.length}</span>
            {:else}
              <span class="text-muted-foreground shrink-0 text-xs">Edit</span>
            {/if}
          </button>
        {/each}
      </div>
    {/if}

    <!-- Mobile: AI Chat Tab -->
    {#if mobileTab === "chat"}
      <div class="flex flex-1 flex-col gap-3 overflow-y-auto p-3 lg:hidden">
        {#if messages.length}
          <div
            bind:this={mobileChatEl}
            class="flex-1 space-y-2 overflow-y-auto rounded-md border p-3 text-sm"
          >
            {#each messages as msg}
              <div>
                <span class="text-xs font-semibold uppercase">{msg.role}:</span>
                <span class="ml-1">{msg.content}</span>
              </div>
            {/each}
          </div>
        {:else}
          <p class="text-muted-foreground text-sm">
            Describe the workflow steps, Python logic, or human gates you want to generate.
          </p>
        {/if}
        <form class="space-y-2" onsubmit={sendChat}>
          <textarea
            class="textarea w-full text-base"
            rows="3"
            bind:value={chatInput}
            placeholder="e.g. Score items in sandbox, then pause at human gate."
          ></textarea>
          <button type="submit" class="btn w-full" data-variant="secondary" disabled={chatBusy}>
            {chatBusy ? "Drafting..." : "Generate / Refine Draft"}
          </button>
        </form>
      </div>
    {/if}

    <!-- Mobile: Raw JSON Tab -->
    {#if mobileTab === "json"}
      <div class="flex flex-1 flex-col p-3 lg:hidden">
        {#if jsonError}
          <p class="text-destructive mb-2 text-xs">{jsonError}</p>
        {/if}
        <textarea
          class="textarea flex-1 font-mono text-base"
          value={graphText}
          oninput={(e) => handleJsonInput(e.currentTarget.value)}
        ></textarea>
      </div>
    {/if}

    <!-- Right Rail: Node Inspector (Desktop) -->
    <aside class="border-border bg-card hidden w-80 shrink-0 overflow-y-auto border-l lg:block xl:w-96">
      {#if selectedNode}
        <NodeInspector
          node={selectedNode}
          block={blocksByKind[selectedNode.kind] ?? null}
          {graph}
          {blocksByKind}
          errors={validation.stepErrors[selectedNode.step_key] ?? []}
          onupdate={updateNode}
          onrename={handleRename}
          onduplicate={duplicateNode}
          ondelete={deleteNode}
        />
      {:else}
        <div class="text-muted-foreground flex h-full items-center justify-center p-6 text-center text-sm">
          Select a step on the canvas to configure its parameters, code, and input bindings.
        </div>
      {/if}
    </aside>
  </div>
</div>

<!-- Mobile Bottom Sheet: Node Inspector -->
{#if selectedNode}
  <div class="fixed inset-0 z-40 bg-black/40 lg:hidden" role="presentation" onclick={() => (selectedStepKey = null)}></div>
  <div
    role="dialog"
    aria-modal="true"
    aria-label="Step inspector"
    class="border-border bg-card fixed inset-x-0 bottom-0 z-50 max-h-[82dvh] overflow-y-auto rounded-t-xl border-t shadow-xl lg:hidden"
  >
    <NodeInspector
      node={selectedNode}
      block={blocksByKind[selectedNode.kind] ?? null}
      {graph}
      {blocksByKind}
      errors={validation.stepErrors[selectedNode.step_key] ?? []}
      onupdate={updateNode}
      onrename={handleRename}
      onduplicate={duplicateNode}
      ondelete={deleteNode}
      onclose={() => {
        selectedStepKey = null;
      }}
    />
  </div>
{/if}

<!-- Add Block Sheet (Mobile + Edge Insert) -->
{#if showBlockSheet}
  <div class="fixed inset-0 z-40 bg-black/40" role="presentation" onclick={() => { showBlockSheet = false; pendingEdgeSplit = null; }}></div>
  <div
    role="dialog"
    aria-modal="true"
    aria-label="Add block"
    class="border-border bg-card fixed inset-x-0 bottom-0 z-50 mx-auto max-h-[75dvh] max-w-lg space-y-3 overflow-y-auto rounded-t-xl border-t p-4 shadow-xl"
  >
    <div class="flex items-center justify-between">
      <h3 class="text-sm font-semibold">
        {pendingEdgeSplit ? `Insert between ${pendingEdgeSplit.source} → ${pendingEdgeSplit.target}` : "Add Block"}
      </h3>
      <button type="button" class="btn" data-variant="ghost" data-size="sm" onclick={() => { showBlockSheet = false; pendingEdgeSplit = null; }}>
        Close
      </button>
    </div>
    {#each blocks as block}
      <button
        type="button"
        class="border-border flex w-full items-start justify-between gap-3 rounded-lg border p-3 text-left"
        onclick={() => addBlockNode(block)}
      >
        <div class="space-y-0.5">
          <div class="text-sm font-semibold">{block.label}</div>
          <p class="text-muted-foreground text-xs">{block.description}</p>
        </div>
        <span class="badge shrink-0" data-variant="outline">{block.kind}</span>
      </button>
    {/each}
  </div>
{/if}

<!-- Test Run Modal -->
{#if showRunModal}
  <div class="fixed inset-0 z-40 bg-black/50" role="presentation" onclick={() => (showRunModal = false)}></div>
  <div
    role="dialog"
    aria-modal="true"
    aria-label="Test Run Workflow"
    class="border-border bg-card fixed inset-x-4 top-1/2 z-50 mx-auto max-w-lg -translate-y-1/2 rounded-xl border p-5 shadow-xl"
  >
    <div class="mb-3 flex items-center justify-between">
      <h3 class="text-base font-semibold">Test Run Workflow</h3>
      <button type="button" class="btn" data-variant="ghost" data-size="sm" onclick={() => (showRunModal = false)}>
        Close
      </button>
    </div>
    <p class="text-muted-foreground mb-3 text-xs">
      {dirty || !slug ? "Unsaved changes will be saved automatically before running." : `Running saved workflow "${slug}".`}
    </p>
    {#if errorMsg}
      <div class="alert mb-3" data-variant="destructive" role="alert">
        <section class="text-xs">{errorMsg}</section>
      </div>
    {/if}
    <form class="space-y-3" onsubmit={runWorkflow}>
      <div class="field">
        <label class="label" for="test-run-inputs">Workflow Inputs (JSON object)</label>
        <textarea
          id="test-run-inputs"
          class="textarea font-mono text-base sm:text-xs"
          rows="5"
          bind:value={runInputsText}
        ></textarea>
      </div>
      <div class="flex justify-end gap-2">
        <button type="button" class="btn" data-variant="outline" onclick={() => (showRunModal = false)}>
          Cancel
        </button>
        <button type="submit" class="btn" disabled={runBusy}>
          {runBusy ? "Starting..." : "Save & Run"}
        </button>
      </div>
    </form>
  </div>
{/if}
