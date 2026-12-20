"""Prove a directory is still the worker's own checkout before anything deletes it."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["OwnCheckout"]


@final
class OwnCheckout:
    """The proof that a recorded worktree path still belongs to its worker.

    With the repository gone, or its entry pruned, nothing else says what the
    directory is. A path that was repurposed, or whose parent is a symlink
    now, must not be deleted even when forced.
    """

    __slots__ = ()

    @staticmethod
    def require(project: Path, worktree: Path, *, launched: bool = True) -> None:
        """Raise unless the path is the worker's own ``<id>/worktree`` checkout.

        The path may not pass through a symlink, and a directory with files
        needs a ``.git`` link into the recorded project. An empty directory
        holds nothing of anyone's.

        Raises:
            ValueError: If the path is not the worker's own checkout.
        """
        OwnCheckout._require_path(worktree)
        if worktree.exists() and any(worktree.iterdir()):
            OwnCheckout._require_link_into(project, worktree, launched=launched)

    @staticmethod
    def _require_path(worktree: Path) -> None:
        """Refuse a path that passes through a symlink at its last two parts."""
        owner = worktree.parent
        if (
            worktree.resolve() != owner.resolve() / worktree.name
            or owner.resolve() != owner.parent.resolve() / owner.name
        ):
            raise ValueError(f"not the worker's own worktree: {worktree}")

    @staticmethod
    def _require_link_into(project: Path, worktree: Path, *, launched: bool) -> None:
        """Refuse a non-empty directory whose ``.git`` link leaves the project.

        A failed launch's half-made directory may have no link yet; the
        debris check has already read what it holds.
        """
        link = worktree / ".git"
        if not launched and not link.exists():
            return
        target = OwnCheckout._link_target(project, worktree, link)
        if not target.is_relative_to(project.resolve()):
            raise ValueError(
                f"the checkout at {worktree} belongs to another repository; "
                "kept even with --force"
            )

    @staticmethod
    def _link_target(project: Path, worktree: Path, link: Path) -> Path:
        """Resolve where the ``.git`` link points, or refuse a directory with none."""
        if not link.is_file() or not link.read_text().startswith("gitdir:"):
            raise ValueError(
                f"the directory at {worktree} is not a checkout of {project}; "
                "kept even with --force"
            )
        return (worktree / link.read_text().removeprefix("gitdir:").strip()).resolve()
