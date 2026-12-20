"""Speak one programmer identifier: snake_case, camelCase, or ALL_CAPS.

The words a TTS engine already pronounces when written in capitals live in
``assets/pronounceable-acronyms.txt``, one per line, ``#`` starting a comment;
every other short ALL_CAPS token is spaced out so the engine spells it.
"""

from __future__ import annotations

import importlib.resources
import re
import unicodedata
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.daemon.speech._speech_abbreviations import SpeechAbbreviations

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["SpeechIdentifier"]


@final
class SpeechIdentifier:
    """Turn one whitespace-free token into the words a listener should hear."""

    __slots__ = ("_pronounceable",)

    # Split camelCase and letter/digit boundaries.
    _CAMEL_BOUNDARY: ClassVar[re.Pattern[str]] = re.compile(
        r"(?<=[a-z])(?=[A-Z])"  # fooBar → foo Bar
        r"|(?<=[A-Z])(?=[A-Z][a-z])"  # HTMLParser → HTML Parser
        r"|(?<=[a-zA-Z])(?=[0-9])"  # foo2bar → foo 2bar
        r"|(?<=[0-9])(?=[a-zA-Z])"  # foo2bar → foo2 bar (combined: foo 2 bar)
    )

    _pronounceable: frozenset[str]

    def __new__(cls, pronounceable: Iterable[str]) -> Self:
        """Leave the capitalised words in *pronounceable* whole; spell the rest."""
        self = super().__new__(cls)
        self._pronounceable = frozenset(pronounceable)
        return self

    @classmethod
    def from_asset(cls) -> Self:
        """Read the pronounceable words from the package's acronyms asset."""
        text = (
            importlib.resources.files("punt_vox.assets")
            .joinpath("pronounceable-acronyms.txt")
            .read_text(encoding="utf-8")
        )
        return cls(
            filter(None, (line.partition("#")[0].strip() for line in text.splitlines()))
        )

    def speak(self, core: str) -> str:
        """Return *core*, a token with no path syntax, as spoken words."""
        if "_" in core:
            return " ".join(map(self._snake_part, filter(None, core.split("_"))))
        if len(parts := self._CAMEL_BOUNDARY.split(core)) > 1:
            return " ".join(map(self._part, parts))
        if expanded := SpeechAbbreviations(core).expansion():
            return expanded
        return core if core in self._pronounceable else self.spell_acronym(core)

    def spell_acronym(self, part: str) -> str:
        """Space out ALL_CAPS tokens so TTS engines spell them letter-by-letter.

        Returns the input unchanged if it contains digits, is a pronounceable
        word, or has fewer than 2 or more than 5 letters. Combining marks stay
        with their letters.
        """
        if not part.isupper():
            return part
        letters = "".join(
            ch for ch in part if not unicodedata.category(ch).startswith("M")
        )
        if letters in self._pronounceable:
            return part
        if 2 <= len(letters) <= 5 and letters.isalpha() and part[0].isalpha():
            return re.sub(r"(?<=.)(?=\w)", " ", part)
        return part

    def _snake_part(self, part: str) -> str:
        """Look up the whole snake_case part before splitting it further."""
        return SpeechAbbreviations(part).expansion() or " ".join(
            map(self._part, self._CAMEL_BOUNDARY.split(part))
        )

    def _part(self, part: str) -> str:
        """Expand a single sub-token after identifier splitting."""
        if expanded := SpeechAbbreviations(part).expansion():
            return expanded
        # ALL_CAPS: space out acronyms so TTS spells them letter-by-letter,
        # unless the word is pronounceable (real word or known acronym).
        if part.isupper():
            return part if part in self._pronounceable else self.spell_acronym(part)
        return part.lower() if part[0].isupper() else part
