from django.conf import settings
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.urls import include, path, re_path
from django.views.static import serve

from dmr.openapi import build_schema
from dmr.openapi.views import SwaggerView, OpenAPIJsonView
from dmr.routing import Router

from apps.api.urls import urlpatterns as api_urlpatterns
from apps.core.views import healthz

# Build OpenAPI schema from the API router
_api_router = Router("api/v1/", api_urlpatterns)
schema = build_schema(_api_router)

# Core URL patterns
urlpatterns = [
    path("healthz/", healthz, name="healthz"),
    # DJ Control Room panel URLs — mounted under /admin/
    path("admin/dj-cache-panel/", include("dj_cache_panel.urls")),
    path("admin/dj-urls-panel/", include("dj_urls_panel.urls")),
    path("admin/dj-signals-panel/", include("dj_signals_panel.urls")),
    path("admin/dj-control-room/", include("dj_control_room.urls")),
    path("admin/", admin.site.urls),
    path("anymail/", include("anymail.urls")),
    path("api/v1/", include("apps.api.urls")),
    path("accounts/", include("allauth.urls")),
    path("dashboard/", include("apps.dashboard.urls")),
    path("dashboard/user/", include("apps.users.urls")),
    path("dashboard/orgs/", include("apps.orgs.urls")),
    path("projects/", include("apps.projects.urls")),
    path("brands/", include("apps.brands.urls")),
    path("campaigns/", include("apps.campaigns.urls")),
    path("context/", include("apps.context_library.urls")),
    path("workflows/", include("apps.workflows.urls")),
    path("intelligence/", include("apps.intelligence.urls")),
    path("creation/", include("apps.creation.urls")),
    path("distribution/", include("apps.distribution.urls")),
    path("reels/", include("apps.instagram.urls")),
    path("", include("apps.pages.urls")),
    # OpenAPI docs
    path(
        "docs/openapi.json",
        staff_member_required(OpenAPIJsonView.as_view(schema=schema)),
        name="openapi",
    ),
    path(
        "docs/swagger/",
        staff_member_required(SwaggerView.as_view(schema=schema)),
        name="swagger",
    ),
]

# Include debug toolbar URLs only in debug mode
if settings.DEBUG:
    try:
        import debug_toolbar

        urlpatterns.insert(0, path("__debug__/", include(debug_toolbar.urls)))
    except ImportError:
        pass

# Serve local uploaded media in dev (including dev-no-debug when STORAGE_BACKEND=local).
if settings.DEBUG or getattr(settings, "STORAGE_BACKEND", "") == "local":
    prefix = settings.MEDIA_URL.lstrip("/")
    urlpatterns += [
        re_path(
            rf"^{prefix}(?P<path>.*)$",
            serve,
            {"document_root": settings.MEDIA_ROOT},
        )
    ]
