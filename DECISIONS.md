# DECISIONS.md — Design Decisions and Trade-offs

## Architecture Overview

The agent is a **Django REST API backed by a Celery worker**. When a user POSTs a question:

1. Django creates a `ResearchSession` (status=`pending`) and returns **202 Accepted** with the session ID immediately.
2. A Celery task is dispatched to a background worker.
3. The worker runs `AgentOrchestrator`, which clones the repo, primes context from prior findings, and enters an **OpenAI function-calling loop**.
4. Every tool call is logged to `ToolCall`; curated observations are saved to `Finding`.
5. The loop ends when the agent calls `finish_research` or hits the 25-iteration cap.
6. The client polls `GET /api/sessions/<id>/` for the result.

This keeps the HTTP layer non-blocking and makes every session fully auditable.

**LLM:** OpenRouter + `meta-llama/Llama-3.1-8B-Instruct` via the OpenAI-compatible API. Switching to GPT-4o is a one-line change in the constructor (`settings.py` already holds `OPENAI_API_KEY` / `OPENAI_MODEL`).

---

## LLM Choice: `meta-llama/Llama-3.1-8B-Instruct` via OpenRouter

**Why this model:**
- Free tier via OpenRouter — no billing setup for reviewers running the code
- Sufficient function-calling capability for structured code exploration
- Low latency, important for the iterative Celery-based tool loop
- OpenAI-compatible API — no agent code changes to switch models

**Why OpenRouter over OpenAI directly:**
- Single API interface over dozens of open-source models
- No card required for free-tier models
- Easy model switching: change one env var (`OPENAI_MODEL`) and restart

**Trade-offs vs GPT-4o:**
- Tool/function calling is less reliable — occasional malformed JSON in arguments
- Weaker long-context reasoning on very large codebases
- More variance in answer quality across runs

**Mitigations:**
- Temperature `0.1` for deterministic behaviour
- `json.loads` in a `try/except` — bad JSON falls back to `{}` rather than crashing
- Narrow, targeted tools keep each prompt small and reduce reasoning demand

---

## Database Schema Rationale

Four models: `Repository`, `ResearchSession`, `ToolCall`, `Finding`.

**Why four, not fewer?** The access patterns are fundamentally different:

- **Repository** — normalised, one row per URL. Many sessions share one repo row, enabling cross-session queries without duplicating repo metadata.
- **ResearchSession** — one row per question. Tracks `status` (the async contract between API and worker), token usage, and timestamps.
- **ToolCall** — raw, immutable audit log. Every invocation is stored with timing and truncated output (4 KB cap). High-volume, used for debugging and replay.
- **Finding** — the agent's curated conclusions. Low-volume, high-signal. These are re-injected into the system prompt on future sessions for the same repo, making the agent progressively smarter without re-reading files.

Merging `ToolCall` and `Finding` into one table with a type discriminator was considered and rejected — the query patterns are too different (findings queried by repo+keyword; tool calls queried by session for debugging).

**At scale:** Add a vector embedding column to `Finding` for semantic retrieval instead of keyword `icontains` filtering. Partition `ToolCall` by `created_at`. Add a `CachedSummary` keyed by `(repo_url, file_path, git_sha)`.

---

## Key Design Decisions

**Tool set (9 tools total):** 5 code exploration (`list_files`, `read_file`, `search_code`, `get_file_summary`, `find_definition`) + 3 DB tools (`save_finding`, `get_previous_findings`, `list_past_sessions`) + 1 stop signal (`finish_research`). Grep was chosen over a vector store — it's deterministic, debuggable, and token-free. For repos under ~200K LOC, targeted grep is faster and simpler than maintaining an embedding index.

**`finish_research` as an explicit stop tool:** LLMs can produce plain-text responses mid-loop without calling any tool, creating ambiguous stop conditions. Requiring an explicit tool call makes the stop unambiguous and forces the model to commit. Plain-text fallback is still handled gracefully.

**Loop safety — three layers:**
1. Hard iteration cap (25 calls, env-configurable).
2. Celery `TASK_TIME_LIMIT = 600s` as a process-level kill.
3. On cap hit, a final unconstrained LLM call requests a best-effort answer from what was gathered.

**Context management:** `read_file` defaults to 200-line windows; `search_code` caps at 5 matches per file + 3 context lines; `get_file_summary` reads only the first 60 lines for triage; `list_files` caps at depth 6 / 300 entries. Prior findings are injected as context but keyword-filtered to avoid filling the prompt with unrelated knowledge.

**Agent-DB interaction is first-class, not an afterthought:** `get_previous_findings` is called *twice* — once hardcoded before the loop (all findings injected into the system prompt), and once as an agent tool (so the agent can filter by keyword). `save_finding` is called during exploration, not just at the end, so partial sessions leave useful records even on failure.

**Judgment — what was built carefully vs left rough:**
- Built carefully: schema normalisation, context caps on every tool, the dual findings-injection design, and the three-layer loop safety.
- Left intentionally rough: no authentication, no session cancellation, no GC of cloned repos, `AGENT_MAX_INPUT_TOKENS` is defined in settings but not yet enforced mid-loop (a mid-loop token check would be the first thing I'd add).

---

## What I'd Do Differently With More Time

1. **Mid-loop token guard** — enforce `AGENT_MAX_INPUT_TOKENS` before each LLM call to prevent silent context-window errors.
2. **SSE streaming** — stream tool calls and partial answers so the client gets real-time progress instead of polling.
3. **Semantic finding retrieval** — embeddings on `Finding.note` for better context priming.
4. **Session cancellation** — `celery.control.revoke()` is straightforward to wire up.
5. **Structured final answer** — force `finish_research` to emit JSON with `explanation` and `references` as separate fields.

---

## AI Tool Usage

I used **Antigravity (Google DeepMind)** throughout.

- **AI generated:** Initial boilerplate (settings, URL patterns, serializers), tool schema definitions, seed script structure.
- **I designed, AI assisted:** Schema separation of `ToolCall` from `Finding`, agent loop stopping conditions, context-management strategy.
- **I corrected:** Tool dispatch refactored from `if/elif` to `match/case`; `search_code` grep was missing `--exclude-dir` flags and searched `.git` directories; system prompt required several iterations to balance thoroughness with token efficiency.

---

## Known Limitations

- Sessions are non-cancellable once dispatched.
- No authentication — any caller can trigger sessions.
- Repo clones accumulate on disk indefinitely.
- Private repositories are not supported (no credential injection).
- `AGENT_MAX_INPUT_TOKENS` is defined but not yet enforced mid-loop.
