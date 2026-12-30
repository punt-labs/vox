"""Reconcile the panel's confirmed settings with disk and the daemon."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.selection_pick import SelectionPick
from punt_vox.panel.state import PanelState

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.panel.panel_settings import PanelSettings
    from punt_vox.panel.ports import PanelDaemonClient, SettingsSource
    from punt_vox.panel.selection_pick import PickOutcome

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RefreshNotices:
    """Notice policy for normal refresh or write-failure recovery."""

    success: PanelNotice
    unavailable: PanelNotice
    rejected: Callable[[str], PanelNotice]

    @classmethod
    def write_failure(cls, field: str, reason: str) -> Self:
        """Keep the write failure and its *reason* visible beside a daemon failure."""
        return cls(
            PanelNotice.write_failed(field, reason),
            PanelNotice.write_failed_and_voxd_unavailable(field, reason),
            lambda detail: PanelNotice.write_failed_and_voxd_rejected(
                field, reason, detail
            ),
        )

    def for_unreadable_config(self) -> PanelNotice:
        """Name the notice for a config file that could not be read."""
        return (
            self.success if self.success.is_present else PanelNotice.config_unreadable()
        )

    def for_read(self, outcome: PickOutcome) -> PanelNotice:
        """Name the notice for a daemon read: its fault, else success, else its own."""
        if outcome.fault is not None:
            return outcome.fault_notice(self.unavailable, self.rejected)
        return self.success if self.success.is_present else outcome.notice


_NORMAL_NOTICES = RefreshNotices(
    PanelNotice.silent(),
    PanelNotice.voxd_unavailable(),
    PanelNotice.voxd_rejected,
)


@final
class SettingsRefresh:
    """Read a snapshot and install it only while its predecessor is current."""

    __slots__ = ("_pick", "_store")
    _pick: SelectionPick
    _store: SettingsSource

    def __new__(
        cls,
        client: PanelDaemonClient,
        store: SettingsSource,
        repo: str | None,  # None: outside any repo, so the machine default.
    ) -> Self:
        """Bind the config and the daemon's choice for the repo rooted at *repo*."""
        self = super().__new__(cls)
        self._pick = SelectionPick.for_refresh(client, repo)
        self._store = store
        return self

    def refresh(
        self,
        settings: PanelSettings,
        notices: RefreshNotices = _NORMAL_NOTICES,
        *,
        external: bool = False,
    ) -> bool:
        """Read and compare-and-replace a snapshot using the caller's notices."""
        before = settings.snapshot()
        fresh, notice, failure = self._read(before, notices)
        if notices.success.is_present:
            # A write failure survives subsequent successful background reads.
            changed = settings.replace_if_current(before, fresh, notice)
        else:
            control = None if external else PanelNotice.silent()
            changed = settings.replace_if_current(
                before, fresh, control, refresh_notice=notice
            )
        if changed and failure is not None:
            logger.warning(
                "vox-panel: resync failed: %s", notice.message, exc_info=failure
            )
        return changed

    def _read(
        self, before: PanelState, notices: RefreshNotices
    ) -> tuple[PanelState, PanelNotice, Exception | None]:
        try:
            fresh = PanelState.read(self._store, choice=before)
        except (OSError, UnicodeDecodeError) as exc:
            return before, notices.for_unreadable_config(), exc
        outcome = self._pick.read(fresh)
        # Only the picker depends on voxd. A failed read must not discard
        # the modes just confirmed on disk, including an explicit mute.
        state = fresh if outcome.fault is not None else outcome.state
        return state, notices.for_read(outcome), outcome.fault
