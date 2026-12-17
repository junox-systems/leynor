from django.urls import path

from . import views

urlpatterns = [
    path("", views.distribution_index, name="distribution"),
    path("calendar/", views.distribution_calendar, name="distribution_calendar"),
]
