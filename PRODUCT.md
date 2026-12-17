# Product

<!-- impeccable:product-schema 1 -->

## Manifesto
> We believe artificial labour should complement human creativity, never replace human taste, voice, or judgement. ([MANIFESTO.md](MANIFESTO.md))

## Platform

web

## Users
Operators inside a small organization (a studio or in-house team) who run marketing across three connected layers: understanding a market, creating multi-channel deliverables, and distributing & learning from results. They work in campaigns for a brand and its audiences, on a laptop at a desk and between tasks on a phone.
_Assumption, inferred from `CONTEXT.md`; not interviewed._

## Product Purpose
Leynor connects **Intelligence → Creation → Distribution** around a Campaign:
1. **Intelligence (`apps/intelligence`, `apps/brands`):** Capture observed `Evidence`, market awareness & positioning (`StrategyBrief`), and testable `Hypothesis` tied to a `Brand` and `Audience`.
2. **Creation (`apps/creation`, `apps/instagram` paused):** Turn campaign strategy into multi-channel `Deliverable`s — currently **Carousel Studio** for Instagram (4:5) and LinkedIn (1:1), with AI-assisted slide drafting, brand-uploaded fonts, live in-browser `takumi-js` WASM preview, and PNG/ZIP export. The legacy 6-step Reel pipeline (`apps/instagram`) is preserved and paused.
3. **Distribution (`apps/distribution`):** Connect org/brand `ChannelAccount`s, schedule and publish via uniform `ChannelAdapter`s, manage the **Calendar**, and record `MetricSnapshot`s (analytics ingestion deferred) to feed learnings back into Intelligence.

## Operating Context
`Organization → Project → Campaign` (with `Brand → Audience` + `BrandFont` beside projects). A campaign carries its `StrategyBrief` and `Hypothesis` list; deliverables link back to the campaign and hypothesis. Terms used in the interface: see `CONTEXT.md`.

## Capabilities and Constraints
- **Brand fonts:** Up to 3 uploaded fonts (`.woff2`, `.ttf`, `.otf`) per brand, stored via Django `STORAGES["default"]`.
- **Carousels:** 2–10 slides (AI draft) or 1–30 slides (studio), validated by Pydantic (`CarouselDoc`); no duplicated JS schema validation.
- **Reels (paused):** 60–180 seconds via the 6-step gated route (`Spark`, `Hook`, `Board`, `Look`, `Voice`, `Print`).
- **Mutations:** Standard Django `<c-form>` POST for CRUD/uploads; HTMX 4 for filterable views (Calendar); authenticated DMR `PATCH` + `X-CSRFToken` for live Carousel Studio saves.
- **Publishing:** Unconfigured accounts/transports raise `PublishUnavailable`, never a fake success.

## Product Principles
1. **Human intelligence leads:** Human taste, voice, empathy, and judgement stay central; AI amplifies with drafts and synthesis.
2. **Evidence over guesses:** Separate observed facts (`Evidence`), positioning (`StrategyBrief`), bets (`Hypothesis`), and results (`MetricSnapshot`).
3. **Never invent specifics:** AI drafts cite only operator direction, brand/audience context, and recorded evidence.
4. **Everything connects:** Campaign is the hub linking strategy, creative assets, distribution, and outcomes.

## Accessibility & Inclusion
WCAG 2.2 AA. Keyboard-complete forms, polite live regions for background progress, reduced motion respected.
