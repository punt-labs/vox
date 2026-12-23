"""Real git repositories for tests, untouched by the caller's git environment.

A commit hook runs the suite with ``GIT_DIR``, ``GIT_INDEX_FILE`` and their
relatives pointing at the repository being committed.  A bare ``git init`` or
``git add`` inherits them and acts on that repository, not the test's, so every
git command here runs with those variables removed.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from _host_tools import GIT

__all__ = [
    "break_head",
    "clean_git_env",
    "commit_all",
    "corrupt_index",
    "git",
    "git_failure",
    "init_repo",
    "repo_with_bad_head",
    "repo_with_corrupt_index",
    "stale_gitfile",
]


def clean_git_env() -> dict[str, str]:
    """Return the environment with every ``GIT_*`` variable removed."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(repo: Path, *args: str) -> str:
    """Run ``git *args`` in *repo* and return its stdout; raise if it fails."""
    done = subprocess.run(
        [GIT, *args],
        cwd=repo,
        env=clean_git_env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout


def git_failure(root: Path, subcommand: str = r"\S+") -> re.Pattern[str]:
    """Match the error vox raises when git cannot answer in *root*.

    The pattern holds what vox owns: its own words, the subcommand, the
    resolved root, and that git's ``fatal:`` line is carried.  What git says
    after that differs between git versions, so it is not matched.
    """
    where = re.escape(str(root.resolve()))
    return re.compile(rf"git {subcommand} failed in {where}: fatal: \S")


def init_repo(root: Path) -> Path:
    """Create *root* (and parents) as an empty repository and return it."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "--quiet", "--template=")
    return root


def commit_all(repo: Path) -> Path:
    """Stage and commit everything in *repo*, ignored files excepted."""
    git(repo, "add", "--all")
    identity = ("-c", "user.name=Test", "-c", "user.email=test@punt-labs.com")
    git(repo, *identity, "-c", "commit.gpgsign=false", "commit", "-qm", "all")
    return repo


def break_head(repo: Path) -> Path:
    """Make *repo* unreadable to git by writing garbage over its ``HEAD``."""
    (repo / ".git" / "HEAD").write_text("not a ref\n", encoding="utf-8")
    return repo


def corrupt_index(repo: Path) -> Path:
    """Make *repo* unreadable to git by writing garbage over its index."""
    (repo / ".git" / "index").write_bytes(b"not an index")
    return repo


def repo_with_bad_head(root: Path) -> Path:
    """Create *root* as a repository whose ``HEAD`` git cannot read."""
    return break_head(init_repo(root))


def repo_with_corrupt_index(root: Path) -> Path:
    """Create *root* as a repository whose index git cannot read."""
    return corrupt_index(init_repo(root))


def stale_gitfile(root: Path) -> Path:
    """Create *root* as a linked worktree whose repository has been deleted."""
    root.mkdir(parents=True, exist_ok=True)
    gone = root.parent / "deleted-repository" / ".git" / "worktrees" / root.name
    (root / ".git").write_text(f"gitdir: {gone}\n", encoding="utf-8")
    return root
