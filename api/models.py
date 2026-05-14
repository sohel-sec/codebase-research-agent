"""
Database models for the Codebase Research Agent.

Schema design rationale:
- Repository: canonical record for a repo; normalised so many sessions
  share one repo row, enabling cross-session context queries.
- ResearchSession: one row per question asked; tracks status so the async
  Celery workflow can be polled.
- ToolCall: full audit log of every tool invocation the agent made;
  kept separate from Finding so high-volume call logs don't pollute
  the curated knowledge store.
- Finding: the agent's curated conclusions — what it found meaningful.
  These are re-injected as context on future sessions for the same repo,
  making the agent progressively smarter without re-reading files.
"""

import uuid
from django.db import models
from django.utils import timezone


class Repository(models.Model):
    """A GitHub repository (or local path) that has been researched."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    url = models.URLField(unique=True, db_index=True)
    name = models.CharField(max_length=255)          # e.g. "tiangolo/fastapi"
    local_path = models.CharField(max_length=512, blank=True)  # cloned path on disk
    last_analyzed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-last_analyzed_at"]
        verbose_name_plural = "repositories"

    def __str__(self):
        return self.name

    def update_analyzed(self):
        self.last_analyzed_at = timezone.now()
        self.save(update_fields=["last_analyzed_at"])


class ResearchSession(models.Model):
    """One question asked against a repository."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    repo = models.ForeignKey(
        Repository, on_delete=models.CASCADE, related_name="sessions"
    )
    question = models.TextField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    final_answer = models.TextField(blank=True)
    # Token accounting — helps reason about cost
    total_input_tokens = models.IntegerField(default=0)
    total_output_tokens = models.IntegerField(default=0)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.status}] {self.repo.name}: {self.question[:60]}"

    @property
    def total_tokens(self):
        return self.total_input_tokens + self.total_output_tokens

    @property
    def duration_seconds(self):
        if self.completed_at and self.created_at:
            return (self.completed_at - self.created_at).total_seconds()
        return None


class ToolCall(models.Model):
    """
    Immutable log of a single tool invocation by the agent.

    Every call is recorded — even failed ones — so sessions are fully
    reproducible and debuggable.  The output is truncated to 4 KB to
    keep the table lean; the full output lives only in memory during
    execution.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        ResearchSession, on_delete=models.CASCADE, related_name="tool_calls"
    )
    sequence = models.PositiveIntegerField()       # call order within session
    tool_name = models.CharField(max_length=64)
    input_params = models.JSONField(default=dict)
    output_summary = models.TextField(blank=True)  # truncated to MAX_OUTPUT_LEN
    execution_time_ms = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    MAX_OUTPUT_LEN = 4096  # characters stored in DB

    class Meta:
        ordering = ["sequence"]
        unique_together = [("session", "sequence")]

    def __str__(self):
        return f"#{self.sequence} {self.tool_name} (session {self.session_id})"


class Finding(models.Model):
    """
    A curated observation the agent considered significant.

    Unlike ToolCall (which is a raw log), Finding stores the agent's
    synthesised conclusions.  These are retrieved on future sessions
    for the same repo to give the agent a head-start.
    """

    class Importance(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        ResearchSession, on_delete=models.CASCADE, related_name="findings"
    )
    file_path = models.CharField(max_length=512)
    line_start = models.IntegerField(null=True, blank=True)
    line_end = models.IntegerField(null=True, blank=True)
    note = models.TextField()
    importance = models.CharField(
        max_length=10,
        choices=Importance.choices,
        default=Importance.MEDIUM,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-importance", "-created_at"]

    def __str__(self):
        loc = f":{self.line_start}" if self.line_start else ""
        return f"{self.file_path}{loc} — {self.note[:60]}"
