"""The audio Programs domain: albums made by creation and played by playback.

Creation (:mod:`punt_vox.voxd.programs.creation`) makes an album's tracks and
writes each to the catalog as it lands. Playback reads only the catalog's
finished tracks. The two share nothing but the catalog on disk.
"""

from __future__ import annotations

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import PartRef, ProgramName, Reason
from punt_vox.core.types.programs.mode import Mode
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.voxd.programs.part import Part, PartStatus
from punt_vox.voxd.programs.playback_policy import (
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
    "Format",
    "Mode",
    "NowPlaying",
    "Part",
    "PartRef",
    "PartStatus",
    "PlaybackPolicy",
    "ProgramName",
    "ProgramStatus",
    "Reason",
]
