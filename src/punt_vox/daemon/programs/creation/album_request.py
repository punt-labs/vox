"""What one music creation makes: an album's store, its tags, and a prompt per track."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from itertools import count
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS, AudioTags
from punt_vox.daemon.programs.made_track import MadeTrack
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec
from punt_vox.daemon.programs.track_naming import DistinctNames, TrackPrompt

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Set as AbstractSet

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
    prompt, unless :meth:`added` gave the tracks other numbers. The words that open
    the variation name it, so a music player labels each track distinctly rather
    than by its bare ``NNN`` file name.
    """

    store: PartStore
    tags: AlbumTags
    prompts: PromptSet
    title: str = ""  # the one track's title, when the script makes one; else ""
    # Track index -> its 0-based place in the script; None: track i has place i - 1.
    places: Mapping[int, int] | None = None

    def added(self, taken: AbstractSet[int], prompts: Iterable[str]) -> Self:
        """Return the request for only the tracks the album does not have yet.

        A track of the script is one the album has when an entry was made from its
        prompt, finished or failed, or when creations hold one: ``prompts`` are
        those of the tracks they hold and ``taken`` their numbers. A script may give
        one prompt to several tracks, so they are counted. Each of the others gets
        the next free number, as the album may hold files that are not vox's.
        """
        entries = self.store.manifest().parts
        had = Counter([*prompts, *(entry.prompt for entry in entries)])
        free = self._free({entry.index for entry in entries} | taken)
        places: dict[int, int] = {}
        for place in range(self.prompts.track_count):
            prompt = self.prompts.prompt_for(place)
            if had[prompt]:
                had[prompt] -= 1
            else:
                places[next(free)] = place
        return replace(self, places=places)

    def _free(self, used: AbstractSet[int]) -> Iterator[int]:
        """Yield each number that is not ``used`` and whose file name no file has."""
        files = {entry.file for entry in self.store.manifest().parts}
        for index in count(1):
            target = self.store.write_target(index)
            is_there = target.exists(follow_symlinks=False)
            if not (index in used or target.name in files or is_there):
                yield index

    def missing(self, reserved: AbstractSet[int]) -> tuple[int, ...]:
        """Return the track indices no manifest entry and no creation holds yet.

        A track already in the manifest -- finished or failed -- is never made
        again, and an index another running creation holds is left to it, so
        two creations for one album never write the same track.
        """
        recorded = {entry.index for entry in self.store.manifest().parts}
        numbered = range(1, self.prompts.track_count + 1)
        wanted = numbered if self.places is None else self.places
        return tuple(i for i in wanted if i not in recorded and i not in reserved)

    def _place(self, index: int) -> int:
        """Return the 0-based place in the script of track ``index``."""
        return index - 1 if self.places is None else self.places[index]

    def unrecorded_audio(self, reserved: AbstractSet[int]) -> tuple[PartEntry, ...]:
        """Return a ready entry for each missing track whose ``NNN.mp3`` is there.

        Such a file is a track a stopped daemon made but never recorded; its
        credits are spent, so it is recorded rather than made again. One without the
        track's own tags is the user's. An index a creation holds is skipped: its
        file may be half written.
        """
        specs = self.specs_for(self.missing(reserved))
        return tuple(self._ready_entry(s.index) for s in specs if self._is_made(s))

    def _is_made(self, spec: PartSpec) -> bool:
        """Return whether the file of the track is the one a creation made for it."""
        if not self._has_regular_audio(spec.index):
            return False
        try:
            found = AudioTags.of(self.store.write_target(spec.index))
        except AUDIO_FAULTS as exc:
            logger.warning("music: no tags read from track %d: %s", spec.index, exc)
            return False
        return spec.tags.are_in(found)

    def _has_regular_audio(self, index: int) -> bool:
        """Return whether track ``index`` is a regular file, never a symlink to one.

        A link is a file the user put there, not a track a creation made.
        """
        target = self.store.write_target(index)
        return target.is_file() and not target.is_symlink()

    def _ready_entry(self, index: int) -> PartEntry:
        """Return the ready manifest entry for track ``index``, prompt and length."""
        target = self.store.write_target(index)
        prompt = self.prompts.prompt_for(self._place(index))
        return MadeTrack(index, target, prompt).entry()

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
        total = max(self.prompts.track_count, manifest.next_index() - 1, *indices)
        on_disk = self._names_on_disk({*indices, *held}, total)
        names = DistinctNames((*held.values(), *on_disk))
        return tuple(self._spec(i, names, album, total) for i in indices)

    def _spec(
        self, index: int, names: DistinctNames, album: str, total: int
    ) -> PartSpec:
        """Return the prompt and ID3 tags of track ``index``."""
        place = self._place(index)
        variations = self.prompts.variations
        own = variations[place % len(variations)] if variations else ""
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
        return PartSpec(self.prompts.prompt_for(place), index, tags)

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
