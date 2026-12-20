"""What enablement needs from the checks that keep its writes in place.

:class:`~punt_vox.setup.enablement.RepoEnablement` depends on these, not on the
adapters that implement them: :class:`~punt_vox.core.gitignore_entry.VoxGitignore`
and :class:`~punt_vox.core.personal_target_guard.PersonalTargetGuard`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["GitignoreFile", "PersonalGuard"]


class GitignoreFile(Protocol):
    """The repository's ``.gitignore``, which must ignore vox's personal state."""

    @property
    def lock_path(self) -> Path:
        """Return the lock file held while ``.gitignore`` is rewritten."""
        ...

    def refuse_unwritable(self) -> None:
        """Raise ``ValueError`` when :meth:`ensure` would refuse; create nothing."""
        ...

    def ensure(self) -> bool:
        """Append the missing rules; return whether the file changed."""
        ...


class PersonalGuard(Protocol):
    """The check that every personal write stays ignored and untracked by git."""

    def verify(self, *targets: Path, afresh: bool = False) -> None:
        """Raise ``ValueError`` unless every target is safe for personal state."""
        ...

    def refuse_unfixable(self, *targets: Path) -> None:
        """Raise ``ValueError`` for what :meth:`verify` would refuse; write nothing."""
        ...

    def cover_locks(self, *locks: Path) -> None:
        """Ignore each sibling lock a writer takes beside a verified target."""
        ...

    def exclude_file(self) -> Path:
        """Return git's ``info/exclude``, the file personal ignore rules go in."""
        ...

    def verify_dir_untracked(self, target_dir: Path) -> None:
        """Raise ``ValueError`` if *target_dir* holds anything git or a user owns."""
        ...
