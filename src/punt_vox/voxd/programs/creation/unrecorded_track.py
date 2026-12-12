"""A track whose outcome could not be written to its album's manifest."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, cast, final

if TYPE_CHECKING:
    from punt_vox.voxd.programs.part_entry import PartEntry

__all__ = ["UnrecordedTrack", "UnrecordedTrackError"]


@final
@dataclass(frozen=True, slots=True)
class UnrecordedTrack:
    """A track a creation finished or failed, whose manifest write failed twice.

    A made track's audio is on disk but no manifest entry names it, so it
    cannot play; a failed track's reason is lost. The creation remembers it,
    so ``music list`` can say so and a later ``music on`` does not spend the
    credits to make it again.
    """

    entry: PartEntry  # what the manifest should hold, kept to write it again
    error: str  # why the manifest write failed

    @classmethod
    def of(cls, entry: PartEntry, error: str) -> Self:
        """Return the unrecorded track ``entry`` describes, with the write error.

        ``error`` is shown to clients by ``music list``, so the caller passes it
        with host paths already removed.
        """
        return cls(entry, error)

    @property
    def index(self) -> int:
        """Return the track's 1-based index."""
        return self.entry.index

    @property
    def made(self) -> bool:
        """Return whether the track was made (else it failed)."""
        return self.entry.is_ready

    @property
    def reason(self) -> str:
        """Return the failure reason of a failed track; empty for a made one."""
        return self.entry.reason or ""

    def describe(self) -> str:
        """Return the one line ``music list`` shows for this track."""
        if self.made:
            return f"track {self.index} was made but not recorded: {self.error}"
        return (
            f"track {self.index} failed ({self.reason}) and the failure was"
            f" not recorded: {self.error}"
        )


class UnrecordedTrackError(Exception):
    """The manifest write for a track failed even after one retry.

    Raised as ``UnrecordedTrackError(track)``: the track is the one argument.
    """

    @property
    def track(self) -> UnrecordedTrack:
        """Return the track that could not be recorded."""
        (track,) = self.args
        return cast("UnrecordedTrack", track)

    def __str__(self) -> str:
        return self.track.describe()
