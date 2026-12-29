from django.urls import path

from apps.workflows import views

urlpatterns = [
    path("", views.index, name="workflows"),
    path("new/", views.creator_view, name="workflow_new"),
    path("<slug:slug>/edit/", views.creator_view, name="workflow_edit"),
    path("<slug:slug>/run/", views.start_run_view, name="workflow_run_start"),
    path("<slug:slug>/delete/", views.delete_workflow_view, name="workflow_delete"),
    path("runs/<uuid:run_id>/", views.run_detail_view, name="workflow_run_detail"),
]
