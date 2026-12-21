"""Choose where a call's caller audio comes from, once its output can play."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.conversation_mode.mic_audio_source import MicAudioSource
from punt_vox.daemon.pcm_output import OutputPreflight, sounddevice_output_stream
from punt_vox.daemon.voice_agent.call_overrides import CallOverrides
from punt_vox.daemon.voice_call.inputs import ScriptInput
from punt_vox.daemon.voice_call.mic_input import MicInput

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.contracts import CallInput

__all__ = ["CallAudio"]


@final
class CallAudio:
    """One call's start request, and the caller audio it asks for."""

    __slots__ = ("_msg",)
    _msg: dict[str, object]  # PY-TS-14: wire request; the input parsers narrow it.

    def __new__(cls, msg: dict[str, object]) -> Self:
        """Hold the ``call_start`` request the input is chosen from."""
        self = super().__new__(cls)
        self._msg = msg
        return self

    async def call_input(self) -> CallInput:
        """Return the scripted input when the request names a script, else the mic.

        Every call plays the agent, so an output that cannot load refuses the
        call first, before anything is reserved or dialled. The output is the
        one ``SystemPlaybackHost`` chose at boot, from the same switch.

        Raises:
            IncompleteInstallError: When the PortAudio output's sounddevice
                package or PortAudio library cannot be loaded.
            OSError: When PortAudio loads but will not initialize.
        """
        output = CallOverrides.pcm_output(sounddevice_output_stream)
        await asyncio.to_thread(OutputPreflight(output).require_loadable)
        if "script" in self._msg:
            return await asyncio.to_thread(ScriptInput.from_wire, self._msg["script"])
        return MicInput.from_wire(self._msg, MicAudioSource.with_portaudio())
