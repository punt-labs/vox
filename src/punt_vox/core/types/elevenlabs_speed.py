"""What ElevenLabs does with a requested speech rate on one model."""

from __future__ import annotations

from typing import ClassVar, Self, final

__all__ = ["ElevenLabsSpeed"]


@final
class ElevenLabsSpeed:
    """Turn a percentage speech rate into the ``speed`` ElevenLabs applies.

    ElevenLabs reads ``voice_settings.speed`` as a multiplier from 0.7 to 1.2,
    where 1.0 leaves the voice's own pace alone. Only some models apply it:
    Eleven v3 and Eleven v4 accept the field and ignore it. A model not listed
    here is treated as one that ignores it, so a rate is never promised for a
    model the provider has not confirmed.
    """

    __slots__ = ("_applied", "_clamped", "_model", "_requested")

    MIN_PERCENT: ClassVar[int] = 70
    MAX_PERCENT: ClassVar[int] = 120
    NORMAL_PERCENT: ClassVar[int] = 100
    PROVIDER_DEFAULT_MODEL: ClassVar[str] = "eleven_v3"
    _SPEED_MODELS: ClassVar[frozenset[str]] = frozenset(
        {
            "eleven_multilingual_v2",
            "eleven_flash_v2_5",
            "eleven_turbo_v2_5",
            "eleven_turbo_v2",
            "eleven_monolingual_v1",
        }
    )

    _applied: int | None
    _clamped: bool
    _model: str
    _requested: int | None

    def __new__(cls, model: str | None, rate: int | None) -> Self:
        """Resolve *rate* (a percentage, or None for none asked) on *model*."""
        self = super().__new__(cls)
        self._model = model or cls.PROVIDER_DEFAULT_MODEL
        self._requested = rate
        self._applied = None
        self._clamped = False
        if rate is not None and self._model in cls._SPEED_MODELS:
            bounded = max(cls.MIN_PERCENT, min(cls.MAX_PERCENT, rate))
            self._clamped = bounded != rate
            if bounded != cls.NORMAL_PERCENT:
                self._applied = bounded
        return self

    @staticmethod
    def serves(provider: str | None) -> bool:
        """Whether *provider* names ElevenLabs, in any letter case."""
        return (provider or "").lower() == "elevenlabs"

    @property
    def supported(self) -> bool:
        """Whether the model applies a speech rate at all."""
        return self._model in self._SPEED_MODELS

    @property
    def clamped(self) -> bool:
        """Whether the requested rate fell outside what ElevenLabs applies."""
        return self._clamped

    @property
    def applied_rate(self) -> int | None:
        """The percentage that reaches ElevenLabs, or None when none does.

        None covers an unsupported model, no rate asked, and normal speed: in
        each the voice keeps its own pace, so the audio is the same.
        """
        return self._applied

    @property
    def speed(self) -> float | None:
        """The ``voice_settings.speed`` multiplier to send, or None to send none."""
        return None if self._applied is None else self._applied / 100

    def shortfall(self) -> str | None:
        """Say what differs from the request, or None when it was honored."""
        if self._requested is None:
            return None
        if not self.supported:
            return (
                f"ElevenLabs model {self._model} does not apply a speech rate;"
                f" the requested {self._requested}% was not used."
            )
        if self._clamped:
            return (
                f"ElevenLabs applies speech rates from {self.MIN_PERCENT}%"
                f" to {self.MAX_PERCENT}%; {self._requested}% was used"
                f" as {max(self.MIN_PERCENT, min(self.MAX_PERCENT, self._requested))}%."
            )
        return None

    def __repr__(self) -> str:
        """Return the constructor call that rebuilds this value."""
        return f"ElevenLabsSpeed({self._model!r}, {self._requested!r})"
