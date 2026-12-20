"""The ``ExportResult`` protocol -- what a ``music get`` export reports back.

The catalog gateway names this role rather than the client's concrete export
type, so the domain contract never depends on how a reply was parsed.
"""

from __future__ import annotations

from typing import Protocol

__all__ = ["ExportResult"]


class ExportResult(Protocol):
    """An exported album: where it landed and which ready parts were skipped."""

    def payload(self, album_id: str) -> dict[str, object]:  # the JSON tool reply
        """Return the surface result: the id, the path, and any skipped parts."""
        ...

    def summary(self) -> str:
        """Return the human line: the path, then a note naming any skipped part."""
        ...
