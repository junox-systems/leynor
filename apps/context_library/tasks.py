"""Background tasks for ContextLibrary ingestion via django-q2."""

from __future__ import annotations

from datetime import timedelta
import logging

from django.db.models import F
from django.utils import timezone

from .ingest import ingest_source
from .models import ContextSource, RetrievalLog, SourceStatus

logger = logging.getLogger(__name__)
MAX_INGEST_ATTEMPTS = 3
SAFE_INGEST_ERROR = "Ingestion failed. Check logs or retry."


def ingest_source_task(source_id: str) -> int:
    """Atomically claim ContextSource and run ingestion (pending|failed -> processing -> ready|failed)."""
    now = timezone.now()
    claimed = ContextSource.objects.filter(
        pk=source_id,
        status__in=[SourceStatus.PENDING, SourceStatus.FAILED],
        attempts__lt=MAX_INGEST_ATTEMPTS,
    ).update(
        status=SourceStatus.PROCESSING,
        processing_started_at=now,
        error_message="",
        attempts=F("attempts") + 1,
        updated_at=now,
    )
    if not claimed:
        return 0

    source = ContextSource.objects.select_related("library").filter(pk=source_id).first()
    if source is None:
        return 0

    try:
        count = ingest_source(source, expected_started_at=now)
    except Exception:
        logger.exception("ContextSource %s ingestion failed", source_id)
        ContextSource.objects.filter(
            pk=source_id,
            status=SourceStatus.PROCESSING,
            processing_started_at=now,
        ).update(
            status=SourceStatus.FAILED,
            error_message=SAFE_INGEST_ERROR,
            updated_at=timezone.now(),
        )
        return 0

    done_at = timezone.now()
    ContextSource.objects.filter(
        pk=source_id,
        status=SourceStatus.PROCESSING,
        processing_started_at=now,
    ).update(
        status=SourceStatus.READY,
        error_message="",
        last_indexed_at=done_at,
        updated_at=done_at,
    )
    return count


def reap_stuck_sources(minutes: int = 35) -> int:
    """Mark PROCESSING sources older than `minutes` (> Q_CLUSTER_TIMEOUT) as FAILED."""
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
