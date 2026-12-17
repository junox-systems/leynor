import { zipSync } from "fflate";
import spaceGroteskUrl from "@fontsource-variable/space-grotesk/files/space-grotesk-latin-wght-normal.woff2?url";
import manropeUrl from "@fontsource-variable/manrope/files/manrope-latin-wght-normal.woff2?url";
import { FORMATS } from "./model";
import { slideTree } from "./tree";
import workerPath from "./worker.js?worker&url";

const ASSET_ORIGIN = new URL(import.meta.url).origin;

const FALLBACK_FONTS = [
  { family: "Space Grotesk", style: "normal", url: new URL(spaceGroteskUrl, ASSET_ORIGIN).href },
  { family: "Manrope", style: "normal", url: new URL(manropeUrl, ASSET_ORIGIN).href },
];

let worker;
let useMainThread = false;
let mainRendererPromise;
let seq = 0;
const pending = new Map();
const slideCache = new Map();
const mainFontCache = new Map();
const MAX_CACHE = 40;

function fallbackToMain(reason) {
  console.warn("Carousel worker unavailable, falling back to main thread:", reason);
  useMainThread = true;
  if (worker) {
    worker.terminate();
    worker = undefined;
  }
}

function createWorker() {
  const url = new URL(workerPath, ASSET_ORIGIN);
  if (typeof window !== "undefined" && url.origin !== window.location.origin) {
    // Vite dev server runs on :5173 while Django serves :8000; browsers block
    // cross-origin Worker URLs, so bootstrap via a same-origin module Blob.
    const blob = new Blob([`import ${JSON.stringify(url.href)};`], {
      type: "application/javascript",
    });
    return new Worker(URL.createObjectURL(blob), { type: "module" });
  }
  return new Worker(url, { type: "module" });
}

function getWorker() {
  if (useMainThread) return null;
  if (!worker) {
    try {
      worker = createWorker();
      worker.onmessage = (event) => {
        const { id, ok, bytes, error } = event.data;
        const entry = pending.get(id);
        if (!entry) return;
        pending.delete(id);
        if (ok) entry.resolve(bytes);
        else entry.reject(new Error(error || "Render failed"));
      };
      worker.onerror = (err) => {
        fallbackToMain(err?.message || "Worker error");
        const inflight = Array.from(pending.entries());
        pending.clear();
        for (const [, entry] of inflight) {
          renderMainThread(entry.payload)
            .then(entry.resolve)
            .catch(entry.reject);
        }
      };
    } catch (err) {
      fallbackToMain(err);
      return null;
    }
  }
  return worker;
}

async function loadFontMain(url) {
  if (!mainFontCache.has(url)) {
    mainFontCache.set(
      url,
      fetch(url, { credentials: "same-origin" })
        .then((res) => (res.ok ? res.arrayBuffer() : null))
        .catch(() => null),
    );
  }
  return mainFontCache.get(url);
}

async function renderMainThread({ doc, index, fonts, dpr }) {
  if (!mainRendererPromise) {
    mainRendererPromise = Promise.all([
      import("takumi-js/wasm/no-init"),
      import("takumi-js/wasm-url"),
    ]).then(async ([{ init, Renderer }, { default: wasmUrl }]) => {
      await init({ module_or_path: new URL(wasmUrl, ASSET_ORIGIN).href });
      return new Renderer();
    });
  }
  const slide = doc.slides[index];
  if (!slide) throw new Error(`No slide at index ${index}`);
  const { w, h } = FORMATS[doc.format] || FORMATS["4:5"];
  const [r, loaded] = await Promise.all([
    mainRendererPromise,
    Promise.all(
      (fonts || []).map(async (f) => {
        const bytes = await loadFontMain(f.url);
        return bytes
          ? { name: f.family, style: f.style === "italic" ? "italic" : "normal", data: () => bytes.slice(0) }
          : null;
      }),
    ),
  ]);
  return r.render(slideTree(doc, slide), {
    width: w,
    height: h,
    format: "png",
    fonts: loaded.filter(Boolean),
    devicePixelRatio: dpr,
  });
}

function resolveFonts(fonts) {
  const pageOrigin = typeof window !== "undefined" ? window.location.origin : ASSET_ORIGIN;
  const userFonts = (fonts || []).map((f) => ({
    ...f,
    url: new URL(f.url, pageOrigin).href,
  }));
  return [...userFonts, ...FALLBACK_FONTS];
}

function cacheKey(doc, index, fonts, dpr) {
  return JSON.stringify({
    slide: doc.slides[index],
    theme: doc.theme,
    format: doc.format,
    dpr,
    fonts: fonts.map((f) => f.url),
  });
}

export async function renderSlide(doc, index, fonts = [], dpr = 1) {
  const resolvedFonts = resolveFonts(fonts);
  const key = cacheKey(doc, index, resolvedFonts, dpr);
  if (slideCache.has(key)) {
    return slideCache.get(key);
  }
  const payload = { assetOrigin: ASSET_ORIGIN, doc, index, fonts: resolvedFonts, dpr };
  const w = getWorker();
  const bytes = w
    ? await new Promise((resolve, reject) => {
        const id = ++seq;
        pending.set(id, { resolve, reject, payload });
        w.postMessage({ id, ...payload });
      })
    : await renderMainThread(payload);

  if (slideCache.size >= MAX_CACHE) {
    slideCache.delete(slideCache.keys().next().value);
  }
  slideCache.set(key, bytes);
  return bytes;
}

export function pngBlob(png) {
  return new Blob([png], { type: "image/png" });
}

export async function exportSlidesZip(doc, fonts = [], dpr = 1) {
  const files = {};
  for (let i = 0; i < doc.slides.length; i += 1) {
    const bytes = await renderSlide(doc, i, fonts, dpr);
    const num = String(i + 1).padStart(2, "0");
    files[`slide-${num}.png`] = bytes;
  }
  return new Blob([zipSync(files)], { type: "application/zip" });
}
