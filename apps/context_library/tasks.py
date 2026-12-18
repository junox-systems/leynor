"""Background tasks for ContextLibrary ingestion via django-q2."""

from __future__ import annotations

from datetime import timedelta

from django.db import OperationalError, transaction
from django.db.models import F
from django.utils import timezone

from apps.core.tasks import retry

from .ingest import ingest_source, rebuild_library_topics
from .models import ContextLibrary, ContextSource, RetrievalLog, SourceStatus

MAX_INGEST_ATTEMPTS = 3


def _maybe_rebuild_topics(library_id) -> None:
    """Lock library row and rebuild topics only if no source is still pending/processing."""
    with transaction.atomic():
        lib = ContextLibrary.objects.select_for_update().get(pk=library_id)
        if not lib.sources.filter(
            status__in=[SourceStatus.PENDING, SourceStatus.PROCESSING]
        ).exists():
            rebuild_library_topics(lib)


@retry(OperationalError, TimeoutError, retries=3)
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
        count = ingest_source(source, rebuild_topics=False)
    except Exception as exc:
        source.status = SourceStatus.FAILED
        source.error_message = str(exc)[:500]
        save_fields = ["status", "error_message", "updated_at"]
        count = 0
    else:
        source.status = SourceStatus.READY
        source.error_message = ""
        source.last_indexed_at = timezone.now()
        save_fields = ["status", "error_message", "last_indexed_at", "updated_at"]

    with transaction.atomic():
        lib = ContextLibrary.objects.select_for_update().get(pk=source.library_id)
        source.save(update_fields=save_fields)
        if not lib.sources.filter(
            status__in=[SourceStatus.PENDING, SourceStatus.PROCESSING]
        ).exists():
            rebuild_library_topics(lib)
    return count


def reap_stuck_sources(minutes: int = 15) -> int:
    """Mark PROCESSING sources older than `minutes` as FAILED and rebuild topics if unblocked."""
    now = timezone.now()
    cutoff = now - timedelta(minutes=minutes)
    with transaction.atomic():
        stale = list(
            ContextSource.objects.select_for_update().filter(
                status=SourceStatus.PROCESSING,
                processing_started_at__lt=cutoff,
            )
        )
        if not stale:
            return 0
        lib_ids = {s.library_id for s in stale}
        ContextSource.objects.filter(pk__in=[s.pk for s in stale]).update(
            status=SourceStatus.FAILED,
            error_message="timed out",
            updated_at=now,
        )
    for lib_id in lib_ids:
        _maybe_rebuild_topics(lib_id)
    return len(stale)


def prune_retrieval_logs(days: int = 180) -> int:
    """Delete RetrievalLog rows older than `days` (default 180)."""
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = RetrievalLog.objects.filter(created_at__lt=cutoff).delete()
    return deleted
