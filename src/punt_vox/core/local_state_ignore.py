"""Keep a config directory's local state out of its checkout's commits."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.personal_target_guard import PersonalTargetGuard

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["LocalStateIgnore"]

logger = logging.getLogger(__name__)


@final
class LocalStateIgnore:
    """Whether git ignores one config directory's ``vox.local.md``, and making it so.

    The checkout that holds the config decides whether the file is ignored.
    A rule that is missing goes in the ``.gitignore`` beside the config's
    ``.punt-labs`` directory, where it covers that config and no other.
    """

    __slots__ = ("_gitignore", "_guard", "_local")

    _gitignore: Path
    _guard: PersonalTargetGuard
    _local: Path

    def __new__(cls, checkout: Path, own: Path) -> Self:
        """Bind the top of the Git *checkout* and the config directory *own*."""
        self = super().__new__(cls)
        self._guard = PersonalTargetGuard(checkout)
        self._local = own / "vox.local.md"
        self._gitignore = own.parent.parent / ".gitignore"
        return self

    def ensure(self) -> None:
        """Add vox's ignore rules unless git already ignores the local state.

        Nothing is written unless git has said the file is not ignored: a
        repository git cannot read gets no rule.  A file the repository
        tracks is left alone too.  Git never reports a tracked file as
        ignored, so a rule would change nothing, and committing the file was
        the repository's choice.

        Raises:
            TrackedSpellingError: Git tracks the file only under
                another spelling, so no rule can be chosen for it.
            ValueError: Git could not answer, the ``.gitignore`` cannot be
                edited, or the file is still not ignored once the rules are
                there.  The message names the file or repository and the
                reason.
        """
        if self._guard.is_ignored(self._local):
            return
        if self._guard.is_tracked(self._local):
            logger.info("%s is tracked in git; no ignore rule added", self._local)
            return
        try:
            if VoxGitignore(self._gitignore.parent).ensure():
                logger.info("Added vox's ignore rules to %s", self._gitignore)
        except UnicodeDecodeError as exc:
            # The writer's reason already names the file.
            msg = f"{exc.reason}; vox won't edit it"
            raise ValueError(msg) from exc
        if not self._guard.is_ignored(self._local):
            msg = (
                f"{self._local} is still not ignored after adding rules to "
                f"{self._gitignore}; another ignore rule re-includes it"
            )
            raise ValueError(msg)
