"""API endpoint tests — uses mocked agent so no real OpenAI calls are made."""

import pytest
from unittest.mock import patch, MagicMock
from django.urls import reverse
from rest_framework.test import APIClient
from api.models import Repository, ResearchSession


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def repo(db):
    return Repository.objects.create(
        url="https://github.com/test/repo",
        name="test/repo",
    )


@pytest.fixture
def session(db, repo):
    return ResearchSession.objects.create(
        repo=repo,
        question="How does this work?",
        status=ResearchSession.Status.COMPLETED,
        final_answer="It works by doing X, Y, Z. See `main.py` line 42.",
        total_input_tokens=1000,
        total_output_tokens=200,
    )


@pytest.mark.django_db
class TestRepoEndpoints:
    def test_list_repos_empty(self, client):
        response = client.get("/api/repos/")
        assert response.status_code == 200
        assert response.data["count"] == 0

    def test_list_repos_with_data(self, client, repo):
        response = client.get("/api/repos/")
        assert response.status_code == 200
        assert response.data["count"] == 1
        assert response.data["results"][0]["name"] == "test/repo"

    def test_repo_detail(self, client, repo):
        response = client.get(f"/api/repos/{repo.id}/")
        assert response.status_code == 200
        assert response.data["url"] == "https://github.com/test/repo"

    def test_repo_not_found(self, client):
        import uuid
        response = client.get(f"/api/repos/{uuid.uuid4()}/")
        assert response.status_code == 404

    def test_repo_findings_empty(self, client, repo):
        response = client.get(f"/api/repos/{repo.id}/findings/")
        assert response.status_code == 200
        assert response.data["count"] == 0


@pytest.mark.django_db
class TestSessionEndpoints:
    def test_list_sessions_empty(self, client):
        response = client.get("/api/sessions/")
        assert response.status_code == 200
        assert response.data["count"] == 0

    def test_list_sessions_with_data(self, client, session):
        response = client.get("/api/sessions/")
        assert response.status_code == 200
        assert response.data["count"] == 1

    def test_filter_by_repo_url(self, client, session):
        response = client.get("/api/sessions/?repo_url=https://github.com/test/repo")
        assert response.status_code == 200
        assert response.data["count"] == 1

    def test_filter_by_status(self, client, session):
        response = client.get("/api/sessions/?status=completed")
        assert response.status_code == 200
        assert response.data["count"] == 1

    def test_session_detail(self, client, session):
        response = client.get(f"/api/sessions/{session.id}/")
        assert response.status_code == 200
        assert response.data["question"] == "How does this work?"
        assert response.data["status"] == "completed"
        assert "tool_calls" in response.data
        assert "findings" in response.data

    def test_session_not_found(self, client):
        import uuid
        response = client.get(f"/api/sessions/{uuid.uuid4()}/")
        assert response.status_code == 404

    @patch("api.views.run_research_session")
    def test_create_session_dispatches_task(self, mock_task, client, db):
        """POST /sessions/ should create a session and dispatch a Celery task."""
        mock_task.delay = MagicMock()

        response = client.post(
            "/api/sessions/",
            {
                "repo_url": "https://github.com/tiangolo/fastapi",
                "question": "How does routing work?",
            },
            format="json",
        )
        assert response.status_code == 202
        assert response.data["status"] == "pending"
        assert "id" in response.data
        mock_task.delay.assert_called_once()

    def test_create_session_invalid_payload(self, client, db):
        response = client.post(
            "/api/sessions/",
            {"repo_url": "not-a-url"},
            format="json",
        )
        assert response.status_code == 400

    def test_create_session_missing_question(self, client, db):
        response = client.post(
            "/api/sessions/",
            {"repo_url": "https://github.com/tiangolo/fastapi"},
            format="json",
        )
        assert response.status_code == 400
