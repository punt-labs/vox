"""Prove a directory is still the worker's own checkout before anything deletes it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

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

    __slots__ = ("_project", "_worktree")
    _project: Path
    _worktree: Path

    def __new__(cls, project: Path, worktree: Path) -> Self:
        """Hold the recorded project and the worktree path claimed to be its."""
        self = super().__new__(cls)
        self._project = project
        self._worktree = worktree
        return self

    def require(self, *, launched: bool = True) -> None:
        """Raise unless the path is the worker's own ``<id>/worktree`` checkout.

        The path may not pass through a symlink, and a directory with files
        needs a ``.git`` link into the recorded project. An empty directory
        holds nothing of anyone's.

        Raises:
            ValueError: If the path is not the worker's own checkout.
        """
        self._require_path()
        if self._worktree.exists() and any(self._worktree.iterdir()):
            self._require_link_into(launched=launched)

    def _require_path(self) -> None:
        """Refuse a path that passes through a symlink at its last two parts."""
        worktree = self._worktree
        owner = worktree.parent
        if (
            worktree.resolve() != owner.resolve() / worktree.name
            or owner.resolve() != owner.parent.resolve() / owner.name
        ):
            raise ValueError(f"not the worker's own worktree: {worktree}")

    def _require_link_into(self, *, launched: bool) -> None:
        """Refuse a non-empty directory whose ``.git`` link leaves the project.

        A failed launch's half-made directory may have no link yet; the
        debris check has already read what it holds.
        """
        link = self._worktree / ".git"
        if not launched and not link.exists():
            return
        if not self._link_target(link).is_relative_to(self._project.resolve()):
            raise ValueError(
                f"the checkout at {self._worktree} belongs to another repository; "
                "kept even with --force"
            )

    def _link_target(self, link: Path) -> Path:
        """Resolve where the ``.git`` link points, or refuse a directory with none."""
        if not link.is_file() or not link.read_text().startswith("gitdir:"):
            raise ValueError(
                f"the directory at {self._worktree} is not a checkout of "
                f"{self._project}; kept even with --force"
            )
        gitdir = link.read_text().removeprefix("gitdir:").strip()
        return (self._worktree / gitdir).resolve()
