"""The reasons voxd names when it ends a call are the four the wire documents."""

from __future__ import annotations

from typing import get_args

from punt_vox.daemon.voice_call.end_reason import EndReason


def test_the_end_reasons_are_the_four_voxd_names() -> None:
    assert get_args(EndReason.__value__) == (
        "stop",
        "daemon-shutdown",
        "max-duration",
        "connect-timeout",
    )
