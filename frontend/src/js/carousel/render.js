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

function loadFontBytes(url) {
  if (!fontCache.has(url)) {
    fontCache.set(
      url,
      fetch(url).then((res) => {
        if (!res.ok) throw new Error(`Failed to fetch font ${url}`);
        return res.arrayBuffer();
      }),
    );
  }
  return fontCache.get(url);
}

function toTakumiFonts(fonts) {
  return (fonts || []).map((f) => ({
    name: f.family,
    style: f.style === "italic" ? "italic" : "normal",
    data: () => loadFontBytes(f.url),
  }));
}

export async function renderSlide(doc, index, fonts = [], dpr = 1) {
  const slide = doc.slides[index];
  if (!slide) throw new Error(`No slide at index ${index}`);
  const { w, h } = FORMATS[doc.format] || FORMATS["4:5"];
  const r = await getRenderer();
  return r.render(slideTree(doc, slide), {
    width: w,
    height: h,
    format: "png",
    fonts: toTakumiFonts(fonts),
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
