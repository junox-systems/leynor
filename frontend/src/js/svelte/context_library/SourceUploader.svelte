<script>
  import { untrack } from "svelte";

  let props = $props();
  const {
    libraryUrl,
    uploadUrl,
    csrfToken = "",
    accept = "",
    maxFiles = 10,
    maxBytes = 104857600,
  } = untrack(() => props);

  const CONCURRENCY = 2;
  const MAX_NET_RETRIES = 2;

  let items = $state([]);
  let dragDepth = $state(0);
  const dragging = $derived(dragDepth > 0);
  let bannerError = $state("");
  let activeCount = $state(0);
  let fileInput;

  const allDone = $derived(
    items.length > 0 && items.every((item) => item.status === "queued")
  );
  const busy = $derived(
    items.some(
      (item) =>
        item.status === "waiting" ||
        item.status === "uploading" ||
        item.status === "retrying"
    )
  );

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function addFiles(fileList) {
    bannerError = "";
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;

    const remainingSlots = maxFiles - items.length;
    if (remainingSlots <= 0) {
      bannerError = `Maximum ${maxFiles} files per batch.`;
      return;
    }

    const accepted = incoming.slice(0, remainingSlots);
    if (incoming.length > remainingSlots) {
      bannerError = `Only the first ${remainingSlots} file(s) were added (max ${maxFiles} at a time).`;
    }

    const next = accepted.map((file, idx) => {
      const tooBig = file.size > maxBytes;
      return {
        id: `${Date.now()}-${idx}-${file.name}`,
        file,
        name: file.name,
        size: file.size,
        progress: 0,
        status: tooBig ? "error" : "waiting",
        error: tooBig ? `Exceeds ${formatBytes(maxBytes)} limit.` : "",
        attempts: 0,
      };
    });

    items = [...items, ...next];
    pumpQueue();
  }

  function pumpQueue() {
    while (activeCount < CONCURRENCY) {
      const next = items.find((item) => item.status === "waiting");
      if (!next) break;
      uploadItem(next.id);
    }
  }

  function updateItem(id, patch) {
    items = items.map((item) => (item.id === id ? { ...item, ...patch } : item));
  }

  function uploadItem(id) {
    const target = items.find((item) => item.id === id);
    if (!target || target.status === "queued") return;

    activeCount += 1;
    updateItem(id, {
      status: "uploading",
      progress: 0,
      error: "",
      attempts: target.attempts + 1,
    });

    const xhr = new XMLHttpRequest();
    xhr.open("POST", uploadUrl);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-CSRFToken", csrfToken);

    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
      updateItem(id, { progress: pct });
    };

    const finish = () => {
      activeCount = Math.max(0, activeCount - 1);
      pumpQueue();
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        updateItem(id, { status: "queued", progress: 100, error: "" });
        finish();
        if (items.length > 0 && items.every((i) => i.status === "queued")) {
          setTimeout(() => window.location.assign(libraryUrl), 400);
        }
        return;
      }
      let msg = `Upload failed (${xhr.status}).`;
      try {
        const parsed = JSON.parse(xhr.responseText);
        if (parsed.error) msg = parsed.error;
      } catch {
        // Keep HTTP status fallback.
      }
      updateItem(id, { status: "error", error: msg });
      finish();
    };

    xhr.onerror = () => {
      const current = items.find((item) => item.id === id);
      if (current && current.attempts <= MAX_NET_RETRIES) {
        const delayMs = 1000 * current.attempts;
        updateItem(id, { status: "retrying", error: "Connection dropped, retrying..." });
        finish();
        setTimeout(() => {
          updateItem(id, { status: "waiting" });
          pumpQueue();
        }, delayMs);
        return;
      }
      updateItem(id, {
        status: "error",
        error: "Connection dropped. Click Retry to resume.",
      });
      finish();
    };

    const formData = new FormData();
    formData.append("file", target.file);
    xhr.send(formData);
  }

  function retryItem(id) {
    updateItem(id, { status: "waiting", progress: 0, error: "", attempts: 0 });
    pumpQueue();
  }

  function removeItem(id) {
    items = items.filter((item) => item.id !== id);
    bannerError = "";
  }

  function onDrop(event) {
    event.preventDefault();
    dragDepth = 0;
    addFiles(event.dataTransfer?.files);
  }
