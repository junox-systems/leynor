<script>
  import { validAncestors } from "../../workflows/graph.js";

  let {
    node,
    block = null,
    graph,
    blocksByKind = {},
    errors = [],
    onupdate = () => {},
    onrename = () => {},
    onduplicate = null,
    ondelete = () => {},
    onclose = null,
  } = $props();

  let draftStepKey = $state("");
  let renameError = $state("");
  let draftJsonByKey = $state({});
  let jsonConfigErrors = $state({});
  let newBindingVar = $state("");
  let newBindingExpr = $state("input.x");

  $effect(() => {
    const stepKey = node?.step_key;
    draftStepKey = stepKey ?? "";
    renameError = "";
    jsonConfigErrors = {};
    const nextDrafts = {};
    for (const [k, prop] of Object.entries(block?.config_schema?.properties ?? {})) {
      if (prop.type === "object" || prop.type === "array") {
        const val = node?.config?.[k];
        nextDrafts[k] = typeof val === "string" ? val : JSON.stringify(val ?? (prop.type === "array" ? [] : {}), null, 2);
      }
    }
    draftJsonByKey = nextDrafts;
  });

  const ancestors = $derived(node ? validAncestors(node.step_key, graph) : []);
  const schemaProps = $derived(Object.entries(block?.config_schema?.properties ?? {}));
  const requiredFields = $derived(new Set(block?.config_schema?.required ?? []));

  const bindingSuggestions = $derived.by(() => {
    const items = [{ label: "input (workflow input)", value: "input" }];
    for (const anc of ancestors) {
      const ancBlock = blocksByKind[anc.kind];
      const outProps = Object.keys(ancBlock?.output_schema?.properties ?? {});
      if (outProps.length) {
        for (const prop of outProps) {
          items.push({
            label: `${anc.step_key}.output.${prop}`,
            value: `steps.${anc.step_key}.output.${prop}`,
          });
        }
      } else {
        items.push({
          label: `${anc.step_key}.output`,
          value: `steps.${anc.step_key}.output`,
        });
      }
    }
    return items;
  });

  function updateField(patch) {
    onupdate(node.step_key, patch);
  }

  function updateConfig(key, value) {
    const nextConfig = { ...(node.config ?? {}) };
    if (value === undefined) {
      delete nextConfig[key];
    } else {
      nextConfig[key] = value;
    }
    updateField({ config: nextConfig });
  }

  function toggleDependency(depKey) {
    const current = new Set(node.depends_on ?? []);
    if (current.has(depKey)) {
      current.delete(depKey);
    } else {
      current.add(depKey);
    }
    updateField({ depends_on: [...current] });
  }

  function commitStepKey() {
    const trimmed = draftStepKey.trim();
    if (!trimmed || trimmed === node.step_key) {
      draftStepKey = node.step_key;
      renameError = "";
      return;
    }
    if (!/^[a-z][a-z0-9_]{0,63}$/.test(trimmed)) {
      renameError = "step_key must be lowercase snake_case (a-z, 0-9, _).";
      draftStepKey = node.step_key;
      return;
    }
    const ok = onrename(node.step_key, trimmed);
    if (ok === false) {
      renameError = `Step key "${trimmed}" already exists or is invalid.`;
      draftStepKey = node.step_key;
      return;
    }
    renameError = "";
  }

  function addBinding(event) {
    event.preventDefault();
    const varName = newBindingVar.trim();
    const expr = newBindingExpr.trim();
    if (!varName || !expr) return;
    updateField({
      input_bindings: {
        ...(node.input_bindings ?? {}),
        [varName]: expr,
      },
    });
    newBindingVar = "";
  }

  function removeBinding(varName) {
    const next = { ...(node.input_bindings ?? {}) };
    delete next[varName];
    updateField({ input_bindings: next });
  }
</script>

