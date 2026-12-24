"""The settings in force for a ``vox`` command, read from the daemon."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Self, final

from websockets.exceptions import WebSocketException

from punt_vox.cli.commands.shell_session import ShellSession
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.session_view import SessionView, ViewRequest

__all__ = ["ShellSettings"]

logger = logging.getLogger(__name__)


@final
class ShellSettings:
    """What voxd holds for the directory and session a command is run from."""

    __slots__ = ("_session",)

    # Everything a read of voxd can raise: its own errors, a websocket, the socket.
    FAULTS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)

    _session: ShellSession

    def __new__(cls) -> Self:
        """Read for the session this command's environment names, if any."""
        self = super().__new__(cls)
        self._session = ShellSession.from_environment()
        return self

    @property
    def session(self) -> str | None:
        """Return the session's ID; ``None`` in a plain shell."""
        return self._session.id

    def view(self) -> SessionView:
        """Return the notify level, speak mode and vibe in force here.

        Raises:
            VoxdConnectionError: If the daemon is unreachable.
            VoxdProtocolError: If the daemon rejects the request or answers with
                something unreadable.
        """
        request = ViewRequest(repo=str(Path.cwd()), session=self._session.id)
        return VoxClientSync().session_view(request)

    def known(self) -> SessionView | None:
        """Return :meth:`view`, or ``None`` when voxd cannot say, which is logged."""
        try:
            return self.view()
        except self.FAULTS as exc:
            logger.warning("settings unavailable: %s", exc)
            return None

    @staticmethod
    def shown(
        view: SessionView | None,  # None: voxd could not be asked.
    ) -> dict[str, object]:
        """Return *view* as a status reading shows it, unknown without voxd."""
        return SessionView.unknown_fields() if view is None else view.fields()
