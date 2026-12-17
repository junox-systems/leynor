"""Payload shaping for Carousel Studio Svelte island."""

from django.urls import reverse

from apps.brands.models import BrandFont

from .schemas import CarouselDoc, default_carousel_doc


def carousel_fonts(carousel) -> list[dict]:
    org = carousel.organization
    brand = getattr(carousel.campaign.project, "brand", None)
    qs = BrandFont.objects.filter(organization=org)
    if brand is not None:
        qs = qs.filter(brand__in=[brand, None]) | qs.filter(brand__isnull=True)
    else:
        qs = qs.filter(brand__isnull=True)
    return [
        {
            "id": str(f.pk),
            "name": f.name,
            "family": f.family,
            "style": f.style,
            "url": f.file.url,
        }
        for f in qs.distinct().order_by("name")
    ]


def carousel_studio_payload(carousel) -> dict:
    fmt = "4:5" if not carousel.channels or "instagram" in carousel.channels else "1:1"
    raw_doc = carousel.doc or default_carousel_doc(carousel.title, fmt=fmt)
    validated_doc = CarouselDoc.model_validate(raw_doc).model_dump()
    return {
        "id": str(carousel.pk),
        "title": carousel.title,
        "formula": carousel.formula,
        "status": carousel.status,
        "channels": carousel.channels,
        "caption": carousel.caption,
        "hashtags": carousel.hashtags,
        "doc": validated_doc,
        "fonts": carousel_fonts(carousel),
        "urls": {
            "save": reverse("api-carousel-doc", args=[carousel.pk]),
            "draft": reverse("carousel_draft", args=[carousel.pk]),
            "campaign": reverse("campaign_detail", args=[carousel.campaign_id]),
        },
    }
