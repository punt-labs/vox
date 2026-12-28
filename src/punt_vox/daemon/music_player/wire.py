"""The names the window and voxd use to talk to each other through lux.

The elements publish with them and :class:`LuxSubscription` subscribes and decodes
with them, so a rename can never leave one side behind.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

__all__ = [
    "ANCHOR_KEY",
    "CONTROL_KEY",
    "TAB_KEY",
    "MusicTab",
    "MusicTopic",
    "TransportControl",
]


class MusicTopic(StrEnum):
    """The lux pub-sub topics the window publishes and voxd subscribes to.

    Each carries what was clicked in its payload: ``PLAY`` the album row, under
    :data:`ANCHOR_KEY`, ``CONTROL`` the transport control, under
    :data:`CONTROL_KEY`, and ``TAB`` the tab, under :data:`TAB_KEY`.
    """

    PLAY = "music.play"
    CONTROL = "music.control"
    TAB = "music.tab"


class TransportControl(StrEnum):
    """The transport controls, named by what a click on each one does."""

    PREV = "prev"
    PAUSE = "pause"
    RESUME = "resume"
    NEXT = "next"


class MusicTab(StrEnum):
    """The window's tabs by id; the Music tab is always there and leftmost."""

    MUSIC = "music"
    PLAYING = "playing"


ANCHOR_KEY: Final = "anchor"
"""The ``music.play`` payload key holding the clicked row's ``key_column`` cell."""

CONTROL_KEY: Final = "value"
"""The ``music.control`` payload key holding the clicked region's id."""

TAB_KEY: Final = "tab_id"
"""The ``music.tab`` payload key holding the clicked tab's id."""
