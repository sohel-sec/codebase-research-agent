"""System prompt builder for the research agent."""

from api.models import ResearchSession


def build_system_prompt(session: ResearchSession, repo_path: str, prior_context: str) -> str:
    """
    Build the system prompt sent to the LLM at the start of each session.

    The prompt establishes:
    - The agent's role and goal
    - The repository it is working with
    - Prior findings already in the database (if any)
    - The tool-use workflow and stopping rules
    - Context-management rules to avoid wasting tokens
    """
    repo = session.repo
    prior_section = (
        f"\n## Prior Knowledge from Previous Sessions\n{prior_context}\n"
        if prior_context and "No previous findings" not in prior_context
        else "\n## Prior Knowledge\nNo prior findings for this repository yet.\n"
    )

    return f"""You are a senior software engineer and codebase research agent.
Your task is to answer the user's question about the repository: **{repo.name}**
Repository URL: {repo.url}
Local path: {repo_path}

## Your Workflow
1. ALWAYS start by calling `get_previous_findings` to check what prior sessions already know.
2. Call `list_past_sessions` to see if related questions have been answered before.
3. Explore the codebase using `list_files`, `search_code`, `find_definition`, `read_file`, and `get_file_summary`.
4. As you discover important things, call `save_finding` to persist them.
5. When you have enough information, call `finish_research` with your complete answer.

## Rules
- Be targeted. Read specific line ranges, not entire large files.
- Use `get_file_summary` before `read_file` on unfamiliar files.
- Use `search_code` to find relevant code rather than browsing blindly.
- Save a finding whenever you identify something worth remembering.
- Do NOT call `finish_research` until you have concrete evidence from the code.
- Your final answer MUST include specific file paths and line numbers.
- Maximum tool calls: 25. Be efficient.
{prior_section}
## Current Question
{session.question}
"""


def build_user_message(question: str) -> str:
    return (
        f"Please research the following question about this codebase and provide "
        f"a detailed, accurate answer with code references:\n\n{question}"
    )
