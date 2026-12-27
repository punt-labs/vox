"""Text normalization for natural speech synthesis.

Converts programmer-facing strings (snake_case, camelCase, abbreviations)
to natural spoken English before passing text to TTS providers.  Applied
once per segment, before ``AudioRequest`` construction.
"""

from __future__ import annotations

import importlib.resources
import re
import unicodedata
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE
from punt_vox.daemon.speech._speech_abbreviations import expand_abbreviation
from punt_vox.daemon.speech._speech_input import prepare_speech_input
from punt_vox.daemon.speech._speech_punctuation import SpeechPunctuation

if TYPE_CHECKING:
    from collections.abc import Iterable


@final
class _SpeechIdentifier:
    """Speak one programmer identifier: snake_case, camelCase, or ALL_CAPS.

    The words a TTS engine already pronounces when written in capitals live in
    ``assets/pronounceable-acronyms.txt``, one per line, ``#`` starting a comment;
    every other short ALL_CAPS token is spaced out so the engine spells it.
    """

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
        if expanded := expand_abbreviation(core):
            return expanded
        return core if core in self._pronounceable else self.spell_acronym(core)

    def spell_acronym(self, part: str) -> str:
        """Space out ALL_CAPS tokens so TTS engines spell them letter-by-letter.

        Returns the input unchanged if it contains digits, is a pronounceable
        word, or has fewer than 2 or more than 5 letters. Combining marks stay
        with their letters.
        """
        if not part.isupper() or not self._is_spelled(part):
            return part
        return re.sub(r"(?<=.)(?=\w)", " ", part)

    def _is_spelled(self, part: str) -> bool:
        """Report capitals that are said letter by letter."""
        letters = "".join(
            ch for ch in part if not unicodedata.category(ch).startswith("M")
        )
        if letters in self._pronounceable or not 2 <= len(letters) <= 5:
            return False
        return letters.isalpha() and part[0].isalpha()

    def _snake_part(self, part: str) -> str:
        """Look up the whole snake_case part before splitting it further."""
        return expand_abbreviation(part) or " ".join(
            map(self._part, self._CAMEL_BOUNDARY.split(part))
        )

    def _part(self, part: str) -> str:
        """Expand a single sub-token after identifier splitting."""
        if expanded := expand_abbreviation(part):
            return expanded
        # ALL_CAPS: space out acronyms so TTS spells them letter-by-letter,
        # unless the word is pronounceable (real word or known acronym).
        if part.isupper():
            return part if part in self._pronounceable else self.spell_acronym(part)
        return part.lower() if part[0].isupper() else part


# Read once at import: every normalized token consults the same word set.
_IDENTIFIER = _SpeechIdentifier.from_asset()

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def strip_vibe_tags(text: str) -> str:
    """Remove ElevenLabs-style expressive tags from *text*.

    Strips bracketed tokens **at any position** that contain a single
    lowercase-alpha word -- e.g. ``[serious]``, ``[warm]``, ``[sighs]``.

    Preserves brackets that don't match this narrow pattern:
    ``[Figure 1]`` (has space/uppercase), ``[1]`` (digits),
    ``[citation needed]`` (two words), ``[slow breath]`` (two words),
    ``[IMPORTANT]`` (all caps).

    Collapses any extra whitespace left behind after removal.

    .. note::

       Providers that do not support expressive tags at all (say, espeak)
       call this to sanitise the full text before passing it to a
       subprocess.
    """
    stripped = re.sub(r"  +", " ", VIBE_TAG_RE.sub("", text)).strip()
    # Keep the original if removing tags would leave an empty provider request.
    return stripped or text


def normalize_for_speech(text: str) -> str:
    """Normalize programmer strings in *text* to natural spoken English.

    Currency amounts (money in prose, literal in code) and standalone
    comparisons are spoken before these whitespace-delimited transforms:

    1. **File paths** (start with ``/``, ``~/``, ``./``) — skipped.
    2. **snake_case** — underscores replaced with spaces, parts processed
       individually for abbreviation expansion.
    3. **camelCase / PascalCase** — split on case boundaries.
    4. **Known abbreviations** — expanded (case-insensitive whole-word).

    Idempotent: running twice produces the same result.
    """
    return SpeechText(text).normalize()


@final
class SpeechText:
    """Normalize one raw speech text without losing inline code context."""

    __slots__ = ("_text",)
    _text: str

    def __new__(cls, text: str) -> Self:
        """Normalize *text*, which may hold code spans and expressive tags."""
        self = super().__new__(cls)
        self._text = text
        return self

    def normalize(self) -> str:
        """Normalize text without interpreting expressive tags."""
        return self._words(prepare_speech_input(self._text))

    def for_synthesis(self, *, expressive: bool) -> str:
        """Normalize text, retaining expressive tags only for supported models."""
        prepared = prepare_speech_input(self._text, vibed=True)
        if not expressive:
            return self._words(VIBE_TAG_RE.sub("", prepared))
        return " ".join(filter(None, self._expressive_parts(prepared)))

    @classmethod
    def _expressive_parts(cls, text: str) -> list[str]:
        parts: list[str] = []
        cursor = 0
        for tag in VIBE_TAG_RE.finditer(text):
            parts.extend((cls._words(text[cursor : tag.start()]), tag[0]))
            cursor = tag.end()
        parts.append(cls._words(text[cursor:]))
        return parts

    @classmethod
    def _words(cls, text: str) -> str:
        return " ".join(filter(None, map(cls._token, text.split())))

    @classmethod
    def _token(cls, token: str) -> str:
        core, suffix = SpeechPunctuation(token).split()
        return " ".join(map(cls._identifier, core.split())) + suffix

    @staticmethod
    def _identifier(core: str) -> str:
        if SpeechPunctuation.is_path(core):
            return core
        return _IDENTIFIER.speak(core)
