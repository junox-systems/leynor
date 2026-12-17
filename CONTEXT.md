# Leynor

A private three-layer system connecting market understanding (**Intelligence**), multi-channel creative production (**Creation**), and publishing & measurement (**Distribution**) around a Campaign. The language below is what the code and interface call things.

## Core Tenancy & Hierarchy

**Organization**:
The tenant. Everything a person sees is scoped to one.
_Avoid_: Account, team, workspace

**Brand**:
The client a project works for, owned by the organization. Holds `Audience` slices and up to 3 uploaded `BrandFont` files.
_Avoid_: Client (in code), company

**Audience**:
One group of people a brand makes work for (`wants`, `barrier`, `primary`), described once on that brand.
_Avoid_: Target, segment, ICP (in code)

**Project**:
The workspace a brand's work is delivered in. Holds campaigns.
_Avoid_: Folder, board

**Campaign**:
The hub connecting all three layers: holds the brief, `StrategyBrief`, `Hypothesis` list, `Deliverable`s, and `Publication`s.
_Avoid_: Post, content, draft

---

## Layer 1: Intelligence

**Evidence**:
An observed fact, competitor note, audience signal, or performance learning (`observation`, `competitor`, `audience_signal`, `performance`). Never an unverified guess.

**Strategy brief**:
One-to-one with a Campaign: `awareness_stage` (5 stages), `sophistication_stage` (1–5), market `diagnosis`, distinct `positioning`, and messaging `pillars`.

**Hypothesis**:
A testable strategic bet grounded in `Evidence` (`draft`, `testing`, `validated`, `invalidated`) that deliverables test in Distribution.

---

## Layer 2: Creation

**Deliverable**:
Abstract base for any creative output belonging to a Campaign (`title`, `prompt`, `goal`, `channels`, `status`, optional `hypothesis`).
_Avoid_: Generic "item"

**Carousel**:
Concrete `Deliverable` for multi-slide Instagram (4:5) and LinkedIn (1:1) posts. Uses a creative `formula` (`listicle`, `before_after`, `myth_buster`, `framework`) and a Pydantic-validated `doc` rendered live in-browser via `takumi-js` WASM.

**Brand font**:
A font file (`.woff2`, `.ttf`, `.otf`) uploaded to Django storage for a brand (max 3 per brand) and loaded into Carousel Studio.

### Legacy / Paused Reel Vocabulary (`apps/instagram`)
- **Output unit (`Unit`)**: Abstract base for legacy channel units (`Reel`, dormant stubs).
- **Reel**: Instagram 9:16 video (60–180s) on a fixed six-step **Route** (`Spark`, `Hook`, `Board`, `Look`, `Voice`, `Print`) with **Gate** decisions and **Take** pitches. Preserved and paused.

---

## Layer 3: Distribution

**Channel account**:
An org/brand-scoped connected social account (`instagram` or `linkedin`) with encrypted credentials.

**Channel adapter**:
Uniform Python interface (`validate_account`, `publish`, `fetch_metrics`) encapsulating per-platform API differences.

**Publication**:
One scheduled or published instance of a `Deliverable` on a `ChannelAccount`, shown on the **Calendar**.

**Metric snapshot**:
Recorded engagement (`impressions`, `reach`, `saves`, `shares`, `likes`, `comments`, `clicks`) and business outcomes (`leads`, `conversions`, `revenue_attributed`) feeding back into Intelligence `Evidence`.
