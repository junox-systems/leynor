import { init, Renderer } from "takumi-js/wasm/no-init";
import wasmUrl from "takumi-js/wasm-url";
import { zipSync } from "fflate";
import { FORMATS } from "./model";
import { slideTree } from "./tree";

let rendererPromise;
const fontCache = new Map();

function getRenderer() {
  rendererPromise ??= init({ module_or_path: wasmUrl }).then(() => new Renderer());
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

export async function renderSlide(doc, index, fonts = [], dpr = 1) {
  const slide = doc.slides[index];
  if (!slide) throw new Error(`No slide at index ${index}`);
  const { w, h } = FORMATS[doc.format] || FORMATS["4:5"];
  const [r, takumiFonts] = await Promise.all([getRenderer(), resolveTakumiFonts(fonts)]);
  return r.render(slideTree(doc, slide), {
    width: w,
    height: h,
    format: "png",
    fonts: takumiFonts,
    devicePixelRatio: dpr,
  });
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
