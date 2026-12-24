"""The ``rec`` verbs that act on recordings already in the daemon's store."""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING, ClassVar, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync_protocol import SyncClient

__all__ = ["RecStore"]

# The daemon-transport faults every verb answers as a JSON error.
_DAEMON_ERRORS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)


@final
class RecStore:
    """List, play, fetch and delete recordings by their bare store id.

    An MCP caller is an agent, not a shell, so ``get`` returns the recording's
    bytes (base64) rather than writing a host file. In each verb the ref is
    ``None`` when the caller gave none, which every verb but ``list`` refuses.
    """

    __slots__ = ("_client_factory",)

    _client_factory: Callable[[], SyncClient]

    def __new__(cls, client_factory: Callable[[], SyncClient]) -> Self:
        """Reach the store through the daemon client *client_factory* returns."""
        self = super().__new__(cls)
        self._client_factory = client_factory
        return self

    @staticmethod
    def error(message: str) -> str:
        """Return a JSON error string."""
        return json.dumps({"error": message})

    def client(self) -> SyncClient:
        """Return a client of the daemon that owns the store."""
        return self._client_factory()

    def run(self, verb: str, ref: str | None) -> str:
        """Return *verb*'s JSON reply for recording *ref*, an error if unknown."""
        handler = self._VERBS.get(verb)
        if handler is None:
            return RecStore.error(f"unknown rec subcommand: {verb!r}")
        return handler(self, ref)

    def _list(self, _ref: str | None) -> str:
        """List the store's recordings as ``{"recordings": [{"id", "bytes"}]}``."""
        try:
            entries = self._client_factory().rec_list()
        except _DAEMON_ERRORS as exc:
            return RecStore.error(str(exc))
        rows = [{"id": e.name, "bytes": e.byte_count} for e in entries]
        return json.dumps({"recordings": rows})

    def _play(self, ref: str | None) -> str:
        """Play recording *ref* on the daemon host; return ``{"played": ref}``.

        A recording a live voice call dropped reports ``{"played": false, ...}``.
        """
        if ref is None:
            return RecStore.error("rec play requires ref")
        try:
            result = self._client_factory().play(ref)
        except (ValueError, *_DAEMON_ERRORS) as exc:
            return RecStore.error(str(exc))
        return json.dumps(result.played_fields(ref))

    def _get(self, ref: str | None) -> str:
        """Return recording *ref*'s bytes, base64-encoded, for the agent.

        The CLI ``rec get`` writes ``./<ref>`` to the caller's directory; an MCP
        caller is an agent with no such directory, so the bytes come back inline
        (base64) rather than landing on the daemon host's filesystem.
        """
        if ref is None:
            return RecStore.error("rec get requires ref")
        try:
            data = self._client_factory().fetch(ref)
        except (ValueError, *_DAEMON_ERRORS) as exc:
            return RecStore.error(str(exc))
        return json.dumps(
            {
                "id": ref,
                "bytes": len(data),
                "base64": base64.b64encode(data).decode(),
            }
        )

    def _remove(self, ref: str | None) -> str:
        """Delete recording *ref* from the store; return ``{"removed": ref}``."""
        if ref is None:
            return RecStore.error("rec remove requires ref")
        try:
            self._client_factory().rec_remove(ref)
        except (ValueError, *_DAEMON_ERRORS) as exc:
            return RecStore.error(str(exc))
        return json.dumps({"removed": ref})

    # An explicit literal of the class's own methods, never getattr-by-name.
    _VERBS: ClassVar[dict[str, Callable[[RecStore, str | None], str]]] = {
        "list": _list,
        "play": _play,
        "get": _get,
        "remove": _remove,
    }
