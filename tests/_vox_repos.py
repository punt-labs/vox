"""Repositories laid out the way vox's enablement and guard tests need them."""

from __future__ import annotations

from typing import TYPE_CHECKING

from _git_sandbox import commit_all, git, init_repo

from punt_vox.core.gitignore_entry import VoxGitignore

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "init_repo_with_baseline",
    "parent_with_submodule_at",
    "repo_with_tracked_local_state",
]


def init_repo_with_baseline(tmp_path: Path) -> Path:
    """Create a real git repo with the TED-20 gitignore baseline committed."""
    git(tmp_path, "init", "--quiet", "--template=")
    git(tmp_path, "config", "user.email", "test@punt-labs.com")
    git(tmp_path, "config", "user.name", "Test")
    VoxGitignore(tmp_path).ensure()
    git(tmp_path, "add", ".gitignore")
    git(tmp_path, "commit", "-m", "Add gitignore baseline", "--quiet")
    return tmp_path


def repo_with_tracked_local_state(root: Path) -> Path:
    """Create a repo whose local vox directory holds a committed file."""
    repo = init_repo(root)
    tracked = repo / ".punt-labs" / "local" / "vox" / "notes.md"
    tracked.parent.mkdir(parents=True)
    tracked.write_text("keep me\n", encoding="utf-8")
    git(repo, "add", "-f", str(tracked))
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@punt-labs.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--quiet",
        "-m",
        "track local state",
    )
    return repo


def parent_with_submodule_at(tmp_path: Path) -> Path:
    """Return a checkout whose ``.punt-labs`` is a submodule tracking local vox files.

    The parent's index holds one gitlink for the submodule, not its files,
    and the parent's ignore rules cover ``.punt-labs/local/``.
    """
    source = repo_with_tracked_local_state(tmp_path / "source" / ".punt-labs")
    git(source, "mv", ".punt-labs/local", "local")
    (source / "local" / "vox" / "enabled").touch()
    commit_all(source)
    parent = init_repo(tmp_path / "parent")
    allow = ("-c", "protocol.file.allow=always")
    git(parent, *allow, "submodule", "add", "--quiet", str(source), ".punt-labs")
    VoxGitignore(parent).ensure()
    commit_all(parent)
    return parent
