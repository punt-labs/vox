"""A mic call on an install without sounddevice or PortAudio says so and frees its ID.

The standard install carries both, so their absence is an incomplete install:
``call_start`` answers an error frame marked ``incomplete_install`` that names
the missing part, and the call ID the request named is released for a retry
rather than refused later as already used.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from punt_vox.daemon.voice_agent.call_overrides import PCM_OUTPUT_ENV

from ._call_rpc import call_rpc
from .fakes import FakePlayback, FakeWorkers
from .test_call import _handlers

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.asyncio

_MISSING = (
    "the vox install is incomplete: the sounddevice package is missing"
    " (import of sounddevice halted; None in sys.modules); re-run install.sh"
)


async def test_a_mic_call_without_sounddevice_answers_an_incomplete_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A mic call checks for the key before it opens the microphone; with a
    # key present, only the missing sounddevice can refuse it.
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import raises
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path / "calls")
    call_id = str(uuid4())
    request: dict[str, object] = {
        "type": "call_start",
        "echo_control": "headset",
        "call_id": call_id,
    }

    first = await call_rpc(handlers, request)
    retry = await call_rpc(handlers, request)  # the ID was given back, not spent

    expected = {
        "type": "error",
        "message": _MISSING,
        "incomplete_install": True,
        "id": "r",
    }
    assert first == expected
    assert retry == expected
    assert list((tmp_path / "calls").iterdir()) == []
    status = await call_rpc(handlers, {"type": "call_status"})
    assert status["result"] == {"state": "idle"}


@pytest.mark.usefixtures("uninitializable_portaudio")
async def test_a_call_whose_portaudio_will_not_start_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # PortAudio loads but its initialization fails: the caller still gets a
    # reply, a device refusal, and nothing is reserved.
    monkeypatch.delenv(PCM_OUTPUT_ENV)  # the PortAudio output, as in production
    pcm = tmp_path / "in.pcm"
    pcm.write_bytes(bytes(640))
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path / "calls")
    request: dict[str, object] = {
        "type": "call_start",
        "script": [{"pcm_path": str(pcm)}],
        "call_id": str(uuid4()),
    }

    reply = await call_rpc(handlers, request)

    assert reply["type"] == "error"
    assert "PortAudio could not initialize" in str(reply["message"])
    assert "incomplete_install" not in reply
    assert not any((tmp_path / "calls").glob("*"))  # nothing reserved


async def test_a_scripted_call_checks_its_output_before_dialling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A scripted call opens no microphone, but plays the agent through
    # sounddevice; an install without it refuses the call undialled.
    monkeypatch.delenv(PCM_OUTPUT_ENV)  # the PortAudio output, as in production
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import raises
    pcm = tmp_path / "in.pcm"
    pcm.write_bytes(bytes(640))
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path / "calls")
    request: dict[str, object] = {
        "type": "call_start",
        "script": [{"pcm_path": str(pcm)}],
        "call_id": str(uuid4()),
    }

    first = await call_rpc(handlers, request)
    retry = await call_rpc(handlers, request)  # the ID was given back, not spent

    expected = {
        "type": "error",
        "message": _MISSING,
        "incomplete_install": True,
        "id": "r",
    }
    assert first == expected
    assert retry == expected
    assert not any((tmp_path / "calls").glob("*"))  # nothing reserved
