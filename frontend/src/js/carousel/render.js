import { zipSync } from "fflate";

let worker;
let seq = 0;
const pending = new Map();
const slideCache = new Map();
const MAX_CACHE = 40;

function getWorker() {
  if (!worker) {
    worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
    worker.onmessage = (event) => {
      const { id, ok, bytes, error } = event.data;
      const entry = pending.get(id);
      if (!entry) return;
      pending.delete(id);
      if (ok) {
        entry.resolve(bytes);
      } else {
        entry.reject(new Error(error || "Render failed"));
      }
    };
    worker.onerror = (err) => {
      for (const entry of pending.values()) {
        entry.reject(new Error(err?.message || "Worker error"));
      }
      pending.clear();
    };
  }
  return worker;
}

function cacheKey(doc, index, fonts, dpr) {
  const slide = doc.slides[index];
  return JSON.stringify({
    slide,
    theme: doc.theme,
    format: doc.format,
    dpr,
    fonts: (fonts || []).map((f) => f.url),
  });
}

export async function renderSlide(doc, index, fonts = [], dpr = 1) {
  const key = cacheKey(doc, index, fonts, dpr);
  if (slideCache.has(key)) {
    return slideCache.get(key);
  }
  const id = ++seq;
  const bytes = await new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    getWorker().postMessage({ id, doc, index, fonts, dpr });
  });
  if (slideCache.size >= MAX_CACHE) {
    const oldest = slideCache.keys().next().value;
    slideCache.delete(oldest);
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
