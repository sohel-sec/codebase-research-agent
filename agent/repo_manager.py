"""
Manages cloning and updating of Git repositories to a local cache directory.

Design decisions:
- Repos are cached by a sanitised directory name derived from the URL.
- A clone is re-used if it already exists; we only `git pull` if the
  last fetch was more than STALE_THRESHOLD_HOURS ago, preventing
  unnecessary network calls on repeated questions about the same repo.
- GitPython is used for structured Git operations rather than shelling
  out, which gives cleaner error handling.
"""

import logging
import os
import re
import time
from pathlib import Path

import git
from django.conf import settings

logger = logging.getLogger(__name__)

STALE_THRESHOLD_SECONDS = 3600  # 1 hour — re-pull if older than this


def _url_to_dir_name(url: str) -> str:
    """Convert a repo URL to a safe filesystem directory name."""
    # e.g. https://github.com/tiangolo/fastapi → tiangolo__fastapi
    url = url.rstrip("/")
    name = re.sub(r"https?://[^/]+/", "", url)  # strip scheme + host
    name = re.sub(r"[^\w.-]", "__", name)
    return name[:200]  # guard against absurdly long names


class RepoManager:
    """Clone or update a repository and expose its local path."""

    def __init__(self, repo_url: str):
        self.repo_url = repo_url
        cache_dir = Path(settings.REPO_CACHE_DIR)
        cache_dir.mkdir(parents=True, exist_ok=True)
        dir_name = _url_to_dir_name(repo_url)
        self.local_path = str(cache_dir / dir_name)

    def prepare(self) -> str:
        """
        Ensure the repository is cloned and reasonably up-to-date.
        Returns the absolute local path to the repo root.
        """
        if os.path.isdir(self.local_path):
            self._update_if_stale()
        else:
            self._clone()
        return self.local_path

    # ── Private ────────────────────────────────────────────────────────────────

    def _clone(self):
        logger.info("Cloning %s → %s", self.repo_url, self.local_path)
        try:
            git.Repo.clone_from(
                self.repo_url,
                self.local_path,
                depth=1,          # shallow clone — saves bandwidth & disk
                single_branch=True,
            )
            logger.info("Clone complete: %s", self.local_path)
        except git.GitCommandError as exc:
            raise RuntimeError(
                f"Failed to clone {self.repo_url}: {exc}"
            ) from exc

    def _update_if_stale(self):
        fetch_head = Path(self.local_path) / ".git" / "FETCH_HEAD"
        if fetch_head.exists():
            age = time.time() - fetch_head.stat().st_mtime
            if age < STALE_THRESHOLD_SECONDS:
                logger.info(
                    "Repo %s is fresh (%.0fs old) — skipping pull", self.local_path, age
                )
                return

        logger.info("Pulling latest changes for %s", self.local_path)
        try:
            repo = git.Repo(self.local_path)
            origin = repo.remotes.origin
            origin.pull(depth=1)
        except git.GitCommandError as exc:
            # Non-fatal — we can still answer with the stale clone
            logger.warning("git pull failed (using stale clone): %s", exc)
