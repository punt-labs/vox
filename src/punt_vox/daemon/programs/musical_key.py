"""The key a track is in, read from a prompt or from its ID3 ``TKEY`` frame."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Self, final

__all__ = ["MusicalKey"]

_ACCIDENTALS: Final = {
    "": "",
    "flat": "b",
    "b": "b",
    "♭": "b",
    "sharp": "#",
    "#": "#",
    "♯": "#",
}
_ACCIDENTAL_WORDS: Final = {"": "", "b": "-flat", "#": "-sharp"}

# The scales a prompt names, longest first so "Phrygian dominant" is read whole.
_MODES: Final = (
    "harmonic minor|melodic minor|phrygian dominant|lydian dominant|major|minor"
    "|ionian|dorian|phrygian|lydian|mixolydian|aeolian|locrian"
)
_ACCIDENTAL: Final = r"(?:[ -]?(?i:(?P<accidental>flat|sharp))\b|(?P<sign>[#♯b♭]))?"

# A tonic with its scale: "F-sharp minor", "Bb major". The letter is a capital, so
# "a minor detail" is not a key, and "a minor-key ballad" is not one either.
_WITH_MODE: Final = re.compile(
    rf"\b(?P<tonic>[A-G]){_ACCIDENTAL}[ -]+(?P<mode>(?i:{_MODES}))\b(?!-)"
)
# The "in" that leads into such a key.
_IN_KEY: Final = re.compile(rf"\b[Ii]n (?={_WITH_MODE.pattern})")
# A tonic alone is a key only after "in": "slow blues in E, slide guitar".
_ALONE: Final = re.compile(
    rf"\b[Ii]n (?P<tonic>[A-G]){_ACCIDENTAL}(?![\w&'\u2019#♯♭-])(?P<mode>)"
)
_ID3: Final = re.compile(r"(?P<tonic>[A-G])(?P<sign>[#b]?)(?P<minor>m?)")


@final
@dataclass(frozen=True, slots=True)
class MusicalKey:
    """A key: its tonic in ID3 spelling (``F#``, ``Bb``, ``C``) and its scale.

    ``mode`` is empty when only the tonic is given; no scale is guessed for it.
    """

    tonic: str
    mode: str = ""

    @classmethod
    def in_text(cls, text: str) -> Self | None:
        """Return the first key ``text`` names, or ``None`` when it names none.

        A mode without a tonic ("free rubato in Phrygian") is no key.
        """
        match = _WITH_MODE.search(text) or _ALONE.search(text)
        if match is None:
            return None
        sign = match["accidental"] or match["sign"] or ""
        return cls(
            match["tonic"] + _ACCIDENTALS[sign.lower()], cls._spelled(match["mode"])
        )

    @classmethod
    def from_id3(cls, value: str) -> Self | None:
        """Return the key a ``TKEY`` value holds, or ``None`` if it is not ID3's form.

        ``Am`` is A minor. ``C`` is what ID3 writes both for C major and for a key
        whose scale is not known, so it is read as the tonic alone.
        """
        match = _ID3.fullmatch(value)
        if match is None:
            return None
        return cls(match["tonic"] + match["sign"], "minor" if match["minor"] else "")

    @staticmethod
    def without(text: str) -> str:
        """Return ``text`` with every key that names its scale taken out."""
        return _WITH_MODE.sub("", text)

    @staticmethod
    def before(text: str) -> str:
        """Return what ``text`` says before the first `` in <key>``."""
        ends = [m.start() for p in (_ALONE, _IN_KEY) if (m := p.search(text))]
        return text[: min(ends)] if ends else text

    @staticmethod
    def _spelled(mode: str) -> str:
        """Return the scale as written: ``minor``, ``Dorian``; empty when none is."""
        lowered = mode.lower()
        if "major" in lowered or "minor" in lowered:
            return lowered
        return lowered.capitalize()

    @property
    def id3(self) -> str:
        """Return the ``TKEY`` value; a scale ID3 has no form for stays in words."""
        match self.mode:
            case "" | "major":
                return self.tonic
            case "minor":
                return f"{self.tonic}m"
            case _:
                return self.words

    @property
    def words(self) -> str:
        """Return the key as a listener reads it: ``F-sharp minor``, ``B-flat``."""
        return (
            f"{self.tonic[0]}{_ACCIDENTAL_WORDS[self.tonic[1:]]} {self.mode}".rstrip()
        )
