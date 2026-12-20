"""One request's reply channel: id-stamped sends and audit-logged rejections."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self

from punt_vox.core.log_sanitize import SANITIZER
from punt_vox.daemon._parse import safe_send
from punt_vox.daemon.rejection_reason import RejectionReason
from punt_vox.daemon.sounddevice_import import IncompleteInstallError
from punt_vox.daemon.wire_fault import SafeFault

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

__all__ = ["WireReply"]

logger = logging.getLogger(__name__)

_LOG_FIELD_LIMIT = 120


class WireReply:
    """A client reply channel bound to one request's socket and id.

    Every store handler -- record, play, fetch -- replies through this one
    object. :meth:`send` stamps the request id and survives a client that has
    already disconnected. Two audit-logged failure paths share one wire frame
    but classify the cause differently: :meth:`error` records a rejected client
    request at WARNING (a hostile record name, or a play/fetch ref that escapes
    the store or names no recording), while :meth:`fault` records a server-side
    operational failure at ERROR (synthesis or a store write broke). Both are
    greppable in vox.log instead of silent, while a clean disconnect stays a
    quiet end-of-request.
    """

    __slots__ = ("_request_id", "_websocket")

    _websocket: WebSocket
    _request_id: str

    def __new__(cls, websocket: WebSocket, request_id: str) -> Self:
        """Create a wire reply."""
        self = super().__new__(cls)
        self._websocket = websocket
        self._request_id = request_id
        return self

    @property
    def request_id(self) -> str:
        """Return the wire request id this channel stamps onto every frame."""
        return self._request_id

    async def send(self, payload: dict[str, object]) -> bool:
        """Send *payload* stamped with this request's id; False if the peer had gone.

        The id is stamped *last* so a payload that happens to carry an ``id`` key
        can never override the wire request id -- the stamp always wins.
        """
        return await safe_send(self._websocket, {**payload, "id": self._request_id})

    async def error(self, message: str | Exception) -> bool:
        """Audit a rejected CLIENT request with a fixed code and send its frame.

        A rejection means the daemon refused a malformed or hostile request --
        a hostile record name, a play/fetch ref that escapes the store or names
        no recording. For a server-side operational failure (synthesis or a
        store write broke) use :meth:`fault` instead, so the audit trail does
        not blame the client for a daemon-side error.

        *message* may embed private caller input, so only the exception type's
        fixed reason code reaches the log. The wire frame carries it verbatim. The
        rejection is logged even when the peer has gone, so the audit trail does
        not depend on the client still being there to receive the frame.
        """
        reason = RejectionReason.for_exception(message).value
        logger.warning("rejected op id=%r: %s", self._request_id, reason)
        return await self.send({"type": "error", "message": str(message)})

    async def refuse(self, exc: Exception) -> bool:
        """Answer a refused request: an incomplete install, else a rejection.

        The standard install carries every part voxd imports, so a missing one
        (an :class:`IncompleteInstallError`) is neither the client's doing nor
        a device condition: it is audited at ERROR and its frame is marked
        ``incomplete_install``, so a client (``vox doctor``, ``vox call``)
        reports a failure naming the missing part rather than a warning about
        the device. Its message names the part and the loader's reason with
        file names only (:meth:`IncompleteInstall.because` drops directories),
        and never caller input; the log also records the traceback and the
        chained cause with its full paths (a dlopen failure, say). It is an
        :class:`OSError`, so a handler that catches ``OSError`` hands it here
        with the rest; every other refusal is a rejection (:meth:`error`).
        """
        if not isinstance(exc, IncompleteInstallError):
            return await self.error(exc)
        logger.error(
            "incomplete install id=%r: %s", self._request_id, exc, exc_info=exc
        )
        return await self.send(
            {"type": "error", "message": str(exc), "incomplete_install": True}
        )

    async def fault(self, fault: SafeFault | BaseException) -> bool:
        """Audit a server-side OPERATIONAL failure at ERROR and send a safe frame.

        An exception is first made a :class:`SafeFault` from its own fields, so a
        caller passes what it caught and never builds the fault itself.

        A fault is a daemon-side error -- synthesis failed, a store write failed
        -- as opposed to :meth:`error`, which records a rejected client request.
        The audit classification differs from :meth:`error`, so a debugger reading
        vox.log sees a server fault logged as "operation failed", never mislabeled
        "rejected op".

        Unlike :meth:`error`, the wire frame does **not** carry the raw text: it
        sends :attr:`SafeFault.wire_message`, a relativized ``"path: reason"`` for
        an in-jail ``OSError`` or the generic ``"operation failed"``, so no
        absolute prefix (home + username) reaches the client. The raw
        :attr:`SafeFault.log_detail` -- the absolute path included -- is sanitized
        for log injection and written to the host-local vox.log alone, and logged
        even when the peer has gone.
        """
        if isinstance(fault, BaseException):
            fault = SafeFault.from_exception(fault)
        logger.error(
            "operation failed id=%r: %s",
            self._request_id,
            self._sanitize(fault.log_detail),
        )
        return await self.send({"type": "error", "message": fault.wire_message})

    async def reject_or_fault(self, exc: Exception) -> bool:
        """Route a domain failure to :meth:`error` or :meth:`fault` by its type.

        The one place the fault-vs-error taxonomy is decided for handlers whose
        boundary catches domain failures: a ``LookupError`` (a resolve that
        found nothing), an ``OSError`` (a filesystem fault, or the daemon's own
        config file without a closing fence) or a ``UnicodeDecodeError`` (that
        file not UTF-8 -- a ``ValueError`` by inheritance, but never the
        client's doing) is a server-side operational failure and audits as
        ``fault``, with the raw detail kept off the wire; everything else (a bad
        field, a lost-race guard, a backing refusal, an unknown worker) is a
        rejected client request and audits as ``error`` with its text verbatim.
        Centralising it here keeps every such handler classifying identically
        instead of drifting apart one boundary at a time.

        A handler whose not-found is a *client* rejection rather than an
        operational fault -- ``rec_remove``, where a ``FileNotFoundError`` means
        "names no recording", matching ``play``/``fetch`` -- must classify
        explicitly instead of using this helper.
        """
        if isinstance(exc, UnicodeDecodeError | LookupError | OSError):
            return await self.fault(exc)
        return await self.error(exc)

    @staticmethod
    def _sanitize(message: str) -> str:
        """Return *message* escaped by the shared log sanitizer and length-capped.

        The shared :data:`SANITIZER` neutralizes the injection surface (every
        C0/C1/DEL control and Unicode line separator); the cap is applied
        *after* escaping so it bounds the actual logged field, not the pre-escape
        input a padded-out probe could inflate. The ellipsis is counted inside
        the limit, so the returned string is never longer than the limit.
        """
        ellipsis = "..."
        escaped = SANITIZER.escape(message)
        if len(escaped) > _LOG_FIELD_LIMIT:
            return f"{escaped[: _LOG_FIELD_LIMIT - len(ellipsis)]}{ellipsis}"
        return escaped
