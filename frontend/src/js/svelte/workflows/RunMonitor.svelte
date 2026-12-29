<script>
  import { untrack } from "svelte";
  import WorkflowCanvas from "./WorkflowCanvas.svelte";
  import { graphToFlow, notify, readCookie, statusBadgeVariant } from "../../workflows/graph.js";

  let { run: initialRun, can_manage = false, urls = {} } = $props();

  let run = $state(untrack(() => initialRun));
  let noteByStep = $state({});
  let actionBusy = $state(false);
  let stateEpoch = 0;
  let errorMsg = $state("");
  let mobileTab = $state("steps"); // steps | graph
  let showRunIO = $state(false);
  let selectedStepKey = $state(
    untrack(
      () =>
        initialRun?.steps?.find((s) => s.status === "waiting_human")?.step_key ??
        initialRun?.steps?.find((s) => s.status === "failed")?.step_key ??
        initialRun?.steps?.[0]?.step_key ??
        null,
    ),
  );

  const isTerminal = $derived(
    run.status === "succeeded" || run.status === "failed" || run.status === "cancelled",
  );
  const shouldPoll = $derived(
    run.status === "pending" || run.status === "running" || run.status === "waiting_human",
  );

  const stepByKey = $derived(Object.fromEntries((run.steps ?? []).map((s) => [s.step_key, s])));
  const selectedStep = $derived(stepByKey[selectedStepKey] ?? run.steps?.[0] ?? null);
  const waitingStep = $derived(
    (run.steps ?? []).find((s) => s.status === "waiting_human") ?? null,
  );

  const syntheticGraph = $derived({
    nodes: (run.steps ?? []).map((s) => ({
      step_key: s.step_key,
      kind: s.kind,
      label: s.step_key,
      depends_on: Array.isArray(s.depends_on) ? s.depends_on : [],
    })),
  });

  let flowNodes = $state.raw([]);
  let flowEdges = $state.raw([]);

  $effect(() => {
    const { nodes, edges } = graphToFlow(syntheticGraph, {
      stepStates: stepByKey,
      selectedKey: selectedStep?.step_key ?? null,
    });
    flowNodes = nodes;
    flowEdges = edges;
  });

  async function refresh() {
    if (actionBusy) return;
    const epoch = stateEpoch;
    try {
      const resp = await fetch(urls.poll, { credentials: "same-origin" });
      if (!resp.ok) return;
      const next = await resp.json();
      if (epoch === stateEpoch && !actionBusy) {
        run = next;
      }
    } catch {
      // Keep last known state on transient poll error.
    }
  }

  $effect(() => {
    if (!shouldPoll) return;
    const timer = setInterval(refresh, 1500);
    return () => clearInterval(timer);
  });

  async function resumeGate(step, approved) {
    const targetUrl = urls.resume?.[step.step_key];
    if (!targetUrl || actionBusy) return;
    const note = (noteByStep[step.step_key] ?? "").trim();
    if (step.output?.require_note && !note) {
      errorMsg = "Reviewer note is required for this gate.";
      return;
    }
    errorMsg = "";
    actionBusy = true;
    stateEpoch += 1;
    try {
      const resp = await fetch(targetUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": readCookie("csrftoken"),
        },
        body: JSON.stringify({
          approved,
          note,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Could not resume step.";
        return;
      }
      run = data;
      notify(approved ? "Step approved" : "Step rejected", "success");
      setTimeout(refresh, 400);
    } catch (err) {
      errorMsg = String(err);
    } finally {
      actionBusy = false;
    }
  }

  async function cancelRun() {
    if (!urls.cancel || actionBusy) return;
    errorMsg = "";
    actionBusy = true;
    stateEpoch += 1;
    try {
      const resp = await fetch(urls.cancel, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": readCookie("csrftoken"),
        },
        body: "{}",
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Could not cancel run.";
        return;
      }
      run = data;
      notify("Run cancelled", "info");
    } catch (err) {
      errorMsg = String(err);
    } finally {
      actionBusy = false;
    }
  }
</script>

