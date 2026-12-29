<script>
  import { untrack } from "svelte";

  let { run: initialRun, can_manage = false, urls = {} } = $props();

  let run = $state(untrack(() => initialRun));
  let noteByStep = $state({});
  let actionBusy = $state(false);
  let errorMsg = $state("");

  const isTerminal = $derived(
    run.status === "succeeded" || run.status === "failed" || run.status === "cancelled",
  );
  const shouldPoll = $derived(run.status === "pending" || run.status === "running");

  function readCookie(cookieName) {
    const match = document.cookie
      .split("; ")
      .find((row) => row.startsWith(`${cookieName}=`));
    return match ? decodeURIComponent(match.split("=").slice(1).join("=")) : "";
  }

  async function refresh() {
    try {
      const resp = await fetch(urls.poll, { credentials: "same-origin" });
      if (resp.ok) {
        run = await resp.json();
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

  async function resumeGate(stepKey, approved) {
    const targetUrl = urls.resume?.[stepKey];
    if (!targetUrl || actionBusy) return;
    errorMsg = "";
    actionBusy = true;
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
          note: noteByStep[stepKey] ?? "",
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Could not resume step.";
        return;
      }
      run = data;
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
    } catch (err) {
      errorMsg = String(err);
    } finally {
      actionBusy = false;
    }
  }
</script>

<div class="space-y-6">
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
    </header>
    {#if errorMsg || run.error}
      <section>
        <div class="alert" data-variant="destructive" role="alert">
          <section>{errorMsg || run.error}</section>
        </div>
      </section>
    {/if}
  </section>

  <div class="space-y-3">
    {#each run.steps as step}
      <section class="card">
        <header class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="text-sm font-semibold">{step.step_key}</span>
            <span class="badge" data-variant="outline">{step.kind}</span>
            <span class="badge" data-variant={step.status === "failed" ? "destructive" : "secondary"}>
              {step.status}
            </span>
          </div>
          <span class="text-muted-foreground text-xs">
            Attempt {step.attempt}/{step.max_attempts}
          </span>
        </header>
        <section class="space-y-3">
          {#if step.error}
            <p class="text-destructive text-xs">{step.error}</p>
          {/if}
          {#if step.status === "waiting_human" && can_manage}
            <div class="space-y-2 rounded-md border p-3">
              <p class="text-sm font-medium">{step.output?.prompt ?? "Approval required"}</p>
              <input
                type="text"
                class="input w-full text-sm"
                placeholder="Optional note"
                value={noteByStep[step.step_key] ?? ""}
                oninput={(e) => {
                  noteByStep = { ...noteByStep, [step.step_key]: e.currentTarget.value };
                }}
              />
              <div class="flex items-center gap-2">
                <button
                  type="button"
                  class="btn"
                  data-size="sm"
                  disabled={actionBusy}
                  onclick={() => resumeGate(step.step_key, true)}
                >
                  Approve
                </button>
                <button
                  type="button"
                  class="btn"
                  data-variant="destructive"
                  data-size="sm"
                  disabled={actionBusy}
                  onclick={() => resumeGate(step.step_key, false)}
                >
                  Reject
                </button>
              </div>
            </div>
          {:else if Object.keys(step.output ?? {}).length}
            <pre class="bg-muted overflow-x-auto rounded-md p-3 text-xs">{JSON.stringify(step.output, null, 2)}</pre>
          {/if}
        </section>
      </section>
    {/each}
  </div>
</div>
