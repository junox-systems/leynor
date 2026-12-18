"""Zero-LLM document parsing and chunking via `xberg` + TF-IDF topic clustering."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import math
import mimetypes
from pathlib import Path
import re

from django.db import transaction
import xberg

from .models import ChunkTopic, ContextChunk, ContextLibrary, ContextSource, ContextTopic

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "you", "are",
        "was", "were", "have", "has", "had", "not", "but", "what", "when", "where",
        "which", "who", "how", "why", "can", "will", "into", "about", "more", "than",
        "they", "their", "them", "there", "these", "those", "also", "only", "such",
    }
)


def _run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _extract_heading(text: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("#").strip()[:200]
    return ""


def _signal_score(text: str) -> float:
    stripped = text.strip()
    if len(stripped) < 40:
        return 0.2
    alpha = sum(1 for c in stripped if c.isalpha())
    ratio = alpha / max(1, len(stripped))
    return round(min(2.0, 0.5 + ratio), 3)


def _tokens(text: str) -> list[str]:
    return [
        t
        for t in re.findall(r"[a-z0-9]{3,}", text.lower())
        if t not in _STOPWORDS and not t.isdigit()
    ]


def extract_with_xberg(source: ContextSource) -> list[tuple[str, str, float]]:
    """Parse & chunk a ContextSource via xberg into (heading, content, signal_score)."""
    config = xberg.ExtractionConfig(
        output_format="markdown",
        chunking=xberg.ChunkingConfig(max_characters=2800, overlap=150),
    )
    if source.file:
        name = Path(source.file.name).name
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with source.file.open("rb") as fh:
            data = fh.read()
        inp = xberg.ExtractInput(kind="bytes", bytes=data, mime_type=mime, filename=name)
    elif source.body.strip():
        inp = xberg.ExtractInput(
            kind="bytes",
            bytes=source.body.encode("utf-8"),
            mime_type="text/markdown",
            filename=f"{source.title or 'source'}.md",
        )
    else:
        return []

    output = _run_async(xberg.extract(inp, config=config))
    if not output.results:
        return []
    doc = output.results[0]
    raw_chunks = [c.content for c in (doc.chunks or []) if c.content and c.content.strip()]
    if not raw_chunks and doc.content and doc.content.strip():
        raw_chunks = [doc.content.strip()]
    return [(_extract_heading(c), c.strip(), _signal_score(c)) for c in raw_chunks]


def rebuild_library_topics(library: ContextLibrary, *, max_topics: int = 8) -> None:
    """Classical TF-IDF keyword clustering inside a ContextLibrary (0 LLM tokens)."""
    chunks = list(library.chunks.all())
    library.topics.all().delete()
    if not chunks:
        return

    doc_tokens = [_tokens(f"{c.heading} {c.content}") for c in chunks]
    df: Counter[str] = Counter()
    for toks in doc_tokens:
        df.update(set(toks))

    n_docs = len(chunks)
    term_scores: Counter[str] = Counter()
    chunk_tfidf: list[dict[str, float]] = []
    for toks in doc_tokens:
        tf = Counter(toks)
        total = max(1, len(toks))
        scores: dict[str, float] = {}
        for term, count in tf.items():
            idf = math.log((n_docs + 1) / (df[term] + 1)) + 1.0
            val = (count / total) * idf
            scores[term] = val
            term_scores[term] += val
        chunk_tfidf.append(scores)

    top_terms = [term for term, _ in term_scores.most_common(max_topics)]
    if not top_terms:
        return

    topics = ContextTopic.objects.bulk_create(
        [
            ContextTopic(library=library, label=term, keywords=[term])
            for term in top_terms
        ]
    )
    topic_by_term = {t.label: t for t in topics}
    links: list[ChunkTopic] = []
    by_topic: dict[str, list[tuple[ContextChunk, float]]] = defaultdict(list)
    for chunk, scores in zip(chunks, chunk_tfidf, strict=True):
        for term in top_terms:
            if term in scores:
                by_topic[term].append((chunk, scores[term]))
    for term, pairs in by_topic.items():
        topic = topic_by_term[term]
        for chunk, score in pairs:
            links.append(ChunkTopic(chunk=chunk, topic=topic, score=round(score, 4)))
    if links:
        ChunkTopic.objects.bulk_create(links)


def ingest_source(source: ContextSource) -> int:
    """Parse, chunk via xberg, store ContextChunks, and refresh library topics."""
    extracted = extract_with_xberg(source)
    lib = source.library
    with transaction.atomic():
        source.chunks.all().delete()
        rows = [
            ContextChunk(
                organization=lib.organization,
                library=lib,
                source=source,
                role=lib.role,
                brand_id=lib.brand_id,
                campaign_id=lib.campaign_id,
                chunk_index=idx,
                heading=heading,
                content=content,
                char_count=len(content),
                signal_score=score,
            )
            for idx, (heading, content, score) in enumerate(extracted)
        ]
        if rows:
            ContextChunk.objects.bulk_create(rows)
        update_fields = ["chunk_count", "updated_at"]
        if source.title == "Untitled source" and rows and rows[0].heading:
            source.title = rows[0].heading[:160]
            update_fields.append("title")
        source.chunk_count = len(rows)
        source.save(update_fields=update_fields)
        rebuild_library_topics(lib)
    return len(rows)
