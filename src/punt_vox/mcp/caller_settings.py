"""The settings voxd holds for the session making a ``mic`` call."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.mcp.current_caller import CurrentCaller

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.synthesis import SynthesisSpec

__all__ = ["CallerSettings"]

logger = logging.getLogger(__name__)


@final
class CallerSettings:
    """Read the notify level, speak mode and vibe the calling session goes by.

    Nothing is kept between calls: voxd holds the settings, so every call shows
    what any client last chose.
    """

    __slots__ = ("_caller", "_read")

    # Everything a read of voxd can raise: its own errors, a websocket, the socket.
    FAULTS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)

    _caller: CurrentCaller
    _read: Callable[[ViewRequest], SessionView]

    def __new__(
        cls, read: Callable[[ViewRequest], SessionView], caller: CurrentCaller
    ) -> Self:
        """Ask the daemon through *read*, for the session *caller* names."""
        self = super().__new__(cls)
        self._read = read
        self._caller = caller
        return self

    @classmethod
    def for_server(cls, read: Callable[[ViewRequest], SessionView]) -> Self:
        """Return the settings of a server's calls, with the caller they note."""
        return cls(read, CurrentCaller())

    @property
    def caller(self) -> CurrentCaller:
        """Return the caller these settings are read for."""
        return self._caller

    def view(self) -> SessionView | None:
        """Return the settings in force for the caller, read from voxd now.

        ``None`` when voxd cannot say, which is logged. A call that names no
        session sees its directory's own settings.
        """
        request = ViewRequest(
            repo=str(self._caller.directory), session=self._caller.session
        )
        try:
            return self._read(request)
        except self.FAULTS as exc:
            logger.warning("settings unavailable: %s", exc)
            return None

    def fields(self) -> dict[str, object]:
        """Return the settings as ``mic:status`` shows them, and what is wrong.

        Without voxd they are unknown. A call that names no session is said, so
        the directory's settings never pass for a session's own.
        """
        view = self.view()
        fields = SessionView.unknown_fields() if view is None else view.fields()
        if self._caller.unidentified is not None:
            fields["session_unidentified"] = self._caller.unidentified
        return fields

    def stamped(self, spec: SynthesisSpec) -> SynthesisSpec:
        """Return *spec* with the caller's repo and, where unset, its vibe tags.

        Without voxd the tags stay unset: the speech request that follows is what
        reports the outage. A call that names no session still speaks, in its
        directory's own vibe. Provider, model and voice are voxd's to fill.
        """
        view = self.view()
        tags = None if view is None else view.vibe.tags
        return SessionSpec.working_in(self._caller.directory, tags).fill(spec)
