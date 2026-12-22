"""A partial choice a client asks the daemon to apply: one field, or none."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon._parse import WireMessage

if TYPE_CHECKING:
    from punt_vox.core.voice_choice import VoiceChoice
    from punt_vox.daemon.voice_selection.cascade import Transition, VoiceCascade

__all__ = ["VoiceRequest"]


@final
class VoiceRequest:
    """At most one of a provider, a model or a voice; none reads the choice.

    An empty-string model is a real request (the model of a provider with
    none), so absence is kept distinct from ``""``.
    """

    __slots__ = ("_model", "_provider", "_voice")

    _provider: str | None  # None: the request does not name a provider.
    _model: str | None  # None: the request does not name a model.
    _voice: str | None  # None: the request does not name a voice.

    def __new__(
        cls,
        *,
        provider: str | None = None,  # None: absent from the request.
        model: str | None = None,  # None: absent from the request.
        voice: str | None = None,  # None: absent from the request.
    ) -> Self:
        """Create a request, refusing one that names more than one field.

        Raises:
            ValueError: If more than one of provider, model and voice is named.
        """
        if sum(field is not None for field in (provider, model, voice)) > 1:
            msg = "select_voice takes at most one of provider, model and voice"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._provider = provider
        self._model = model
        self._voice = voice
        return self

    @classmethod
    def from_wire(cls, msg: dict[str, object]) -> Self:
        """Read the three optional fields of a ``select_voice`` frame.

        Raises:
            ValueError: If a field is not a string, or more than one is named.
        """
        frame = WireMessage(msg)
        return cls(
            provider=frame.present_str("provider"),
            model=frame.present_str("model"),
            voice=frame.present_str("voice"),
        )

    @property
    def is_read(self) -> bool:
        """Return whether the request names no field and only reads the choice."""
        return self._provider is None and self._model is None and self._voice is None

    def transition(
        self, cascade: VoiceCascade, current: VoiceChoice, creds: frozenset[str]
    ) -> Transition:
        """Apply the one named field to *current* under *creds*."""
        if self._provider is not None:
            return cascade.set_provider(current, self._provider, creds)
        if self._model is not None:
            return cascade.set_model(current, self._model)
        if self._voice is not None:
            return cascade.set_voice(current, self._voice)
        return cascade.keep(current)
