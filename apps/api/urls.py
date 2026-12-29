# apps/api/urls.py

from django.urls import path

from .views import (
    CarouselDocController,
    ContextChunkListController,
    ContextLibraryDetailController,
    ContextLibraryListController,
    ContextRetrieveController,
    ContextSourceDetailController,
    ContextSourceListController,
    ContextSourceRetryController,
    ContextSourceUploadController,
    DashboardActivityController,
    ReelPitchController,
    ReelRouteController,
    UserDetailController,
    UserListController,
)

urlpatterns = [
    path("users/", UserListController.as_view(), name="user-list"),
    path("users/<uuid:user_id>/", UserDetailController.as_view(), name="user-detail"),
    path(
        "dashboard/activity/",
        DashboardActivityController.as_view(),
        name="dashboard-activity",
    ),
    path(
        "reels/<uuid:reel_id>/route/",
        ReelRouteController.as_view(),
        name="api-reel-route",
    ),
    path(
        "reels/pitches/<uuid:pitch_id>/",
        ReelPitchController.as_view(),
        name="api-reel-pitch",
    ),
    path(
        "creation/carousels/<uuid:carousel_id>/",
        CarouselDocController.as_view(),
        name="api-carousel-doc",
    ),
    path(
        "context/libraries/",
        ContextLibraryListController.as_view(),
        name="api-context-library-list",
    ),
    path(
        "context/libraries/<uuid:library_id>/",
        ContextLibraryDetailController.as_view(),
        name="api-context-library-detail",
    ),
    path(
        "context/libraries/<uuid:library_id>/sources/",
        ContextSourceListController.as_view(),
        name="api-context-source-list",
    ),
    path(
        "context/libraries/<uuid:library_id>/sources/upload/",
        ContextSourceUploadController.as_view(),
        name="api-context-source-upload",
    ),
    path(
        "context/libraries/<uuid:library_id>/sources/<uuid:source_id>/",
        ContextSourceDetailController.as_view(),
        name="api-context-source-detail",
    ),
    path(
        "context/libraries/<uuid:library_id>/sources/<uuid:source_id>/retry/",
        ContextSourceRetryController.as_view(),
        name="api-context-source-retry",
    ),
    path(
        "context/libraries/<uuid:library_id>/sources/<uuid:source_id>/chunks/",
        ContextChunkListController.as_view(),
        name="api-context-chunk-list",
    ),
    path(
        "context/retrieve/",
        ContextRetrieveController.as_view(),
        name="api-context-retrieve",
    ),
]
