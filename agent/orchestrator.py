"""
Agent orchestrator — the core of the Codebase Research Agent.

This module implements the tool-calling loop using OpenAI's function
calling API.  The design priorities are:

1. Safety:   Hard iteration cap + token tracking prevent runaway loops.
2. Clarity:  Every tool call is logged to the DB with timing and output.
3. Context:  Prior findings are injected before any exploration begins.
4. Frugality: Tools return windowed/truncated results; the agent reads
              targeted slices rather than whole files.
"""

import json
import logging
import time
from typing import Any

from django.conf import settings
from django.utils import timezone
from openai import OpenAI

from api.models import ResearchSession, ToolCall, Finding
from agent.repo_manager import RepoManager
from agent.prompts import build_system_prompt, build_user_message
from agent.tools.code_tools import (
    CODE_TOOL_SCHEMAS,
    list_files,
    read_file,
    search_code,
    get_file_summary,
    find_definition,
)
from agent.tools.db_tools import (
    DB_TOOL_SCHEMAS,
    FINISH_TOOL_SCHEMA,
    save_finding,
    get_previous_findings,
    list_past_sessions,
)

logger = logging.getLogger(__name__)


class AgentOrchestrator:
    """
    Runs the multi-step tool-calling loop for one ResearchSession.

    Usage:
        orchestrator = AgentOrchestrator(session)
        orchestrator.run()   # blocks until complete; writes to DB
    """

    ALL_TOOL_SCHEMAS = CODE_TOOL_SCHEMAS + DB_TOOL_SCHEMAS + [FINISH_TOOL_SCHEMA]

    def __init__(self, session: ResearchSession):
        self.session = session
        self.repo = session.repo
        # self.client = OpenAI(api_key=settings.OPENAI_API_KEY)
        self.client = OpenAI(api_key=settings.OPENROUTER_API_KEY, base_url=settings.OPENROUTER_BASE_URL)
        self.model = settings.OPENAI_MODEL
        self.max_iterations = settings.AGENT_MAX_ITERATIONS
        self.repo_path: str = ""
        self._call_sequence = 0
        self._total_input_tokens = 0
        self._total_output_tokens = 0

    # ── Public entry point ─────────────────────────────────────────────────────

    def run(self):
        """Execute the full research session — clone repo, run loop, save result."""
        logger.info("Orchestrator starting session %s", self.session.id)

        # 1. Prepare local clone
        manager = RepoManager(self.repo.url)
        self.repo_path = manager.prepare()

        # Update repo local_path if changed
        if self.repo.local_path != self.repo_path:
            self.repo.local_path = self.repo_path
            self.repo.save(update_fields=["local_path"])

        # 2. Fetch prior context from DB
        prior_context = get_previous_findings(str(self.session.id))

        # 3. Build initial messages
        system_prompt = build_system_prompt(self.session, self.repo_path, prior_context)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": build_user_message(self.session.question)},
        ]

        # 4. Run tool-calling loop
        final_answer = self._run_loop(messages)

        # 5. Persist result
        self.session.refresh_from_db()
        self.session.status = ResearchSession.Status.COMPLETED
        self.session.final_answer = final_answer
        self.session.total_input_tokens = self._total_input_tokens
        self.session.total_output_tokens = self._total_output_tokens
        self.session.completed_at = timezone.now()
        self.session.save(update_fields=[
            "status", "final_answer", "total_input_tokens",
            "total_output_tokens", "completed_at",
        ])

        # 6. Update repo timestamp
        self.repo.update_analyzed()
        logger.info("Session %s completed. Tokens: %d in / %d out",
                    self.session.id, self._total_input_tokens, self._total_output_tokens)

    # ── Main loop ──────────────────────────────────────────────────────────────

    def _run_loop(self, messages: list) -> str:
        """
        Iteratively call the LLM, execute tool calls, and accumulate context
        until the agent calls finish_research or hits the iteration cap.
        """
        for iteration in range(self.max_iterations):
            logger.debug("Agent loop iteration %d / %d", iteration + 1, self.max_iterations)

            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=self.ALL_TOOL_SCHEMAS,
                tool_choice="auto",
                temperature=0.1,   # low temperature for factual code analysis
            )

            # Track token usage
            if response.usage:
                self._total_input_tokens += response.usage.prompt_tokens
                self._total_output_tokens += response.usage.completion_tokens

            choice = response.choices[0]
            message = choice.message

            # Append assistant message to conversation history
            messages.append(message.model_dump(exclude_unset=True))

            # If no tool calls — the model gave a plain text response
            if not message.tool_calls:
                logger.info("Agent produced text response without tool call — using as answer")
                return message.content or "Research complete but no answer was produced."

            # Execute each tool call in this turn
            finish_answer = None
            tool_results = []

            for tool_call in message.tool_calls:
                tool_name = tool_call.function.name
                try:
                    args = json.loads(tool_call.function.arguments)
                except json.JSONDecodeError:
                    args = {}

                if tool_name == "finish_research":
                    finish_answer = args.get("answer", "")
                    # Still log the finish call
                    self._log_tool_call(tool_name, args, "Research concluded.", 0)
                    tool_results.append({
                        "tool_call_id": tool_call.id,
                        "role": "tool",
                        "name": tool_name,
                        "content": "Research concluded.",
                    })
                else:
                    result, elapsed_ms = self._execute_tool(tool_name, args)
                    self._log_tool_call(tool_name, args, result, elapsed_ms)
                    tool_results.append({
                        "tool_call_id": tool_call.id,
                        "role": "tool",
                        "name": tool_name,
                        "content": result,
                    })

            # Append all tool results before the next LLM call
            messages.extend(tool_results)

            # Exit loop if agent called finish_research
            if finish_answer is not None:
                logger.info("Agent called finish_research at iteration %d", iteration + 1)
                return finish_answer

        # Iteration cap reached — ask model for a best-effort answer
        logger.warning("Hit max iterations (%d) — requesting final answer", self.max_iterations)
        messages.append({
            "role": "user",
            "content": (
                "You have reached the maximum number of tool calls. "
                "Please provide the best answer you can based on what you have found so far. "
                "Include all file and line references you have collected."
            ),
        })
        final = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0.1,
        )
        if final.usage:
            self._total_input_tokens += final.usage.prompt_tokens
            self._total_output_tokens += final.usage.completion_tokens

        return final.choices[0].message.content or "Max iterations reached. Partial research complete."

    # ── Tool dispatch ──────────────────────────────────────────────────────────

    def _execute_tool(self, tool_name: str, args: dict) -> tuple[str, int]:
        """
        Dispatch a tool call to the appropriate function and return
        (result_string, elapsed_ms).
        """
        start = time.monotonic()

        try:
            result = self._dispatch(tool_name, args)
        except Exception as exc:
            logger.exception("Tool %s raised an exception", tool_name)
            result = f"ERROR in {tool_name}: {exc}"

        elapsed_ms = int((time.monotonic() - start) * 1000)
        return result, elapsed_ms

    def _dispatch(self, tool_name: str, args: dict) -> str:
        session_id = str(self.session.id)

        match tool_name:
            # Code tools — all receive repo_path as first arg
            case "list_files":
                return list_files(
                    self.repo_path,
                    path=args.get("path", ""),
                    pattern=args.get("pattern", ""),
                )
            case "read_file":
                return read_file(
                    self.repo_path,
                    path=args["path"],
                    start_line=args.get("start_line"),
                    end_line=args.get("end_line"),
                )
            case "search_code":
                return search_code(
                    self.repo_path,
                    query=args["query"],
                    file_pattern=args.get("file_pattern", ""),
                )
            case "get_file_summary":
                return get_file_summary(self.repo_path, path=args["path"])
            case "find_definition":
                return find_definition(self.repo_path, symbol=args["symbol"])

            # DB tools — receive session_id
            case "save_finding":
                return save_finding(
                    session_id=session_id,
                    file_path=args["file_path"],
                    note=args["note"],
                    line_start=args.get("line_start"),
                    line_end=args.get("line_end"),
                    importance=args.get("importance", "medium"),
                )
            case "get_previous_findings":
                return get_previous_findings(
                    session_id=session_id,
                    query=args.get("query", ""),
                )
            case "list_past_sessions":
                return list_past_sessions(session_id=session_id)

            case _:
                return f"ERROR: unknown tool '{tool_name}'"

    # ── DB logging ─────────────────────────────────────────────────────────────

    def _log_tool_call(
        self,
        tool_name: str,
        args: dict,
        output: str,
        elapsed_ms: int,
    ):
        self._call_sequence += 1
        truncated = output[: ToolCall.MAX_OUTPUT_LEN]
        try:
            ToolCall.objects.create(
                session=self.session,
                sequence=self._call_sequence,
                tool_name=tool_name,
                input_params=args,
                output_summary=truncated,
                execution_time_ms=elapsed_ms,
            )
        except Exception:
            logger.exception("Failed to log tool call %s #%d", tool_name, self._call_sequence)
