"""ContextLibrary: standalone Synthesizer (How) and Content (What) store on ParadeDB."""

from auditlog.registry import auditlog
from django.core.exceptions import ValidationError
from django.db import models
from django.db.backends.ddl_references import Statement
from paradedb import ParadeDBIndex, ParadeDBManager, Tokenizer

from apps.core.models import BaseModel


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


class ContextRole(models.TextChoices):
    SYNTHESIZER = "synthesizer", "Synthesizer (How)"
    CONTENT = "content", "Content (What)"


class ContextLibraryQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(organization=org)


class ContextLibrary(BaseModel):
    """Operator-defined collection of Synthesizer (How) or Content (What) sources."""

    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.CASCADE, related_name="context_libraries"
    )
    name = models.CharField(max_length=120)
    role = models.CharField(
        max_length=20, choices=ContextRole.choices, default=ContextRole.CONTENT
    )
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
        ordering = ["role", "name"]
        verbose_name_plural = "context libraries"

    def __str__(self):
        return f"{self.name} ({self.get_role_display()})"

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
    body = models.TextField(blank=True)
    file = models.FileField(upload_to="context/", blank=True)
    status = models.CharField(
        max_length=20, choices=SourceStatus.choices, default=SourceStatus.PENDING
    )
    error_message = models.TextField(blank=True)
    last_indexed_at = models.DateTimeField(null=True, blank=True)
    chunk_count = models.PositiveIntegerField(default=0)

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def organization(self):
        return self.library.organization


class ChunkType(models.TextChoices):
    GENERAL = "general", "General"
    STAT = "stat", "Stat"
    QUOTE = "quote", "Quote"
    FRAMEWORK = "framework", "Framework"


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
    role = models.CharField(max_length=20)
    brand_id = models.UUIDField(null=True, blank=True)
    campaign_id = models.UUIDField(null=True, blank=True)
    chunk_index = models.PositiveIntegerField()
    heading = models.CharField(max_length=200, blank=True)
    chunk_type = models.CharField(
        max_length=20, choices=ChunkType.choices, default=ChunkType.GENERAL
    )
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
                    "role": {"tokenizer": Tokenizer.literal()},
                    "chunk_type": {"tokenizer": Tokenizer.literal()},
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


class ContextTopic(BaseModel):
    """Classical TF-IDF keyword cluster inside a ContextLibrary (bridges vocab without vectors)."""

    library = models.ForeignKey(
        ContextLibrary, on_delete=models.CASCADE, related_name="topics"
    )
    label = models.CharField(max_length=120)
    keywords = models.JSONField(default=list)

    class Meta(BaseModel.Meta):
        ordering = ["label"]

    def __str__(self):
        return self.label


class ChunkTopic(BaseModel):
    chunk = models.ForeignKey(
        ContextChunk, on_delete=models.CASCADE, related_name="topic_links"
    )
    topic = models.ForeignKey(
        ContextTopic, on_delete=models.CASCADE, related_name="chunk_links"
    )
    score = models.FloatField(default=1.0)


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
