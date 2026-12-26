"""Keep the directories above a per-user state file private.

Per-user state must never be group/other-readable. Two forces fight that: the
process umask masks ``mkdir`` mode bits, and a directory that is already there
keeps whatever looser permissions it had. :func:`ensure_private_tree` forces the
mode on every directory it creates and on the file's own directory.
"""

from __future__ import annotations

import logging
from itertools import takewhile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ensure_private_tree"]

logger = logging.getLogger(__name__)

_DIR_MODE = 0o700  # private per-user directory


def ensure_private_tree(path: Path) -> None:
    """Create every missing directory above *path* at 0o700 and tighten its own.

    ``mkdir(mode=...)`` is masked by the umask, so a bare ``mkdir(parents=True)``
    can leave a freshly created state root (``~/.punt-labs``,
    ``~/.punt-labs/vox``) group/other-traversable on a fresh install. This
    creates the chain from the nearest existing ancestor down and tightens each
    *newly created* directory, so the whole hierarchy under which the file lives
    is private -- not just its immediate parent. The parent is re-tightened
    whether or not this call created it, since two peer processes race to create
    it and the loser must still find it 0o700.
    """
    parent = path.parent
    missing = list(takewhile(lambda d: not d.exists(), (parent, *parent.parents)))
    for directory in reversed(missing):
        directory.mkdir(mode=_DIR_MODE, exist_ok=True)
        _tighten(directory)
    _tighten(parent)


def _tighten(directory: Path) -> None:
    """Force *directory* to 0o700 where permitted.

    A directory another user owns in a shared setup cannot be changed. That is
    logged and never blocks the write: privacy here is defense in depth.
    """
    try:
        directory.chmod(_DIR_MODE)
    except OSError as exc:
        logger.debug("cannot tighten %s to 0o700: %s", directory, exc)
