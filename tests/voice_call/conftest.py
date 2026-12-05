"""Shared fixtures for the voice-call tests."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.brief_screen import BriefScreen


@pytest.fixture
def screened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record each text the named-shape credential screen is asked about."""
    seen: list[str] = []
    real = BriefScreen.named_kind

    def counting(text: str) -> str | None:
        seen.append(text)
        return real(text)

    monkeypatch.setattr(BriefScreen, "named_kind", staticmethod(counting))
    return seen
