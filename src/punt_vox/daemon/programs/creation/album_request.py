"""What one music creation makes: an album's store, its tags, and a prompt per track."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final

from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS, AudioTags
from punt_vox.daemon.programs.made_track import MadeTrack
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec
from punt_vox.daemon.programs.track_naming import DistinctNames, TrackPrompt

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Set as AbstractSet

    from punt_vox.core.types.programs.prompts import PromptSet
    from punt_vox.daemon.programs.album_tags import AlbumTags
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["AlbumRequest"]

logger = logging.getLogger(__name__)

_NONE_HELD: Final[Mapping[int, str]] = MappingProxyType({})


@final
@dataclass(frozen=True, slots=True)
class AlbumRequest:
    """The album a creation writes into and the prompts its tracks are made from.

    Track ``i`` is made from the ``i``-th variation composed onto the base
    prompt. The words that open the variation name it, so a music player labels
    each track distinctly rather than by its bare ``NNN`` file name.
    """

    store: PartStore
    tags: AlbumTags
    prompts: PromptSet
    title: str = ""  # the one track's title, when the script makes one; else ""

    def missing(self, reserved: AbstractSet[int]) -> tuple[int, ...]:
        """Return the track indices no manifest entry and no creation holds yet.

        A track already in the manifest -- finished or failed -- is never made
        again, and an index another running creation holds is left to it, so
        two creations for one album never write the same track.
        """
        recorded = {entry.index for entry in self.store.manifest().parts}
        wanted = range(1, self.prompts.track_count + 1)
        return tuple(i for i in wanted if i not in recorded and i not in reserved)

    def unrecorded_audio(self, reserved: AbstractSet[int]) -> tuple[PartEntry, ...]:
        """Return a ready entry for each ``NNN.mp3`` that no manifest entry names.

        Such a file is a track a stopped daemon made but never recorded; its
        credits are spent, so it is recorded rather than made again. An index a
        creation holds is skipped: its file may be half written.
        """
        return tuple(
            self._ready_entry(i)
            for i in self.missing(reserved)
            if self._has_regular_audio(i)
        )

    def _has_regular_audio(self, index: int) -> bool:
        """Return whether track ``index`` is a regular file, never a symlink to one.

        A link is a file the user put there, not a track a creation made.
        """
        target = self.store.write_target(index)
        return target.is_file() and not target.is_symlink()

    def _ready_entry(self, index: int) -> PartEntry:
        """Return the ready manifest entry for track ``index``, prompt and length."""
        target = self.store.write_target(index)
        return MadeTrack(index, target, self.prompts.prompt_for(index - 1)).entry()

    def specs_for(
        self, indices: tuple[int, ...], held: Mapping[int, str] = _NONE_HELD
    ) -> tuple[PartSpec, ...]:
        """Return the generation spec of each 1-based index, in order.

        They are asked for together because their names must differ from each other,
        from those of the album's other tracks, and from those ``held``: the names,
        by index, that running creations are giving to tracks now.
        """
        manifest = self.store.manifest()
        album = manifest.tags.name or manifest.tags.slug()
        # An album made from another script may already have more tracks.
        total = max(self.prompts.track_count, manifest.next_index() - 1)
        on_disk = self._names_on_disk({*indices, *held}, total)
        names = DistinctNames((*held.values(), *on_disk))
        return tuple(self._spec(i, names, album, total) for i in indices)

    def _spec(
        self, index: int, names: DistinctNames, album: str, total: int
    ) -> PartSpec:
        """Return the prompt and ID3 tags of track ``index``."""
        variations = self.prompts.variations
        own = variations[(index - 1) % len(variations)] if variations else ""
        prompt = TrackPrompt(own, self.prompts.base)
        tags = PartTags(
            title=names.claim(self.title or prompt.name or f"Track {index}"),
            album=album,
            genre=self.tags.style,
            index=index,
            total=total,
            bpm=prompt.bpm,
            key=prompt.id3_key,
        )
        return PartSpec(self.prompts.prompt_for(index - 1), index, tags)

    def _names_on_disk(self, being_made: AbstractSet[int], total: int) -> Iterator[str]:
        """Yield the name in each track's file, but for the tracks being made.

        The files are asked, not the manifest: a track whose outcome could not be
        written has a name too. One that cannot be read stops nothing.
        """
        for index in range(1, total + 1):
            if index not in being_made and self._has_regular_audio(index):
                target = self.store.write_target(index)
                try:
                    yield AudioTags.of(target).title
                except AUDIO_FAULTS as exc:
                    logger.warning("music: no name read from %s: %s", target, exc)
