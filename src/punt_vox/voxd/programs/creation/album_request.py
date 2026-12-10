"""What one music creation makes: an album's store, its tags, and a prompt per track."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.voxd.programs.part import PartStatus
from punt_vox.voxd.programs.part_entry import PartEntry
from punt_vox.voxd.programs.part_tags import PartTags
from punt_vox.voxd.programs.producer import PartSpec

if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

    from punt_vox.types_programs.prompts import PromptSet
    from punt_vox.voxd.programs.album_tags import AlbumTags
    from punt_vox.voxd.programs.store import PartStore

__all__ = ["AlbumRequest"]


@final
@dataclass(frozen=True, slots=True)
class AlbumRequest:
    """The album a creation writes into and the prompts its tracks are made from.

    Track ``i`` is made from the ``i``-th variation composed onto the base
    prompt; its title is that variation clause, so a music player labels each
    track distinctly rather than by its bare ``NNN`` file name.
    """

    store: PartStore
    tags: AlbumTags
    prompts: PromptSet

    def missing(self, reserved: AbstractSet[int]) -> tuple[int, ...]:
        """Return the track indices no manifest entry and no creation holds yet.

        A track already in the manifest -- finished or failed -- is never made
        again, and an index another running creation holds is left to it, so
        two creations for one album never write the same track.
        """
        manifest = self.store.manifest()
        recorded = {entry.index for entry in manifest.parts}
        wanted = range(1, manifest.format.pool_size + 1)
        return tuple(i for i in wanted if i not in recorded and i not in reserved)

    def unrecorded_audio(self, reserved: AbstractSet[int]) -> tuple[PartEntry, ...]:
        """Return a ready entry for each ``NNN.mp3`` that no manifest entry names.

        Such a file is a track a stopped daemon made but never recorded; its
        credits are spent, so it is recorded rather than made again. An index a
        creation holds is skipped: its file may be half written.
        """
        return tuple(
            self._entry(i, PartStatus.READY)
            for i in self.missing(reserved)
            if self.store.write_target(i).is_file()
        )

    def abandoned(
        self, reason: str, reserved: AbstractSet[int]
    ) -> tuple[PartEntry, ...]:
        """Return a failed entry carrying ``reason`` for each track still unmade."""
        return tuple(
            self._entry(i, PartStatus.FAILED, reason) for i in self.missing(reserved)
        )

    def _entry(
        self, index: int, status: PartStatus, reason: str | None = None
    ) -> PartEntry:
        """Return the manifest entry for track ``index`` with its prompt."""
        return PartEntry(
            index,
            self.store.write_target(index).name,
            status,
            reason=reason,
            prompt=self.prompts.prompt_for(index - 1),
        )

    def spec_for(self, index: int) -> PartSpec:
        """Return the generation spec (prompt and ID3 tags) for 1-based ``index``."""
        manifest = self.store.manifest()
        album = manifest.tags.name or manifest.tags.slug()
        variations = self.prompts.variations
        variation = variations[(index - 1) % len(variations)] if variations else ""
        part_tags = PartTags(
            title=variation or self.prompts.base or f"{album} {index}",
            album=album,
            genre=self.tags.style,
            index=index,
            total=manifest.format.pool_size,
        )
        return PartSpec(
            prompt=self.prompts.prompt_for(index - 1), index=index, tags=part_tags
        )
