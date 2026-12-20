"""The playlist advance strategy -- ``RotatePolicy``.

Realises the playlist ``PlaybackPolicy``: shuffle-advance the finished parts,
avoiding an immediate repeat when more than one Part is ready, and replaying the
sole Part when only one is. A playlist has no end, so it never returns
``COMPLETE``; a finite format (podcast/audiobook) supplies its own sequential
policy.
"""

from __future__ import annotations

import secrets
from typing import final

from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_policy import Advance, AdvanceResult

__all__ = ["RotatePolicy"]


@final
class RotatePolicy:
    """Choose the next playlist Part at random, avoiding an immediate repeat."""

    __slots__ = ()

    def next_part(self, pool: tuple[Part, ...], playing: Part | None) -> AdvanceResult:
        """Return a random Part other than ``playing`` (the sole Part replays).

        Raises ``ValueError`` on an empty pool -- ``SelectionPlayback.rotate``
        stops the cursor on an empty pool instead of asking, so this only fires
        on misuse.

        Raises:
            ValueError: If the candidate pool is empty.
        """
        if not pool:
            msg = "cannot rotate an empty pool"
            raise ValueError(msg)
        alternatives = tuple(part for part in pool if part != playing) or pool
        return Advance(secrets.choice(alternatives))
