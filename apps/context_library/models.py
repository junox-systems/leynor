"""ContextLibrary: standalone Synthesizer (How) and Content (What) store on ParadeDB."""

from pathlib import Path
import re
import uuid

from auditlog.registry import auditlog
from django.core.exceptions import ValidationError
from django.db import models
from django.db.backends.ddl_references import Statement
from paradedb import ParadeDBIndex, ParadeDBManager, Tokenizer

from apps.core.models import BaseModel

MAX_TAGS = 10
_TAG_CLEAN_RE = re.compile(r"[^a-z0-9-]+")


def normalize_tags(raw) -> list[str]:
    """Normalize comma-separated string or iterable into up to 10 lowercase slug tags."""
    if not raw:
        return []
    parts = raw.split(",") if isinstance(raw, str) else raw
    seen: list[str] = []
    for item in parts:
        slug = _TAG_CLEAN_RE.sub("-", str(item).strip().lower()).strip("-")[:40]
        if slug and slug not in seen:
            seen.append(slug)
            if len(seen) >= MAX_TAGS:
                break
    return seen


def chunk_tags_str(lib_tags, source_tags) -> str:
    """Space-joined union of library + source tags for ParadeDB indexing."""
    merged = sorted(set(lib_tags or ()) | set(source_tags or ()))
    return " ".join(merged)[:500]


def _context_upload_path(instance, filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return f"context/{instance.library.organization_id}/{uuid.uuid4().hex}{ext}"


class PostgresParadeDBIndex(ParadeDBIndex):
    """ParadeDBIndex on PostgreSQL; no-op DDL when running SQLite test DB."""

    def create_sql(self, model, schema_editor, using="", **kwargs):
        if schema_editor.connection.vendor != "postgresql":
            return Statement("SELECT 1")
        return super().create_sql(model, schema_editor, using=using, **kwargs)

    def remove_sql(self, model, schema_editor, **kwargs):
        if schema_editor.connection.vendor != "postgresql":
            return Statement("SELECT 1")
        return super().remove_sql(model, schema_editor, **kwargs)


class ContextLibraryQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(organization=org)


class ContextLibrary(BaseModel):
    """Operator-defined collection of tagged sources indexed in ParadeDB."""

    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.CASCADE, related_name="context_libraries"
    )
    name = models.CharField(max_length=120)
    tags = models.JSONField(default=list, blank=True)
    brand = models.ForeignKey(
        "brands.Brand",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="context_libraries",
    )
    campaign = models.ForeignKey(
        "campaigns.Campaign",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="context_libraries",
    )
    description = models.TextField(blank=True)

    objects = ContextLibraryQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        ordering = ["name"]
        verbose_name_plural = "context libraries"

    def __str__(self):
        return self.name

    def clean(self):
        if self.brand_id and self.brand.organization_id != self.organization_id:
            raise ValidationError("Brand must belong to the same organization.")
        if (
            self.campaign_id
            and self.campaign.project.organization_id != self.organization_id
        ):
            raise ValidationError("Campaign must belong to the same organization.")


class SourceStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PROCESSING = "processing", "Processing"
    READY = "ready", "Ready"
    FAILED = "failed", "Failed"


class ContextSource(BaseModel):
    """One document, book, or note inside a ContextLibrary."""

    library = models.ForeignKey(
        ContextLibrary, on_delete=models.CASCADE, related_name="sources"
    )
    title = models.CharField(max_length=160)
    tags = models.JSONField(default=list, blank=True)
    body = models.TextField(blank=True)
    file = models.FileField(upload_to=_context_upload_path, max_length=255, blank=True)
    status = models.CharField(
        max_length=20, choices=SourceStatus.choices, default=SourceStatus.PENDING
    )
    error_message = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    last_indexed_at = models.DateTimeField(null=True, blank=True)
    chunk_count = models.PositiveIntegerField(default=0)

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def organization(self):
        return self.library.organization


class ContextChunk(BaseModel):
    """Searchable chunk parsed via xberg and indexed in ParadeDB (partitioned by org)."""

    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.CASCADE, related_name="context_chunks"
    )
    library = models.ForeignKey(
        ContextLibrary, on_delete=models.CASCADE, related_name="chunks"
    )
    source = models.ForeignKey(
        ContextSource, on_delete=models.CASCADE, related_name="chunks"
    )
    tags = models.CharField(max_length=500, blank=True)
    brand_id = models.UUIDField(null=True, blank=True)
    campaign_id = models.UUIDField(null=True, blank=True)
    chunk_index = models.PositiveIntegerField()
    heading = models.CharField(max_length=200, blank=True)
    content = models.TextField()
    char_count = models.PositiveIntegerField()
    signal_score = models.FloatField(default=1.0)

    objects = ParadeDBManager()

    class Meta(BaseModel.Meta):
        ordering = ["source", "chunk_index"]
        indexes = [
            PostgresParadeDBIndex(
                name="context_chunk_paradedb_idx",
                partition_by=["organization_id"],
                fields={
                    "id": {},
                    "content": {
                        "tokenizer": Tokenizer.unicode_words(
                            {"stemmer": "english", "stopwords_language": "english"}
                        )
                    },
                    "heading": {
                        "tokenizer": Tokenizer.unicode_words(
                            {"stemmer": "english", "stopwords_language": "english"}
                        )
                    },
                    "tags": {"tokenizer": Tokenizer.unicode_words()},
                    "organization_id": {},
                    "library_id": {},
                    "brand_id": {},
                    "campaign_id": {},
                    "source_id": {},
                    "signal_score": {},
                },
            )
        ]

    def __str__(self):
        return f"{self.source.title} #{self.chunk_index}"


class RetrievalLog(BaseModel):
    """Compact retrieval audit log (UUIDs + scores only; 180-day default retention)."""

    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.CASCADE, related_name="retrieval_logs"
    )
    query = models.CharField(max_length=500)
    caller = models.CharField(max_length=80, blank=True)
    brand_id = models.UUIDField(null=True, blank=True)
    campaign_id = models.UUIDField(null=True, blank=True)
    returned_chunk_ids = models.JSONField(default=list)
    scores = models.JSONField(default=list)
    total_chars = models.PositiveIntegerField(default=0)

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.query[:40]} ({len(self.returned_chunk_ids)} chunks)"


auditlog.register(ContextLibrary)
auditlog.register(ContextSource)
