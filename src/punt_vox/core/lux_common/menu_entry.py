"""``MenuEntry`` -- a Lux menu item a vox surface registers, and its frame."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import Ok, OpError

__all__ = ["MenuEntry"]


@final
@dataclass(frozen=True, slots=True)
class MenuEntry:
    """The id a click carries back, the label shown, and the frame the click is for.

    ``frame_id`` is the raw id of the frame that the entry's scene is pushed into. It
    is named at registration for two reasons: the display brings a docked or covered
    window forward by it, and the Hub ties the click's launch to that window.

    All three fields are required non-empty, and construction refuses an entry
    missing any of them. An empty callback id matches no click, and an empty label
    shows a blank menu item. A click on an entry with no frame id can still open a
    closed window, but its launch is refused when the window is open.
    """

    callback_id: str
    label: str
    frame_id: str

    def __post_init__(self) -> None:
        """Refuse an entry with an empty callback id, label, or frame id."""
        missing = [
            name
            for name, value in (
                ("callback_id", self.callback_id),
                ("label", self.label),
                ("frame_id", self.frame_id),
            )
            if not value
        ]
        if missing:
            msg = f"menu entry needs a non-empty {', '.join(missing)}: {self!r}"
            raise ValueError(msg)

    def owns(self, callback_id: str) -> bool:
        """Answer whether a click carrying *callback_id* came from this entry."""
        return callback_id == self.callback_id

    async def register_on(self, client: LuxClient) -> Ok | OpError:
        """Register this entry for *client*'s session."""
        return await client.callback.register(
            self.callback_id, self.label, self.frame_id
        )
