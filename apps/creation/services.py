"""Creation services: AI carousel strategy drafting + doc assembly."""

from __future__ import annotations

from uuid import uuid4

from django.db import connection

from apps.ai.services import llm
from apps.context_library.services import retrieve
from apps.text.services import structured

from .models import Carousel
from .schemas import (
    BadgeBlock,
    CarouselDoc,
    CarouselDraft,
    CarouselSlide,
    CarouselTheme,
    HeadingBlock,
    ListBlock,
    TextBlock,
)

CAROUSEL_INSTRUCTIONS = (
    "You are an expert Instagram and LinkedIn carousel strategist. "
    "Build a 2-10 slide carousel following the chosen formula: "
    "Slide 1 MUST be a hook with a bold promise and an open loop (never a bare title). "
    "Slides 2-3 MUST front-load the strongest value. "
    "Each value slide covers ONE concise point readable in 2 seconds. "
    "The final slide MUST be a saveable payoff summary with one clear CTA. "
    "Never invent statistics or customer quotes not present in the context."
)


def _uid() -> str:
    return uuid4().hex[:12]


def _build_brief(carousel: Carousel) -> str:
    campaign = carousel.campaign
    project = campaign.project
    brand = getattr(project, "brand", None)
    audience = campaign.audience or (brand.primary_audience if brand else None)
    brief = getattr(campaign, "strategy_brief", None)
    hyp = carousel.hypothesis

    parts = [
        f"Title: {carousel.title}",
        f"Formula: {carousel.get_formula_display()}",
        f"Goal: {carousel.get_goal_display() or 'Saves'}",
        f"Target channels: {', '.join(carousel.channels or ['instagram'])}",
        f"Campaign: {campaign.title}",
    ]
    if campaign.goal:
        parts.append(f"Campaign goal: {campaign.goal}")
    if brand:
        parts.append(
            f"Brand: {brand.name} (industry={brand.industry or 'n/a'}, tone={brand.tone or 'n/a'})"
        )
    if audience:
        parts.append(
            f"Audience: {audience.name} — wants: {audience.wants or 'n/a'}; barrier: {audience.barrier or 'n/a'}"
        )
    if brief:
        parts.append(
            f"Strategy: awareness={brief.awareness_stage}, sophistication={brief.sophistication_stage}, "
            f"diagnosis={brief.diagnosis or 'n/a'}, positioning={brief.positioning or 'n/a'}"
        )
        if brief.pillars:
            parts.append(f"Messaging pillars: {', '.join(brief.pillars)}")
    if hyp:
        parts.append(f"Hypothesis: {hyp.statement}")
    if carousel.prompt:
        parts.append(f"Operator direction: {carousel.prompt}")
    if connection.vendor == "postgresql":
        pack = retrieve(
            f"{carousel.title} {carousel.prompt}".strip(),
            organization=carousel.organization,
            brand=brand,
            campaign=campaign,
            caller="creation.carousel",
        )
        blocks = pack.as_prompt_blocks()
        if blocks:
            parts.append(blocks)
    return "\n".join(parts)


def draft_to_doc(
    draft: CarouselDraft,
    *,
    title: str,
    channels: list[str] | None = None,
    existing_theme: dict | None = None,
) -> dict:
    fmt = "4:5" if not channels or "instagram" in channels else "1:1"
    theme = CarouselTheme(**existing_theme) if existing_theme else CarouselTheme()
    slides: list[CarouselSlide] = []
    for item in draft.slides:
        blocks = []
        if item.badge:
            blocks.append(BadgeBlock(id=_uid(), text=item.badge))
        blocks.append(HeadingBlock(id=_uid(), text=item.heading))
        if item.body:
            blocks.append(TextBlock(id=_uid(), text=item.body))
        if item.list_items:
            blocks.append(ListBlock(id=_uid(), items=item.list_items, marker="number"))
        slides.append(CarouselSlide(id=_uid(), justify="center", blocks=blocks))
    return CarouselDoc(
        title=title[:120],
        format=fmt,
        theme=theme,
        slides=slides,
    ).model_dump()


def draft_carousel(carousel: Carousel, *, model=None, model_settings=None) -> Carousel:
    """Draft slide strategy, copy, caption, and hashtags using campaign intelligence."""
    if model is None:
        active_model, active_settings = llm(
            "carousel.draft", session=str(carousel.pk)
        )
    else:
        active_model, active_settings = model, model_settings
    draft = structured(
        _build_brief(carousel),
        output_type=CarouselDraft,
        model=active_model,
        instructions=CAROUSEL_INSTRUCTIONS,
        model_settings=active_settings,
    )
    existing_theme = (carousel.doc or {}).get("theme")
    carousel.doc = draft_to_doc(
        draft,
        title=carousel.title,
        channels=carousel.channels,
        existing_theme=existing_theme,
    )
    carousel.caption = draft.caption
    carousel.hashtags = draft.hashtags
    carousel.save(update_fields=["doc", "caption", "hashtags", "updated_at"])
    return carousel
