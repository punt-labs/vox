"""Tests for the panel's preview request resolution."""

from __future__ import annotations

import logging

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.preview_request import PreviewRequest
from punt_vox.panel.state import PanelState

_LOGGER = logging.getLogger(__name__)


def test_preview_resolves_the_requested_voice_with_the_shown_provider() -> None:
    shown = PanelState.empty().with_provider(
        "elevenlabs", roster=("roger",), model=None, voice="roger"
    )

    assert PreviewRequest.resolve(shown, "aria", _LOGGER) == SynthesisSpec(
        voice="aria", provider="elevenlabs"
    )


def test_preview_names_the_shown_model() -> None:
    shown = PanelState.empty().with_provider(
        "openai", roster=("alloy",), model="tts-1-hd", voice="alloy"
    )

    assert PreviewRequest.resolve(shown, "nova", _LOGGER) == SynthesisSpec(
        voice="nova", provider="openai", model="tts-1-hd"
    )


def test_preview_with_no_provider_shown_points_to_the_provider_menu() -> None:
    notice = PreviewRequest.resolve(PanelState.empty(), "aria", _LOGGER)

    assert isinstance(notice, PanelNotice)
    assert notice.message.startswith("⚠ pick a provider from the Provider menu")
