"""
Code exploration tools available to the agent.

Each tool is a plain Python function. The tool schemas (for OpenAI
function calling) are defined as TOOL_SCHEMAS at the bottom of this
module so the orchestrator can register them in a single place.

Context-management strategies used here:
- list_files: limits depth and max entries to avoid gigantic trees
- read_file:  supports start_line / end_line windowing; defaults to
              200 lines so the agent reads in targeted slices
- search_code: returns only matching lines + N context lines (not full
               files), keeping results lean
- get_file_summary: reads first 60 lines as a fast "peek" before the
                    agent decides whether a full read is worthwhile
- find_definition: grep-style search restricted to common definition
                   patterns to surface relevant symbols quickly
"""

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# File extensions we are interested in for code search
CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java",
    ".rb", ".php", ".cpp", ".c", ".h", ".cs", ".swift", ".kt",
    ".md", ".txt", ".yaml", ".yml", ".toml", ".json", ".ini", ".cfg",
}

# Files / dirs to skip entirely
SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", "env",
    ".eggs", "dist", "build", ".tox", ".mypy_cache", ".pytest_cache",
    "htmlcov", ".ruff_cache",
}

MAX_FILE_SIZE_BYTES = 500_000   # skip files larger than 500 KB
DEFAULT_READ_LINES = 200        # default window when no range specified
SEARCH_CONTEXT_LINES = 3        # lines of context around grep matches
MAX_SEARCH_RESULTS = 40         # cap grep output entries


def list_files(repo_path: str, path: str = "", pattern: str = "") -> str:
    """
    List files in a directory within the repository.

    Args:
        repo_path: Absolute path to the cloned repository root.
        path:      Relative path within the repo to list (default: root).
        pattern:   Optional glob pattern to filter filenames, e.g. '*.py'.

    Returns:
        Newline-separated list of relative file paths.
    """
    target = Path(repo_path) / path if path else Path(repo_path)
    if not target.exists():
        return f"ERROR: path '{path}' does not exist in the repository."
    if not target.is_dir():
        return f"ERROR: '{path}' is a file, not a directory."

    results = []
    for root, dirs, files in os.walk(target):
        # Prune unwanted directories in-place
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]

        rel_root = Path(root).relative_to(repo_path)
        depth = len(rel_root.parts)
        if depth > 6:           # don't recurse too deep
            dirs.clear()
            continue

        for fname in sorted(files):
            if pattern and not Path(fname).match(pattern):
                continue
            ext = Path(fname).suffix.lower()
            if ext and ext not in CODE_EXTENSIONS:
                continue
            rel_path = rel_root / fname
            results.append(str(rel_path))

        if len(results) > 300:  # guard against enormous trees
            results.append("... (truncated, use a more specific path)")
            break

    if not results:
        return "No matching files found."
    return "\n".join(results)


def read_file(
    repo_path: str,
    path: str,
    start_line: Optional[int] = None,
    end_line: Optional[int] = None,
) -> str:
    """
    Read the contents of a file, optionally within a line range.

    Args:
        repo_path:  Absolute path to the cloned repository root.
        path:       Relative path to the file within the repo.
        start_line: First line to read (1-indexed, inclusive).
        end_line:   Last line to read (1-indexed, inclusive).

    Returns:
        File contents as a string, prefixed with line numbers.
        If the file is larger than MAX_FILE_SIZE_BYTES, returns an error
        suggesting the caller uses start_line/end_line.
    """
    file_path = Path(repo_path) / path
    if not file_path.exists():
        return f"ERROR: file '{path}' not found in the repository."
    if not file_path.is_file():
        return f"ERROR: '{path}' is a directory."

    size = file_path.stat().st_size
    if size > MAX_FILE_SIZE_BYTES and start_line is None:
        return (
            f"File '{path}' is large ({size // 1024} KB). "
            "Use start_line and end_line to read specific sections. "
            "Consider reading the first 100 lines first with start_line=1, end_line=100."
        )

    try:
        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as exc:
        return f"ERROR reading '{path}': {exc}"

    total = len(lines)
    s = max(1, start_line or 1)
    e = min(total, end_line or (s + DEFAULT_READ_LINES - 1))

    selected = lines[s - 1: e]
    if not selected:
        return f"ERROR: line range {s}-{e} is out of bounds (file has {total} lines)."

    numbered = [f"{s + i:>5} | {line}" for i, line in enumerate(selected)]
    header = f"# {path}  (lines {s}-{s+len(selected)-1} of {total})\n"
    return header + "\n".join(numbered)


