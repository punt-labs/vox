"""Build the creation lines ``music status`` shows from the album list rows."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.voxd.programs.types import AlbumListRow

__all__ = ["CreationNotes"]


@final
class CreationNotes:
    """Say which albums are being made and which hold failed or lost tracks."""

    __slots__ = ()

    @classmethod
    def of(cls, rows: list[AlbumListRow]) -> tuple[str, ...]:
        """Return one line per fault or creation under way, albums in list order."""
        return tuple(line for row in rows for line in cls._lines(row))

    @staticmethod
    def _lines(row: AlbumListRow) -> list[str]:
        """Return the lines one album contributes, each led by its handle."""
        handle = row["name"] or f"{row['style']}--{row['vibe']}"
        lines = [f"making: {handle}"] if row["making"] else []
        if row["error"] is not None:
            lines.append(f"{handle}: unreadable: {row['error']}")
        if row["failed"]:
            last = row["last_failure"] or "-"
            lines.append(f"{handle}: {row['failed']} track(s) failed (last: {last})")
        return lines + [f"{handle}: {line}" for line in row["unrecorded"]]
