"""Refuse a path under a repository when a link stands anywhere along it."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["refuse_links"]


def refuse_links(root: Path, *paths: Path) -> None:
    """Refuse any of *paths* that would be written through a link below *root*.

    A checkout can plant ``.punt-labs -> ../outside`` or ``.claude -> outside``
    and have every file vox writes, and every lock it takes, land beyond the
    repository. Each path is walked from the repository root, one component at
    a time, and refused at the first that is a symlink. Components that do not
    exist yet are fine: nothing is created, so this runs before any write.

    Raises:
        ValueError: A component of a path below the repository root is a
            symlink, or a path is not below the root.
    """
    for path in paths:
        _refuse(root, path)


def _refuse(root: Path, path: Path) -> None:
    """Raise ``ValueError`` if a component of *path* below *root* is a link."""
    if not path.is_relative_to(root):
        msg = f"{path} is outside the repository {root}"
        raise ValueError(msg)
    walked = root
    for part in path.relative_to(root).parts:
        walked /= part
        if walked.is_symlink():
            msg = (
                f"{walked} is a symlink, so {path} would be written through "
                "it; refusing"
            )
            raise ValueError(msg)
