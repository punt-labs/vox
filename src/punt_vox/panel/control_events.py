"""``ControlEvents`` -- what each control-topic event does to the panel."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_selection import PanelSelection
from punt_vox.panel.radio_control import MIC_MODE_SPEC, NOTIFY_SPEC
from punt_vox.panel.topics import PanelTopic
from punt_vox.panel.voice_preview import VoicePreview

if TYPE_CHECKING:
    import logging
    from collections.abc import Mapping

    from punt_vox.panel.panel_settings import PanelSettings
    from punt_vox.panel.ports import PanelDaemonClient, SettingsStore

__all__ = ["ControlEvents"]


@final
class ControlEvents:
    """Apply one control event to the held settings; answer the push it needs."""

    _selection: PanelSelection
    _voice_preview: VoicePreview
    _logger: logging.Logger
    __slots__ = ("_logger", "_selection", "_voice_preview")

    def __new__(
        cls,
        client: PanelDaemonClient,
        store: SettingsStore,
        repo: str | None,  # None: outside any repo, so the machine default.
        logger: logging.Logger,
    ) -> Self:
        """Apply events for the repo rooted at *repo*."""
        self = super().__new__(cls)
        self._selection = PanelSelection(client, repo)
        self._voice_preview = VoicePreview(client, store, logger)
        self._logger = logger
        return self

    def apply(
        self, settings: PanelSettings, topic: str, payload: Mapping[str, object]
    ) -> ControlPush:
        """Apply *topic*'s event to *settings*; an unknown topic changes nothing."""
        if topic == PanelTopic.NOTIFY:
            return settings.commit_notify(
                NOTIFY_SPEC.code_for_index(self._index(payload))
            )
        if topic == PanelTopic.MIC_MODE:
            return settings.commit_speak(
                MIC_MODE_SPEC.code_for_index(self._index(payload))
            )
        if topic == PanelTopic.VOICE:
            return self._selection.voice(settings, self._index(payload))
        if topic == PanelTopic.PROVIDER:
            return self._selection.provider(settings, self._index(payload))
        if topic == PanelTopic.MODEL:
            return self._selection.model(settings, self._index(payload))
        if topic == PanelTopic.VOICE_PREVIEW:
            return self._preview(settings)
        self._logger.warning("vox-panel: no handler for topic %r", topic)
        return ControlPush.NONE

    def _preview(self, settings: PanelSettings) -> ControlPush:
        """Play the held voice back; answer the push the notice band needs.

        :class:`~punt_vox.panel.voice_preview.VoicePreview` speaks the line
        and names the notice its outcome earns; this method only decides what
        that notice does to the band.

        A preview the caller just *heard* is the strongest evidence there is
        that voxd is reachable, so success clears any warning still standing
        -- otherwise a "voxd is unreachable" line outlives its own cause,
        contradicted by the audio that just played. Every outcome here says
        something, including the one where no voice is selected: a button
        press that changes nothing on screen reads as a broken panel.
        """
        voice = settings.snapshot().voice
        if voice is None:
            self._logger.info("vox-panel: no voice selected yet; preview skipped")
            settings.note(PanelNotice.no_voice_selected())
            return ControlPush.REFRESH
        return settings.note_preview(self._voice_preview.play(voice))

    @staticmethod
    def _index(payload: Mapping[str, object]) -> int:
        """Return the payload's int ``value``, or raise if it is missing/wrong-typed."""
        value = payload.get("value")
        if not isinstance(value, int) or isinstance(value, bool):
            msg = f"expected an int 'value' in the control payload, got {value!r}"
            raise TypeError(msg)
        return value
