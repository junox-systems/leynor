import { init, Renderer } from "takumi-js/wasm/no-init";
import wasmUrl from "takumi-js/wasm-url";
import { FORMATS } from "./model";
import { slideTree } from "./tree";

let rendererPromise;
const fontCache = new Map();

function getRenderer(assetOrigin) {
  if (!rendererPromise) {
    const resolvedWasm = assetOrigin ? new URL(wasmUrl, assetOrigin).href : wasmUrl;
    rendererPromise = init({ module_or_path: resolvedWasm }).then(() => new Renderer());
  }
  return rendererPromise;
}

async function loadFontBytes(url) {
  if (!fontCache.has(url)) {
    fontCache.set(
      url,
      fetch(url, { credentials: "same-origin" })
        .then((res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.arrayBuffer();
        })
        .catch((err) => {
          console.warn(`Skipping unavailable font ${url}:`, err);
          return null;
        }),
    );
  }
  return fontCache.get(url);
}

async function resolveTakumiFonts(fonts) {
  const loaded = await Promise.all(
    (fonts || []).map(async (f) => {
      const bytes = await loadFontBytes(f.url);
      if (!bytes) return null;
      return {
        name: f.family,
        style: f.style === "italic" ? "italic" : "normal",
        data: () => bytes.slice(0),
      };
    }),
  );
  return loaded.filter(Boolean);
}

self.onmessage = async (event) => {
  const { id, assetOrigin, doc, index, fonts, dpr } = event.data;
  try {
    const slide = doc.slides[index];
    if (!slide) throw new Error(`No slide at index ${index}`);
    const { w, h } = FORMATS[doc.format] || FORMATS["4:5"];
    const [r, takumiFonts] = await Promise.all([getRenderer(assetOrigin), resolveTakumiFonts(fonts)]);
    const bytes = await r.render(slideTree(doc, slide), {
      width: w,
      height: h,
      format: "png",
      fonts: takumiFonts,
      devicePixelRatio: dpr,
    });
    // Copy into a standalone ArrayBuffer before transferring so WASM memory is never detached.
    const out = new Uint8Array(bytes);
    self.postMessage({ id, ok: true, bytes: out }, [out.buffer]);
  } catch (err) {
    self.postMessage({ id, ok: false, error: err?.message || "Render failed" });
  }
};
