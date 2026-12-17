from django.contrib import admin

from .models import Carousel


@admin.register(Carousel)
class CarouselAdmin(admin.ModelAdmin):
    list_display = ("title", "campaign", "formula", "status", "goal", "updated_at")
    list_filter = ("formula", "status", "goal")
    search_fields = ("title", "prompt", "caption")
