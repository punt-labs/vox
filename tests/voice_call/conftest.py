"""Shared fixtures for the voice-call tests."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_agent.call_overrides import PCM_OUTPUT_ENV
from punt_vox.daemon.voice_call.brief_screen import BriefScreen


@pytest.fixture(autouse=True)
def silent_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Play calls through the silent device, as the call_e2e daemon does.

    The launcher refuses a call whose output cannot load, and a test host may
    have no PortAudio. A test about that refusal unsets the switch itself.
    """
    monkeypatch.setenv(PCM_OUTPUT_ENV, "silent")


@pytest.fixture
def screened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record each text the named-shape credential screen is asked about."""
    seen: list[str] = []
    real = BriefScreen.named_kind

    def counting(screen: BriefScreen) -> str | None:
        seen.append(screen._text)  # the screen's own held text
        return real(screen)

    monkeypatch.setattr(BriefScreen, "named_kind", counting)
    return seen
