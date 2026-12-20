"""Tests for ``TrackEnd.leaves_cursor`` -- which stops make the loop hold the cursor."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.mpv_event import EndFileReason
from punt_vox.daemon.programs.track_end import TrackEnd


@pytest.mark.parametrize(
    ("end", "leaves_cursor"),
    [
        (TrackEnd(interrupted=True, reason=None), True),
        (TrackEnd(interrupted=False, reason=EndFileReason.CRASHED), True),
        (TrackEnd(interrupted=False, reason=EndFileReason.EOF), False),
        (TrackEnd(interrupted=False, reason=EndFileReason.ERROR), False),
        (TrackEnd(interrupted=False, reason=None), False),
    ],
    ids=["interrupted", "crashed", "eof", "error", "no-reason"],
)
def test_leaves_cursor(end: TrackEnd, leaves_cursor: bool) -> None:
    assert end.leaves_cursor is leaves_cursor
