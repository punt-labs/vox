"""``VoxPanelService`` -- the ``Vox`` menu entry a session owns.

Reads vox's current settings, applies a control change to the same config store
and daemon RPCs the CLI and MCP tool already use, and pushes the confirmed scene.
It follows the phases of :class:`punt_lux.applets.AppletService` (an ``entry``,
``prefetch``, ``acknowledge``, ``service``) without satisfying that protocol:
its ``acknowledge`` and ``service`` are coroutines over a ``LuxClient``, so
:class:`~punt_vox.panel.leg.VoxPanelLeg` drives it, along with the extra methods
the leg calls when a control event arrives.

The panel can handle menu and control events concurrently on worker threads.
:class:`~punt_vox.panel.panel_settings.PanelSettings` holds the confirmed
settings and notice and serializes their updates.

Reaching luxd is :class:`~punt_vox.panel.panel_push.PanelPush`'s job, not this
one's. The two verbs it exposes differ in intent rather than content:
:meth:`VoxPanelService.install_scene` shows the whole scene, and is reached only
from the ``Vox`` menu click; :meth:`VoxPanelService.push_scene` refreshes the
panel where it already sits, which is what the confirm push behind a click and
every control-change re-push want. Radio clicks take the refresh path: a ``show``
replaces the whole tree, where a patch leaves focus and tab state alone.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.lux_common import MenuEntry
from punt_vox.panel.control_events import ControlEvents
from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_push import PanelPush
from punt_vox.panel.panel_scene import PanelScene
from punt_vox.panel.panel_settings import PanelSettings
from punt_vox.panel.settings_refresh import RefreshNotices, SettingsRefresh

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from punt_lux.applets import ClickLatency
    from punt_lux.client import LuxClient

    from punt_vox.panel.ports import PanelDaemonClient, SettingsSource

logger = logging.getLogger(__name__)

__all__ = ["VoxPanelService"]

# The frame is the scene's own, so that a click on the entry brings its window forward
# and the click's launch is for that window.
_ENTRY = MenuEntry("vox-panel", "Vox", PanelScene.FRAME_ID)


@final
class VoxPanelService:
    """A session's Vox settings entry: read settings, apply a change, show the scene."""

    _refresh: SettingsRefresh
    _events: ControlEvents
    _settings: PanelSettings
    _push: PanelPush
    __slots__ = ("_events", "_push", "_refresh", "_settings")

    def __new__(
        cls,
        client: PanelDaemonClient,
        store: SettingsSource,
        repo: str | None = None,  # None: outside any repo, so the machine default.
    ) -> Self:
        """Create a vox panel service for the repo rooted at *repo*."""
        self = super().__new__(cls)
        # Settings follow the working directory, where *store* reads them; only the
        # voice selection is keyed by the repo's root.
        self._settings = PanelSettings(SettingsExchange.over(lambda: client))
        self._events = ControlEvents(client, repo, logger)
        self._refresh = SettingsRefresh(client, store, repo)
        self._push = PanelPush()
        return self

    @property
    def entry(self) -> MenuEntry:
        """The ``Vox`` menu entry this session registers, and whose clicks it serves."""
        return _ENTRY

    def prefetch(self) -> None:
        """Read settings once before any click, so the first click has some to show."""
        self._refresh.refresh(self._settings)

    async def acknowledge(self, client: LuxClient, latency: ClickLatency) -> None:
        """Install the held scene now -- the visible half of the click.

        This is the ``Vox`` menu entry answering, so showing the scene is the
        answer, not a side effect.
        """
        with latency.answering():
            await self.install_scene(client)

    async def service(self, client: LuxClient, latency: ClickLatency) -> None:
        """Re-read settings fresh and refresh the scene with the confirmed ones.

        A few milliseconds behind :meth:`acknowledge`, onto the same window it
        just showed -- so this refreshes rather than installing again.
        """
        with latency.stage("refreshed"):
            await asyncio.to_thread(self._refresh.refresh, self._settings)
        await self.push_scene(client)

    def scene(self) -> PanelScene:
        """Return the currently-held settings and notice as a scene."""
        return self._settings.scene()

    async def install_scene(self, client: LuxClient) -> None:
        """Open the panel with the held scene, the whole tree at once (a menu click)."""
        await self._push.install(client, self._settings.scene().render_request())

    async def end_scene(self, connect: Callable[[], LuxClient], frame_id: str) -> None:
        """Close the panel the user closed, removing its content."""
        await self._push.close(connect, frame_id)

    def resend_with(self, resend: Callable[[], None]) -> None:
        """Send a scene luxd missed again through ``resend``, which must not block."""
        self._push.resend_with(resend)

    def hurry_scene(self) -> None:
        """Send a scene luxd missed now: it is back."""
        self._push.hurry()

    async def lost_scene(self) -> None:
        """Send the held scene again later: no push of it could begin."""
        await self._push.lost()

    async def push_scene(self, client: LuxClient) -> bool:
        """Refresh the installed scene with the currently-held one.

        Returns:
            Whether luxd answered. A closed or unchanged panel is sent nothing.
        """
        return await self._push.refresh(client, self._settings.scene().render_request())

    async def correct_scene(self, client: LuxClient) -> bool:
        """Reinstall the held scene in full, snapping back an optimistic widget.

        Reached only after a control-change failure that a widget already
        applied client-side before voxd answered -- see
        :class:`~punt_vox.panel.panel_push.PanelPush` for why a diff-based
        refresh cannot express this correction. A panel the user has closed
        meanwhile stays closed.

        Returns:
            Whether luxd answered. A closed panel is sent nothing.
        """
        return await self._push.reassert(
            client, self._settings.scene().render_request()
        )

    def refresh(self, *, external: bool = False) -> bool:
        """Re-read settings from disk and voxd; note staleness if voxd is down."""
        return self._refresh.refresh(self._settings, external=external)

    async def reconcile(self) -> bool:
        """Check external settings for an installed panel; report if it needs a push."""
        if not self._push.has_confirmed_scene:
            return False
        return await asyncio.to_thread(self.refresh, external=True)

    def recover_from_write_failure(self, field: str, reason: str) -> None:
        """Re-sync from the real settings after a failed persist, and show *reason*."""
        self._refresh.refresh(
            self._settings, RefreshNotices.write_failure(field, reason)
        )

    def note_rejection(self, detail: str) -> None:
        """Flag the scene with voxd's refusal, keeping the last-known settings.

        Unlike :meth:`recover_from_write_failure` this does not re-sync:
        voxd has just proved it answers this session with a refusal, so a
        confirming read would either fail the same way or trade this
        specific reason for a generic one.
        """
        self._settings.note(PanelNotice.voxd_rejected(detail))

    def note_control_rejected(self, control: str) -> None:
        """Flag the scene with a control change that could not be applied.

        *control* is the control's human name, as
        :attr:`~punt_vox.panel.topics.PanelTopic.label` gives it. Reached
        from :class:`~punt_vox.panel.panel_runner.PanelRunner` when
        :meth:`apply_event` refuses an event, so the corrective reinstall
        that follows carries a reason instead of an unexplained revert.
        """
        self._settings.note(PanelNotice.control_rejected(control))

    def apply_event(self, topic: str, payload: Mapping[str, object]) -> ControlPush:
        """Apply one control-topic event; answer what kind of re-push it needs.

        A payload rejection (``TypeError``/``ValueError``), a value the store
        will not serialize (``ConfigValueError``), and a config-write failure
        (``OSError``) all propagate -- this method swallows none of them, so
        :class:`~punt_vox.panel.panel_runner.PanelRunner` can answer each.

        The three-way answer -- :attr:`~ControlPush.NONE`,
        :attr:`~ControlPush.REFRESH`, :attr:`~ControlPush.CORRECT` -- is not
        just "did the scene change": a provider, model or voice pick the daemon
        refuses leaves the confirmed settings where they were without raising.
        That refusal is still a widget the caller already updated
        optimistically and this service never confirmed, so it answers
        :attr:`~ControlPush.CORRECT` like every raising failure does -- a
        bare re-derived ``bool`` cannot tell that apart from a genuine no-op.
        """
        return self._events.apply(self._settings, topic, payload)
