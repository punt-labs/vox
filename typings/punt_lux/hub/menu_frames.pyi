"""Type ``punt_lux.hub.menu_frames``: punt-lux 0.35 ships ``hub`` with no py.typed."""

from typing import Self, final

from punt_lux.kernel.connection_id import ConnectionId
from punt_lux.wire.model.session_callback import SessionCallback

__all__ = ["MenuFrames"]

@final
class MenuFrames:
    def __new__(cls, connection_id: ConnectionId) -> Self: ...
    @property
    def details(self) -> str: ...
    def of(self, callback: SessionCallback) -> str | None: ...
