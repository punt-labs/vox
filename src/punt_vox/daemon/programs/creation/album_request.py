"""What one music creation makes: an album's store, its tags, and a prompt per track."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from itertools import chain, count
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.track_origin import NO_ORIGIN, TrackOrigin
from punt_vox.daemon.programs.album_tags import PromptFingerprint
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec
from punt_vox.daemon.programs.track_naming import DistinctNames, TrackPrompt

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Set as AbstractSet
    from pathlib import Path

    from punt_vox.core.types.programs.prompts import PromptSet
    from punt_vox.daemon.programs.album_tags import AlbumTags
    from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["AlbumRequest"]

logger = logging.getLogger(__name__)

_NONE_HELD: Final[Mapping[int, str]] = MappingProxyType({})
_NONE_FOUND: Final[Mapping[int, Path]] = MappingProxyType({})


@final
@dataclass(frozen=True, slots=True)
class AlbumRequest:
    """The album a creation writes into and the prompts its tracks are made from.

    Track ``i`` is made from the ``i``-th variation composed onto the base
    prompt, unless :meth:`lacking` gave the tracks other numbers. The words that
    open the variation name it, so a music player labels each track distinctly
    rather than by its bare ``NNN`` file name.
    """

    store: PartStore
    tags: AlbumTags
    prompts: PromptSet
    title: str = ""  # the one track's title, when the script makes one; else ""
    # Track index -> its 0-based place in the script; None: track i has place i - 1.
    places: Mapping[int, int] | None = None
    # Track index -> its audio, where that is in the folder but no entry lists it.
    found: Mapping[int, Path] = _NONE_FOUND
    origin: TrackOrigin = NO_ORIGIN  # how each track is made; its file keeps it

    def lacking(self, ledger: AlbumLedger, *, adds: bool) -> Self:
        """Return the request for only the tracks the album does not have yet.

        The album has a track when it has one made from its prompt: an entry,
        finished or failed, or one that ``ledger`` holds. A script may give one
        prompt to several tracks, so they are counted. A file that no entry lists is
        such a track when vox wrote the prompt in its tags; it is ``found``.

        ``adds`` says the script may not be the one the album was made from, and that
        a track without a prompt is the user's. Otherwise such a track counts as the
        one of the script with its number, unless ``ledger`` has that one as unmade.

        Raises:
            OSError: The album's folder cannot be listed, so what it holds is unknown.
        """
        entries = [(e.index, e.prompt or "") for e in self.store.manifest().parts]
        listed = (*entries, *ledger.tracks())
        used = {index for index, _ in listed}
        wanted = self._not_among(listed)
        if adds:
            return self._numbered(wanted, used, ledger, is_own=self._is_own())
        blank = {index for index, prompt in listed if not prompt}
        lacking = ledger.not_replaced(wanted, blank)
        return self._numbered(lacking, used, ledger, is_own=True)

    def own_lacking(self) -> dict[str, int]:
        """Return how many tracks are still to be made from each prompt.

        Only for the album's own script, which says how many tracks a prompt has in
        the album; empty for another. A track that was ``found`` is not to be made.
        """
        if not self._is_own():
            return {}
        numbers = range(self.prompts.track_count)
        lacking = dict.fromkeys(map(self.prompts.prompt_for, numbers), 0)
        for index in self.missing(self.found.keys()):
            lacking[self.prompts.prompt_for(self._place(index))] += 1
        return lacking

    def _numbered(
        self,
        wanted: list[tuple[int, str]],
        used: set[int],
        ledger: AlbumLedger,
        *,
        is_own: bool,
    ) -> Self:
        """Return the request for the ``wanted`` tracks, each under an unused number.

        That is the one in the name of its file, if it has one already, or the one an
        outage left it, or, where the script ``is_own``, the album's, its number
        there. Any other gets a free one.
        """
        strays, unmade = self._strays(ledger), ledger.unmade_prompts()
        places: dict[int, int] = {}
        found: dict[int, Path] = {}
        for index, prompt in wanted:
            files = strays.get(prompt, [])
            wishes = (
                self._number_in_name(files),
                self._pop_number(unmade, prompt),
                index if is_own else 0,
            )
            free = self._free(unmade)
            number = next(n for n in chain(wishes, free) if n and n not in used)
            used.add(number)
            places[number] = index - 1
            if files:
                found[number] = files.pop()
        return replace(self, places=places, found=found)

    def _is_own(self) -> bool:
        """Return whether the album was made from these prompts."""
        script = PromptFingerprint.from_prompts(
            self.prompts.base, self.prompts.variations
        )
        return self.store.manifest().prompt_fingerprint == script

    def _not_among(self, listed: Collection[tuple[int, str]]) -> list[tuple[int, str]]:
        """Return the number and prompt of each track of the script not ``listed``.

        One listed under its own number is that track; the others are looked for by
        their prompts alone, so where a prompt is repeated the right one is missing.
        """
        numbers = range(1, self.prompts.track_count + 1)
        script = {(n, self.prompts.prompt_for(n - 1)) for n in numbers}
        settled = script.intersection(listed)
        others = Counter(prompt for _, prompt in listed)
        others.subtract(prompt for _, prompt in settled)
        lacking: list[tuple[int, str]] = []
        for number, prompt in sorted(script - settled):
            others[prompt] -= 1
            if others[prompt] < 0:
                lacking.append((number, prompt))
        return lacking

    @staticmethod
    def _pop_number(unmade: dict[int, str], prompt: str) -> int:
        """Remove an ``unmade`` track with ``prompt``; return its number, or 0."""
        number = min((n for n, text in unmade.items() if text == prompt), default=0)
        unmade.pop(number, None)
        return number

    @staticmethod
    def _number_in_name(files: list[Path]) -> int:
        """Return the track number that names the last of ``files``, or 0."""
        stem = files[-1].stem if files else ""
        return int(stem) if stem.isdecimal() else 0

    def _strays(self, ledger: AlbumLedger) -> dict[str, list[Path]]:
        """Return the tracks vox made that nothing lists, by prompt, last one first.

        A link is a file the user put there, not a track a creation made.
        """
        known = {track.file for track in ledger.unrecorded()}
        known.update(entry.file for entry in self.store.manifest().parts)
        strays: dict[str, list[Path]] = {}
        # Not glob: it takes a folder that cannot be listed for an empty one.
        files = self.store.write_target(1).parent.iterdir()
        for file in sorted(files, reverse=True):
            is_track = file.suffix == ".mp3" and file.name not in known
            if is_track and file.is_file(follow_symlinks=False):
                prompt = self.store.tags_of(file).prompt
                strays.setdefault(prompt, []).append(file)
        return strays

    def _free(self, unmade: Collection[int]) -> Iterator[int]:
        """Yield the numbers for tracks of other scripts, whose file name is free.

        They come after those of the album's own script, whose missing tracks keep
        theirs, as do the ``unmade`` ones.
        """
        manifest = self.store.manifest()
        files = {entry.file for entry in manifest.parts}
        for index in count(manifest.script_tracks() + 1):
            target = self.store.write_target(index)
            is_there = target.exists(follow_symlinks=False)
            if not (index in unmade or target.name in files or is_there):
                yield index

    def missing(self, reserved: AbstractSet[int]) -> tuple[int, ...]:
        """Return the track indices no manifest entry and no creation holds yet.

        A track already in the manifest -- finished or failed -- is never made
        again, and an index another running creation holds is left to it, so
        two creations for one album never write the same track.
        """
        taken = reserved | {entry.index for entry in self.store.manifest().parts}
        numbered = range(1, self.prompts.track_count + 1)
        wanted = numbered if self.places is None else self.places
        return tuple(index for index in wanted if index not in taken)

    def _place(self, index: int) -> int:
        """Return the 0-based place in the script of track ``index``."""
        return index - 1 if self.places is None else self.places[index]

    def unrecorded_audio(self) -> tuple[PartEntry, ...]:
        """Return a ready entry for each missing track whose audio was ``found``.

        A stopped daemon made it but never recorded it. Its credits are spent, so it
        is recorded rather than made again.
        """
        return tuple(
            PartEntry(
                i,
                file.name,
                PartStatus.READY,
                duration_ms=self.store.length_of(file),
                prompt=self.prompts.prompt_for(self._place(i)),
            )
            for i, file in self.found.items()
        )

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
        text = self.prompts.prompt_for(place)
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
            prompt=text,
            origin=self.origin,
        )
        return PartSpec(text, index, tags)

    def _names_on_disk(self, being_made: AbstractSet[int], total: int) -> Iterator[str]:
        """Yield the name in each track's file, but for the tracks being made.

        The files are asked, not the manifest: a track whose outcome could not be
        written has a name too. One that cannot be read stops nothing.
        """
        for index in range(1, total + 1):
            target = self.store.write_target(index)
            if index not in being_made and target.is_file():
                yield self.store.tags_of(target).title
