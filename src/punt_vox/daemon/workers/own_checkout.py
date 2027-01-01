"""Prove a directory is still the worker's own checkout before anything deletes it.

With the repository gone, or its entry pruned, nothing else says what the
directory is. A path that was repurposed, or whose parent is a symlink now,
must not be deleted even when forced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["require_own_checkout", "surviving_repository"]


def require_own_checkout(
    project: Path, worktree: Path, *, launched: bool = True
) -> None:
    """Raise unless *worktree* is the worker's own ``<id>/worktree`` checkout.

    The path may not pass through a symlink, and a directory with files
    needs a ``.git`` link into the repository of the recorded *project*. An
    empty directory holds nothing of anyone's.

    Raises:
        ValueError: If the path is not the worker's own checkout.
    """
    _require_path(worktree)
    if worktree.exists() and any(worktree.iterdir()):
        _require_link_into(project, worktree, launched=launched)


def surviving_repository(project: Path, worktree: Path) -> Path:
    """Return where to run git for a checkout proven to be the worker's own.

    That is *project* while git can read it. A linked worktree that was deleted
    or pruned leaves the main repository, which the worker's ``.git`` link
    names. A submodule's link names its own repository, never its parent's. The
    path returned does not exist when no repository is left.

    Raises:
        ValueError: If a ``.git`` file names no directory.
    """
    if _git_directory(project).exists():
        return project
    for link in (worktree / ".git", project / ".git"):
        if link.is_file():
            named = _linked_directory(link)
            is_entry = named.parent.name == "worktrees"
            return named.parent.parent if is_entry else named
    return project / ".git"


def _git_directory(project: Path) -> Path:
    """Return where git keeps *project*'s own state, whether or not it exists.

    A linked worktree or a submodule has a ``.git`` file that names it.
    """
    own = project / ".git"
    return _linked_directory(own) if own.is_file() else own.resolve()


def _require_path(worktree: Path) -> None:
    """Refuse a path that passes through a symlink at its last two parts."""
    owner = worktree.parent
    if (
        worktree.resolve() != owner.resolve() / worktree.name
        or owner.resolve() != owner.parent.resolve() / owner.name
    ):
        raise ValueError(f"not the worker's own worktree: {worktree}")


def _require_link_into(project: Path, worktree: Path, *, launched: bool) -> None:
    """Refuse a non-empty directory whose ``.git`` link leaves the repository.

    A failed launch's half-made directory may have no link yet; the
    debris check has already read what it holds.
    """
    link = worktree / ".git"
    if not launched and not link.exists():
        return
    if not link.is_file():
        raise ValueError(
            f"the directory at {worktree} is not a checkout of "
            f"{project}; kept even with --force"
        )
    entries = _linked_directory(link).parent
    # A project that is still there says itself where its entries are.
    lost = not (project / ".git").exists()
    if entries != _worktree_entries(project) and not (
        lost and _is_entered(project, entries)
    ):
        raise ValueError(
            f"the checkout at {worktree} cannot be shown to belong to {project}, "
            "so it may be another repository's; kept even with --force"
        )


def _worktree_entries(project: Path) -> Path:
    """Return where the repository of *project* keeps its worktrees' entries.

    Git's layout alone gives the answer, so it holds when the repository is
    gone: a linked worktree's own entry is beside those of the others.
    """
    directory = _git_directory(project)
    beside = directory.parent
    linked = (project / ".git").is_file() and beside.name == "worktrees"
    return beside if linked else directory / "worktrees"


def _is_entered(project: Path, entries: Path) -> bool:
    """Return whether *entries* still names *project*, a linked worktree now gone."""
    return any(
        (entry.parent / entry.read_text().strip()).resolve()
        == project.resolve() / ".git"
        for entry in entries.glob("*/gitdir")
    )


def _linked_directory(link: Path) -> Path:
    """Resolve the directory that a ``.git`` file names, relative to the file."""
    text = link.read_text()
    if not text.startswith("gitdir:"):
        raise ValueError(f"{link} is not a git link; kept even with --force")
    return (link.parent / text.removeprefix("gitdir:").strip()).resolve()
