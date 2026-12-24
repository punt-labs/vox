"""A held choice for tests that build the daemon's speech handlers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from _voice_catalogue import FakeCatalogue

from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults
from punt_vox.daemon.voice_selection.store import SelectionStore

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

__all__ = ["HELD", "FixedChoice", "held_defaults", "use_fake_selector"]

# A held provider with no model or voice: it adds nothing to a request that names
# its own fields, so a test sees the spec it sent.
HELD: Final = VoiceTriple("elevenlabs", "", "")


@final
class FixedChoice:
    """Answer every read with one triple, and keep the repos it was asked for."""

    __slots__ = ("_seen", "_triple")

    _triple: VoiceTriple | None
    _seen: list[str | None]

    def __new__(cls, triple: VoiceTriple | None = HELD) -> Self:
        self = super().__new__(cls)
        self._triple = triple
        self._seen = []
        return self

    @property
    def seen(self) -> list[str | None]:
        """Return the repos asked for so far."""
        return self._seen

    def saved_for(self, repo: str | None) -> VoiceTriple | None:
        self._seen.append(repo)
        return self._triple

    def held_for(self, repo: str | None) -> VoiceSelection:
        self._seen.append(repo)
        if self._triple is None:
            return VoiceSelection(
                None, SelectionResult.nothing_usable, False, "no provider is usable"
            )
        return VoiceSelection(self._triple, SelectionResult.ok, False, "")

    def check_replacement(self, choice: VoiceTriple) -> None:
        raise AssertionError(f"a fixed choice never needs replacement: {choice}")


def held_defaults(triple: VoiceTriple | None = HELD) -> SpeechDefaults:
    """Return speech defaults that read *triple* (``None``: nothing is usable)."""
    return SpeechDefaults(FixedChoice(triple))


def use_fake_selector(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Make the daemon's selector read a fake catalogue, not this machine's keys."""
    monkeypatch.setattr(
        VoiceSelector,
        "installed",
        classmethod(
            lambda _cls: VoiceSelector(
                FakeCatalogue(), SelectionStore(directory / "selection.json")
            )
        ),
    )
