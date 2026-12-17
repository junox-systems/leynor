"""Single source of truth for Carousel document and AI draft schemas (Pydantic)."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Align = Literal["left", "center", "right"]
Justify = Literal["top", "center", "bottom", "between"]
Format = Literal["4:5", "1:1", "9:16"]


class CarouselTheme(BaseModel):
    fontHeading: str = "Space Grotesk"
    fontBody: str = "Manrope"
    bg: HexColor = "#F4F2EC"
    surface: HexColor = "#FFFFFF"
    text: HexColor = "#141413"
    muted: HexColor = "#5C5B57"
    accent: HexColor = "#E04624"
    onAccent: HexColor = "#FFFFFF"
    pad: float = Field(default=72, ge=0, le=400)
    gap: float = Field(default=28, ge=0, le=200)
    radius: float = Field(default=16, ge=0, le=200)
    headingSize: float = Field(default=64, ge=12, le=240)
    bodySize: float = Field(default=32, ge=10, le=120)
    headingWeight: int = Field(default=700, ge=100, le=900)


class HeadingBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["heading"] = "heading"
    text: str = Field(max_length=400)
    weight: int | None = Field(default=None, ge=100, le=900)
    align: Align | None = None
    size: float | None = Field(default=None, ge=8, le=300)
    color: HexColor | None = None


class TextBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["text"] = "text"
    text: str = Field(max_length=2000)
    lineHeight: float | None = Field(default=None, ge=0.8, le=3.0)
    align: Align | None = None
    size: float | None = Field(default=None, ge=8, le=300)
    color: HexColor | None = None


class ListBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["list"] = "list"
    items: list[str] = Field(max_length=20)
    marker: Literal["dot", "number", "none"] | None = "number"
    align: Align | None = None
    size: float | None = Field(default=None, ge=8, le=300)
    color: HexColor | None = None


class BadgeBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["badge"] = "badge"
    text: str = Field(max_length=80)
    bg: HexColor | None = None
    color: HexColor | None = None


class ImageBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["image"] = "image"
    src: str = Field(max_length=20_000_000)
    fit: Literal["cover", "contain"] | None = "cover"
    radius: float | None = Field(default=None, ge=0, le=200)
    height: float | None = Field(default=None, ge=20, le=1920)


class ShapeBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["shape"] = "shape"
    bg: HexColor | None = None
    height: float | None = Field(default=None, ge=2, le=1920)
    radius: float | None = Field(default=None, ge=0, le=999)


class SpacerBlock(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: Literal["spacer"] = "spacer"
    height: float | None = Field(default=32, ge=0, le=600)


CarouselBlock = Annotated[
    HeadingBlock
    | TextBlock
    | ListBlock
    | BadgeBlock
    | ImageBlock
    | ShapeBlock
    | SpacerBlock,
    Field(discriminator="type"),
]


class CarouselSlide(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    blocks: list[CarouselBlock] = Field(max_length=40)
    justify: Justify | None = "center"


class CarouselDoc(BaseModel):
    version: Literal[1] = 1
    title: str = Field(max_length=120)
    format: Format = "4:5"
    theme: CarouselTheme = Field(default_factory=CarouselTheme)
    slides: list[CarouselSlide] = Field(min_length=1, max_length=30)


def _uid() -> str:
    return uuid4().hex[:12]


def default_carousel_doc(title: str, *, fmt: Format = "4:5") -> dict:
    """Starter 3-slide CarouselDoc validated as a plain dict."""
    doc = CarouselDoc(
        title=title[:120],
        format=fmt,
        slides=[
            CarouselSlide(
                id=_uid(),
                justify="center",
                blocks=[
                    BadgeBlock(id=_uid(), text="HOOK"),
                    HeadingBlock(id=_uid(), text=title or "Your bold promise here"),
                    TextBlock(id=_uid(), text="Open a loop that earns the first swipe."),
                ],
            ),
            CarouselSlide(
                id=_uid(),
                justify="center",
                blocks=[
                    BadgeBlock(id=_uid(), text="01"),
                    HeadingBlock(id=_uid(), text="Front-load the strongest point"),
                    TextBlock(id=_uid(), text="One clear idea readable in 2 seconds."),
                ],
            ),
            CarouselSlide(
                id=_uid(),
                justify="center",
                blocks=[
                    BadgeBlock(id=_uid(), text="SAVE THIS"),
                    HeadingBlock(id=_uid(), text="One-slide takeaway"),
                    TextBlock(id=_uid(), text="Save for later or share with your team."),
                ],
            ),
        ],
    )
    return doc.model_dump()


class CarouselDraftSlide(BaseModel):
    role: Literal["hook", "value", "payoff"]
    badge: str = Field(default="", max_length=40)
    heading: str = Field(max_length=140)
    body: str = Field(default="", max_length=400)
    list_items: list[str] = Field(default_factory=list, max_length=6)


class CarouselDraft(BaseModel):
    """Structured AI output aligned with ig-carousel-planner (2-10 slides)."""

    slides: list[CarouselDraftSlide] = Field(min_length=2, max_length=10)
    caption: str = Field(max_length=2200)
    hashtags: list[str] = Field(default_factory=list, max_length=5)
