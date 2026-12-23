"""Advisory fields for successful speech replies."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from punt_vox.core.types.synthesis import SynthesisSpec


@final
class SpeechReply(WireReply):
    """Add provider advisories to audio replies."""

    __slots__ = ()

    async def audio(self, spec: SynthesisSpec, payload: dict[str, object]) -> None:
        """Send audio metadata, with an advisory if ElevenLabs ignored the rate."""
        await self.send({**payload, **spec.reply_fields()})
