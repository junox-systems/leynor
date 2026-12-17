import { container, image, text } from "takumi-js/helpers";

function markerFor(kind, i) {
  if (kind === "none") return null;
  if (kind === "number") return `${i + 1}.`;
  return "•";
}

function badgeNode(b, t) {
  return container({
    style: {
      display: "flex",
      alignItems: "center",
      alignSelf: "flex-start",
      padding: "12px 22px",
      backgroundColor: b.bg ?? t.accent,
      borderRadius: 999,
    },
    children: [
      text(b.text, {
        color: b.color ?? t.onAccent,
        fontSize: Math.round(t.bodySize * 0.56),
        fontWeight: 600,
        letterSpacing: "0.14em",
        fontFamily: t.fontBody,
      }),
    ],
  });
}

function blockNode(b, t) {
  switch (b.type) {
    case "heading":
      return text(b.text, {
        width: "100%",
        color: b.color ?? t.text,
        fontFamily: t.fontHeading,
        fontSize: b.size ?? t.headingSize,
        fontWeight: b.weight ?? t.headingWeight,
        lineHeight: 1.04,
        letterSpacing: "-0.02em",
        textAlign: b.align ?? "left",
      });

    case "text":
      return text(b.text, {
        width: "100%",
        color: b.color ?? t.text,
        fontFamily: t.fontBody,
        fontSize: b.size ?? t.bodySize,
        lineHeight: b.lineHeight ?? 1.5,
        textAlign: b.align ?? "left",
      });

    case "list":
      return container({
        style: {
          display: "flex",
          flexDirection: "column",
          gap: Math.round(t.bodySize * 0.55),
          width: "100%",
        },
        children: (b.items || []).map((item, i) => {
          const marker = markerFor(b.marker, i);
          return container({
            style: {
              display: "flex",
              flexDirection: "row",
              alignItems: "flex-start",
              gap: Math.round(t.bodySize * 0.4),
            },
            children: [
              ...(marker
                ? [
                    text(marker, {
                      color: b.color ?? t.accent,
                      fontFamily: t.fontBody,
                      fontSize: b.size ?? t.bodySize,
                      fontWeight: 600,
                      lineHeight: 1.4,
                    }),
                  ]
                : []),
              text(item, {
                flexGrow: 1,
                flexShrink: 1,
                color: b.color ?? t.text,
                fontFamily: t.fontBody,
                fontSize: b.size ?? t.bodySize,
                lineHeight: 1.4,
              }),
            ],
          });
        }),
      });

    case "badge":
      return badgeNode(b, t);

    case "image":
      return b.src
        ? image({
            src: b.src,
            style: {
              width: "100%",
              height: b.height ?? 480,
              borderRadius: b.radius ?? t.radius,
              objectFit: b.fit ?? "cover",
              backgroundColor: t.surface,
            },
          })
        : container({
            style: {
              width: "100%",
              height: b.height ?? 480,
              borderRadius: b.radius ?? t.radius,
              backgroundColor: t.surface,
            },
          });

    case "shape":
      return container({
        style: {
          width: "100%",
          height: b.height ?? 160,
          backgroundColor: b.bg ?? t.surface,
          borderRadius: b.radius ?? t.radius,
        },
      });

    case "spacer":
    default:
      return container({ style: { width: "100%", height: b.height ?? 24 } });
  }
}

export function slideTree(doc, slide) {
  const t = doc.theme;
  return container({
    style: {
      display: "flex",
      flexDirection: "column",
      width: "100%",
      height: "100%",
      backgroundColor: t.bg,
      padding: t.pad,
      gap: t.gap,
      justifyContent:
        slide.justify === "center"
          ? "center"
          : slide.justify === "bottom"
            ? "flex-end"
            : slide.justify === "between"
              ? "space-between"
              : "flex-start",
      color: t.text,
      fontFamily: t.fontBody,
    },
    children: (slide.blocks || []).map((b) => blockNode(b, t)),
  });
}
