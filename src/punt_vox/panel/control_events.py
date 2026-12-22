"""``ControlEvents`` -- what each control-topic event does to the panel."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_selection import PanelSelection
from punt_vox.panel.radio_control import MIC_MODE_SPEC, NOTIFY_SPEC
from punt_vox.panel.topics import PanelTopic
from punt_vox.panel.voice_preview import VoicePreview

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Mapping

    from punt_vox.panel.panel_settings import PanelSettings
    from punt_vox.panel.ports import PanelDaemonClient

    type ControlHandler = Callable[[PanelSettings, Mapping[str, object]], ControlPush]

__all__ = ["ControlEvents"]


@final
class ControlEvents:
    """Apply one control event to the held settings; answer the push it needs."""

    _logger: logging.Logger
    _handlers: Mapping[str, ControlHandler]
    __slots__ = ("_handlers", "_logger")

    def __new__(
        cls,
        client: PanelDaemonClient,
        repo: str | None,  # None: outside any repo, so the machine default.
        logger: logging.Logger,
    ) -> Self:
        """Apply events for the repo rooted at *repo*."""
        self = super().__new__(cls)
        selection = PanelSelection(client, repo)
        preview = VoicePreview(client, logger)
        self._logger = logger
        self._handlers = {
            PanelTopic.NOTIFY: self._notify,
            PanelTopic.MIC_MODE: self._mic_mode,
            PanelTopic.VOICE: self._indexed(selection.voice),
            PanelTopic.PROVIDER: self._indexed(selection.provider),
            PanelTopic.MODEL: self._indexed(selection.model),
            PanelTopic.VOICE_PREVIEW: lambda settings, _: settings.preview(
                preview.play
            ),
        }
        return self

    def apply(
        self, settings: PanelSettings, topic: str, payload: Mapping[str, object]
    ) -> ControlPush:
        """Apply *topic*'s event to *settings*; an unknown topic changes nothing."""
        handler = self._handlers.get(topic)
        if handler is None:
            self._logger.warning("vox-panel: no handler for topic %r", topic)
            return ControlPush.NONE
        return handler(settings, payload)

    @staticmethod
    def _notify(settings: PanelSettings, payload: Mapping[str, object]) -> ControlPush:
        return settings.commit_notify(
            NOTIFY_SPEC.code_for_index(ControlEvents._index(payload))
        )

    @staticmethod
    def _mic_mode(
        settings: PanelSettings, payload: Mapping[str, object]
    ) -> ControlPush:
        return settings.commit_speak(
            MIC_MODE_SPEC.code_for_index(ControlEvents._index(payload))
        )

    @staticmethod
    def _indexed(
        pick: Callable[[PanelSettings, int], ControlPush],
    ) -> ControlHandler:
        """Return a handler that reads the click's index and hands it to *pick*."""

        def handle(
            settings: PanelSettings, payload: Mapping[str, object]
        ) -> ControlPush:
            return pick(settings, ControlEvents._index(payload))

        return handle

    @staticmethod
    def _index(payload: Mapping[str, object]) -> int:
        """Return the payload's int ``value``, or raise if it is missing/wrong-typed."""
        value = payload.get("value")
        if not isinstance(value, int) or isinstance(value, bool):
            msg = f"expected an int 'value' in the control payload, got {value!r}"
            raise TypeError(msg)
        return value
