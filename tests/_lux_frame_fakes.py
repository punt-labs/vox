"""A LuxClient stand-in whose ``frame.remove`` refuses, shared by the close tests.

The Music publisher's ``end`` and the panel's ``close`` both remove the content
of a frame the user closed, and both log a refused removal by its code. Their
tests drive that refusal through this one fake rather than a copy each.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_lux.wire.operations import Ok, OpError


@final
class RefusingFrames:
    """The frame verbs: ``remove`` answers with the refusal it was given."""

    __slots__ = ("_refusal",)
    _refusal: OpError

    def __new__(cls, refusal: OpError) -> Self:
        """Create frame verbs that refuse every removal with ``refusal``."""
        self = super().__new__(cls)
        self._refusal = refusal
        return self

    async def remove(self, frame_id: str) -> Ok | OpError:
        """Refuse the removal of ``frame_id``."""
        return self._refusal


@final
class RemovalRefusingClient:
    """A client whose only verbs are frame verbs that refuse every removal."""

    __slots__ = ("_frame",)
    _frame: RefusingFrames

    def __new__(cls, refusal: OpError) -> Self:
        """Create a client whose ``frame.remove`` answers ``refusal``."""
        self = super().__new__(cls)
        self._frame = RefusingFrames(refusal)
        return self

    @property
    def frame(self) -> RefusingFrames:
        """Return the refusing frame verbs."""
        return self._frame
