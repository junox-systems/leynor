<script>
  import { untrack } from "svelte";
  import { BLOCK_TYPES, FORMATS, createBlock, createSlide } from "../../carousel/model";
  import { exportSlidesZip, pngBlob, renderSlide } from "../../carousel/render";

  let props = $props();
  const initial = untrack(() => ({
    title: props.title,
    caption: props.caption || "",
    hashtags: props.hashtags || [],
    doc: structuredClone(props.doc),
    fonts: props.fonts || [],
    urls: props.urls,
  }));

  let title = $state(initial.title);
  let caption = $state(initial.caption);
  let hashtagsText = $state((initial.hashtags || []).join(" "));
  let doc = $state(initial.doc);
  let activeIndex = $state(0);
  let inspectorTab = $state("blocks");
  let previewUrl = $state("");
  let rendering = $state(false);
  let renderError = $state("");
  let saving = $state(false);
  let saveState = $state("");

  const activeSlide = $derived(doc.slides[activeIndex] || doc.slides[0]);
  const fontFamilies = $derived(
    Array.from(
      new Set([
        "Space Grotesk",
        "Manrope",
        ...(initial.fonts || []).map((f) => f.family),
      ]),
    ),
  );

  function csrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  let lastRenderedIndex = -1;

  $effect(() => {
    const snapshot = $state.snapshot(doc);
    const idx = Math.min(activeIndex, Math.max(0, snapshot.slides.length - 1));
    const immediate = idx !== lastRenderedIndex;
    let cancelled = false;

    const run = () => {
      if (cancelled) return;
      lastRenderedIndex = idx;
      rendering = true;
      renderError = "";
      renderSlide(snapshot, idx, initial.fonts, 1)
        .then((bytes) => {
          if (cancelled) return;
          const nextUrl = URL.createObjectURL(pngBlob(bytes));
          const prev = previewUrl;
          previewUrl = nextUrl;
          if (prev) URL.revokeObjectURL(prev);
        })
        .catch((err) => {
          if (!cancelled) renderError = err?.message || "Render failed";
        })
        .finally(() => {
          if (!cancelled) rendering = false;
        });
    };

    const timer = immediate ? null : setTimeout(run, 120);
    if (immediate) run();

    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  });

  async function saveAll() {
    saving = true;
    saveState = "";
    try {
      const hashtags = hashtagsText
        .split(/\s+/)
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await fetch(initial.urls.save, {
        method: "PATCH",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken(),
        },
        body: JSON.stringify({
          title,
          doc: $state.snapshot(doc),
          caption,
          hashtags,
        }),
      });
      if (!res.ok) {
        const err = await res.text();
        saveState = `Error: ${err}`;
        return;
      }
      saveState = "Saved";
    } catch (err) {
      saveState = `Error: ${err?.message || "Network error"}`;
    } finally {
      saving = false;
    }
  }

  async function downloadCurrentPng() {
    const bytes = await renderSlide($state.snapshot(doc), activeIndex, initial.fonts, 2);
    triggerDownload(pngBlob(bytes), `slide-${String(activeIndex + 1).padStart(2, "0")}.png`);
  }

  async function downloadZip() {
    const blob = await exportSlidesZip($state.snapshot(doc), initial.fonts, 2);
    triggerDownload(blob, `${(title || "carousel").toLowerCase().replace(/\s+/g, "-")}.zip`);
  }

  function triggerDownload(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function addSlide() {
    doc.slides.push(createSlide());
    activeIndex = doc.slides.length - 1;
  }

  function removeSlide(idx) {
    if (doc.slides.length <= 1) return;
    doc.slides.splice(idx, 1);
    activeIndex = Math.min(activeIndex, doc.slides.length - 1);
  }

  function moveSlide(idx, delta) {
    const target = idx + delta;
    if (target < 0 || target >= doc.slides.length) return;
    const [item] = doc.slides.splice(idx, 1);
    doc.slides.splice(target, 0, item);
    activeIndex = target;
  }

  function addBlock(type) {
    activeSlide.blocks.push(createBlock(type));
  }

  function removeBlock(idx) {
    activeSlide.blocks.splice(idx, 1);
  }

  function moveBlock(idx, delta) {
    const target = idx + delta;
    if (target < 0 || target >= activeSlide.blocks.length) return;
    const [item] = activeSlide.blocks.splice(idx, 1);
    activeSlide.blocks.splice(target, 0, item);
  }
</script>

<div class="space-y-4">
  <section class="card">
    <section class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-2">
        <input type="text" class="input w-56" bind:value={title} aria-label="Carousel title" />
        <select class="select w-auto" bind:value={doc.format} aria-label="Format">
          {#each Object.entries(FORMATS) as [key, fmt]}
            <option value={key}>{fmt.label}</option>
          {/each}
        </select>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        {#if saveState}
          <span class="badge" data-variant={saveState.startsWith("Error") ? "destructive" : "outline"}>
            {saveState}
          </span>
        {/if}
        <button type="button" class="btn" data-variant="outline" data-size="sm" onclick={downloadCurrentPng}>
          Export PNG
        </button>
        <button type="button" class="btn" data-variant="outline" data-size="sm" onclick={downloadZip}>
          Export ZIP
        </button>
        <button type="button" class="btn" data-size="sm" disabled={saving} onclick={saveAll}>
          {saving ? "Saving..." : "Save"}
        </button>
      </div>
    </section>
  </section>

  <div class="grid items-start gap-4 lg:grid-cols-[210px_minmax(0,1fr)_340px] xl:grid-cols-[240px_minmax(0,1fr)_380px]">
    <section class="card">
      <header>
        <h2>Slides ({doc.slides.length})</h2>
        <div data-slot="card-action">
          <button type="button" class="btn" data-variant="outline" data-size="sm" onclick={addSlide}>
            + Slide
          </button>
        </div>
      </header>
      <section class="max-h-[72vh] space-y-2 overflow-y-auto">
        {#each doc.slides as slide, idx (slide.id)}
          <div class="flex cursor-pointer items-center justify-between gap-1 rounded-md border p-2 transition-colors {idx === activeIndex ? 'border-primary bg-muted/60' : 'hover:bg-muted/30'}"
               role="button"
               tabindex="0"
               onclick={() => (activeIndex = idx)}
               onkeydown={(e) => {
                 if (e.key === "Enter" || e.key === " ") {
                   e.preventDefault();
                   activeIndex = idx;
                 }
               }}>
            <span class="min-w-0 flex-1 truncate text-left text-xs font-medium">
              {idx + 1}. {slide.blocks.find((b) => b.text)?.text || "Slide"}
            </span>
            <div class="flex items-center gap-0.5">
              <button type="button" class="btn" data-variant="ghost" data-size="sm"
                      disabled={idx === 0}
                      onclick={(e) => { e.stopPropagation(); moveSlide(idx, -1); }}>↑</button>
              <button type="button" class="btn" data-variant="ghost" data-size="sm"
                      disabled={idx === doc.slides.length - 1}
                      onclick={(e) => { e.stopPropagation(); moveSlide(idx, 1); }}>↓</button>
              <button type="button" class="btn" data-variant="ghost" data-size="sm"
                      disabled={doc.slides.length <= 1}
                      onclick={(e) => { e.stopPropagation(); removeSlide(idx); }}>×</button>
            </div>
          </div>
        {/each}
      </section>
    </section>

    <section class="card min-w-0">
      <header>
        <h2>Preview · Slide {activeIndex + 1} of {doc.slides.length}</h2>
        {#if rendering}
          <span class="badge" data-variant="secondary">Rendering</span>
        {/if}
      </header>
      <section class="bg-muted/40 flex min-h-[62vh] flex-col items-center justify-center gap-3 rounded-md p-4 md:p-6">
        {#if renderError}
          <div class="alert" data-variant="destructive" role="alert">{renderError}</div>
        {/if}
        {#if previewUrl}
          <img src={previewUrl}
               alt={`Slide ${activeIndex + 1} preview`}
               class="max-h-[70vh] w-auto rounded-md border object-contain shadow-md" />
        {:else}
          <p class="text-muted-foreground text-sm">Preparing Takumi renderer...</p>
        {/if}
      </section>
    </section>

    <section class="card">
      <header>
        <div class="flex gap-2">
          <button type="button" class="btn" data-size="sm"
                  data-variant={inspectorTab === "blocks" ? "primary" : "outline"}
                  onclick={() => (inspectorTab = "blocks")}>Blocks</button>
          <button type="button" class="btn" data-size="sm"
                  data-variant={inspectorTab === "theme" ? "primary" : "outline"}
                  onclick={() => (inspectorTab = "theme")}>Theme</button>
          <button type="button" class="btn" data-size="sm"
                  data-variant={inspectorTab === "caption" ? "primary" : "outline"}
                  onclick={() => (inspectorTab = "caption")}>Caption</button>
        </div>
      </header>
      <section class="max-h-[72vh] space-y-4 overflow-y-auto">
        {#if inspectorTab === "blocks"}
          <div class="field">
            <label class="label" for="slide-justify">Alignment</label>
            <select id="slide-justify" class="select" bind:value={activeSlide.justify}>
              <option value="top">Top</option>
              <option value="center">Center</option>
              <option value="bottom">Bottom</option>
              <option value="between">Space between</option>
            </select>
          </div>

          <div class="flex flex-wrap gap-1">
            {#each BLOCK_TYPES as bt}
              <button type="button" class="btn" data-variant="outline" data-size="sm"
                      onclick={() => addBlock(bt.type)}>+ {bt.label}</button>
            {/each}
          </div>

          <div class="space-y-3">
            {#each activeSlide.blocks as block, bIdx (block.id)}
              <div class="space-y-2 rounded-md border p-3">
                <div class="flex items-center justify-between gap-2">
                  <span class="badge" data-variant="outline">{block.type}</span>
                  <div class="flex gap-1">
                    <button type="button" class="btn" data-variant="ghost" data-size="sm"
                            disabled={bIdx === 0} onclick={() => moveBlock(bIdx, -1)}>↑</button>
                    <button type="button" class="btn" data-variant="ghost" data-size="sm"
                            disabled={bIdx === activeSlide.blocks.length - 1} onclick={() => moveBlock(bIdx, 1)}>↓</button>
                    <button type="button" class="btn" data-variant="ghost" data-size="sm"
                            onclick={() => removeBlock(bIdx)}>×</button>
                  </div>
                </div>

                {#if block.type === "heading" || block.type === "text" || block.type === "badge"}
                  <textarea class="textarea" rows={block.type === "text" ? 3 : 2}
                            bind:value={block.text}></textarea>
                {:else if block.type === "list"}
                  <textarea class="textarea" rows="3"
                            value={(block.items || []).join("\n")}
                            oninput={(e) => {
                              block.items = e.currentTarget.value.split("\n");
                            }}></textarea>
                {:else if block.type === "image"}
                  <input type="url" class="input" placeholder="Image URL" bind:value={block.src} />
                {:else if block.type === "shape" || block.type === "spacer"}
                  <input type="number" class="input" min="2" max="600" bind:value={block.height} />
                {/if}
              </div>
            {/each}
          </div>
        {:else if inspectorTab === "theme"}
          <div class="grid grid-cols-2 gap-3">
            <div class="field">
              <label class="label" for="t-font-h">Heading font</label>
              <select id="t-font-h" class="select" bind:value={doc.theme.fontHeading}>
                {#each fontFamilies as fam}<option value={fam}>{fam}</option>{/each}
              </select>
            </div>
            <div class="field">
              <label class="label" for="t-font-b">Body font</label>
              <select id="t-font-b" class="select" bind:value={doc.theme.fontBody}>
                {#each fontFamilies as fam}<option value={fam}>{fam}</option>{/each}
              </select>
            </div>
            <div class="field">
              <label class="label" for="t-bg">Background</label>
              <input id="t-bg" type="color" class="input h-9 p-1" bind:value={doc.theme.bg} />
            </div>
            <div class="field">
              <label class="label" for="t-text">Text</label>
              <input id="t-text" type="color" class="input h-9 p-1" bind:value={doc.theme.text} />
            </div>
            <div class="field">
              <label class="label" for="t-accent">Accent</label>
              <input id="t-accent" type="color" class="input h-9 p-1" bind:value={doc.theme.accent} />
            </div>
            <div class="field">
              <label class="label" for="t-on-accent">On accent</label>
              <input id="t-on-accent" type="color" class="input h-9 p-1" bind:value={doc.theme.onAccent} />
            </div>
            <div class="field">
              <label class="label" for="t-pad">Padding</label>
              <input id="t-pad" type="number" class="input" min="0" max="400" bind:value={doc.theme.pad} />
            </div>
            <div class="field">
              <label class="label" for="t-hsize">Heading size</label>
              <input id="t-hsize" type="number" class="input" min="12" max="240" bind:value={doc.theme.headingSize} />
            </div>
          </div>
        {:else}
          <div class="field">
            <label class="label" for="c-caption">Caption</label>
            <textarea id="c-caption" class="textarea" rows="6" bind:value={caption}></textarea>
          </div>
          <div class="field">
            <label class="label" for="c-tags">Hashtags (space-separated)</label>
            <input id="c-tags" type="text" class="input" bind:value={hashtagsText} />
          </div>
        {/if}
      </section>
    </section>
  </div>
</div>
