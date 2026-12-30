"""The scene-sink seams the receive leg drives: a quiet re-push, or a failure warning.

The player's *read* seam is :class:`~punt_vox.daemon.music_player.ports.PlayerService`
and its scene *sink* is
:class:`~punt_vox.daemon.music_player.ports.ScenePublisher`. This module adds the two
seams a *failed* click needs: :class:`FailurePresenter`, the sink an inbound event
drives when its ``apply`` raised, and :class:`ScenePresenter`, the union the
subscription holds so one object both repaints on demand and surfaces a click that
could not be applied. They live apart from ``ports`` so each module carries one
concern (PY-IC-6).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from punt_vox.daemon.programs.change_listener import ChangeListener

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.wire import MusicTab, TransportControl
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.nothing_to_play import PlayRefusal

__all__ = ["FailurePresenter", "ScenePresenter"]


@runtime_checkable
class FailurePresenter(Protocol):
    """The sink an inbound event drives when its apply could not run.

    The receive leg catches a click whose ``apply`` raised and sends the event a
    message (double dispatch), so each event names its own failure rather than the
    subscription branching on the topic (oo.md *Polymorphism Over Conditionals*).
    """

    def present_play_failure(self, album: AlbumId, reason: PlayRefusal) -> None:
        """Re-project the scene with a warning why ``album`` could not play."""
        ...

    def present_resolve_failure(self, anchor: str) -> None:
        """Re-project the scene with a warning that ``anchor`` names no album.

        The click carried a well-formed name but the catalog no longer holds it
        -- a vanished album, or a stale row-cache click. Parallel to
        :meth:`present_play_failure`, which names an already-resolved album that
        refused to play; here nothing resolved, so the warning names the anchor
        text the user clicked, not an album id.
        """
        ...

    def present_transport_failure(self, control: TransportControl) -> None:
        """Re-project the scene with a warning that ``control`` failed.

        For a fault only. A control the daemon merely refused, because nothing plays,
        is answered with a quiet repaint.
        """
        ...

    def present_unsaved_setting(self, warning: str) -> None:
        """Re-project the scene with voxd's ``warning`` about a changed setting.

        The change has taken effect; only saving it failed.
        """
        ...


@runtime_checkable
class ScenePresenter(ChangeListener, FailurePresenter, Protocol):
    """The receive leg's full scene sink: repaint, install, or warn.

    It unites the :class:`ChangeListener` quiet repaint with the
    :class:`FailurePresenter` warnings, so the subscription holds one object that
    both refreshes on demand and surfaces a click that could not be applied --
    plus :meth:`install`, the verb for the one moment that means "show the whole
    scene" rather than "the numbers in it changed": the user's menu click.
    """

    def frame_id(self) -> str:
        """Return the frame the scene lands in, which a menu click reopens."""
        ...

    async def install(self) -> None:
        """Project the scene and install it in full.

        The Music menu was clicked: the user asked to see the window. No other
        trigger installs -- not a change, not a hub handshake, not a restart --
        because only the user decides whether the window is on screen. Async only to
        satisfy this Protocol -- the concrete presenter never awaits here, so a
        session lease is never held up by an inline disk read.
        """
        ...

    def select_tab(self, tab: MusicTab) -> None:
        """Take the tab the user clicked and answer by naming it."""
        ...

    def reconnected(self) -> None:
        """Bring an open window up to date after lux was away."""
        ...

    def release_row(self) -> None:
        """Let the album row the user clicked be clicked again."""
        ...
