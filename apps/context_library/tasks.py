"""Background tasks for ContextLibrary ingestion via django-q2."""

from __future__ import annotations

from datetime import timedelta

from django.db import OperationalError
from django.utils import timezone

from apps.core.tasks import retry

from .ingest import ingest_source, rebuild_library_topics
from .models import ContextSource, RetrievalLog, SourceStatus


@retry(OperationalError, TimeoutError, retries=3)
def ingest_source_task(source_id: str) -> int:
    """Atomically claim ContextSource and run ingestion (pending|failed -> processing -> ready|failed)."""
    now = timezone.now()
    claimed = ContextSource.objects.filter(
        pk=source_id,
        status__in=[SourceStatus.PENDING, SourceStatus.FAILED],
    ).update(
        status=SourceStatus.PROCESSING,
        processing_started_at=now,
        error_message="",
        updated_at=now,
    )
    if not claimed:
        return 0

    source = ContextSource.objects.select_related("library").filter(pk=source_id).first()
    if source is None:
        return 0

    try:
        count = ingest_source(source, rebuild_topics=False)
    except Exception as exc:
        source.status = SourceStatus.FAILED
        source.error_message = str(exc)[:500]
        source.save(update_fields=["status", "error_message", "updated_at"])
        count = 0
    else:
        source.status = SourceStatus.READY
        source.error_message = ""
        source.last_indexed_at = timezone.now()
        source.save(update_fields=["status", "error_message", "last_indexed_at", "updated_at"])

    if not source.library.sources.filter(
        status__in=[SourceStatus.PENDING, SourceStatus.PROCESSING]
    ).exists():
        rebuild_library_topics(source.library)
    return count


def reap_stuck_sources(minutes: int = 15) -> int:
    """Mark PROCESSING sources older than `minutes` as FAILED so they can be retried."""
    now = timezone.now()
    cutoff = now - timedelta(minutes=minutes)
    return ContextSource.objects.filter(
        status=SourceStatus.PROCESSING,
        processing_started_at__lt=cutoff,
    ).update(
        status=SourceStatus.FAILED,
        error_message="timed out",
        updated_at=now,
    )


def prune_retrieval_logs(days: int = 180) -> int:
    """Delete RetrievalLog rows older than `days` (default 180)."""
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = RetrievalLog.objects.filter(created_at__lt=cutoff).delete()
    return deleted
