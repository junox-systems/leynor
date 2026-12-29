<script>
  import "@xyflow/svelte/dist/style.css";
  import "../../../css/workflows-xyflow.css";
  import { Background, Controls, MiniMap, SvelteFlow } from "@xyflow/svelte";
  import BlockNode from "./BlockNode.svelte";

  let {
    nodes = $bindable([]),
    edges = $bindable([]),
    readonly = false,
    onselect = () => {},
    onconnect = () => {},
    ondelete = () => {},
    ondragstop = () => {},
  } = $props();

  const nodeTypes = { block: BlockNode };
</script>

<div class="bg-background relative h-full w-full">
  <SvelteFlow
    bind:nodes
    bind:edges
    {nodeTypes}
    fitView
    panOnDrag={true}
    zoomOnPinch={true}
    nodesDraggable={!readonly}
    nodesConnectable={!readonly}
    elementsSelectable={true}
    deleteKeyCode={readonly ? null : ["Backspace", "Delete"]}
    onnodeclick={({ node }) => onselect(node.id)}
    onpaneclick={() => onselect(null)}
    {onconnect}
    {ondelete}
    onnodedragstop={ondragstop}
  >
    <Background gap={20} size={1} />
    <Controls showLock={!readonly} />
    <MiniMap class="hidden md:block" />
  </SvelteFlow>
</div>
