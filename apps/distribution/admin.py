from django.contrib import admin

from .models import ChannelAccount, MetricSnapshot, Publication


@admin.register(ChannelAccount)
class ChannelAccountAdmin(admin.ModelAdmin):
    list_display = ("label", "platform", "handle", "organization", "brand", "is_active")
    list_filter = ("platform", "is_active")


@admin.register(Publication)
class PublicationAdmin(admin.ModelAdmin):
    list_display = ("campaign", "account", "carousel", "status", "scheduled_for", "published_at")
    list_filter = ("status", "account__platform")


@admin.register(MetricSnapshot)
class MetricSnapshotAdmin(admin.ModelAdmin):
    list_display = ("publication", "captured_at", "impressions", "saves", "shares", "leads", "conversions")
