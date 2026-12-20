"""The audio Programs domain: albums made by creation and played by playback.

Creation (:mod:`punt_vox.daemon.programs.creation`) makes an album's tracks and
writes each to the catalog as it lands. Playback reads only the catalog's
finished tracks. The two share nothing but the catalog on disk.
"""

from __future__ import annotations

from punt_vox.daemon.programs.part import Part, PartStatus
from punt_vox.daemon.programs.playback_policy import (
    COMPLETE,
    Advance,
    AdvanceResult,
    Complete,
    PlaybackPolicy,
)

__all__ = [
    "COMPLETE",
    "Advance",
    "AdvanceResult",
    "Complete",
    "Part",
    "PartStatus",
    "PlaybackPolicy",
]
