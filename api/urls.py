"""URL patterns for the api app."""

from django.urls import path
from . import views

urlpatterns = [
    # Repositories
    path("repos/", views.repo_list, name="repo-list"),
    path("repos/<uuid:repo_id>/", views.repo_detail, name="repo-detail"),
    path("repos/<uuid:repo_id>/findings/", views.repo_findings, name="repo-findings"),

    # Research Sessions
    path("sessions/", views.session_list_create, name="session-list-create"),
    path("sessions/<uuid:session_id>/", views.session_detail, name="session-detail"),
]
