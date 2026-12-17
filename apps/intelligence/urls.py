from django.urls import path

from . import views

urlpatterns = [
    path("", views.intelligence_index, name="intelligence"),
    path(
        "campaigns/<uuid:campaign_pk>/",
        views.campaign_strategy,
        name="campaign_strategy",
    ),
    path(
        "hypotheses/<uuid:pk>/status/",
        views.hypothesis_status,
        name="hypothesis_status",
    ),
]
