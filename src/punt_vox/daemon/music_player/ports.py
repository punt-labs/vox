"""The structural ports the music player depends on: the daemon seam and the sink.

The player reads voxd's state through :class:`PlayerService` (status + catalog)
and hands each freshly projected scene to a :class:`ScenePublisher`. Both are
``Protocol``s (PY-TS-6) so a test drives the player with an in-memory fake service
and a fake publisher, and the daemon injects the real ``ProgramService`` and
``LuxScenePublisher`` at the composition root.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.daemon.music_player.window_look import WindowLook
    from punt_vox.daemon.music_player.wire import MusicTab
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlayerService", "ScenePublisher", "SceneWithLook"]

# A scene that is drawn once the look of the window is known: only the publisher talks
# to lux, and so only it can know that.
type SceneWithLook = Callable[[WindowLook], RenderRequest]


@runtime_checkable
class PlayerService(Protocol):
    """The read-only daemon seam the player projects onto a scene."""

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        """Read fresh status, optionally projecting only the user pause."""
        ...

    def catalog_albums(self) -> tuple[Album, ...]:
        """Return every saved album, newest first (the catalog list view)."""
        ...


@runtime_checkable
class ScenePublisher(Protocol):
    """A non-blocking sink the player hands each rendered scene to.

    Two verbs send a scene, because a push carries an intent as well as a tree. A
    refresh updates a window the user is already looking at and must leave its
    stacking order alone; an install opens the window and puts the whole scene on
    the wire, which only the user's menu click asks for.
    """

    @property
    def is_watched(self) -> bool:
        """Return whether the window is open and lux takes what is sent to it."""
        ...

    def submit(self, scene: SceneWithLook) -> None:
        """Accept the newest scene as a refresh, without blocking the caller."""
        ...

    def reinstall(self, scene: SceneWithLook) -> None:
        """Accept the newest scene as an install -- shown in full, not patched."""
        ...

    def select_tab(self, tab: MusicTab) -> None:
        """Accept that the user is on ``tab`` now, and name it to the window."""
        ...

    def reconnected(self) -> None:
        """Send now a scene that was lost while lux was away."""
        ...
