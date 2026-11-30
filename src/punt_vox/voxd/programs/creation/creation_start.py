"""What a ``music on`` started: the tracks being made, or why there are none."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.types_programs.control import CommandOutcome

if TYPE_CHECKING:
    from punt_vox.voxd.programs.album_tags import AlbumTags
    from punt_vox.voxd.programs.manifest import AlbumManifest

__all__ = ["CreationStart"]


@final
@dataclass(frozen=True, slots=True)
class CreationStart:
    """The tracks a creation started for one album, and why none when empty.

    ``reason`` is empty whenever ``indices`` is not: a started creation needs
    no explanation, and an empty one always carries one.
    """

    album: str
    indices: tuple[int, ...]
    reason: str = ""

    @classmethod
    def started(cls, tags: AlbumTags, indices: tuple[int, ...]) -> Self:
        """Return a start of ``indices``, named from the album's durable tags.

        Reads nothing from disk: the creation is already running, so no read
        error may turn its reply into a failure.
        """
        return cls(tags.name or tags.slug(), indices)

    @classmethod
    def nothing_to_make(
        cls, manifest: AlbumManifest, *, held: bool, lost: int = 0
    ) -> Self:
        """Return an empty start for the album ``manifest`` describes, and why.

        A track already in the manifest -- finished or failed -- is never made
        again, so an album whose every track is recorded has nothing left; an
        album whose missing tracks another creation holds (``held``) is already
        underway; and ``lost`` tracks were made or failed but their outcome
        could not be written, so they are not made again either.
        """
        album = manifest.tags.name or manifest.tags.slug()
        if held:
            return cls(album, (), f"the rest of {album} is already being made")
        ready = len(manifest.ready_parts())
        failed = len(manifest.parts) - ready
        unrecorded = (
            f", and {lost} whose outcome was not recorded (see music list)"
            if lost
            else ""
        )
        return cls(
            album,
            (),
            f"{album} has {ready} finished and {failed} failed tracks{unrecorded};"
            " a failed track is not made again",
        )

    def outcome(self) -> CommandOutcome:
        """Return the command reply: applied with the indices, else refused."""
        if self.indices:
            return CommandOutcome(applied=True, message="", started=self.indices)
        return CommandOutcome(
            applied=False, message=f"no tracks to make: {self.reason}", started=()
        )
