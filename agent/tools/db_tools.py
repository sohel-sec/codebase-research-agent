"""
Database interaction tools available to the agent.

These tools let the agent read from and write to the database as part
of its reasoning — not as an afterthought, but as a first-class part
of the workflow:

  - save_finding: the agent persists noteworthy observations as it
    explores, so they are available to future sessions.
  - get_previous_findings: before deep-diving, the agent checks what
    prior sessions already found for this repo — avoiding redundant
    file reads and reducing token cost.
  - list_past_sessions: gives the agent awareness of prior questions
    so it can cross-reference related work.
"""

import logging
from typing import Optional

logger = logging.getLogger(__name__)


def save_finding(
    session_id: str,
    file_path: str,
    note: str,
    line_start: Optional[int] = None,
    line_end: Optional[int] = None,
    importance: str = "medium",
) -> str:
    """
    Persist a curated finding to the database for the current session.

    Args:
        session_id: UUID of the current ResearchSession.
        file_path:  Relative path to the file this finding relates to.
        note:       A concise description of what was found and why it matters.
        line_start: Optional start line number for precise referencing.
        line_end:   Optional end line number.
        importance: 'low', 'medium', or 'high'.

    Returns:
        Confirmation string with the created finding ID.
    """
    from api.models import ResearchSession, Finding

    valid_importance = {"low", "medium", "high"}
    if importance not in valid_importance:
        importance = "medium"

    try:
        session = ResearchSession.objects.get(pk=session_id)
        finding = Finding.objects.create(
            session=session,
            file_path=file_path,
            note=note,
            line_start=line_start,
            line_end=line_end,
            importance=importance,
        )
        logger.info("Saved finding %s for session %s", finding.id, session_id)
        return f"Finding saved (id={finding.id}): {file_path}" + (
            f" lines {line_start}-{line_end}" if line_start else ""
        )
    except ResearchSession.DoesNotExist:
        return f"ERROR: session {session_id} not found."
    except Exception as exc:
        logger.exception("Failed to save finding")
        return f"ERROR saving finding: {exc}"


def get_previous_findings(session_id: str, query: str = "") -> str:
    """
    Retrieve findings from prior sessions for the same repository.

    Findings are ordered by importance (high first) then recency.
    An optional keyword query filters findings whose note or file_path
    contains the query string (case-insensitive).

    Args:
        session_id: UUID of the current session (used to locate the repo).
        query:      Optional keyword to filter findings.

    Returns:
        Formatted list of past findings, or a message if none exist.
    """
    from api.models import ResearchSession, Finding

    try:
        session = ResearchSession.objects.select_related("repo").get(pk=session_id)
    except ResearchSession.DoesNotExist:
        return f"ERROR: session {session_id} not found."

    # Fetch findings from OTHER completed sessions for the same repo
    findings_qs = (
        Finding.objects
        .filter(
            session__repo=session.repo,
            session__status="completed",
        )
        .exclude(session=session)
        .select_related("session")
        .order_by("-importance", "-created_at")
    )

    if query:
        from django.db.models import Q
        findings_qs = findings_qs.filter(
            Q(note__icontains=query) | Q(file_path__icontains=query)
        )

    findings = list(findings_qs[:30])  # cap at 30 to control context size

    if not findings:
        return "No previous findings found for this repository" + (
            f" matching '{query}'" if query else ""
        ) + "."

    lines = [f"=== Previous findings for {session.repo.name} ===\n"]
    for f in findings:
        loc = f" (lines {f.line_start}-{f.line_end})" if f.line_start else ""
        lines.append(
            f"[{f.importance.upper()}] {f.file_path}{loc}\n"
            f"  Session: {f.session.question[:80]}\n"
            f"  Note: {f.note}\n"
        )
    return "\n".join(lines)


def list_past_sessions(session_id: str) -> str:
    """
    List all completed research sessions for the same repository.

    Useful for the agent to understand what questions have already been
    answered, enabling cross-referencing and avoiding redundant work.

    Args:
        session_id: UUID of the current session.

    Returns:
        Formatted list of past sessions with their questions and answers.
    """
    from api.models import ResearchSession

    try:
        session = ResearchSession.objects.select_related("repo").get(pk=session_id)
    except ResearchSession.DoesNotExist:
        return f"ERROR: session {session_id} not found."

    past = (
        ResearchSession.objects
        .filter(repo=session.repo, status="completed")
        .exclude(pk=session_id)
        .order_by("-created_at")[:10]
    )

    if not past:
        return f"No past completed sessions for {session.repo.name}."

    lines = [f"=== Past sessions for {session.repo.name} ===\n"]
    for s in past:
        answer_preview = s.final_answer[:200].replace("\n", " ") if s.final_answer else "(no answer)"
        lines.append(
            f"Q: {s.question}\n"
            f"A: {answer_preview}...\n"
            f"  (session {s.id}, {s.created_at.strftime('%Y-%m-%d')})\n"
        )
    return "\n".join(lines)


# ── Tool Schemas (OpenAI function-calling format) ──────────────────────────────

DB_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "save_finding",
            "description": (
                "Persist a significant finding to the database. "
                "Call this whenever you discover something important: a key file, "
                "a central class, an algorithm, or a design pattern. "
                "These findings will be reused in future sessions to avoid re-exploring the same code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Relative path to the file this finding relates to.",
                    },
                    "note": {
                        "type": "string",
                        "description": "Concise, informative note about what was found and why it matters.",
                    },
                    "line_start": {
                        "type": "integer",
                        "description": "Optional: starting line number of the relevant code.",
                    },
                    "line_end": {
                        "type": "integer",
                        "description": "Optional: ending line number of the relevant code.",
                    },
                    "importance": {
                        "type": "string",
                        "enum": ["low", "medium", "high"],
                        "description": "How important is this finding to understanding the codebase?",
                    },
                },
                "required": ["file_path", "note"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_previous_findings",
            "description": (
                "Retrieve findings that prior sessions recorded for this repository. "
                "Always call this FIRST before exploring the codebase — it may already contain "
                "the answer or point to the right files, saving unnecessary exploration."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Optional keyword to filter findings by relevance to the current question.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_past_sessions",
            "description": (
                "List prior research sessions and their questions/answers for this repository. "
                "Use this to understand what has already been investigated."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]

# ── Stop Tool Schema ───────────────────────────────────────────────────────────

FINISH_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "finish_research",
        "description": (
            "Submit your final answer to the user's question. "
            "Call this ONLY when you have gathered enough information to give a complete, "
            "accurate answer with specific file and line references. "
            "Do NOT call this prematurely — explore the code first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "answer": {
                    "type": "string",
                    "description": (
                        "Your complete, well-structured answer. Include: "
                        "1) A clear explanation of how the concept works, "
                        "2) Specific file paths and line numbers as references, "
                        "3) Code snippets where helpful."
                    ),
                },
            },
            "required": ["answer"],
        },
    },
}
