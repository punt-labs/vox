"""The window's tabs: the bar that draws them, and the one the user is on.

lux keeps the selected tab, and forgets it whenever a whole scene replaces the bar.
So every render names a tab, and the tab it names is the one voxd was last told of:
the user's own last click. Playback never moves the user to another tab.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, cast, final

from punt_vox.daemon.music_player.wire import MusicTab, MusicTopic

if TYPE_CHECKING:
    from collections.abc import Sequence

    from punt_lux.wire.operations import RenderRequest

__all__ = ["TabBar", "TabSelection"]

logger = logging.getLogger(__name__)

_BAR_ID: Final = "music.tabs"


@final
@dataclass(frozen=True, slots=True)
class TabBar:
    """The tabs in screen order, each with what it shows.

    Each tab has a constant label: lux refuses a patch to a label, and voxd takes a
    refusal to mean the window is gone. A count or a title belongs elsewhere.
    """

    tabs: tuple[tuple[MusicTab, tuple[dict[str, object], ...]], ...]

    def to_dict(self) -> dict[str, object]:
        """Return the bar, on its first tab until :class:`TabSelection` names one."""
        return {
            "kind": "tab_bar",
            "id": _BAR_ID,
            "active_tab": self.tabs[0][0].value,
            "tabs": [
                {
                    "id": tab.value,
                    "label": tab.value.capitalize(),
                    "children": list(children),
                }
                for tab, children in self.tabs
            ],
            "handlers": [{"event": "tab_changed", "publish": [MusicTopic.TAB.value]}],
        }


@final
class TabSelection:
    """The tab the user is on, as far as voxd knows."""

    __slots__ = ("_known", "_shown")
    _known: MusicTab
    # The tabs of the last scene sent. A report naming any other is a click on a
    # tab that has gone since, and says nothing about where the user is now.
    _shown: frozenset[MusicTab]

    def __new__(cls) -> Self:
        """Start on the leftmost tab, where lux starts too."""
        self = super().__new__(cls)
        self._known = MusicTab.MUSIC
        self._shown = frozenset({MusicTab.MUSIC})
        return self

    def report(self, tab: MusicTab) -> None:
        """Take lux's word that the user clicked ``tab``."""
        if tab in self._shown:
            self._known = tab
            return
        logger.debug(
            "music window: a click on the %s tab came after it had gone", tab.value
        )

    def name_in(self, request: RenderRequest) -> RenderRequest:
        """Return ``request`` naming the user's tab, as it is about to be sent.

        A known tab the scene no longer has is forgotten here, for good: otherwise
        the next album to start would bring the tab back and take the user to it.
        Deciding at the moment of sending, not when playback stops, keeps a user on
        the Playing tab when one album follows another before a scene goes out.
        """
        bar = next(e for e in request.elements if e["id"] == _BAR_ID)
        tabs = cast("Sequence[dict[str, object]]", bar["tabs"])
        self._shown = frozenset(MusicTab(str(tab["id"])) for tab in tabs)
        if self._known not in self._shown:
            self._known = MusicTab.MUSIC
        named = {**bar, "active_tab": self._known.value}
        elements = [named if e is bar else e for e in request.elements]
        return request.model_copy(update={"elements": elements})
