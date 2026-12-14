"""require_loadable loads what an output factory needs, before a call dials.

A call plays the agent through a PCM output; the PortAudio factory needs
``sounddevice`` and the PortAudio library. The launcher asks first, so an
install without them refuses the call undialled with the incomplete-install
message, rather than failing at the agent's first word.
"""

from __future__ import annotations

import sys

import pytest

from punt_vox.voxd.pcm_output import require_loadable, sounddevice_output_stream
from punt_vox.voxd.pcm_silent import SilentOutputStream
from punt_vox.voxd.sounddevice_import import IncompleteInstallError


def test_the_portaudio_output_without_sounddevice_is_an_incomplete_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import raises
    with pytest.raises(IncompleteInstallError, match="the sounddevice package"):
        require_loadable(sounddevice_output_stream)


@pytest.mark.usefixtures("uninitializable_portaudio")
def test_a_portaudio_that_will_not_start_is_a_device_refusal() -> None:
    # The library loaded, so the install is complete; the host's device stack
    # refused. An OSError is what every caller answers as a refused device.
    with pytest.raises(OSError, match="PortAudio could not initialize") as caught:
        require_loadable(sounddevice_output_stream)
    assert not isinstance(caught.value, IncompleteInstallError)
    assert "PaErrorCode -9999" in str(caught.value)


def test_another_output_needs_no_sounddevice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import would raise
    require_loadable(SilentOutputStream)
