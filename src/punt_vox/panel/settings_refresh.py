"""Reconcile the panel's confirmed settings with disk and the daemon."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.client_errors import VoxdRejectionError
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.selection_pick import SelectionPick
from punt_vox.panel.state import PanelState

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.panel.panel_settings import PanelSettings
    from punt_vox.panel.ports import PanelDaemonClient, SettingsStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RefreshNotices:
    """Notice policy for normal refresh or write-failure recovery."""

    success: PanelNotice
    unavailable: PanelNotice
    rejected: Callable[[str], PanelNotice]

    @classmethod
    def write_failure(cls, field: str) -> Self:
        """Keep the write failure visible alongside any daemon failure."""
        return cls(
            PanelNotice.write_failed(field),
            PanelNotice.write_failed_and_voxd_unavailable(field),
            lambda detail: PanelNotice.write_failed_and_voxd_rejected(field, detail),
        )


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
    _store: SettingsStore

    def __new__(
        cls,
        client: PanelDaemonClient,
        store: SettingsStore,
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
        changed = settings.replace_if_current(
            before,
            fresh,
            notice,
            refresh_notice=external
            or (failure is not None and not notices.success.is_present),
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
            notice = (
                notices.success
                if notices.success.is_present
                else PanelNotice.config_unreadable()
            )
            return before, notice, exc
        outcome = self._pick.read(fresh)
        if isinstance(outcome.fault, VoxdRejectionError):
            return before, notices.rejected(str(outcome.fault)), outcome.fault
        if outcome.fault is not None:
            return before, notices.unavailable, outcome.fault
        notice = notices.success if notices.success.is_present else outcome.notice
        return outcome.state, notice, None
