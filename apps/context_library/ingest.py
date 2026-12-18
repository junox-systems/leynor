"""Zero-LLM document parsing and chunking via `xberg` + TF-IDF topic clustering."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import mimetypes
from pathlib import Path
import re

from django.db import transaction
import xberg

from .models import (
    ChunkTopic,
    ChunkType,
    ContextChunk,
    ContextLibrary,
    ContextSource,
    ContextTopic,
)

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "you", "are",
        "was", "were", "have", "has", "had", "not", "but", "what", "when", "where",
        "which", "who", "how", "why", "can", "will", "into", "about", "more", "than",
        "they", "their", "them", "there", "these", "those", "also", "only", "such",
        "our", "out", "use", "using", "used", "one", "two", "all", "any", "its",
    }
)
_NUMBERED_STEP_RE = re.compile(r"(?:^|\n)\s*\d+[.)]\s+\S")
_FRAMEWORK_RE = re.compile(r"\b(?:how\s+to|step\s+\d+)\b", re.IGNORECASE)
_QUOTE_RE = re.compile(r'["“][^"”\n]{20,}["”]')
_STAT_RE = re.compile(r"\d+(?:\.\d+)?%|\$\d[\d,]*(?:\.\d+)?|\b\d+(?:\.\d+)?x\b", re.IGNORECASE)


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


def classify_chunk_type(text: str) -> str:
    """Zero-LLM regex classification of chunk into framework, quote, stat, or general."""
    if _FRAMEWORK_RE.search(text) or len(_NUMBERED_STEP_RE.findall(text)) >= 2:
        return ChunkType.FRAMEWORK
    if _QUOTE_RE.search(text):
        return ChunkType.QUOTE
    if _STAT_RE.search(text) or len(re.findall(r"\b\d+(?:\.\d+)?\b", text)) >= 2:
        return ChunkType.STAT
    return ChunkType.GENERAL


def extract_with_xberg(source: ContextSource) -> list[tuple[str, str, float, str]]:
    """Parse & chunk a ContextSource via xberg into (heading, content, signal_score, chunk_type)."""
    config = xberg.ExtractionConfig(
        output_format="markdown",
        chunking=xberg.ChunkingConfig(max_characters=800, overlap=100),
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

    results: list[tuple[str, str, float, str]] = []
    current_heading = ""
    for raw in raw_chunks:
        cleaned = raw.strip()
        heading = _extract_heading(cleaned)
        if heading:
            current_heading = heading
        results.append(
            (
                current_heading,
                cleaned,
                _signal_score(cleaned),
                classify_chunk_type(cleaned),
            )
        )
    return results


def _candidate_phrases(text: str) -> list[list[str]]:
    """Split text into stopword/punctuation-delimited word runs for RAKE."""
    phrases: list[list[str]] = []
    for segment in re.split(r"[\n.!?,;:()\[\]{}\"'/—–-]+", text.lower()):
        run: list[str] = []
        for word in re.findall(r"[a-z0-9]+", segment):
            if len(word) < 3 or word.isdigit() or word in _STOPWORDS:
                if run:
                    phrases.append(run)
                    run = []
            else:
                run.append(word)
        if run:
            phrases.append(run)
    return [p[:3] for p in phrases if 1 <= len(p) <= 3]


def rebuild_library_topics(library: ContextLibrary, *, max_topics: int = 8) -> None:
    """Pure-Python RAKE keyphrase extraction inside a ContextLibrary (0 LLM tokens)."""
    chunks = list(library.chunks.all())
    library.topics.all().delete()
    if not chunks:
        return

    word_freq: Counter[str] = Counter()
    word_deg: Counter[str] = Counter()
    chunk_phrases: list[set[str]] = []

    for chunk in chunks:
        phrases = _candidate_phrases(f"{chunk.heading}. {chunk.content}")
        joined_set: set[str] = set()
        for words in phrases:
            deg = len(words)
            for w in words:
                word_freq[w] += 1
                word_deg[w] += deg
            joined_set.add(" ".join(words))
        chunk_phrases.append(joined_set)

    phrase_scores: Counter[str] = Counter()
    for joined_set in chunk_phrases:
        for phrase in joined_set:
            words = phrase.split()
            score = sum(word_deg[w] / max(1, word_freq[w]) for w in words)
            if len(words) >= 2:
                score *= 1.2
            phrase_scores[phrase] += score

    top_phrases = [p for p, _ in phrase_scores.most_common(max_topics)]
    if not top_phrases:
        return

    topics = ContextTopic.objects.bulk_create(
        [
            ContextTopic(library=library, label=phrase[:120], keywords=phrase.split())
            for phrase in top_phrases
        ]
    )
    topic_by_label = {t.label: t for t in topics}
    links: list[ChunkTopic] = []
    by_topic: dict[str, list[tuple[ContextChunk, float]]] = defaultdict(list)
    for chunk, joined_set in zip(chunks, chunk_phrases, strict=True):
        for phrase in top_phrases:
            if phrase in joined_set:
                by_topic[phrase[:120]].append((chunk, phrase_scores[phrase]))
    for label, pairs in by_topic.items():
        topic = topic_by_label[label]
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
                chunk_type=chunk_type,
                content=content,
                char_count=len(content),
                signal_score=score,
            )
            for idx, (heading, content, score, chunk_type) in enumerate(extracted)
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
