"""Celery tasks for asynchronous research session execution."""

import logging
from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0, name="api.tasks.run_research_session")
def run_research_session(self, session_id: str):
    """
    Execute a research session in the background.

    This task:
    1. Marks the session as RUNNING
    2. Invokes the agent orchestrator (which clones the repo, runs the
       tool loop, writes findings and tool-call logs to the DB)
    3. Marks the session COMPLETED or FAILED

    max_retries=0 — we don't auto-retry because a failed session may
    indicate an API quota issue or a bad repo URL; the user should
    inspect the error_message and start a fresh session if needed.
    """
    # Import here to avoid circular imports at module load time
    from api.models import ResearchSession
    from agent.orchestrator import AgentOrchestrator

    logger.info("Starting research task for session %s", session_id)

    try:
        session = ResearchSession.objects.select_related("repo").get(pk=session_id)
    except ResearchSession.DoesNotExist:
        logger.error("Session %s not found — aborting task", session_id)
        return

    # Mark running
    session.status = ResearchSession.Status.RUNNING
    session.save(update_fields=["status"])

    try:
        orchestrator = AgentOrchestrator(session)
        orchestrator.run()
    except Exception as exc:
        logger.exception("Research session %s failed: %s", session_id, exc)
        session.refresh_from_db()
        session.status = ResearchSession.Status.FAILED
        session.error_message = str(exc)
        session.completed_at = timezone.now()
        session.save(update_fields=["status", "error_message", "completed_at"])
        raise  # re-raise so Celery marks task as FAILURE
