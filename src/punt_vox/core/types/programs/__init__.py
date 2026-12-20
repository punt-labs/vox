"""Neutral wire value types the voxd clients return and parse.

These are the format-general, importable-anywhere value objects that cross the
``voxd`` wire: the Program runtime status and its sub-views, the format/mode
enums, the ``ProgramName`` identity, the ``PromptSet`` generation input, the
command request/result DTOs, and the ``JsonObject`` deserialization helper.
They carry no I/O and no state-machine logic, so a thin client (and the daemon)
can name them without importing the Programs domain.
"""

from __future__ import annotations

from punt_vox.core.types.programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
    StartRequest,
)
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import PartRef, ProgramName, Reason
from punt_vox.core.types.programs.mode import Mode
from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.prompts import POOL_SIZE, PromptSet
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.types.programs.wire import JsonObject

__all__ = [
    "POOL_SIZE",
    "CommandOutcome",
    "Format",
    "JsonObject",
    "Mode",
    "NowPlaying",
    "PartRef",
    "PlaybackFault",
    "PlaybackFaultKind",
    "ProgramName",
    "ProgramStatus",
    "ProgramSummary",
    "PromptSet",
    "Reason",
    "SelectionRequest",
    "StartRequest",
]
