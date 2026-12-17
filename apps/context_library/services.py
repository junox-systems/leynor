"""ParadeDB BM25 + ContextTopic retrieval returning a bounded ContextPack."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re

from django.db.models import Q
from paradedb import MatchAll, MatchAny, ParadeDB, Score

from .models import ContextChunk, ContextRole, ContextTopic


@dataclass
class ContextPack:
    """Bounded, diversity-capped prompt bundle of Synthesizer (How) + Content (What)."""

    synthesizer: list[ContextChunk] = field(default_factory=list)
    content: list[ContextChunk] = field(default_factory=list)
    total_chars: int = 0

    def as_prompt_blocks(self) -> str:
        sections = []
        if self.synthesizer:
            lines = ["HOW (Synthesizer — voice, strategy, craft):"]
            for c in self.synthesizer:
                prefix = f"[{c.heading}] " if c.heading else ""
                lines.append(f"- {prefix}{c.content}")
            sections.append("\n".join(lines))
        if self.content:
            lines = ["WHAT (Content — facts, product specs, source material):"]
            for c in self.content:
                prefix = f"[{c.heading}] " if c.heading else ""
                lines.append(f"- {prefix}{c.content}")
            sections.append("\n".join(lines))
        return "\n\n".join(sections)


def _query_terms(query: str) -> list[str]:
    seen: list[str] = []
    for tok in re.findall(r"[A-Za-z0-9]{2,}", query.lower()):
        if tok not in seen:
            seen.append(tok)
    return seen[:12]


def _scope_queryset(organization, *, brand=None, campaign=None, role=None, exclude_ids=()):
    qs = ContextChunk.objects.filter(organization_id=organization.pk)
    if role:
        qs = qs.filter(role=role)
    if brand is not None:
        qs = qs.filter(Q(brand_id=brand.pk) | Q(brand_id__isnull=True))
    else:
        qs = qs.filter(brand_id__isnull=True)
    if campaign is not None:
        qs = qs.filter(Q(campaign_id=campaign.pk) | Q(campaign_id__isnull=True))
    else:
        qs = qs.filter(campaign_id__isnull=True)
    if exclude_ids:
        qs = qs.exclude(pk__in=list(exclude_ids))
    return qs


def _paradedb_candidates(base_qs, terms: list[str], *, limit: int) -> list[ContextChunk]:
    if not terms:
        return list(base_qs.order_by("-signal_score", "-created_at")[:limit])
    joined = " ".join(terms)
    hits = list(
        base_qs.filter(content=ParadeDB(MatchAll(joined)))
        .annotate(bm25=Score())
        .order_by("-bm25", "-signal_score")[:limit]
    )
    if hits:
        return hits
    return list(
        base_qs.filter(content=ParadeDB(MatchAny(joined)))
        .annotate(bm25=Score())
        .order_by("-bm25", "-signal_score")[:limit]
    )


def _topic_boost_ids(organization, terms: list[str]) -> set:
    if not terms:
        return set()
    topics = ContextTopic.objects.filter(library__organization=organization)
    matched_topic_ids = [
        t.pk for t in topics if any(term in (t.keywords or []) for term in terms)
    ]
    if not matched_topic_ids:
        return set()
    return set(
        ContextChunk.objects.filter(
            organization_id=organization.pk,
            topic_links__topic_id__in=matched_topic_ids,
        ).values_list("pk", flat=True)
    )


def select_for_pack(
    candidates: list[ContextChunk],
    *,
    max_per_source: int,
    max_chars: int,
    limit: int,
    boosted_ids: set | None = None,
) -> tuple[list[ContextChunk], int]:
    """Apply topic boost ordering, per-source diversity cap, and char budget."""
    boosted = boosted_ids or set()
    ordered = sorted(
        candidates,
        key=lambda c: (
            1 if c.pk in boosted else 0,
            getattr(c, "bm25", 0.0) or 0.0,
            c.signal_score,
        ),
        reverse=True,
    )
    chosen: list[ContextChunk] = []
    source_counts: Counter = Counter()
    used_chars = 0
    for chunk in ordered:
        if len(chosen) >= limit:
            break
        if source_counts[chunk.source_id] >= max_per_source:
            continue
        if used_chars + chunk.char_count > max_chars and chosen:
            continue
        chosen.append(chunk)
        source_counts[chunk.source_id] += 1
        used_chars += chunk.char_count
    return chosen, used_chars


def retrieve(
    query: str,
    *,
    organization,
    brand=None,
    campaign=None,
    exclude_ids=(),
    max_per_source: int = 2,
    limit: int = 12,
    max_chars: int = 16000,
) -> ContextPack:
    """Query ParadeDB BM25 + ContextTopics and pack Synthesizer (How) + Content (What)."""
    if organization is None:
        return ContextPack()
    terms = _query_terms(query)
    boosted = _topic_boost_ids(organization, terms)
    per_role_limit = max(1, limit // 2)
    per_role_chars = max(500, max_chars // 2)

    synth_qs = _scope_queryset(
        organization,
        brand=brand,
        campaign=campaign,
        role=ContextRole.SYNTHESIZER,
        exclude_ids=exclude_ids,
    )
    content_qs = _scope_queryset(
        organization,
        brand=brand,
        campaign=campaign,
        role=ContextRole.CONTENT,
        exclude_ids=exclude_ids,
    )

    synth_hits = _paradedb_candidates(synth_qs, terms, limit=per_role_limit * 3)
    content_hits = _paradedb_candidates(content_qs, terms, limit=per_role_limit * 3)

    synth_chosen, synth_chars = select_for_pack(
        synth_hits,
        max_per_source=max_per_source,
        max_chars=per_role_chars,
        limit=per_role_limit,
        boosted_ids=boosted,
    )
    content_chosen, content_chars = select_for_pack(
        content_hits,
        max_per_source=max_per_source,
        max_chars=per_role_chars,
        limit=per_role_limit,
        boosted_ids=boosted,
    )
    return ContextPack(
        synthesizer=synth_chosen,
        content=content_chosen,
        total_chars=synth_chars + content_chars,
    )
