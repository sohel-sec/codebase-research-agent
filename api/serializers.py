"""DRF serializers for the Research Agent API."""

from rest_framework import serializers
from .models import Repository, ResearchSession, ToolCall, Finding


class RepositorySerializer(serializers.ModelSerializer):
    session_count = serializers.SerializerMethodField()

    class Meta:
        model = Repository
        fields = [
            "id", "url", "name", "local_path",
            "last_analyzed_at", "created_at", "session_count",
        ]
        read_only_fields = ["id", "name", "local_path", "last_analyzed_at", "created_at"]

    def get_session_count(self, obj):
        return obj.sessions.count()


class ToolCallSerializer(serializers.ModelSerializer):
    class Meta:
        model = ToolCall
        fields = [
            "id", "sequence", "tool_name", "input_params",
            "output_summary", "execution_time_ms", "created_at",
        ]


class FindingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Finding
        fields = [
            "id", "file_path", "line_start", "line_end",
            "note", "importance", "created_at",
        ]


class ResearchSessionListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views — excludes heavy nested data."""

    repo_name = serializers.CharField(source="repo.name", read_only=True)
    repo_url = serializers.URLField(source="repo.url", read_only=True)

    class Meta:
        model = ResearchSession
        fields = [
            "id", "repo", "repo_name", "repo_url", "question", "status",
            "total_input_tokens", "total_output_tokens", "created_at", "completed_at",
        ]


class ResearchSessionDetailSerializer(serializers.ModelSerializer):
    """Full serializer with nested tool calls and findings."""

    repo = RepositorySerializer(read_only=True)
    tool_calls = ToolCallSerializer(many=True, read_only=True)
    findings = FindingSerializer(many=True, read_only=True)
    duration_seconds = serializers.FloatField(read_only=True)
    total_tokens = serializers.IntegerField(read_only=True)

    class Meta:
        model = ResearchSession
        fields = [
            "id", "repo", "question", "status", "final_answer",
            "total_input_tokens", "total_output_tokens", "total_tokens",
            "duration_seconds", "error_message",
            "created_at", "completed_at",
            "tool_calls", "findings",
        ]


class StartSessionSerializer(serializers.Serializer):
    """Input payload for POST /api/sessions/."""

    repo_url = serializers.URLField(
        help_text="Public GitHub repository URL, e.g. https://github.com/tiangolo/fastapi"
    )
    question = serializers.CharField(
        max_length=2000,
        help_text="Natural language question about the codebase",
    )
