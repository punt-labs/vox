"""The ways one planned scene push completes: install, patch, resend, or nothing.

``show`` and ``update`` are not two spellings of one operation. ``show`` installs
the whole tree, which is what a user gesture -- clicking the menu entry that
opens the window -- asks for. ``update`` writes fields onto an installed tree
and touches frame, focus, and tab state not at all, which is what a refresh of a
window the user is already looking at asks for. Conflating them is what makes a
widget steal focus every time a number in it changes.

vox's ``show`` opens a window only when it carries the launch of a menu click, and
only :meth:`LiveScene.install` is that click. Lux then opens the window in the Room
where the user clicked. A window that is docked or covered is brought forward by the
display, which knows it by the frame registered with the menu entry. An open window
may also take a whole scene that no click asked for -- when a refresh changes its
frame shell or element roster, or as a correction that reasserts every field -- but
only as a :class:`RefreshWhole`, which first asks whether the window is there.

Each push knows how to complete itself, so the caller has no branch of its own:
:class:`InstallScene` awaits ``show``; :class:`PatchScene` awaits ``update`` and
returns luxd's refusal as it is -- never installing in its place, because a
background change must not open a window luxd no longer has. The caller marks the
window closed when the refusal is :data:`WINDOW_GONE` and pushes nothing more until
the next click; any other refusal is about a window that is on screen.
:class:`NoPush` awaits nothing at all,
which is the common case on a change signal that altered nothing the widget
shows.

``apply`` returns luxd's refusal or ``None`` for success, and never raises on a
refusal. A :class:`HubUnavailableError` *does* propagate: an absent display is the
caller's business, because the caller owns the client it has to drop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol, final

from punt_lux.wire.operations import OpError, UpdateRequest

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.lux_common.scene_patch import ScenePatchSet

__all__ = [
    "WINDOW_GONE",
    "InstallScene",
    "NoPush",
    "PatchScene",
    "RefreshWhole",
    "ScenePush",
]

# How luxd refuses a scene it does not have. Every other code is about a window that
# is on screen.
WINDOW_GONE: Final = "not_found"


class ScenePush(Protocol):
    """One planned push, knowing how to put itself on the wire (PY-DP-11).

    Structural only, deliberately not ``runtime_checkable``: nothing isinstances
    a push, and the decorator could not check this shape honestly if anything
    did -- it verifies member *names*, not that ``apply`` is a coroutine or that
    ``summary`` is a property, which is the whole contract here.
    """

    async def apply(self, client: LuxClient) -> OpError | None:
        """Complete the push; return luxd's refusal, or ``None`` on success.

        ``None`` is the documented success contract, not a swallowed failure --
        a refusal is returned for the caller to log, and an absent luxd raises
        :class:`HubUnavailableError` straight through.
        """
        ...

    @property
    def summary(self) -> str:
        """Return the one-line description of what this push put on the wire."""
        ...


@final
@dataclass(frozen=True, slots=True)
class InstallScene:
    """Install (or replace) the whole tree -- ``show``.

    Opens the window when the user has it closed; the display brings forward one that
    is docked.
    """

    request: RenderRequest

    async def apply(self, client: LuxClient) -> OpError | None:
        """Install the whole scene, returning luxd's refusal if it declined."""
        result = await client.scene.show(self.request)
        return result if isinstance(result, OpError) else None

    @property
    def summary(self) -> str:
        """Return the install line: the scene installed and how big it was."""
        return (
            f"installed {self.request.scene_id} scene "
            f"({len(self.request.elements)} elements)"
        )


@final
@dataclass(frozen=True, slots=True)
class RefreshWhole:
    """Send a whole scene that no user asked for, into an open window only.

    Some changes no patch can express, such as an element that comes or goes. For a
    window that luxd does not have, it can refuse vox's whole scene as ``rejected``,
    since no click's launch comes with it. That reads like a refusal about a window on
    screen, and the scene would be sent again without end. Only a patch is refused as
    :data:`WINDOW_GONE` whenever the window is gone, so one goes first, and then the
    scene stays unsent. A patch refused for another reason still found the window, and
    a whole scene is what mends one luxd could not draw.

    ``probe`` is the id of the text element that patch addresses, one the window
    shows in every scene.
    """

    install: InstallScene
    probe: str

    async def apply(self, client: LuxClient) -> OpError | None:
        """Ask whether the window is there, then send the scene; return a refusal."""
        request = self.install.request
        shown = next(e for e in request.elements if e["id"] == self.probe)
        check = UpdateRequest.parse(
            [{"id": self.probe, "set": {"content": shown["content"]}}]
        )
        gone = await client.scene.update(request.scene_id, check)
        if isinstance(gone, OpError) and gone.code == WINDOW_GONE:
            return gone
        return await self.install.apply(client)

    @property
    def summary(self) -> str:
        """Return the install line."""
        return self.install.summary


@final
@dataclass(frozen=True, slots=True)
class PatchScene:
    """Write the changed fields onto the installed tree, leaving the frame alone."""

    request: RenderRequest
    patches: ScenePatchSet

    async def apply(self, client: LuxClient) -> OpError | None:
        """Patch the installed scene, returning luxd's refusal if it declined.

        A refusal is returned as is and never answered with an install. After a
        lux restart the patch meets a scene luxd no longer holds and is refused;
        the window stays closed, and only the user's next menu click reopens it.
        """
        request = UpdateRequest.parse(self.patches.to_wire())
        result = await client.scene.update(self.request.scene_id, request)
        return result if isinstance(result, OpError) else None

    @property
    def summary(self) -> str:
        """Return the patch line: how many elements were written, and where."""
        return (
            f"patched {len(self.patches)} elements of the {self.request.scene_id} scene"
        )


@final
@dataclass(frozen=True, slots=True)
class NoPush:
    """The Null Object: the render is byte-identical, so nothing goes on the wire."""

    scene_id: str

    async def apply(self, client: LuxClient) -> OpError | None:
        """Do nothing and report success; the installed scene is already correct.

        The client goes untouched on purpose -- that is the whole point of the
        null push, and it is why a change signal that alters nothing the widget
        shows costs zero bytes on the wire.
        """
        _ = client
        return None

    @property
    def summary(self) -> str:
        """Return the quiet line: the scene was already what the render says."""
        return f"{self.scene_id} scene unchanged; nothing pushed"
