"""CallAssembly builds each call from the daemon's shared services."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest

from punt_vox.daemon.voice_agent.session import Conversation
from punt_vox.daemon.voice_call.call_assembly import CallAssembly
from punt_vox.daemon.voice_call.call_services import CallServices
from punt_vox.daemon.voice_call.progress import ProgressEvents

from .fakes import FakePlayback, FakeSessions, FakeWorkers

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.voice_call.contracts import ProjectAllowlist


def _assembly(trace_dir: Path) -> CallAssembly:
    workers = FakeWorkers()
    services = CallServices(
        workers,
        cast("ProjectAllowlist", workers),
        cast("PlaybackQueue", FakePlayback()),
        FakeSessions(),
    )
    return CallAssembly(
        services,
        progress=ProgressEvents(),
        opener=Conversation.open,
        trace_dir=trace_dir,
    )


def test_prepare_makes_the_trace_directory(tmp_path: Path) -> None:
    trace_dir = tmp_path / "calls"

    _assembly(trace_dir).prepare()

    assert trace_dir.is_dir()


def test_a_call_that_left_no_handoff_has_none_to_read(tmp_path: Path) -> None:
    assembly = _assembly(tmp_path)
    assembly.prepare()

    with pytest.raises(ValueError, match="handoff"):
        assembly.stored_handoff(uuid4())
