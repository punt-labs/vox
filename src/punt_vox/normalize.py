"""Text normalization for natural speech synthesis.

Converts programmer-facing strings (snake_case, camelCase, abbreviations)
to natural spoken English before passing text to TTS providers.  Applied
once per segment, before ``SynthesisRequest`` construction.
"""

from __future__ import annotations

import re
from typing import final

from punt_vox._link_labels import VIBE_TAG_RE
from punt_vox._speech_identifier import SpeechIdentifier
from punt_vox._speech_input import SpeechInput
from punt_vox._speech_punctuation import SpeechPunctuation

# Read once at import: every normalized token consults the same word set.
_IDENTIFIER = SpeechIdentifier.from_asset()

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

       ``resolve.strip_expressive_tags`` strips only *leading* tags and
       is used during vibe application (before synthesis).  This function
       strips tags at *any* position and is used by providers that do not
       support expressive tags at all (say, espeak) to sanitise the full
       text before passing it to a subprocess.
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
    return SpeechText.normalize(text)


@final
class SpeechText:
    """Normalize raw speech text without losing inline code context."""

    @classmethod
    def normalize(cls, text: str) -> str:
        """Normalize text without interpreting expressive tags."""
        return cls._words(SpeechInput.prepare(text))

    @classmethod
    def for_synthesis(cls, text: str, *, expressive: bool) -> str:
        """Normalize text, retaining expressive tags only for supported models."""
        prepared = SpeechInput.prepare(text, vibed=True)
        if not expressive:
            return cls._words(VIBE_TAG_RE.sub("", prepared))
        return " ".join(filter(None, cls._expressive_parts(prepared)))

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
        core, suffix = SpeechPunctuation.split(token)
        return " ".join(map(cls._identifier, core.split())) + suffix

    @staticmethod
    def _identifier(core: str) -> str:
        if SpeechPunctuation.is_path(core):
            return core
        return _IDENTIFIER.speak(core)
