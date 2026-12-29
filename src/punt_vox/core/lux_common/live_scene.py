"""``LiveScene`` -- whether the user has a window open, and how to change what it shows.

Only the user decides whether a window is on screen. The window opens on the
user's menu click (:meth:`install`) and closes when the user ends its frame
(:meth:`close`). Nothing else opens it: no change signal, no hub handshake, no
lux or voxd restart. While it is closed every :meth:`plan` and :meth:`reassert`
puts nothing on the wire.

While it is open, :meth:`plan` compares the render just built against the one last
put out and answers with the cheapest push that is still correct: nothing at all
when the two renders are identical, a field patch when only values moved, a full
install when the element roster or the frame shell changed and no patch could
express it.

This class only decides.
:class:`~punt_vox.core.lux_common.live_window.LiveWindow` completes the pushes, and
sends an install that is not the user's click so that it creates no window.

``_previous`` is the whole open/closed state: the render believed on screen, or
``None`` when the window is closed. ``_confirmed`` is the render ``_previous``
replaced, kept so :meth:`retract` can step back to what luxd still holds when it
refuses a push.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.lux_common.scene_patch import SceneTree
from punt_vox.core.lux_common.scene_push import InstallScene, NoPush, PatchScene

if TYPE_CHECKING:
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.lux_common.scene_push import ScenePush

__all__ = ["LiveScene"]


@final
class LiveScene:
    """Hold the render on screen, if any, and plan the next push to it."""

    __slots__ = ("_confirmed", "_previous")
    # PY-TS-14: absence is the state itself -- ``None`` is "the window is closed",
    # the initial state and the one ``close`` returns to.
    _previous: RenderRequest | None
    # PY-TS-14: the render before the last claim, ``None`` when there was none.
    _confirmed: RenderRequest | None

    def __new__(cls) -> Self:
        """Create a live scene whose window is closed until the user opens it."""
        self = super().__new__(cls)
        self._previous = None
        self._confirmed = None
        return self

    @property
    def is_open(self) -> bool:
        """Return whether the user has the window open."""
        return self._previous is not None

    def plan(self, request: RenderRequest) -> ScenePush:
        """Return the cheapest push carrying ``request``; nothing while closed."""
        if (previous := self._previous) is None:
            return NoPush(request.scene_id)
        push = self._push_for(previous, request)
        self._confirmed, self._previous = previous, request
        return push

    def install(self, request: RenderRequest) -> ScenePush:
        """Open the window and install ``request`` in full -- the user's menu click."""
        self._confirmed, self._previous = self._previous, request
        return InstallScene(request)

    def reassert(self, request: RenderRequest) -> ScenePush:
        """Install ``request`` in full over an open window; nothing while closed.

        A correction, not an opening: every field is written again, so a widget
        that guessed a value the daemon then refused shows the real one.
        """
        if self._previous is None:
            return NoPush(request.scene_id)
        return self.install(request)

    def close(self) -> None:
        """Record the window closed; nothing reaches it until the user reopens it."""
        self._previous = None
        self._confirmed = None

    def retract(self) -> None:
        """Step back to the render luxd still holds after it refused a push.

        With nothing to step back to -- the push was the one to open the window --
        the window is closed: luxd opened none, and only the user's next click may
        put it on screen. A push luxd did not answer is not one to step back from,
        because it may have landed.
        """
        self._previous = self._confirmed
        self._confirmed = None

    @staticmethod
    def _push_for(previous: RenderRequest, request: RenderRequest) -> ScenePush:
        """Choose between installing, patching, and doing nothing for ``request``."""
        if not LiveScene._same_shell(previous, request):
            return InstallScene(request)
        current, before = SceneTree.of(request), SceneTree.of(previous)
        if not current.patchable_against(before):
            return InstallScene(request)
        patches = current.patches_against(before)
        if not patches:
            return NoPush(request.scene_id)
        return PatchScene(request, patches)

    @staticmethod
    def _same_shell(previous: RenderRequest, request: RenderRequest) -> bool:
        """Return whether the two renders share a frame shell a patch cannot move.

        The scene id, title, layout, and frame spec are installed with the tree and
        cannot be patched, so any difference in them is an install.
        """
        return (
            previous.scene_id == request.scene_id
            and previous.title == request.title
            and previous.layout == request.layout
            and previous.frame == request.frame
        )