</script>

<div class="space-y-6">
  {#if bannerError}
    <div class="alert" data-variant="destructive" role="alert">
      <p>{bannerError}</p>
    </div>
  {/if}

  {#if allDone}
    <div class="alert" role="status">
      <p>All files uploaded and queued for ingestion. Returning to library…</p>
    </div>
  {/if}

  <div
    class="rounded-lg border-2 border-dashed p-8 text-center transition-colors {dragging
      ? 'border-primary bg-muted/40'
      : 'border-border'}"
    role="region"
    aria-label="File upload dropzone"
    ondragenter={(e) => {
      e.preventDefault();
      dragDepth += 1;
    }}
    ondragover={(e) => {
      e.preventDefault();
    }}
    ondragleave={() => {
      dragDepth = Math.max(0, dragDepth - 1);
    }}
    ondrop={onDrop}
  >
    <input
      bind:this={fileInput}
      type="file"
      multiple
      {accept}
      class="sr-only"
      aria-label="Choose source files"
      onchange={(e) => {
        addFiles(e.currentTarget.files);
        e.currentTarget.value = "";
      }}
    />
    <div class="space-y-3">
      <p class="text-sm font-medium">
        Drop up to {maxFiles} files here, or choose files from your device
      </p>
      <p class="text-muted-foreground text-xs">
        PDF, EPUB, DOCX, Markdown, or text · max {formatBytes(maxBytes)} per file · auto-queues on upload
      </p>
      <button
        type="button"
        class="btn"
        disabled={items.length >= maxFiles}
        onclick={() => fileInput?.click()}
      >
        Choose files
      </button>
    </div>
  </div>

  {#if items.length > 0}
    <ul class="divide-border divide-y rounded-lg border">
      {#each items as item (item.id)}
        <li class="space-y-2 px-4 py-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="min-w-0">
              <p class="truncate text-sm font-medium">{item.name}</p>
              <p class="text-muted-foreground text-xs">{formatBytes(item.size)}</p>
            </div>
            <div class="flex items-center gap-2">
              {#if item.status === "queued"}
                <span class="badge" data-variant="secondary">Queued</span>
              {:else if item.status === "uploading"}
                <span class="badge" data-variant="outline">{item.progress}%</span>
              {:else if item.status === "retrying"}
                <span class="badge" data-variant="outline">Retrying…</span>
              {:else if item.status === "waiting"}
                <span class="badge" data-variant="outline">Waiting</span>
                <button
                  type="button"
                  class="btn"
                  data-variant="ghost"
                  data-size="sm"
                  onclick={() => removeItem(item.id)}
                >
                  Dismiss
                </button>
              {:else}
                <span class="badge" data-variant="destructive">Failed</span>
                {#if item.size <= maxBytes}
                  <button
                    type="button"
                    class="btn"
                    data-variant="outline"
                    data-size="sm"
                    onclick={() => retryItem(item.id)}
                  >
                    Retry
                  </button>
                {/if}
                <button
                  type="button"
                  class="btn"
                  data-variant="ghost"
                  data-size="sm"
                  onclick={() => removeItem(item.id)}
                >
                  Dismiss
                </button>
              {/if}
            </div>
          </div>

          <div class="bg-muted h-2 w-full overflow-hidden rounded-full" role="progressbar" aria-valuenow={item.progress} aria-valuemin="0" aria-valuemax="100">
            <div
              class="h-full transition-all duration-150 {item.status === 'error' ? 'bg-destructive' : 'bg-primary'}"
              style="width: {item.progress}%"
            ></div>
          </div>

          {#if item.error}
            <p class="text-destructive text-xs">{item.error}</p>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}

  <div class="flex items-center justify-between">
    <a href={libraryUrl} class="btn" data-variant="ghost" data-size="sm">
      {busy ? "Back to library (uploads continue on server once queued)" : "Back to library"}
    </a>
  </div>
</div>
