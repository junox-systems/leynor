from django.urls import path

from . import views

urlpatterns = [
    path("", views.library_index, name="context_library"),
    path("<uuid:pk>/", views.library_detail, name="context_library_detail"),
    path(
        "<uuid:pk>/sources/<uuid:source_pk>/delete/",
        views.source_delete,
        name="context_source_delete",
    ),
]
