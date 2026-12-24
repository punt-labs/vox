"""The session a hook fired in, and what voxd holds for it."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.plugins.claude_code.nudge_hook import NudgeHook

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.core.hook_envelope import HookEnvelope

__all__ = ["HookSession"]

logger = logging.getLogger(__name__)


@final
class HookSession:
    """Ask voxd about the session and directory a hook payload names."""

    __slots__ = ("_client", "_cwd", "_id")

    _client: Callable[[], SyncClient]
    _cwd: Path | None  # None: the payload named no directory.
    _id: str

    def __new__(cls, client: Callable[[], SyncClient], envelope: HookEnvelope) -> Self:
        """Take the session and its directory from *envelope*."""
        self = super().__new__(cls)
        self._client = client
        self._cwd = None if envelope.cwd is None else Path(envelope.cwd)
        self._id = envelope.session_id
        return self

    def view(self) -> SessionView | None:
        """Return the settings in force; ``None`` when the hook must stay silent.

        That is when the directory has no vox settings, or voxd cannot say what
        they are. voxd plays every sound, so without it there is none to make.
        """
        try:
            request = ViewRequest(repo=str(self._start), session=self._id or None)
            view = self._client().session_view(request)
        except (ValueError, VoxdConnectionError, VoxdProtocolError) as exc:
            logger.warning("hook: settings unavailable, staying silent: %s", exc)
            return None
        if not view.configured:
            # DEBUG, not INFO: hooks are globally installed, so this fires on
            # every event in every non-vox repo -- noise at the default level.
            logger.debug("hook: no vox config for cwd; staying silent")
            return None
        if view.unreadable is not None:
            logger.warning("hook: settings file unreadable: %s", view.unreadable)
        return replace(view, repo_name=self._repo_name or view.repo_name)

    def count(self) -> NudgeHook:
        """Return the session's count of prompts toward the vibe reminder."""
        return NudgeHook(self._client, self._start, self._id)

    @property
    def _repo_name(self) -> str | None:
        """Return the name of the repo the session works in, from any worktree.

        ``None`` outside a repo. The settings may be inherited from a workspace
        above it, whose name is not the one to speak.
        """
        return ConfigStore.repo_name_at(self._cwd)

    @property
    def _start(self) -> Path:
        """Return the directory as an absolute path, the process's own by default."""
        return ConfigStore.start_at(self._cwd)
