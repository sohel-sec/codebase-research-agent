"""Tests for code exploration tools."""

import os
import tempfile
import pytest
from pathlib import Path


@pytest.fixture
def sample_repo(tmp_path):
    """Create a tiny fake repo tree for testing tools."""
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text(
        "def greet(name):\n    return f'Hello, {name}'\n\nclass MyService:\n    pass\n"
    )
    (tmp_path / "app" / "utils.py").write_text(
        "import os\n\ndef helper():\n    return 42\n"
    )
    (tmp_path / "README.md").write_text("# Sample Repo\nThis is a test.\n")
    (tmp_path / ".git").mkdir()  # simulate git dir (should be skipped)
    (tmp_path / ".git" / "config").write_text("[core]\n  bare = false\n")
    return str(tmp_path)


class TestListFiles:
    def test_lists_root_files(self, sample_repo):
        from agent.tools.code_tools import list_files
        result = list_files(sample_repo)
        assert "app/main.py" in result
        assert "app/utils.py" in result
        assert "README.md" in result

    def test_skips_git_directory(self, sample_repo):
        from agent.tools.code_tools import list_files
        result = list_files(sample_repo)
        assert ".git/config" not in result

    def test_glob_pattern_filter(self, sample_repo):
        from agent.tools.code_tools import list_files
        result = list_files(sample_repo, pattern="*.py")
        assert "main.py" in result
        assert "README.md" not in result

    def test_nonexistent_path(self, sample_repo):
        from agent.tools.code_tools import list_files
        result = list_files(sample_repo, path="nonexistent")
        assert "ERROR" in result


class TestReadFile:
    def test_reads_full_file(self, sample_repo):
        from agent.tools.code_tools import read_file
        result = read_file(sample_repo, "app/main.py")
        assert "def greet" in result
        assert "class MyService" in result

    def test_line_range(self, sample_repo):
        from agent.tools.code_tools import read_file
        result = read_file(sample_repo, "app/main.py", start_line=1, end_line=1)
        assert "def greet" in result
        assert "class MyService" not in result

    def test_nonexistent_file(self, sample_repo):
        from agent.tools.code_tools import read_file
        result = read_file(sample_repo, "app/missing.py")
        assert "ERROR" in result

    def test_includes_line_numbers(self, sample_repo):
        from agent.tools.code_tools import read_file
        result = read_file(sample_repo, "app/utils.py")
        assert "|" in result  # line number format: "    1 | import os"


class TestSearchCode:
    def test_finds_pattern(self, sample_repo):
        from agent.tools.code_tools import search_code
        result = search_code(sample_repo, "def greet")
        assert "main.py" in result
        assert "greet" in result

    def test_no_match(self, sample_repo):
        from agent.tools.code_tools import search_code
        result = search_code(sample_repo, "xyzzy_not_in_repo")
        assert "No matches found" in result

    def test_file_pattern_filter(self, sample_repo):
        from agent.tools.code_tools import search_code
        # Search for "import" only in .md files — should find nothing
        result = search_code(sample_repo, "import os", file_pattern="*.md")
        assert "No matches found" in result

    def test_short_query_rejected(self, sample_repo):
        from agent.tools.code_tools import search_code
        result = search_code(sample_repo, "x")
        assert "ERROR" in result


class TestFindDefinition:
    def test_finds_function(self, sample_repo):
        from agent.tools.code_tools import find_definition
        result = find_definition(sample_repo, "greet")
        assert "def greet" in result
        assert "main.py" in result

    def test_finds_class(self, sample_repo):
        from agent.tools.code_tools import find_definition
        result = find_definition(sample_repo, "MyService")
        assert "class MyService" in result

    def test_not_found(self, sample_repo):
        from agent.tools.code_tools import find_definition
        result = find_definition(sample_repo, "NonExistentSymbol")
        assert "No definition found" in result
