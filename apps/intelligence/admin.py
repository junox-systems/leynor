from django.contrib import admin

from .models import Evidence, Hypothesis, StrategyBrief


@admin.register(Evidence)
class EvidenceAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "organization", "brand", "campaign", "created_at")
    list_filter = ("kind",)
    search_fields = ("title", "summary")


@admin.register(StrategyBrief)
class StrategyBriefAdmin(admin.ModelAdmin):
    list_display = ("campaign", "awareness_stage", "sophistication_stage", "updated_at")
    list_filter = ("awareness_stage",)


@admin.register(Hypothesis)
class HypothesisAdmin(admin.ModelAdmin):
    list_display = ("statement", "campaign", "status", "updated_at")
    list_filter = ("status",)
