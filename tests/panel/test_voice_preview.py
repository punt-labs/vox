"""Tests for :mod:`punt_vox.panel.voice_preview`."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast, final

import pytest

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.state import PanelState
from punt_vox.panel.voice_preview import VoicePreview

if TYPE_CHECKING:
    from punt_vox.core.voice_target import VoiceTarget
    from punt_vox.panel.ports import PanelDaemonClient

_LOGGER = logging.getLogger("test.voice-preview")


@final
class _Daemon:
    """A daemon that records each synthesis, or raises *error* instead."""

    def __init__(self, error: Exception | None = None) -> None:
        # None: synthesis succeeds and is recorded.
        self._error = error
        self.spoken: list[tuple[str, SynthesisSpec | None]] = []

    def voices(self, provider: VoiceTarget) -> list[str]:
        raise NotImplementedError

    def synthesize(self, text: str, spec: SynthesisSpec | None = None) -> object:
        if self._error is not None:
            raise self._error
        self.spoken.append((text, spec))
        return {}


def _shown(provider: str | None, model: str | None = None) -> PanelState:
    state = PanelState.empty()
    if provider is None:
        return state
    return state.with_provider(provider, roster=("roger",), model=model, voice="roger")


def _preview(daemon: _Daemon) -> VoicePreview:
    return VoicePreview(cast("PanelDaemonClient", daemon), _LOGGER)


def test_a_heard_preview_answers_a_silent_notice() -> None:
    assert (
        _preview(_Daemon()).play("aria", _shown("elevenlabs")) == PanelNotice.silent()
    )


def test_the_preview_speaks_the_line_in_the_configured_provider() -> None:
    daemon = _Daemon()

    _preview(daemon).play("aria", _shown("elevenlabs"))

    assert daemon.spoken == [
        ("This is my voice.", SynthesisSpec(voice="aria", provider="elevenlabs"))
    ]


def test_an_unreachable_voxd_answers_unavailable() -> None:
    daemon = _Daemon(VoxdConnectionError("voxd unreachable"))

    assert (
        _preview(daemon).play("aria", _shown("elevenlabs"))
        == PanelNotice.voxd_unavailable()
    )


def test_an_undeclared_provider_is_refused_before_voxd_is_asked() -> None:
    daemon = _Daemon()

    notice = _preview(daemon).play("aria", _shown(None))

    assert (notice.is_present, daemon.spoken) == (True, [])


@pytest.mark.parametrize(
    ("daemon", "provider"),
    [
        (_Daemon(VoxdConnectionError("voxd unreachable")), "elevenlabs"),
        (_Daemon(), None),
    ],
    ids=["unreachable", "refused"],
)
def test_a_failed_preview_warns_under_the_injected_logger(
    caplog: pytest.LogCaptureFixture, daemon: _Daemon, provider: str | None
) -> None:
    with caplog.at_level(logging.WARNING, logger=_LOGGER.name):
        _preview(daemon).play("aria", _shown(provider))

    assert [(r.name, r.levelno) for r in caplog.records] == [
        (_LOGGER.name, logging.WARNING)
    ]


def test_a_real_bug_propagates() -> None:
    with pytest.raises(RuntimeError, match="boom"):
        _preview(_Daemon(RuntimeError("boom"))).play("aria", _shown("elevenlabs"))
