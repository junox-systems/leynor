from django.urls import path

from . import views

urlpatterns = [
    path("", views.deliverable_list, name="creation"),
    path(
        "campaigns/<uuid:campaign_pk>/carousels/new/",
        views.carousel_new,
        name="carousel_new",
    ),
    path(
        "carousels/<uuid:pk>/",
        views.carousel_studio,
        name="carousel_studio",
    ),
    path(
        "carousels/<uuid:pk>/draft/",
        views.carousel_draft,
        name="carousel_draft",
    ),
    path(
        "carousels/<uuid:pk>/status/",
        views.carousel_status,
        name="carousel_status",
    ),
]
