<script>
  import { untrack } from "svelte";

  let { blocks = [], workflow = null, urls = {} } = $props();

  let name = $state(untrack(() => workflow?.name ?? ""));
  let slug = $state(untrack(() => workflow?.slug ?? ""));
  let description = $state(untrack(() => workflow?.description ?? ""));
  let graphText = $state(
    untrack(() =>
      JSON.stringify(
        workflow?.graph ?? {
          nodes: [
            {
              step_key: "step_1",
              kind: "sandbox",
              label: "Compute",
              depends_on: [],
              config: { code: "workflow_input" },
              input_bindings: {},
            },
          ],
        },
        null,
        2,
      ),
    ),
  );

  let messages = $state([]);
  let chatInput = $state("");
  let chatBusy = $state(false);
  let saveBusy = $state(false);
  let errorMsg = $state("");
  let statusMsg = $state("");

  function readCookie(cookieName) {
    const match = document.cookie
      .split("; ")
      .find((row) => row.startsWith(`${cookieName}=`));
    return match ? decodeURIComponent(match.split("=").slice(1).join("=")) : "";
  }

  function currentGraphOrNull() {
    try {
      return JSON.parse(graphText);
    } catch {
      return null;
    }
  }

  function addBlockNode(block) {
    errorMsg = "";
    const parsed = currentGraphOrNull() ?? { nodes: [] };
    const nodes = Array.isArray(parsed.nodes) ? [...parsed.nodes] : [];
    const idx = nodes.length + 1;
    const defaultConfig =
      block.kind === "sandbox"
        ? { code: "workflow_input" }
        : block.kind === "human_gate"
          ? { prompt: "Approve to continue?", require_note: false }
          : {};
    nodes.push({
      step_key: `${block.kind.replace(/[^a-z0-9_]/g, "_")}_${idx}`,
      kind: block.kind,
      label: block.label,
      depends_on: nodes.length ? [nodes[nodes.length - 1].step_key] : [],
      config: defaultConfig,
      input_bindings: {},
    });
    graphText = JSON.stringify({ nodes }, null, 2);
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
          current_graph: currentGraphOrNull(),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Chat request failed.";
        return;
      }
      messages = [...nextMessages, { role: "assistant", content: data.reply }];
      if (data.suggested_name && !name) name = data.suggested_name;
      if (data.suggested_description && !description) description = data.suggested_description;
      if (data.graph) {
        graphText = JSON.stringify(data.graph, null, 2);
        statusMsg = "Updated workflow draft from AI Creator.";
      }
    } catch (err) {
      errorMsg = String(err);
    } finally {
      chatBusy = false;
    }
  }

  async function saveWorkflow(event) {
    event.preventDefault();
    errorMsg = "";
    statusMsg = "";
    const parsed = currentGraphOrNull();
    if (!parsed) {
      errorMsg = "Graph JSON is invalid.";
      return;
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
          graph: parsed,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        errorMsg = data?.detail?.[0]?.msg ?? data?.error ?? "Could not save workflow.";
        return;
      }
      slug = data.slug;
      statusMsg = `Saved ${data.name} (v${data.version}).`;
    } catch (err) {
      errorMsg = String(err);
    } finally {
      saveBusy = false;
    }
  }
</script>

<div class="grid gap-6 lg:grid-cols-12">
  <div class="space-y-4 lg:col-span-5">
    <section class="card">
      <header>
        <h3>Available Blocks</h3>
        <p class="text-muted-foreground text-xs">Click a Block to append it to the workflow graph.</p>
      </header>
      <section class="space-y-2">
        {#each blocks as block}
          <div class="border-border flex items-start justify-between gap-3 rounded-md border p-3">
            <div class="space-y-1">
              <div class="flex items-center gap-2">
                <span class="text-sm font-medium">{block.label}</span>
                <span class="badge" data-variant="outline">{block.kind}</span>
              </div>
              <p class="text-muted-foreground text-xs">{block.description}</p>
            </div>
            <button
              type="button"
              class="btn shrink-0"
              data-variant="outline"
              data-size="sm"
              onclick={() => addBlockNode(block)}
            >
              Add
            </button>
          </div>
        {/each}
      </section>
    </section>

    <section class="card">
      <header>
        <h3>AI Workflow Chat</h3>
        <p class="text-muted-foreground text-xs">Describe requirements and desired outcomes.</p>
      </header>
      <section class="space-y-3">
        {#if messages.length}
          <div class="max-h-64 space-y-2 overflow-y-auto rounded-md border p-3 text-sm">
            {#each messages as msg}
              <div>
                <span class="text-xs font-semibold uppercase">{msg.role}:</span>
                <span class="ml-1">{msg.content}</span>
              </div>
            {/each}
          </div>
        {/if}
        <form class="space-y-2" onsubmit={sendChat}>
          <textarea
            class="textarea w-full text-sm"
            rows="3"
            bind:value={chatInput}
            placeholder="e.g. Score items in a sandbox block, then pause at a human gate for approval."
          ></textarea>
          <button type="submit" class="btn" data-variant="secondary" disabled={chatBusy}>
            {chatBusy ? "Drafting..." : "Generate / Refine Draft"}
          </button>
        </form>
      </section>
    </section>
  </div>

  <div class="lg:col-span-7">
    <section class="card">
      <header>
        <h3>Workflow Definition</h3>
      </header>
      <section>
        {#if errorMsg}
          <div class="alert mb-4" data-variant="destructive" role="alert">
            <section>{errorMsg}</section>
          </div>
        {/if}
        {#if statusMsg}
          <div class="alert mb-4" role="status">
            <section>{statusMsg}</section>
          </div>
        {/if}

        <form class="space-y-4" onsubmit={saveWorkflow}>
          <div class="grid gap-4 sm:grid-cols-2">
            <div class="field">
              <label class="label" for="wf-name">Name</label>
              <input id="wf-name" class="input" type="text" required bind:value={name} />
            </div>
            <div class="field">
              <label class="label" for="wf-slug">Slug (optional)</label>
              <input id="wf-slug" class="input" type="text" bind:value={slug} placeholder="auto-from-name" />
            </div>
          </div>

          <div class="field">
            <label class="label" for="wf-desc">Description</label>
            <input id="wf-desc" class="input" type="text" bind:value={description} />
          </div>

          <div class="field">
            <label class="label" for="wf-graph">Workflow Graph (JSON)</label>
            <textarea
              id="wf-graph"
              class="textarea font-mono text-xs"
              rows="16"
              bind:value={graphText}
            ></textarea>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <button type="submit" class="btn" disabled={saveBusy}>
              {saveBusy ? "Saving..." : "Save Workflow"}
            </button>
            <a href={urls.index} class="btn" data-variant="outline">Done</a>
          </div>
        </form>
      </section>
    </section>
  </div>
</div>
