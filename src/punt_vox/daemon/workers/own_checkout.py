"""Prove a directory is still the worker's own checkout before anything deletes it.

With the repository gone, or its entry pruned, nothing else says what the
directory is. A path that was repurposed, or whose parent is a symlink now,
must not be deleted even when forced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["require_own_checkout"]


def require_own_checkout(
    project: Path, worktree: Path, *, launched: bool = True
) -> None:
    """Raise unless *worktree* is the worker's own ``<id>/worktree`` checkout.

    The path may not pass through a symlink, and a directory with files
    needs a ``.git`` link into the recorded *project*. An empty directory
    holds nothing of anyone's.

    Raises:
        ValueError: If the path is not the worker's own checkout.
    """
    _require_path(worktree)
    if worktree.exists() and any(worktree.iterdir()):
        _require_link_into(project, worktree, launched=launched)


def _require_path(worktree: Path) -> None:
    """Refuse a path that passes through a symlink at its last two parts."""
    owner = worktree.parent
    if (
        worktree.resolve() != owner.resolve() / worktree.name
        or owner.resolve() != owner.parent.resolve() / owner.name
    ):
        raise ValueError(f"not the worker's own worktree: {worktree}")


def _require_link_into(project: Path, worktree: Path, *, launched: bool) -> None:
    """Refuse a non-empty directory whose ``.git`` link leaves the project.

    A failed launch's half-made directory may have no link yet; the
    debris check has already read what it holds.
    """
    if not launched and not (worktree / ".git").exists():
        return
    if not _link_target(project, worktree).is_relative_to(project.resolve()):
        raise ValueError(
            f"the checkout at {worktree} belongs to another repository; "
            "kept even with --force"
        )


def _link_target(project: Path, worktree: Path) -> Path:
    """Resolve where the ``.git`` link points, or refuse a directory with none."""
    link = worktree / ".git"
    if not link.is_file() or not link.read_text().startswith("gitdir:"):
        raise ValueError(
            f"the directory at {worktree} is not a checkout of "
            f"{project}; kept even with --force"
        )
    gitdir = link.read_text().removeprefix("gitdir:").strip()
    return (worktree / gitdir).resolve()
