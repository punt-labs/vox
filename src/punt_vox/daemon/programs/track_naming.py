"""Short names, tempo and key for new tracks, taken from the prompts they are made from.

A prompt reads like "dreamwave at 100 BPM in C major, lush pads". The words that
open it say what the track is, so they are its name: "Dreamwave".
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import count
from typing import Final, Self, final

from punt_vox.daemon.programs.musical_key import MusicalKey
from punt_vox.daemon.programs.short_title import ShortTitle

__all__ = ["DistinctNames", "TrackPrompt"]

_CLAUSE_END: Final = re.compile(r"[,;:()\u2014\u2013|]|\.(?=\s|$)")
_BPM: Final = r"\s?(?:bpm|beats per minute)\b"
_NUMBER: Final = r"\d[\d.]{0,5}"
# "at 132 BPM", "at a slow 60-70 BPM": everything from "at" on is not the name.
_AT_TEMPO: Final = re.compile(
    rf"\s(?:at|around|about) (?:[^\W\d]+ ){{0,3}}"
    rf"{_NUMBER}(?:[ \u2013-]+(?:to )?{_NUMBER})?{_BPM}.*",
    re.IGNORECASE,
)
_TEMPO: Final = re.compile(
    rf"(?P<low>{_NUMBER}(?:\s?[\u2013-]\s?| to ))?"
    rf"(?P<bpm>{_NUMBER}){_BPM}(?: half-time)?",
    re.IGNORECASE,
)
_PLAUSIBLE_BPM: Final = range(20, 401)


@final
@dataclass(frozen=True, slots=True)
class TrackPrompt:
    """What a track's own prompt, and the album's base prompt behind it, say of it.

    The track's words win; the base answers only what they leave open.
    """

    own: str
    base: str = ""

    @property
    def name(self) -> str:
        """Return the track's short name; empty when no clause holds one."""
        return next(self._names(), "")

    @property
    def bpm(self) -> int | None:
        """Return the tempo, or ``None`` when no single one is given.

        A range ("90-100 BPM") is not a tempo, and none is guessed from it.
        """
        for text in (self.own, self.base):
            if match := _TEMPO.search(text):
                return self._whole(match)
        return None

    @property
    def key(self) -> MusicalKey | None:
        """Return the key, or ``None`` when neither prompt names one."""
        return MusicalKey.in_text(self.own) or MusicalKey.in_text(self.base)

    @property
    def id3_key(self) -> str:
        """Return the key as the ``TKEY`` frame holds it; empty when unknown."""
        return "" if self.key is None else self.key.id3

    def _names(self) -> Iterator[str]:
        """Yield the name each clause gives, first clause first."""
        for text in (self.own, self.base):
            for clause in _CLAUSE_END.split(text):
                if name := ShortTitle.of(self._subject(clause)).text:
                    yield name

    @staticmethod
    def _whole(match: re.Match[str]) -> int | None:
        """Return the matched tempo if it is one plausible whole number."""
        bpm = match["bpm"]
        if match["low"] or not bpm.isdecimal() or int(bpm) not in _PLAUSIBLE_BPM:
            return None
        return int(bpm)

    @staticmethod
    def _subject(clause: str) -> str:
        """Return the clause without its tempo and key."""
        head = MusicalKey.before(_AT_TEMPO.sub("", f" {clause}"))
        return MusicalKey.without(_TEMPO.sub("", head))


@final
class DistinctNames:
    """Hand out track names no two of which are alike on one album."""

    __slots__ = ("_taken",)
    _taken: set[str]

    def __new__(cls, taken: Iterable[str]) -> Self:
        """Start from the names the album's finished tracks already carry."""
        self = super().__new__(cls)
        self._taken = {name.casefold() for name in taken}
        return self

    def claim(self, name: str) -> str:
        """Return ``name``, numbered from 2 if the album already has it."""
        free = next(
            n for n in self._candidates(name) if n.casefold() not in self._taken
        )
        self._taken.add(free.casefold())
        return free

    @staticmethod
    def _candidates(name: str) -> Iterator[str]:
        """Yield ``name``, then ``name 2``, ``name 3`` and so on, within the limit."""
        yield name
        for number in count(2):
            suffix = f" {number}"
            yield name[: ShortTitle.MAX_CHARS - len(suffix)].rstrip() + suffix
