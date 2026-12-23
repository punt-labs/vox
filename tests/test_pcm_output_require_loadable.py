"""require_loadable loads what an output factory needs, before a call dials.

A call plays the agent through a PCM output; the PortAudio factory needs
``sounddevice`` and the PortAudio library. The launcher asks first, so an
install without them refuses the call undialled with the incomplete-install
message, rather than failing at the agent's first word.
"""

from __future__ import annotations

import logging
import sys

import pytest

from punt_vox.daemon.pcm_output import OutputPreflight, sounddevice_output_stream
from punt_vox.daemon.pcm_silent import SilentOutputStream
from punt_vox.daemon.sounddevice_import import IncompleteInstallError


def test_the_portaudio_output_without_sounddevice_is_an_incomplete_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import raises
    with pytest.raises(IncompleteInstallError, match="the sounddevice package"):
        OutputPreflight(sounddevice_output_stream).require_loadable()


@pytest.mark.usefixtures("uninitializable_portaudio")
def test_a_portaudio_that_will_not_start_is_a_device_refusal() -> None:
    # The library loaded, so the install is complete; the host's device stack
    # refused. An OSError is what every caller answers as a refused device.
    with pytest.raises(OSError, match="PortAudio could not initialize") as caught:
        OutputPreflight(sounddevice_output_stream).require_loadable()
    assert not isinstance(caught.value, IncompleteInstallError)
    assert "PaErrorCode -9999" in str(caught.value)


@pytest.mark.usefixtures("uninitializable_portaudio")
def test_a_portaudio_that_will_not_start_is_logged_with_its_cause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The client sees a refused device; vox.log keeps the traceback, so a
    # cause that is not the device stack can still be found.
    with pytest.raises(OSError):
        OutputPreflight(sounddevice_output_stream).require_loadable()
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert [r.getMessage() for r in errors] == [
        "PortAudio could not initialize: Error querying host APIs [PaErrorCode -9999]"
    ]
    assert errors[0].exc_info is not None


def test_another_output_needs_no_sounddevice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import would raise
    OutputPreflight(SilentOutputStream).require_loadable()
