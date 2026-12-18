from django.contrib import admin

from .models import ContextChunk, ContextLibrary, ContextSource, ContextTopic, RetrievalLog


@admin.register(ContextLibrary)
class ContextLibraryAdmin(admin.ModelAdmin):
    list_display = ("name", "role", "organization", "brand", "campaign", "updated_at")
    list_filter = ("role",)


@admin.register(ContextSource)
class ContextSourceAdmin(admin.ModelAdmin):
    list_display = ("title", "library", "status", "chunk_count", "last_indexed_at", "created_at")
    list_filter = ("status",)


@admin.register(ContextChunk)
class ContextChunkAdmin(admin.ModelAdmin):
    list_display = ("source", "chunk_index", "role", "chunk_type", "char_count", "signal_score")
    list_filter = ("role", "chunk_type")


@admin.register(ContextTopic)
class ContextTopicAdmin(admin.ModelAdmin):
    list_display = ("label", "library")


@admin.register(RetrievalLog)
class RetrievalLogAdmin(admin.ModelAdmin):
    list_display = ("query", "caller", "organization", "total_chars", "created_at")
    list_filter = ("caller",)
    readonly_fields = (
        "organization",
        "query",
        "caller",
        "brand_id",
        "campaign_id",
        "returned_chunk_ids",
        "scores",
        "total_chars",
        "created_at",
    )
