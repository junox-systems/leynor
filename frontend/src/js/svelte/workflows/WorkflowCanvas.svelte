<script>
  import "@xyflow/svelte/dist/style.css";
  import "../../../css/workflows-xyflow.css";
  import { Background, Controls, MiniMap, SvelteFlow } from "@xyflow/svelte";
  import BlockNode from "./BlockNode.svelte";

  let {
    nodes = $bindable([]),
    edges = $bindable([]),
    readonly = false,
    fitTrigger = 0,
    onselect = () => {},
    onconnect = () => {},
    ondelete = () => {},
    oninsertedge = null,
    ondragstop = () => {},
  } = $props();

  const nodeTypes = { block: BlockNode };
  let selectedEdge = $state(null);

  function handleFlowDelete(payload) {
    selectedEdge = null;
    ondelete(payload);
  }
</script>

<div class="bg-background relative h-full w-full">
  {#key fitTrigger}
    <SvelteFlow
      bind:nodes
      bind:edges
      {nodeTypes}
      proOptions={{ hideAttribution: true }}
      fitView
      panOnDrag={true}
      zoomOnPinch={true}
      nodesDraggable={!readonly}
      nodesConnectable={!readonly}
      elementsSelectable={true}
      deleteKeyCode={readonly ? null : ["Backspace", "Delete"]}
      onnodeclick={({ node }) => {
        selectedEdge = null;
        onselect(node.id);
      }}
      onedgeclick={({ edge }) => {
        if (!readonly) {
          selectedEdge = edge;
        }
      }}
      onpaneclick={() => {
        selectedEdge = null;
        onselect(null);
      }}
      {onconnect}
      ondelete={handleFlowDelete}
      onnodedragstop={ondragstop}
    >
      <Background gap={20} size={1} />
      <Controls showLock={!readonly} />
      <MiniMap class="hidden md:block" />
    </SvelteFlow>
  {/key}

  {#if !readonly && selectedEdge}
    <div class="border-border bg-card absolute left-1/2 top-3 z-20 flex -translate-x-1/2 items-center gap-1.5 rounded-full border px-3 py-1.5 shadow-md">
      <span class="font-mono text-xs">{selectedEdge.source} → {selectedEdge.target}</span>
      {#if oninsertedge}
        <button
          type="button"
          class="btn"
          data-variant="outline"
          data-size="sm"
          onclick={() => {
            oninsertedge(selectedEdge);
            selectedEdge = null;
          }}
        >
          + Insert
        </button>
      {/if}
      <button
        type="button"
        class="btn text-destructive"
        data-variant="ghost"
        data-size="sm"
        onclick={() => {
          ondelete({ nodes: [], edges: [selectedEdge] });
          selectedEdge = null;
        }}
      >
        Disconnect
      </button>
    </div>
  {/if}
</div>
