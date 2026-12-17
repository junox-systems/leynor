export const FORMATS = {
  "4:5": { w: 1080, h: 1350, label: "Instagram 4:5" },
  "1:1": { w: 1080, h: 1080, label: "LinkedIn / Square 1:1" },
  "9:16": { w: 1080, h: 1920, label: "Story 9:16" },
};

export const BLOCK_TYPES = [
  { type: "badge", label: "Badge" },
  { type: "heading", label: "Heading" },
  { type: "text", label: "Text" },
  { type: "list", label: "List" },
  { type: "image", label: "Image" },
  { type: "shape", label: "Shape" },
  { type: "spacer", label: "Spacer" },
];

export function uid() {
  return Math.random().toString(36).slice(2, 10);
}

export function createBlock(type) {
  const id = uid();
  switch (type) {
    case "heading":
      return { id, type: "heading", text: "New heading" };
    case "text":
      return { id, type: "text", text: "Supporting point readable in two seconds." };
    case "list":
      return { id, type: "list", items: ["First point", "Second point"], marker: "number" };
    case "badge":
      return { id, type: "badge", text: "KEY POINT" };
    case "image":
      return { id, type: "image", src: "", fit: "cover", height: 420 };
    case "shape":
      return { id, type: "shape", height: 120 };
    case "spacer":
      return { id, type: "spacer", height: 32 };
    default:
      return { id, type: "text", text: "" };
  }
}

export function createSlide() {
  return {
    id: uid(),
    justify: "center",
    blocks: [
      { id: uid(), type: "badge", text: "POINT" },
      { id: uid(), type: "heading", text: "One clear idea" },
      { id: uid(), type: "text", text: "Keep it scannable." },
    ],
  };
}
