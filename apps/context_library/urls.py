from django.urls import path

from . import views

urlpatterns = [
    path("", views.library_index, name="context_library"),
    path("new/", views.library_new, name="context_library_new"),
    path("<uuid:pk>/", views.library_detail, name="context_library_detail"),
    path("<uuid:pk>/delete/", views.library_delete, name="context_library_delete"),
    path(
        "<uuid:pk>/sources/<uuid:source_pk>/rename/",
        views.source_rename,
        name="context_source_rename",
    ),
    path(
        "<uuid:pk>/sources/<uuid:source_pk>/retry/",
        views.source_retry,
        name="context_source_retry",
    ),
    path(
        "<uuid:pk>/sources/<uuid:source_pk>/delete/",
        views.source_delete,
        name="context_source_delete",
    ),
]
