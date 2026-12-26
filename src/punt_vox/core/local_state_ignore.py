"""Keep a config directory's local state out of its checkout's commits."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.personal_target_guard import PersonalTargetGuard

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ensure_local_state_ignored"]

logger = logging.getLogger(__name__)


def ensure_local_state_ignored(checkout: Path, own: Path) -> None:
    """Add vox's ignore rules unless git already ignores *own*'s ``vox.local.md``.

    *checkout* is the top of the Git checkout that holds *own*, a config
    directory, and it decides whether the file is ignored.  A rule that is
    missing goes in the ``.gitignore`` beside *own*'s ``.punt-labs``
    directory, where it covers that config and no other.

    Nothing is written unless git has said the file is not ignored: a
    repository git cannot read gets no rule.  A file the repository tracks is
    left alone too.  Git never reports a tracked file as ignored, so a rule
    would change nothing, and committing the file was the repository's choice.

    Raises:
        TrackedSpellingError: Git tracks the file only under another spelling,
            so no rule can be chosen for it.
        ValueError: Git could not answer, the ``.gitignore`` cannot be edited,
            or the file is still not ignored once the rules are there.  The
            message names the file or repository and the reason.
    """
    guard = PersonalTargetGuard(checkout)
    local = own / "vox.local.md"
    gitignore = own.parent.parent / ".gitignore"
    if guard.is_ignored(local):
        return
    if guard.is_tracked(local):
        logger.info("%s is tracked in git; no ignore rule added", local)
        return
    try:
        if VoxGitignore(gitignore.parent).ensure():
            logger.info("Added vox's ignore rules to %s", gitignore)
    except UnicodeDecodeError as exc:
        # The writer's reason already names the file.
        msg = f"{exc.reason}; vox won't edit it"
        raise ValueError(msg) from exc
    if not guard.is_ignored(local):
        msg = (
            f"{local} is still not ignored after adding rules to "
            f"{gitignore}; another ignore rule re-includes it"
        )
        raise ValueError(msg)
