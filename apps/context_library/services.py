"""ParadeDB BM25 + ContextTopic retrieval returning a bounded ContextPack."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import logging
import re

from django.db.models import Q
from paradedb import Boost, MatchAll, MatchAny, ParadeDB, Phrase, Score

from .models import ContextChunk, ContextRole, ContextTopic, RetrievalLog

logger = logging.getLogger(__name__)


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


def _shingles(text: str, n: int = 3) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    if len(words) < n:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _scope_queryset(
    organization,
    *,
    brand=None,
    campaign=None,
    role=None,
    exclude_ids=(),
):
    qs = ContextChunk.objects.filter(organization_id=organization.pk)
    if role:
        qs = qs.filter(role__in=[role, ContextRole.BOTH])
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


def _rm3_expand_terms(
    hits: list[ContextChunk], base_terms: list[str], *, extra: int = 4
) -> list[str]:
    """Extract top BM25-weighted corpus terms from initial hits for zero-LLM RM3 PRF."""
    base_set = set(base_terms)
    weights: Counter[str] = Counter()
    for chunk in hits[:5]:
        bm25 = float(getattr(chunk, "bm25", 0.0) or 0.0)
        weight = bm25 if bm25 > 0.0 else 1.0
        for tok in _query_terms(f"{chunk.heading} {chunk.content}"):
            if tok not in base_set and len(tok) >= 4:
                weights[tok] += weight
    return [term for term, _ in weights.most_common(extra)]


def _paradedb_candidates(base_qs, terms: list[str], *, limit: int) -> list[ContextChunk]:
    if not terms:
        return list(base_qs.order_by("-signal_score", "-created_at")[:limit])
    joined = " ".join(terms)
    heading_boosted = Q(heading=ParadeDB(Boost(MatchAny(joined), 2.0)))
    phrase_clause = (
        Q(content=ParadeDB(Boost(Phrase(" ".join(terms[:4])), 1.5)))
        if len(terms) >= 2
        else Q()
    )

    hits = list(
        base_qs.filter(Q(content=ParadeDB(MatchAll(joined))) | heading_boosted | phrase_clause)
        .annotate(bm25=Score())
        .order_by("-bm25", "-signal_score")[:limit]
    )
    if hits:
        return hits

    initial = list(
        base_qs.filter(Q(content=ParadeDB(MatchAny(joined))) | heading_boosted)
        .annotate(bm25=Score())
        .order_by("-bm25", "-signal_score")[: max(5, limit)]
    )
    if not initial:
        return []
    if float(getattr(initial[0], "bm25", 0.0) or 0.0) <= 0.0:
        return initial[:limit]
    extra_terms = _rm3_expand_terms(initial, terms)
    if not extra_terms:
        return initial[:limit]
    return list(
        base_qs.filter(
            Q(content=ParadeDB(Boost(MatchAny(joined), 1.0)))
            | Q(content=ParadeDB(Boost(MatchAny(" ".join(extra_terms)), 0.4)))
            | heading_boosted
        )
        .annotate(bm25=Score())
        .order_by("-bm25", "-signal_score")[:limit]
    )


def _term_matches_keyword(term: str, keyword: str) -> bool:
    if term == keyword:
        return True
    # 4-char prefix handles common English inflections (e.g. retain/retention/retaining).
    return len(term) >= 4 and len(keyword) >= 4 and term[:4] == keyword[:4]


def _topic_boost_ids(organization, terms: list[str], *, brand=None, campaign=None) -> set:
    if not terms:
        return set()
    topics = ContextTopic.objects.filter(library__organization=organization)
    if brand is not None:
        topics = topics.filter(Q(library__brand=brand) | Q(library__brand__isnull=True))
    else:
        topics = topics.filter(library__brand__isnull=True)
    if campaign is not None:
        topics = topics.filter(Q(library__campaign=campaign) | Q(library__campaign__isnull=True))
    else:
        topics = topics.filter(library__campaign__isnull=True)

    matched_topic_ids = [
        t.pk
        for t in topics.only("id", "keywords")
        if any(
            _term_matches_keyword(term, kw)
            for kw in (t.keywords or [])
            for term in terms
        )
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
    mmr_lambda: float = 0.7,
) -> tuple[list[ContextChunk], int]:
    """Apply topic boost, 3-gram Jaccard MMR diversity, per-source cap, and char budget."""
    if not candidates:
        return [], 0
    boosted = boosted_ids or set()
    raw_scores = [
        (1.0 if c.pk in boosted else 0.0)
        + float(getattr(c, "bm25", 0.0) or 0.0)
        + float(c.signal_score) * 0.1
        for c in candidates
    ]
    max_raw = max(raw_scores) or 1.0
    norm_scores = {c.pk: s / max_raw for c, s in zip(candidates, raw_scores, strict=True)}
    shingle_map = {c.pk: _shingles(c.content) for c in candidates}

    remaining = list(candidates)
    chosen: list[ContextChunk] = []
    source_counts: Counter = Counter()
    used_chars = 0

    while remaining and len(chosen) < limit:
        best_idx = -1
        best_mmr = float("-inf")
        for idx, chunk in enumerate(remaining):
            if source_counts[chunk.source_id] >= max_per_source:
                continue
            if used_chars + chunk.char_count > max_chars and chosen:
                continue
            max_sim = max(
                (_jaccard(shingle_map[chunk.pk], shingle_map[sel.pk]) for sel in chosen),
                default=0.0,
            )
            mmr = mmr_lambda * norm_scores[chunk.pk] - (1.0 - mmr_lambda) * max_sim
            if mmr > best_mmr:
                best_mmr = mmr
                best_idx = idx
        if best_idx < 0:
            break
        pick = remaining.pop(best_idx)
        chosen.append(pick)
        source_counts[pick.source_id] += 1
        used_chars += pick.char_count

    return chosen, used_chars


def _expand_neighbors(
    chosen: list[ContextChunk], *, max_chars: int, used_chars: int
) -> tuple[list[ContextChunk], int]:
    """Attach +-1 adjacent chunks from the same source when char budget permits."""
    if not chosen or used_chars >= max_chars:
        return chosen, used_chars
    seen = {c.pk for c in chosen}
    filters = Q()
    for chunk in chosen:
        idxs = [i for i in (chunk.chunk_index - 1, chunk.chunk_index + 1) if i >= 0]
        if idxs:
            filters |= Q(source_id=chunk.source_id, chunk_index__in=idxs)
    if not filters:
        return chosen, used_chars

    neighbors = list(ContextChunk.objects.filter(filters).exclude(pk__in=seen))
    merged = list(chosen)
    for nb in neighbors:
        if used_chars + nb.char_count > max_chars:
            continue
        merged.append(nb)
        used_chars += nb.char_count
    merged.sort(key=lambda c: (str(c.source_id), c.chunk_index))
    return merged, used_chars


def retrieve(
    query: str,
    *,
    organization,
    brand=None,
    campaign=None,
    exclude_ids=(),
    max_per_source: int = 3,
    limit: int = 18,
    max_chars: int = 16000,
    expand_neighbors: bool = True,
    caller: str = "",
) -> ContextPack:
    """Query ParadeDB BM25 + ContextTopics and pack Synthesizer (How) + Content (What)."""
    if organization is None:
        return ContextPack()
    terms = _query_terms(query)
    boosted = _topic_boost_ids(organization, terms, brand=brand, campaign=campaign)
    per_role_limit = max(1, limit // 2)
    per_role_chars = max(500, max_chars // 2)

    synth_qs = _scope_queryset(
        organization,
        brand=brand,
        campaign=campaign,
        role=ContextRole.SYNTHESIZER,
        exclude_ids=exclude_ids,
    )
    synth_hits = _paradedb_candidates(synth_qs, terms, limit=per_role_limit * 3)
    synth_chosen, synth_chars = select_for_pack(
        synth_hits,
        max_per_source=max_per_source,
        max_chars=per_role_chars,
        limit=per_role_limit,
        boosted_ids=boosted,
    )
    if expand_neighbors:
        synth_chosen, synth_chars = _expand_neighbors(
            synth_chosen, max_chars=per_role_chars, used_chars=synth_chars
        )

    content_exclude = [*exclude_ids, *(c.pk for c in synth_chosen)]
    content_qs = _scope_queryset(
        organization,
        brand=brand,
        campaign=campaign,
        role=ContextRole.CONTENT,
        exclude_ids=content_exclude,
    )
    content_hits = _paradedb_candidates(content_qs, terms, limit=per_role_limit * 3)
    content_chosen, content_chars = select_for_pack(
        content_hits,
        max_per_source=max_per_source,
        max_chars=per_role_chars,
        limit=per_role_limit,
        boosted_ids=boosted,
    )
    if expand_neighbors:
        content_chosen, content_chars = _expand_neighbors(
            content_chosen, max_chars=per_role_chars, used_chars=content_chars
        )
        synth_ids = {c.pk for c in synth_chosen}
        content_chosen = [c for c in content_chosen if c.pk not in synth_ids]
        content_chars = sum(c.char_count for c in content_chosen)

    total_chars = synth_chars + content_chars
    all_chosen = synth_chosen + content_chosen
    try:
        RetrievalLog.objects.create(
            organization=organization,
            query=query[:500],
            caller=caller[:80],
            brand_id=getattr(brand, "pk", None),
            campaign_id=getattr(campaign, "pk", None),
            returned_chunk_ids=[str(c.pk) for c in all_chosen],
            scores=[round(float(getattr(c, "bm25", 0.0) or 0.0), 4) for c in all_chosen],
            total_chars=total_chars,
        )
    except Exception:
        logger.warning("Failed to record RetrievalLog", exc_info=True)

    return ContextPack(
        synthesizer=synth_chosen,
        content=content_chosen,
        total_chars=total_chars,
    )
