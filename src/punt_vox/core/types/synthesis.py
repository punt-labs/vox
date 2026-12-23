"""Synthesis parameter bundle for TTS requests."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import ClassVar

from punt_vox.core.types.elevenlabs_speed import ElevenLabsSpeed
from punt_vox.core.types.voice_tuning import VoiceTuning

__all__ = ["DEFAULT_RATE", "SynthesisSpec"]

DEFAULT_RATE = 90
"""Client-side speech rate (percent) sent when a caller sets none.

voxd forwards an absent rate to the provider unchanged, and ElevenLabs, Polly,
and espeak all default to 100. Emitting 90 at the wire boundary keeps every
CLI, MCP, and hook path at the same 90% default speed.
"""


@dataclass(frozen=True, slots=True)
class SynthesisSpec:
    """Bundle the synthesis parameters that travel together across CLI, MCP, and voxd.

    All fields except ``once`` default to ``None`` (unset), which means
    "use the provider/session default."  Validation happens at the
    boundary via :meth:`validate`.
    """

    ELEVENLABS_VOICE_ID: ClassVar[re.Pattern[str]] = re.compile(r"[0-9a-zA-Z]{20}")

    voice: str | None = None
    language: str | None = None
    rate: int | None = None
    provider: str | None = None
    model: str | None = None
    tuning: VoiceTuning = field(default_factory=VoiceTuning)
    api_key: str | None = None
    vibe_tags: str | None = None
    # The root of the repo the request comes from: which held choice fills the
    # provider, model and voice the request leaves unset. Absent: the machine default.
    repo: str | None = None
    once: bool = False

    def __post_init__(self) -> None:
        # Normalize the voice name here so every synthesis surface -- CLI
        # ``vox say``/``record``, and the ``mic:unmute``/``mic:speak`` MCP
        # tools -- inherits the ``@``-tolerance from one choke point.
        object.__setattr__(self, "voice", self.normalize_voice(self.voice))

    @staticmethod
    def normalize_voice(name: str | None) -> str | None:
        """Return *name* with a stray leading ``@`` sigil and whitespace stripped.

        Slash-command help documents the bare form (``/unmute sarah``); a caller
        who types ``@sarah`` -- or whose Claude Code prompt kept an ``@``
        from mention-autocomplete -- still resolves to ``sarah``. A lone ``@`` or
        blank input carries no voice and returns ``None``.
        """
        return (name or "").strip().removeprefix("@").strip() or None

    def overridden_by(self, seg: Mapping[str, str]) -> SynthesisSpec:
        """Return this spec with a segment's voice, language and cue winning."""
        return replace(
            self,
            voice=seg.get("voice") or self.voice,
            language=seg.get("language") or self.language,
            vibe_tags=seg.get("vibe_tags") or self.vibe_tags,
        )

    def validate(self) -> None:
        """Validate speech rate and voice settings ranges.

        Raises:
            ValueError: If rate is nonpositive or a voice setting is out of range.
        """
        if self.rate is not None and self.rate <= 0:
            msg = f"rate must be greater than 0, got {self.rate}"
            raise ValueError(msg)
        self.tuning.validate()

    def reply_fields(self) -> dict[str, object]:
        """Return what a speech reply adds: what spoke, and a rate advisory."""
        fields = self.spoken_with()
        if self.rate not in (None, DEFAULT_RATE) and ElevenLabsSpeed.serves(
            self.provider
        ):
            shortfall = ElevenLabsSpeed(self.model, self.rate).shortfall()
            if shortfall is not None:
                fields["warning"] = shortfall
        return fields

    def audible(self) -> SynthesisSpec:
        """Return this spec with only the settings that change the audio.

        ElevenLabs applies a speech rate on some models and clamps it to a
        range; a rate it does not apply must not give the same audio a second
        cache entry. Other providers apply every rate, so they are unchanged.
        """
        if not ElevenLabsSpeed.serves(self.provider):
            return self
        return replace(self, rate=ElevenLabsSpeed(self.model, self.rate).applied_rate)

    def spoken_with(self) -> dict[str, object]:
        """Return the provider, model and voice this spec names, as reply fields.

        The daemon sends them in a speech reply once it has filled the spec, so a
        client that named none learns what actually spoke. Unset fields are left out.
        """
        named: dict[str, object | None] = {
            "provider": self.provider,
            "model": self.model,
            "voice": self.voice,
        }
        return {k: v for k, v in named.items() if v is not None}

    def to_client_kwargs(self) -> dict[str, object]:
        """Build a kwargs dict for ``VoxClientSync.synthesize`` / ``record``.

        Omits fields whose value is ``None`` so the client method
        receives only explicitly-set parameters.  ``rate`` is the exception:
        an unset rate is sent as :data:`DEFAULT_RATE` so the wire message
        always carries the 90% default speed. The
        ``once`` field is not a wire parameter here -- callers pass it
        separately to :meth:`VoxClientSync.synthesize`.
        """
        optional: dict[str, object | None] = {
            "voice": self.voice,
            "language": self.language,
            "provider": self.provider,
            "model": self.model,
            **self.tuning.wire(),
            "api_key": self.api_key,
            "vibe_tags": self.vibe_tags,
            "repo": self.repo,
            "rate": self.rate if self.rate is not None else DEFAULT_RATE,
        }
        return {k: v for k, v in optional.items() if v is not None}
