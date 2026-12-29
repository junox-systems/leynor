"""Zero-LLM document parsing and chunking via `xberg`."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import mimetypes
from pathlib import Path
import re
import tempfile

from django.db import transaction
import xberg

from .models import ContextChunk, ContextSource, SourceStatus, chunk_tags_str

_DATA_URI_RE = re.compile(
    r"!\[[^\]]*\]\(data:[^)]+\)|data:image/[^\s)\"'>]+",
    re.IGNORECASE,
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


def extract_with_xberg(source: ContextSource) -> list[tuple[str, str, float]]:
    """Parse & chunk a ContextSource via xberg into (heading, content, signal_score)."""
    config = xberg.ExtractionConfig(
        output_format="markdown",
        chunking=xberg.ChunkingConfig(max_characters=800, overlap=100),
    )
    tmp_path: Path | None = None
    try:
        if source.file:
            name = Path(source.file.name).name
            suffix = Path(name).suffix
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp_path = Path(tmp.name)
                with source.file.open("rb") as fh:
                    while chunk := fh.read(1024 * 1024):
                        tmp.write(chunk)
            inp = xberg.ExtractInput(
                kind="uri", uri=str(tmp_path), mime_type=mime, filename=name
            )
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
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    if not output.results:
        return []
    doc = output.results[0]
    raw_chunks = [c.content for c in (doc.chunks or []) if c.content and c.content.strip()]
    if not raw_chunks and doc.content and doc.content.strip():
        raw_chunks = [doc.content.strip()]

    results: list[tuple[str, str, float]] = []
    current_heading = ""
    for raw in raw_chunks:
        cleaned = _DATA_URI_RE.sub("", raw).strip()
        if not cleaned:
            continue
        heading = _extract_heading(cleaned)
        if heading:
            current_heading = heading
        results.append((current_heading, cleaned, _signal_score(cleaned)))
    return results


def ingest_source(source: ContextSource, *, expected_started_at=None) -> int:
    """Parse, chunk via xberg, and store ContextChunks."""
    extracted = extract_with_xberg(source)
    with transaction.atomic():
        locked = (
            ContextSource.objects.select_for_update()
            .select_related("library")
            .filter(pk=source.pk)
            .first()
        )
        if locked is None:
            return 0
        if expected_started_at is not None and (
            locked.status != SourceStatus.PROCESSING
            or locked.processing_started_at != expected_started_at
        ):
            return 0
        lib = locked.library
        merged_tags = chunk_tags_str(lib.tags, locked.tags)
        locked.chunks.all().delete()
        rows = [
            ContextChunk(
                organization=lib.organization,
                library=lib,
                source=locked,
                tags=merged_tags,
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
        if locked.title == "Untitled source" and rows and rows[0].heading:
            locked.title = rows[0].heading[:160]
            update_fields.append("title")
        locked.chunk_count = len(rows)
        locked.save(update_fields=update_fields)
    return len(rows)
