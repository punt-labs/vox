"""The recordings wire: fetch one recording, and decode paged listings."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.results import RecordingSummary
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.programs import JsonObject
from punt_vox.core.types.recording import RecordingFetchRequest

if TYPE_CHECKING:
    from punt_vox.client.exchange import VoxdExchange

__all__ = ["RecordingWire"]


@final
class RecordingWire:
    """The recordings frames: a fetch request, and a listing read page by page."""

    __slots__ = ("_exchange", "_timeout")
    _exchange: VoxdExchange
    _timeout: float

    def __new__(cls, exchange: VoxdExchange, *, timeout: float) -> Self:
        """Read listings from *exchange*, bounding the wait for each page."""
        self = super().__new__(cls)
        self._exchange = exchange
        self._timeout = timeout
        return self

    @staticmethod
    def fetch_request(ref: str) -> dict[str, object]:
        """Return a ``fetch`` frame for the recording *ref*, with a fresh id."""
        msg = RecordingFetchRequest(type="fetch", id=uuid.uuid4().hex[:12], ref=ref)
        return dict(msg)

    async def read_listing(self) -> tuple[RecordingSummary, ...]:
        """Collect a complete listing, bounding the wait for each page."""
        loop = asyncio.get_running_loop()
        rows: list[RecordingSummary] = []
        page = 0
        while True:
            frame = await self._exchange.recv_before(
                loop.time() + self._timeout, "recordings_page"
            )
            obj = JsonObject.coerce(frame, "rec_list")
            if obj.require_str("type") != "recordings_page" or (
                obj.require_int("page") != page
            ):
                raise VoxdProtocolError(f"expected recordings page {page}")
            rows.extend(map(RecordingWire._row, obj.require_list("entries")))
            if not obj.require_bool("more"):
                return tuple(rows)
            page += 1

    @staticmethod
    def _row(item: object) -> RecordingSummary:
        return RecordingSummary.from_wire(JsonObject.coerce(item, "rec_list.entries"))
