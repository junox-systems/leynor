<script>
  import { Handle, Position } from "@xyflow/svelte";

  let { data, selected = false } = $props();

  const node = $derived(data?.node ?? {});
  const block = $derived(data?.block ?? null);
  const stepState = $derived(data?.stepState ?? null);
  const errors = $derived(data?.errors ?? []);
  const bindingCount = $derived(data?.bindingCount ?? 0);

  const statusVariant = $derived.by(() => {
    const s = stepState?.status;
    if (s === "failed" || s === "cancelled") return "destructive";
    if (s === "succeeded") return "default";
    if (s === "waiting_human" || s === "running") return "secondary";
    return "outline";
  });
</script>

<div
  class="bg-card text-card-foreground w-56 rounded-lg border p-3 shadow-xs transition-shadow {selected
    ? 'border-primary ring-ring/40 ring-2'
    : 'border-border'} {errors.length ? 'border-destructive' : ''}"
>
  <Handle type="target" position={Position.Left} />

  <div class="flex items-start justify-between gap-2">
    <div class="min-w-0">
      <div class="truncate text-sm font-semibold">{node.label || node.step_key}</div>
      <div class="text-muted-foreground truncate font-mono text-[11px]">{node.step_key}</div>
    </div>
    <span class="badge shrink-0 text-[10px]" data-variant="outline">
      {block?.category ?? node.kind}
    </span>
  </div>

  <div class="mt-2 flex flex-wrap items-center justify-between gap-1.5">
    <span class="text-muted-foreground text-[11px]">{node.kind}</span>

    {#if stepState}
      <div class="flex items-center gap-1.5">
        <span class="badge text-[10px]" data-variant={statusVariant}>{stepState.status}</span>
        <span class="text-muted-foreground text-[10px]">
          {stepState.attempt}/{stepState.max_attempts}
        </span>
      </div>
    {:else}
      <div class="flex items-center gap-1.5">
        {#if bindingCount > 0}
          <span class="text-muted-foreground text-[11px]">
            {bindingCount} {bindingCount === 1 ? "binding" : "bindings"}
          </span>
        {/if}
        {#if errors.length}
          <span class="badge text-[10px]" data-variant="destructive">
            {errors.length} {errors.length === 1 ? "issue" : "issues"}
          </span>
        {/if}
      </div>
    {/if}
  </div>

  <Handle type="source" position={Position.Right} />
</div>
