"""A track whose outcome could not be written to its album's manifest."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, Self, final

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["KeptAudio", "UnrecordedTrack", "UnrecordedTrackError"]


class KeptAudio(Protocol):
    """A made track's audio, kept outside the album's folder."""

    @property
    def file(self) -> str:
        """Return the name of its file in the album, or the one it asks for."""
        ...

    def save_as(self, target: Path) -> None:
        """Copy the audio to ``target``, or beside it when another file is there.

        Raises:
            OSError: If the audio cannot be read or the album's folder written.
        """
        ...

    def keep(self) -> Path:
        """Leave the audio on disk for good; return where it is."""
        ...


@final
@dataclass(frozen=True, slots=True)
class UnrecordedTrack:
    """A track a creation finished or failed, that could not be written twice.

    A made track is paid for but no manifest entry names it, so it cannot play;
    its audio is kept here. A failed track's reason is lost. The creation remembers it,
    so ``music list`` can say so and a later ``music create`` does not spend the
    credits to make it again.
    """

    entry: PartEntry  # what the manifest should hold, kept to write it again
    error: str  # why the write failed
    audio: KeptAudio | None = None  # None: failed, or its file is in the album

    @classmethod
    def of(cls, entry: PartEntry, error: str, audio: KeptAudio | None = None) -> Self:
        """Return the unrecorded track ``entry`` describes, with the write error.

        ``error`` is shown to clients by ``music list``, so the caller passes it
        with host paths already removed.
        """
        return cls(entry, error, audio)

    def write_to(self, store: PartStore) -> None:
        """Save the audio in the album's folder as it is now, then record the track.

        Raises:
            AlbumNotFoundError: If the album has gone.
            OSError: If the audio or the manifest cannot be written.
            ValueError: If the manifest is damaged.
        """
        if self.audio is not None:
            self.audio.save_as(store.write_target(self.index))
        store.record(replace(self.entry, file=self.file))

    @property
    def file(self) -> str:
        """Return the name of the track's file in the album."""
        return self.entry.file if self.audio is None else self.audio.file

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
        entry = self.entry
        if entry.is_ready:
            return f"track {entry.index} was made but not recorded: {self.error}"
        return (
            f"track {entry.index} failed ({self.reason}) and the failure"
            f" was not recorded: {self.error}"
        )


class UnrecordedTrackError(Exception):
    """The manifest write for a track failed even after one retry.

    Built with :meth:`of`, whose message is the line ``music list`` shows.
    """

    _track: UnrecordedTrack

    @classmethod
    def of(cls, track: UnrecordedTrack) -> Self:
        """Return the error for *track*, worded as ``music list`` shows it."""
        error = cls(track.describe())
        error._track = track
        return error

    def __repr__(self) -> str:
        """Return the track index and the message this error was built with."""
        return (
            f"{type(self).__name__}(track={self._track.index}, message={str(self)!r})"
        )

    @property
    def track(self) -> UnrecordedTrack:
        """Return the track that could not be recorded."""
        return self._track