<div class="space-y-5 p-4">
  <div class="flex items-start justify-between gap-2">
    <div class="min-w-0">
      <h3 class="truncate text-sm font-semibold">{block?.label ?? node.kind}</h3>
      <p class="text-muted-foreground text-xs">{block?.category ?? "block"} · {node.kind}</p>
    </div>
    <div class="flex shrink-0 items-center gap-1">
      {#if onduplicate}
        <button
          type="button"
          class="btn"
          data-variant="outline"
          data-size="sm"
          onclick={() => onduplicate(node.step_key)}
        >
          Duplicate
        </button>
      {/if}
      <button
        type="button"
        class="btn text-destructive"
        data-variant="ghost"
        data-size="sm"
        onclick={() => ondelete(node.step_key)}
      >
        Delete
      </button>
      {#if onclose}
        <button type="button" class="btn" data-variant="outline" data-size="sm" onclick={onclose}>
          Done
        </button>
      {/if}
    </div>
  </div>

  {#if errors.length}
    <div class="alert" data-variant="destructive" role="alert">
      <section class="space-y-1 text-xs">
        {#each errors as err}
          <p>{err}</p>
        {/each}
      </section>
    </div>
  {/if}

  <div class="space-y-3">
    <div class="field">
      <label class="label" for="insp-label">Label</label>
      <input
        id="insp-label"
        class="input text-base sm:text-sm"
        type="text"
        value={node.label ?? ""}
        oninput={(e) => updateField({ label: e.currentTarget.value })}
      />
    </div>

    <div class="field">
      <label class="label" for="insp-key">Step Key (snake_case)</label>
      <input
        id="insp-key"
        class="input font-mono text-base sm:text-sm"
        type="text"
        bind:value={draftStepKey}
        onblur={commitStepKey}
        onkeydown={(e) => e.key === "Enter" && commitStepKey()}
      />
      {#if renameError}
        <p class="text-destructive text-xs">{renameError}</p>
      {/if}
    </div>
  </div>

  <div class="space-y-2">
    <span class="label">Depends On</span>
    {#if ancestors.length}
      <div class="flex flex-wrap gap-1.5">
        {#each ancestors as anc}
          {@const active = (node.depends_on ?? []).includes(anc.step_key)}
          <button
            type="button"
            class="btn"
            data-variant={active ? "primary" : "outline"}
            data-size="sm"
            onclick={() => toggleDependency(anc.step_key)}
          >
            {anc.step_key}
          </button>
        {/each}
      </div>
    {:else}
      <p class="text-muted-foreground text-xs">No upstream steps available.</p>
    {/if}
  </div>

  {#if schemaProps.length}
    <div class="space-y-3 border-t pt-4">
      <h4 class="text-xs font-semibold uppercase tracking-wide">Configuration</h4>
      {#each schemaProps as [key, prop]}
        {@const val = node.config?.[key]}
        {@const isReq = requiredFields.has(key)}
        {#if Array.isArray(prop.enum) && prop.enum.length}
          <div class="field">
            <label class="label" for={`cfg-${key}`}>{key}{isReq ? " *" : ""}</label>
            <select
              id={`cfg-${key}`}
              class="select text-base sm:text-sm"
              value={val ?? prop.default ?? prop.enum[0]}
              onchange={(e) => updateConfig(key, e.currentTarget.value)}
            >
              {#each prop.enum as opt}
                <option value={opt}>{opt}</option>
              {/each}
            </select>
          </div>
        {:else if prop.type === "boolean"}
          <label class="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              class="checkbox"
              checked={Boolean(val)}
              onchange={(e) => updateConfig(key, e.currentTarget.checked)}
            />
            <span>{key}{isReq ? " *" : ""}</span>
          </label>
        {:else if prop.type === "number" || prop.type === "integer"}
          <div class="field">
            <label class="label" for={`cfg-${key}`}>{key}{isReq ? " *" : ""}</label>
            <input
              id={`cfg-${key}`}
              class="input text-base sm:text-sm"
              type="number"
              step={prop.type === "integer" ? "1" : "any"}
              min={prop.minimum ?? prop.exclusiveMinimum ?? undefined}
              max={prop.maximum ?? undefined}
              value={val ?? prop.default ?? ""}
              oninput={(e) => {
                const raw = e.currentTarget.value.trim();
                if (raw === "") {
                  updateConfig(key, undefined);
                  return;
                }
                const parsed = prop.type === "integer" ? Number.parseInt(raw, 10) : Number.parseFloat(raw);
                if (Number.isFinite(parsed)) {
                  updateConfig(key, parsed);
                }
              }}
            />
          </div>
        {:else if prop.type === "object" || prop.type === "array"}
          <div class="field">
            <label class="label" for={`cfg-${key}`}>{key}{isReq ? " *" : ""}</label>
            <textarea
              id={`cfg-${key}`}
              class="textarea font-mono text-base sm:text-xs"
              rows="4"
              value={draftJsonByKey[key] ?? ""}
              oninput={(e) => {
                const raw = e.currentTarget.value;
                draftJsonByKey = { ...draftJsonByKey, [key]: raw };
                try {
                  const parsed = JSON.parse(raw);
                  const nextErrs = { ...jsonConfigErrors };
                  delete nextErrs[key];
                  jsonConfigErrors = nextErrs;
                  updateConfig(key, parsed);
                } catch (err) {
                  jsonConfigErrors = { ...jsonConfigErrors, [key]: String(err.message || err) };
                }
              }}
            ></textarea>
            {#if jsonConfigErrors[key]}
              <p class="text-destructive text-xs">{jsonConfigErrors[key]}</p>
            {/if}
          </div>
        {:else if key === "code" || key === "prompt" || (prop.description ?? "").toLowerCase().includes("snippet")}
          <div class="field">
            <label class="label" for={`cfg-${key}`}>{key}{isReq ? " *" : ""}</label>
            <textarea
              id={`cfg-${key}`}
              class="textarea {key === 'code' ? 'font-mono text-base sm:text-xs' : 'text-base sm:text-sm'}"
              rows={key === "code" ? 6 : 2}
              value={val ?? ""}
              oninput={(e) => updateConfig(key, e.currentTarget.value)}
            ></textarea>
          </div>
        {:else}
          <div class="field">
            <label class="label" for={`cfg-${key}`}>{key}{isReq ? " *" : ""}</label>
            <input
              id={`cfg-${key}`}
              class="input text-base sm:text-sm"
              type="text"
              value={val ?? ""}
              oninput={(e) => updateConfig(key, e.currentTarget.value)}
            />
          </div>
        {/if}
      {/each}
    </div>
  {/if}

  <div class="space-y-3 border-t pt-4">
    <h4 class="text-xs font-semibold uppercase tracking-wide">Input Bindings</h4>
    {#if Object.keys(node.input_bindings ?? {}).length}
      <ul class="space-y-1.5">
        {#each Object.entries(node.input_bindings) as [varName, expr]}
          <li class="border-border flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-xs">
            <div class="min-w-0 truncate font-mono">
              <span class="font-semibold">{varName}</span>
              <span class="text-muted-foreground"> = {expr}</span>
            </div>
            <button
              type="button"
              class="btn shrink-0"
              data-variant="ghost"
              data-size="sm"
              onclick={() => removeBinding(varName)}
            >
              Remove
            </button>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-muted-foreground text-xs">No bound variables yet.</p>
    {/if}

    <form class="space-y-2" onsubmit={addBinding}>
      <div class="grid grid-cols-2 gap-2">
        <input
          type="text"
          class="input font-mono text-base sm:text-xs"
          placeholder="var_name"
          bind:value={newBindingVar}
        />
        <select
          class="select text-base sm:text-xs"
          aria-label="Binding preset"
          onchange={(e) => {
            if (e.currentTarget.value) newBindingExpr = e.currentTarget.value;
          }}
        >
          <option value="">Pick source...</option>
          {#each bindingSuggestions as item}
            <option value={item.value}>{item.label}</option>
          {/each}
        </select>
      </div>
      <div class="flex gap-2">
        <input
          type="text"
          class="input flex-1 font-mono text-base sm:text-xs"
          placeholder="input.x or steps.s1.output.value"
          bind:value={newBindingExpr}
        />
        <button type="submit" class="btn shrink-0" data-variant="outline" data-size="sm">
          Bind
        </button>
      </div>
    </form>
  </div>

  <div class="grid grid-cols-2 gap-3 border-t pt-4">
    <div class="field">
      <label class="label" for="insp-attempts">Max Attempts</label>
      <input
        id="insp-attempts"
        class="input text-base sm:text-sm"
        type="number"
        min="1"
        max="10"
        value={node.max_attempts ?? 3}
        oninput={(e) => {
          const parsed = Number.parseInt(e.currentTarget.value, 10);
          if (Number.isFinite(parsed)) {
            updateField({ max_attempts: Math.max(1, Math.min(10, parsed)) });
          }
        }}
      />
    </div>
    <div class="field">
      <label class="label" for="insp-timeout">Timeout (s)</label>
      <input
        id="insp-timeout"
        class="input text-base sm:text-sm"
        type="number"
        min="5"
        max="1800"
        value={node.timeout_s ?? 120}
        oninput={(e) => {
          const parsed = Number.parseInt(e.currentTarget.value, 10);
          if (Number.isFinite(parsed)) {
            updateField({ timeout_s: Math.max(5, Math.min(1800, parsed)) });
          }
        }}
      />
    </div>
  </div>
</div>
