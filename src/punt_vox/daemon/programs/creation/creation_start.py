"""What a ``music create`` started: the tracks being made, or why there are none."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.control import CommandOutcome
from punt_vox.core.types.programs.track_origin import NO_ORIGIN, TrackOrigin

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_tags import AlbumTags

__all__ = ["AlbumTally", "CreationStart"]


@final
@dataclass(frozen=True, slots=True)
class AlbumTally:
    """What an album holds when a creation finds nothing to make."""

    ready: int
    failed: int
    lost: int  # made or failed, but the outcome could not be written
    held: bool  # whether another creation is making the missing tracks

    def reason(self, album: str) -> str:
        """Return why *album* has nothing left to make.

        A track already in the manifest -- ready or failed -- is never
        made again, so an album whose every track is recorded has nothing left;
        an album whose missing tracks another creation holds (``held``) is
        already underway; and ``lost`` tracks were made or failed but their
        outcome could not be written, so they are not made again either.
        """
        if self.held:
            return f"the rest of {album} is already being made"
        unrecorded = (
            f", and {self.lost} whose outcome was not recorded (see music list)"
            if self.lost
            else ""
        )
        return (
            f"{album} has {self.ready} finished and {self.failed} failed tracks"
            f"{unrecorded};"
            " a failed track is not made again"
        )


@final
@dataclass(frozen=True, slots=True)
class CreationStart:
    """The tracks a creation started for one album, and why none when empty.

    ``reason`` is empty whenever ``indices`` is not: a started creation needs
    no explanation, and an empty one always carries one.
    """

    album: str
    album_id: str  # the bare id ``play`` takes; the handle alone can be re-suffixed
    indices: tuple[int, ...]
    reason: str = ""
    origin: TrackOrigin = NO_ORIGIN  # what the tracks being made will record

    @classmethod
    def started(
        cls,
        tags: AlbumTags,
        indices: tuple[int, ...],
        *,
        album_id: str,
        origin: TrackOrigin,
    ) -> Self:
        """Return a start of ``indices``, named from the album's durable tags.

        Reads nothing from disk: the creation is already running, so no read
        error may turn its reply into a failure.
        """
        return cls(tags.name or tags.slug(), album_id, indices, origin=origin)

    @classmethod
    def nothing_to_make(
        cls, tags: AlbumTags, tally: AlbumTally, *, album_id: str
    ) -> Self:
        """Return an empty start for the album ``tags`` name, and why."""
        album = tags.name or tags.slug()
        return cls(album, album_id, (), tally.reason(album))

    def outcome(self) -> CommandOutcome:
        """Return the command reply: applied with the indices, else refused."""
        if self.indices:
            return CommandOutcome(
                applied=True,
                message="",
                started=self.indices,
                album=self.album,
                album_id=self.album_id,
                user_request=self.origin.user_request,
                based_on=self.origin.based_on,
            )
        return CommandOutcome(
            applied=False,
            message=f"no tracks to make: {self.reason}",
            started=(),
            album=self.album,
            album_id=self.album_id,
        )
