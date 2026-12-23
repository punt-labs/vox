"""Tests for :mod:`punt_vox.panel.state`."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, final

from punt_vox.panel.state import PanelState

if TYPE_CHECKING:
    from punt_vox.core.types.vox_config import VoxConfig


@final
class _FakeStore:
    """A minimal ``ConfigStore``-shaped double: one canned ``read()`` result."""

    def __init__(self, cfg: VoxConfig) -> None:
        self._cfg = cfg

    def read(self) -> VoxConfig:
        return self._cfg


def _config(provider: str | None = None, model: str | None = None) -> VoxConfig:
    from punt_vox.core.types.vox_config import VoxConfig

    return VoxConfig(
        notify="y",
        speak="y",
        vibe_mode="auto",
        voice="roger",
        provider=provider,
        model=model,
        vibe=None,
        vibe_tags=None,
    )


class TestEmpty:
    def test_safe_defaults(self) -> None:
        state = PanelState.empty()
        assert state.notify == "n"
        assert state.speak == "y"
        assert state.voice is None
        assert state.roster == ()
        assert state.provider is None
        assert state.model is None


class TestRead:
    def test_reads_notify_and_speak_from_config(self) -> None:
        state = PanelState.read(
            _FakeStore(_config(provider="elevenlabs")), choice=PanelState.empty()
        )
        assert (state.notify, state.speak) == ("y", "y")

    def test_keeps_the_choice_it_is_given_because_config_does_not_hold_it(
        self,
    ) -> None:
        held = PanelState.empty().with_provider(
            "openai", roster=("alloy",), model="tts-1", voice="alloy"
        )

        state = PanelState.read(_FakeStore(_config(provider="espeak")), choice=held)

        assert (state.provider, state.model, state.voice, state.roster) == (
            "openai",
            "tts-1",
            "alloy",
            ("alloy",),
        )


class TestWithFields:
    def test_with_notify_changes_only_notify(self) -> None:
        state = PanelState.empty().with_notify("c")

        assert state == replace(PanelState.empty(), notify="c")

    def test_with_speak_changes_only_speak(self) -> None:
        state = PanelState.empty().with_speak("n")

        assert state == replace(PanelState.empty(), speak="n")

    def test_with_provider_stores_every_field_even_for_the_same_provider(self) -> None:
        first = PanelState.empty().with_provider(
            "openai", roster=("alloy",), model="tts-1", voice="alloy"
        )

        again = first.with_provider(
            "openai", roster=("alloy", "nova"), model="tts-1", voice="nova"
        )

        assert (again.provider, again.model, again.voice, again.roster) == (
            "openai",
            "tts-1",
            "nova",
            ("alloy", "nova"),
        )
        assert (again.notify, again.speak) == (first.notify, first.speak)

    def test_with_provider_accepts_no_model_and_no_voice(self) -> None:
        state = PanelState.empty().with_provider(
            "espeak", roster=(), model=None, voice=None
        )

        assert (state.provider, state.model, state.voice) == ("espeak", None, None)
