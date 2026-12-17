"""Deliverable registry: maps deliverable kinds to concrete model paths."""

from django.urls import reverse
from django.utils.module_loading import import_string

DELIVERABLES = {
    "carousel": "apps.creation.models.Carousel",
}

DELIVERABLE_URLS = {
    "carousel": "carousel_studio",
}


def deliverable_models() -> dict[str, type]:
    return {kind: import_string(path) for kind, path in DELIVERABLES.items()}


def deliverables(campaign) -> list[dict]:
    rows = []
    for kind, model in deliverable_models().items():
        url_name = DELIVERABLE_URLS.get(kind)
        for item in model.objects.filter(campaign=campaign):
            rows.append(
                {
                    "kind": kind,
                    "deliverable": item,
                    "url": reverse(url_name, args=[item.pk]) if url_name else "",
                }
            )
    return rows
