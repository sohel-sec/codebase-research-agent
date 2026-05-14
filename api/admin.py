"""Django admin registrations for the Codebase Research Agent models."""

from django.contrib import admin
from .models import Repository, ResearchSession, ToolCall, Finding


class ResearchSessionInline(admin.TabularInline):
    model = ResearchSession
    extra = 0
    fields = ("question", "status", "total_input_tokens", "total_output_tokens", "created_at")
    readonly_fields = ("created_at",)
    show_change_link = True


@admin.register(Repository)
class RepositoryAdmin(admin.ModelAdmin):
    list_display = ("name", "url", "last_analyzed_at", "created_at")
    search_fields = ("name", "url")
    readonly_fields = ("id", "created_at")
    inlines = [ResearchSessionInline]


class ToolCallInline(admin.TabularInline):
    model = ToolCall
    extra = 0
    fields = ("sequence", "tool_name", "execution_time_ms", "created_at")
    readonly_fields = ("sequence", "tool_name", "execution_time_ms", "created_at")
    show_change_link = True


class FindingInline(admin.TabularInline):
    model = Finding
    extra = 0
    fields = ("file_path", "line_start", "line_end", "importance", "note")
    show_change_link = True


@admin.register(ResearchSession)
class ResearchSessionAdmin(admin.ModelAdmin):
    list_display = (
        "id", "repo", "status", "total_input_tokens", "total_output_tokens", 
        "created_at", "completed_at",
    )
    list_filter = ("status", "repo")
    search_fields = ("question", "final_answer", "repo__name")
    readonly_fields = ("id", "created_at", "completed_at", "total_tokens")
    inlines = [ToolCallInline, FindingInline]

    def total_tokens(self, obj):
        return obj.total_tokens
    total_tokens.short_description = "Total Tokens"


@admin.register(ToolCall)
class ToolCallAdmin(admin.ModelAdmin):
    list_display = ("session", "sequence", "tool_name", "execution_time_ms", "created_at")
    list_filter = ("tool_name",)
    search_fields = ("tool_name", "session__id")
    readonly_fields = ("id", "created_at")


@admin.register(Finding)
class FindingAdmin(admin.ModelAdmin):
    list_display = ("file_path", "importance", "session", "created_at")
    list_filter = ("importance",)
    search_fields = ("file_path", "note")
    readonly_fields = ("id", "created_at")
