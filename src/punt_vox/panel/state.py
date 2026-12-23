"""``PanelState`` -- the panel's last confirmed settings.

Held by :class:`~punt_vox.panel.service.VoxPanelService` so a click's visible
answer never waits on a fresh read. The state is refreshed off the loop.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.panel_scene import PanelScene

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import VoiceTriple
    from punt_vox.panel.ports import SettingsSource

__all__ = ["PanelState"]


@final
@dataclass(frozen=True, slots=True)
class PanelState:
    """The settings snapshot the panel shows: notify, speak, voice engine, roster."""

    notify: str
    speak: str
    voice: str | None
    roster: tuple[str, ...]
    provider: str | None = None
    model: str | None = None

    @classmethod
    def empty(cls) -> Self:
        """Return the safe default held before the first successful read."""
        return cls(notify="n", speak="y", voice=None, roster=())

    @staticmethod
    def read(store: SettingsSource, *, choice: PanelState) -> PanelState:
        """Read notify and speak from config; keep the voice choice of *choice*.

        The provider, model and voice are not in the config: the daemon holds
        them, and :class:`~punt_vox.panel.selection_pick.SelectionPick` reads them.
        """
        cfg = store.read()
        return replace(choice, notify=cfg.notify, speak=cfg.speak)

    def with_notify(self, code: str) -> Self:
        """Return a copy with ``notify`` set to ``code``."""
        return replace(self, notify=code)

    def with_speak(self, code: str) -> Self:
        """Return a copy with ``speak`` set to ``code``."""
        return replace(self, speak=code)

    def with_provider(
        self,
        provider: str,
        *,
        roster: tuple[str, ...],
        model: str | None,
        voice: str | None,
    ) -> Self:
        """Return a copy with the supplied provider, model, voice, and roster.

        Store all fields even when the provider is unchanged: a refreshed roster can
        accompany the same provider. Model and voice names must be valid for that
        provider; None means no model or no available voice.
        """
        return replace(self, provider=provider, model=model, roster=roster, voice=voice)

    def draws_roster_for(self, triple: VoiceTriple) -> bool:
        """Say whether the voice list on screen already serves *triple*."""
        return (self.provider, self.model) == (
            triple.provider,
            triple.model or None,
        ) and triple.voice in self.roster

    def without_choice(self) -> Self:
        """Return a copy that holds no provider, model, voice or roster."""
        return replace(self, provider=None, model=None, voice=None, roster=())

    def scene(self) -> PanelScene:
        """Return this state as the scene it projects onto."""
        return PanelScene(self)
