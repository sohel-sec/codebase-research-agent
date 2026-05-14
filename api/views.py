"""API views for the Codebase Research Agent."""

import logging
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination

from .models import Repository, ResearchSession, Finding
from .serializers import (
    RepositorySerializer,
    ResearchSessionListSerializer,
    ResearchSessionDetailSerializer,
    StartSessionSerializer,
    FindingSerializer,
)
from .tasks import run_research_session

logger = logging.getLogger(__name__)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _normalize_repo_url(url: str) -> str:
    """Strip trailing slashes and .git suffix for canonical storage."""
    url = url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    return url


def _repo_name_from_url(url: str) -> str:
    """Extract 'owner/repo' from a GitHub URL."""
    parts = url.rstrip("/").split("/")
    if len(parts) >= 2:
        return "/".join(parts[-2:])
    return parts[-1]


# ── Repos ──────────────────────────────────────────────────────────────────────

@api_view(["GET"])
def repo_list(request):
    """
    GET /api/repos/
    List all repositories that have been researched, ordered by most recent.
    """
    repos = Repository.objects.all()
    paginator = PageNumberPagination()
    paginator.page_size = 20
    page = paginator.paginate_queryset(repos, request)
    serializer = RepositorySerializer(page, many=True)
    return paginator.get_paginated_response(serializer.data)


@api_view(["GET"])
def repo_detail(request, repo_id):
    """
    GET /api/repos/<id>/
    Retrieve a single repository.
    """
    try:
        repo = Repository.objects.get(pk=repo_id)
    except Repository.DoesNotExist:
        return Response({"detail": "Repository not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(RepositorySerializer(repo).data)


@api_view(["GET"])
def repo_findings(request, repo_id):
    """
    GET /api/repos/<id>/findings/
    All findings across all sessions for a repository, useful for a
    quick knowledge-base view of what has been learned about this repo.
    """
    try:
        repo = Repository.objects.get(pk=repo_id)
    except Repository.DoesNotExist:
        return Response({"detail": "Repository not found."}, status=status.HTTP_404_NOT_FOUND)

    importance_filter = request.query_params.get("importance")
    findings = Finding.objects.filter(session__repo=repo).select_related("session")
    if importance_filter:
        findings = findings.filter(importance=importance_filter)

    paginator = PageNumberPagination()
    paginator.page_size = 50
    page = paginator.paginate_queryset(findings, request)
    serializer = FindingSerializer(page, many=True)
    return paginator.get_paginated_response(serializer.data)


# ── Sessions ───────────────────────────────────────────────────────────────────

@api_view(["GET", "POST"])
def session_list_create(request):
    """
    GET  /api/sessions/           – list all sessions (filter by ?repo_url=)
    POST /api/sessions/           – start a new research session (async)

    POST body:
        {
            "repo_url": "https://github.com/tiangolo/fastapi",
            "question": "How does FastAPI handle dependency injection?"
        }

    Returns immediately with session id and status="pending".
    Poll GET /api/sessions/<id>/ to check progress.
    """
    if request.method == "GET":
        sessions = ResearchSession.objects.select_related("repo").all()
        repo_url = request.query_params.get("repo_url")
        if repo_url:
            normalized = _normalize_repo_url(repo_url)
            sessions = sessions.filter(repo__url=normalized)

        status_filter = request.query_params.get("status")
        if status_filter:
            sessions = sessions.filter(status=status_filter)

        paginator = PageNumberPagination()
        paginator.page_size = 20
        page = paginator.paginate_queryset(sessions, request)
        serializer = ResearchSessionListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    # POST — create a new session and dispatch Celery task
    serializer = StartSessionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    repo_url = _normalize_repo_url(serializer.validated_data["repo_url"])
    question = serializer.validated_data["question"]

    # Get or create Repository record
    repo, _ = Repository.objects.get_or_create(
        url=repo_url,
        defaults={"name": _repo_name_from_url(repo_url)},
    )

    # Create session in pending state
    session = ResearchSession.objects.create(
        repo=repo,
        question=question,
        status=ResearchSession.Status.PENDING,
    )

    # Dispatch background task — non-blocking
    run_research_session.delay(str(session.id))

    logger.info("Research session %s created for repo %s", session.id, repo_url)

    return Response(
        ResearchSessionListSerializer(session).data,
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["GET"])
def session_detail(request, session_id):
    """
    GET /api/sessions/<id>/
    Retrieve full session details including tool call log and findings.
    """
    try:
        session = (
            ResearchSession.objects
            .select_related("repo")
            .prefetch_related("tool_calls", "findings")
            .get(pk=session_id)
        )
    except ResearchSession.DoesNotExist:
        return Response({"detail": "Session not found."}, status=status.HTTP_404_NOT_FOUND)

    serializer = ResearchSessionDetailSerializer(session)
    return Response(serializer.data)
