"""
Seed script — creates real sample research sessions by running the agent.

Usage (inside Docker):
    docker compose exec web python scripts/seed_data.py

Or locally (with .env loaded):
    python scripts/seed_data.py

The script runs TWO actual agent sessions against real public repos so
the database has real records demonstrating the full workflow.

NOTE: This will make real OpenAI API calls and clone two repos.
Estimated cost: ~$0.10–0.30 depending on model and repo size.
"""

import os
import sys
import django

# Bootstrap Django before importing models
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from api.models import Repository, ResearchSession
from api.tasks import run_research_session
from agent.orchestrator import AgentOrchestrator

SAMPLE_SESSIONS = [
    {
        "repo_url": "https://github.com/tiangolo/fastapi",
        "question": "How does FastAPI handle dependency injection internally?",
    },
    {
        "repo_url": "https://github.com/celery/celery",
        "question": "Where is task retry logic implemented, and what backoff strategies are supported?",
    },
]


def normalize_url(url: str) -> str:
    return url.strip().rstrip("/").removesuffix(".git")


def repo_name(url: str) -> str:
    parts = url.rstrip("/").split("/")
    return "/".join(parts[-2:])


def main():
    print("=" * 60)
    print("Codebase Research Agent — Seed Data Generator")
    print("=" * 60)

    for idx, sample in enumerate(SAMPLE_SESSIONS, 1):
        url = normalize_url(sample["repo_url"])
        question = sample["question"]

        print(f"\n[{idx}/{len(SAMPLE_SESSIONS)}] Repo: {url}")
        print(f"  Question: {question}")

        repo, created = Repository.objects.get_or_create(
            url=url,
            defaults={"name": repo_name(url)},
        )
        if created:
            print(f"  → Created Repository record: {repo.name}")
        else:
            print(f"  → Found existing Repository: {repo.name}")

        session = ResearchSession.objects.create(
            repo=repo,
            question=question,
            status=ResearchSession.Status.PENDING,
        )
        print(f"  → Created session {session.id} — running agent (this may take 1-3 min)...")

        session.status = ResearchSession.Status.RUNNING
        session.save(update_fields=["status"])

        try:
            orchestrator = AgentOrchestrator(session)
            orchestrator.run()
            session.refresh_from_db()
            findings_count = session.findings.count()
            tool_calls_count = session.tool_calls.count()
            print(f"  ✓ Completed!")
            print(f"    Status       : {session.status}")
            print(f"    Tool calls   : {tool_calls_count}")
            print(f"    Findings     : {findings_count}")
            print(f"    Input tokens : {session.total_input_tokens:,}")
            print(f"    Output tokens: {session.total_output_tokens:,}")
            print(f"    Duration     : {session.duration_seconds:.1f}s")
            print(f"    Answer preview: {session.final_answer[:200]}...")
        except Exception as exc:
            print(f"  ✗ Session failed: {exc}")
            session.refresh_from_db()
            session.status = ResearchSession.Status.FAILED
            session.error_message = str(exc)
            session.save(update_fields=["status", "error_message"])

    print("\n" + "=" * 60)
    print("Seed complete. Check the Django admin or API to review records.")
    print("  Admin: http://localhost:8000/admin/")
    print("  API:   http://localhost:8000/api/sessions/")
    print("=" * 60)


if __name__ == "__main__":
    main()