<div class="space-y-4">
  <section class="card">
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-2">
        <span class="badge" data-variant={run.status === "failed" ? "destructive" : "outline"}>
          {run.status}
        </span>
        <span class="text-muted-foreground text-xs">
          {run.progress.done}/{run.progress.total} steps · v{run.workflow_version}
        </span>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        {#if urls.edit}
          <a href={urls.edit} class="btn" data-variant="outline" data-size="sm">
            Edit Workflow
          </a>
        {/if}
        <button
          type="button"
          class="btn"
          data-variant="outline"
          data-size="sm"
          onclick={() => {
            showRunIO = !showRunIO;
          }}
        >
          {showRunIO ? "Hide Run I/O" : "Run I/O"}
        </button>
        {#if can_manage && !isTerminal}
          <button
            type="button"
            class="btn"
            data-variant="outline"
            data-size="sm"
            disabled={actionBusy}
            onclick={cancelRun}
          >
            Cancel run
          </button>
        {/if}
      </div>
    </header>

    {#if errorMsg || run.error || showRunIO}
      <section class="space-y-3">
        {#if errorMsg || run.error}
          <div class="alert" data-variant="destructive" role="alert">
            <section>{errorMsg || run.error}</section>
          </div>
        {/if}
        {#if showRunIO}
          <div class="grid gap-3 md:grid-cols-2">
            <div>
              <div class="mb-1 text-xs font-semibold">Run Input</div>
              <pre class="bg-muted overflow-x-auto rounded-md p-2.5 text-xs">{JSON.stringify(run.input ?? {}, null, 2)}</pre>
            </div>
            <div>
              <div class="mb-1 text-xs font-semibold">Run Output</div>
              <pre class="bg-muted overflow-x-auto rounded-md p-2.5 text-xs">{JSON.stringify(run.output ?? {}, null, 2)}</pre>
            </div>
          </div>
        {/if}
      </section>
    {/if}
  </section>

  <!-- Mobile Steps | Graph Switcher -->
  <div class="flex gap-2 md:hidden">
    <button
      type="button"
      class="btn flex-1"
      data-variant={mobileTab === "steps" ? "primary" : "outline"}
      data-size="sm"
      onclick={() => {
        mobileTab = "steps";
      }}
    >
      Steps
    </button>
    <button
      type="button"
      class="btn flex-1"
      data-variant={mobileTab === "graph" ? "primary" : "outline"}
      data-size="sm"
      onclick={() => {
        mobileTab = "graph";
      }}
    >
      Graph
    </button>
  </div>

  <div class="grid gap-4 md:grid-cols-12">
    <!-- Read-only DAG -->
    <div
      class="border-border h-[420px] overflow-hidden rounded-lg border md:col-span-7 md:block {mobileTab === 'graph'
        ? 'block'
        : 'hidden'}"
    >
      <WorkflowCanvas
        bind:nodes={flowNodes}
        bind:edges={flowEdges}
        readonly={true}
        onselect={(id) => {
          if (id) selectedStepKey = id;
        }}
      />
    </div>

    <!-- Step List (Desktop + Mobile) + Selected Step Inspector -->
    <div class="space-y-3 md:col-span-5">
      <div class="space-y-2 md:block {mobileTab === 'steps' ? 'block' : 'hidden'}">
        {#each run.steps as step}
          <button
            type="button"
            class="border-border bg-card flex w-full items-center justify-between gap-2 rounded-lg border p-2.5 text-left {selectedStep?.step_key === step.step_key
              ? 'border-primary ring-ring/30 ring-2'
              : ''}"
            onclick={() => {
              selectedStepKey = step.step_key;
            }}
          >
            <div class="min-w-0">
              <div class="truncate text-sm font-semibold">{step.step_key}</div>
              <div class="text-muted-foreground text-xs">
                {step.kind} · Attempt {step.attempt}/{step.max_attempts}{#if step.output?.duration_ms != null} · {Math.round(step.output.duration_ms)}ms{/if}
              </div>
            </div>
            <span class="badge shrink-0" data-variant={statusBadgeVariant(step.status)}>
              {step.status}
            </span>
          </button>
        {/each}
      </div>

      {#if selectedStep}
        <section class="card">
          <header class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <span class="text-sm font-semibold">{selectedStep.step_key}</span>
              <span class="badge" data-variant="outline">{selectedStep.kind}</span>
              <span class="badge" data-variant={statusBadgeVariant(selectedStep.status)}>
                {selectedStep.status}
              </span>
            </div>
            <span class="text-muted-foreground text-xs">
              Attempt {selectedStep.attempt}/{selectedStep.max_attempts}
            </span>
          </header>
          <section class="space-y-3">
            {#if selectedStep.error}
              <p class="text-destructive text-xs">{selectedStep.error}</p>
            {/if}
            {#if selectedStep.input && Object.keys(selectedStep.input).length}
              <div>
                <div class="mb-1 text-xs font-semibold">Step Input</div>
                <pre class="bg-muted overflow-x-auto rounded-md p-2.5 text-xs">{JSON.stringify(selectedStep.input, null, 2)}</pre>
              </div>
            {/if}
            {#if selectedStep.status === "waiting_human" && can_manage}
              {@const requireNote = Boolean(selectedStep.output?.require_note)}
              {@const noteVal = (noteByStep[selectedStep.step_key] ?? "").trim()}
              <div class="space-y-2 rounded-md border p-3">
                <p class="text-sm font-medium">{selectedStep.output?.prompt ?? "Approval required"}</p>
                <input
                  type="text"
                  class="input w-full text-base sm:text-sm"
                  placeholder={requireNote ? "Note required" : "Optional note"}
                  value={noteByStep[selectedStep.step_key] ?? ""}
                  oninput={(e) => {
                    noteByStep = { ...noteByStep, [selectedStep.step_key]: e.currentTarget.value };
                  }}
                />
                <div class="flex items-center gap-2">
                  <button
                    type="button"
                    class="btn"
                    data-size="sm"
                    disabled={actionBusy || (requireNote && !noteVal)}
                    onclick={() => resumeGate(selectedStep, true)}
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    class="btn"
                    data-variant="destructive"
                    data-size="sm"
                    disabled={actionBusy || (requireNote && !noteVal)}
                    onclick={() => resumeGate(selectedStep, false)}
                  >
                    Reject
                  </button>
                </div>
              </div>
            {:else if Object.keys(selectedStep.output ?? {}).length}
              {#if selectedStep.output?.stdout}
                <div>
                  <div class="mb-1 text-xs font-semibold">Stdout</div>
                  <pre class="bg-muted overflow-x-auto rounded-md p-2.5 font-mono text-xs">{selectedStep.output.stdout}</pre>
                </div>
              {/if}
              {#if selectedStep.output?.stderr}
                <div>
                  <div class="mb-1 text-xs font-semibold text-destructive">Stderr</div>
                  <pre class="bg-muted text-destructive overflow-x-auto rounded-md p-2.5 font-mono text-xs">{selectedStep.output.stderr}</pre>
                </div>
              {/if}
              <div>
                <div class="mb-1 text-xs font-semibold">Step Output</div>
                <pre class="bg-muted overflow-x-auto rounded-md p-3 text-xs">{JSON.stringify(selectedStep.output, null, 2)}</pre>
              </div>
            {:else}
              <p class="text-muted-foreground text-xs">No step output yet.</p>
            {/if}
          </section>
        </section>
      {/if}
    </div>
  </div>
</div>

<!-- Sticky Mobile Approval Bar -->
{#if waitingStep && can_manage}
  {@const requireNote = Boolean(waitingStep.output?.require_note)}
  {@const noteVal = (noteByStep[waitingStep.step_key] ?? "").trim()}
  <div class="border-border bg-card sticky bottom-0 z-30 mt-4 space-y-2 border-t p-3 md:hidden">
    <div class="flex items-center justify-between gap-2">
      <span class="truncate text-xs font-medium">{waitingStep.step_key}: approval needed</span>
      <div class="flex shrink-0 gap-2">
        <button
          type="button"
          class="btn"
          data-size="sm"
          disabled={actionBusy || (requireNote && !noteVal)}
          onclick={() => resumeGate(waitingStep, true)}
        >
          Approve
        </button>
        <button
          type="button"
          class="btn"
          data-variant="destructive"
          data-size="sm"
          disabled={actionBusy || (requireNote && !noteVal)}
          onclick={() => resumeGate(waitingStep, false)}
        >
          Reject
        </button>
      </div>
    </div>
    {#if requireNote}
      <input
        type="text"
        class="input w-full text-base"
        placeholder="Note required to approve or reject"
        value={noteByStep[waitingStep.step_key] ?? ""}
        oninput={(e) => {
          noteByStep = { ...noteByStep, [waitingStep.step_key]: e.currentTarget.value };
        }}
      />
    {/if}
  </div>
{/if}