def search_code(repo_path: str, query: str, file_pattern: str = "") -> str:
    """
    Search for a text pattern across the repository using grep.

    Args:
        repo_path:     Absolute path to the cloned repository root.
        query:         Text (or basic regex) to search for.
        file_pattern:  Optional glob to restrict search, e.g. '*.py'.

    Returns:
        Matching lines with context and file/line references.
    """
    if not query or len(query.strip()) < 2:
        return "ERROR: query must be at least 2 characters."

    cmd = [
        "grep", "-rn",
        f"--include={file_pattern or '*'}",
        f"-C{SEARCH_CONTEXT_LINES}",
        "--max-count=5",        # max 5 matches per file
        "-I",                   # skip binary files
        query,
        repo_path,
    ]

    # Exclude noisy directories
    for skip in SKIP_DIRS:
        cmd += [f"--exclude-dir={skip}"]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30, cwd=repo_path
        )
        output = result.stdout
    except subprocess.TimeoutExpired:
        return "ERROR: search timed out (query may be too broad)."
    except Exception as exc:
        return f"ERROR running search: {exc}"

    if not output.strip():
        return f"No matches found for '{query}'."

    # Strip absolute path prefix for cleaner output
    lines = output.split("\n")
    cleaned = [line.replace(repo_path + "/", "") for line in lines]

    # Truncate if too many results
    if len(cleaned) > MAX_SEARCH_RESULTS * (SEARCH_CONTEXT_LINES * 2 + 2):
        cleaned = cleaned[: MAX_SEARCH_RESULTS * (SEARCH_CONTEXT_LINES * 2 + 2)]
        cleaned.append(f"\n... (results truncated — refine your query)")

    return "\n".join(cleaned)


def get_file_summary(repo_path: str, path: str) -> str:
    """
    Return the first 60 lines of a file as a quick structural preview.

    This is cheaper than read_file for deciding whether a file is
    relevant before committing to reading it in full.

    Args:
        repo_path: Absolute path to the cloned repository root.
        path:      Relative path to the file within the repo.

    Returns:
        First 60 lines with line numbers, plus total line count.
    """
    return read_file(repo_path, path, start_line=1, end_line=60)


def find_definition(repo_path: str, symbol: str) -> str:
    """
    Find where a function, class, or variable is defined in the repo.

    Searches for common definition patterns:
      - Python:  def <symbol>, class <symbol>
      - JS/TS:   function <symbol>, const <symbol> =, class <symbol>
      - Generic: <symbol>( or <symbol> =

    Args:
        repo_path: Absolute path to the cloned repository root.
        symbol:    Function or class name to search for.

    Returns:
        Matching lines with file and line number references.
    """
    if not symbol or len(symbol.strip()) < 2:
        return "ERROR: symbol must be at least 2 characters."

    # Build a regex that catches common definition forms
    pattern = (
        rf"(def {re.escape(symbol)}"
        rf"|class {re.escape(symbol)}"
        rf"|function {re.escape(symbol)}"
        rf"|const {re.escape(symbol)}\s*="
        rf"|{re.escape(symbol)}\s*=\s*(function|class|\()"
        rf")"
    )

    cmd = [
        "grep", "-rn", "-E",
        pattern,
        repo_path,
        "-I",
    ]
    for skip in SKIP_DIRS:
        cmd += [f"--exclude-dir={skip}"]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=20, cwd=repo_path
        )
        output = result.stdout
    except subprocess.TimeoutExpired:
        return "ERROR: search timed out."
    except Exception as exc:
        return f"ERROR: {exc}"

    if not output.strip():
        return f"No definition found for symbol '{symbol}'."

    lines = output.split("\n")
    cleaned = [line.replace(repo_path + "/", "") for line in lines if line.strip()]
    return "\n".join(cleaned[:50])  # cap at 50 hits


# ── Tool Schemas (OpenAI function-calling format) ──────────────────────────────

CODE_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": (
                "List files in a directory of the repository. "
                "Use this to explore the structure before reading specific files. "
                "Supports optional glob pattern filtering."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path within the repo to list. Use '' for the root.",
                    },
                    "pattern": {
                        "type": "string",
                        "description": "Optional glob pattern to filter files, e.g. '*.py'.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read the contents of a file. Always prefer reading a specific line range "
                "with start_line and end_line to avoid overwhelming the context. "
                "Default reads up to 200 lines from start_line."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file within the repository.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "First line to read (1-indexed, inclusive).",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Last line to read (1-indexed, inclusive).",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": (
                "Search for a text pattern or keyword across the entire repository. "
                "Returns matching lines with surrounding context. "
                "Use this to locate where a concept, class, or function is used."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Text or basic regex pattern to search for.",
                    },
                    "file_pattern": {
                        "type": "string",
                        "description": "Optional glob to restrict search to certain files, e.g. '*.py'.",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_file_summary",
            "description": (
                "Read the first 60 lines of a file as a quick structural preview. "
                "Use this before read_file to decide if a file is relevant."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file within the repository.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_definition",
            "description": (
                "Find where a function, class, or symbol is defined in the repository. "
                "More targeted than search_code for locating definitions specifically."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "Name of the function, class, or variable to find.",
                    },
                },
                "required": ["symbol"],
            },
        },
    },
]
