"""``PanelSelection`` -- the provider, model and voice controls' commits."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.click_target import ClickTarget
from punt_vox.panel.selection_pick import SelectionPick

if TYPE_CHECKING:
    from punt_vox.panel.control_push import ControlPush
    from punt_vox.panel.panel_settings import PanelSettings
    from punt_vox.panel.ports import PanelDaemonClient

__all__ = ["PanelSelection"]


@final
class PanelSelection:
    """Ask the daemon for what a control picked; hold what it answers.

    A click carries a position in a list the user saw. Each commit resolves it
    against the settings it is given, sends the daemon one partial request, and
    installs the reply in the settings.
    """

    _pick: SelectionPick
    __slots__ = ("_pick",)

    def __new__(
        cls,
        client: PanelDaemonClient,
        repo: str | None,  # None: outside any repo, so the machine default.
    ) -> Self:
        """Commit picks for the repo rooted at *repo*."""
        self = super().__new__(cls)
        self._pick = SelectionPick(client, repo)
        return self

    def provider(self, settings: PanelSettings, index: int) -> ControlPush:
        """Ask for the provider at *index*; show the model and voice it chose."""
        shown = settings.snapshot()
        return settings.install_pick(
            self._pick.provider(ClickTarget(shown).provider(index), shown)
        )

    def model(self, settings: PanelSettings, index: int) -> ControlPush:
        """Ask for the model at *index*; show the voice the daemon chose."""
        shown = settings.snapshot()
        return settings.install_pick(
            self._pick.model(ClickTarget(shown).model(index), shown)
        )

    def voice(self, settings: PanelSettings, index: int) -> ControlPush:
        """Ask for the voice at *index*, keeping the provider and model."""
        shown = settings.snapshot()
        return settings.install_pick(
            self._pick.voice(ClickTarget(shown).voice(index), shown)
        )
