"""A prompt's own words: what the person said, apart from what they pasted."""

from __future__ import annotations

import re
from typing import Final, Self, final

from punt_vox.voxd.hook_slash_command import SlashCommand

__all__ = ["PromptText"]

_CLOSED_PASTE: Final = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content>", re.S)
_OPEN_PASTE: Final = re.compile(r"<pasted_content\b[^>]*>.*", re.S)
_STRAY_TAG: Final = re.compile(r"</?pasted_content\b[^>]*>?")
_PASTE_MARK: Final = re.compile(r"\[Pasted text #\d+[^\]]*\]")
_SPACES: Final = re.compile(r"[ \t]{2,}")
_TERMINAL_LINE: Final = re.compile(r"^\S+@\S+ \S+ [%$#]", re.M)
# More lines than this and an untagged prompt is taken for a pasted log or
# terminal session; only a short lead paragraph before a blank line is the
# person's own.
_PASTE_LINES: Final = 12
_LEAD_LINES: Final = 3
_PASTE_NOTE: Final = "[pasted text omitted]"


@final
class PromptText:
    """Split a submitted prompt into the person's words and any pasted content.

    A pasted terminal block is no goal for a call to open on, and a raw
    ``<pasted_content>`` tag is no sentence to speak.
    """

    __slots__ = ("_has_paste", "_raw", "_words")
    _raw: str
    _words: str
    _has_paste: bool

    def __new__(cls, raw: object) -> Self:
        """Take the prompt as the hook delivered it; anything but text is empty."""
        self = super().__new__(cls)
        self._raw = raw if isinstance(raw, str) else ""
        self._words, self._has_paste = self._split(self._raw)
        return self

    @property
    def words(self) -> str:
        """Return the person's own words; empty when the prompt is all paste."""
        return self._words

    @property
    def has_paste(self) -> bool:
        """Return whether the prompt held pasted content."""
        return self._has_paste

    def spoken(self) -> str:
        """Return the words with a note where a paste was, for the agent to read."""
        if not self._has_paste:
            return self._words
        return f"{self._words} {_PASTE_NOTE}".strip()

    @property
    def is_command(self) -> bool:
        """Return whether the prompt is a slash command, not a task."""
        return SlashCommand.is_typed(self._raw)

    @staticmethod
    def _split(raw: str) -> tuple[str, bool]:
        text, has_paste = raw, False
        for shape in (_CLOSED_PASTE, _OPEN_PASTE, _STRAY_TAG, _PASTE_MARK):
            text, count = shape.subn(" ", text)
            has_paste = has_paste or count > 0
        text = _SPACES.sub(" ", text).strip()
        if sum(1 for line in text.splitlines() if line.strip()) > _PASTE_LINES:
            return PromptText._lead(text), True
        return text, has_paste

    @staticmethod
    def _lead(text: str) -> str:
        """Return the short paragraph before the first blank line, if it is words."""
        lead = text.split("\n\n", 1)[0] if "\n\n" in text else ""
        lines = [line for line in lead.splitlines() if line.strip()]
        if len(lines) > _LEAD_LINES or _TERMINAL_LINE.search(lead):
            return ""
        return lead.strip()
