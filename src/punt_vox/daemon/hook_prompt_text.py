"""A prompt's own words: what the person said, apart from what they pasted."""

from __future__ import annotations

import logging
import re
from typing import Final, Self, final

from punt_vox.core.hook_context_projection import HookText

__all__ = ["PASTE_NOTE", "PromptText"]

logger = logging.getLogger(__name__)

# A path such as `/usr/bin/python` or `/README.md` has a slash or a dot inside its
# first word, so it is a task that mentions a path, not a command. A prompt like
# "/etc is broken" is read as a command because text alone cannot tell it from
# "/clear"; the cost is that the previous goal stays.
_COMMAND: Final = re.compile(r"\s*/[\w:-]+(\s|$)")
# A closed paste runs from the nearest opening tag before its closing tag, so a
# typed mention of the tag earlier in the prompt is not swallowed with it.
_CLOSED_PASTE: Final = re.compile(
    r"<pasted_content\b[^>]*>(?:(?!<pasted_content\b).)*?</pasted_content>", re.S
)
_OPENING_TAG: Final = re.compile(r"<pasted_content\b[^>]*>")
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
PASTE_NOTE: Final = "[pasted text omitted]"
_NOTE_RUN: Final = re.compile(
    rf"{re.escape(PASTE_NOTE)}(?:\s*{re.escape(PASTE_NOTE)})+"
)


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

    def typed(self) -> str:
        """Return the prompt whole, with a note where the hook marked a paste.

        Only a paste the prompt marks completely (a closed tag or a
        ``[Pasted text]`` mark) becomes the note: an unclosed or stray tag cannot
        be told from typed text, so it stays. The line-count heuristic that
        shortens the goal never applies here, so the agent can read everything
        the person typed.
        """
        text = _PASTE_MARK.sub(PASTE_NOTE, _CLOSED_PASTE.sub(PASTE_NOTE, self._raw))
        text = self._cut_paste_noted(text)
        return _NOTE_RUN.sub(PASTE_NOTE, text).strip()

    @property
    def is_command(self) -> bool:
        """Return whether the person typed a slash command, which is never a goal.

        ``/vox:call`` is what places a call, so it must not be what it opens on.
        """
        return _COMMAND.match(self._raw) is not None

    @staticmethod
    def _cut_paste_noted(text: str) -> str:
        """Note a paste whose closing tag the hook cut off with the rest of the text.

        The hook keeps the first characters of a prompt too large to send and
        marks the cut with ``HookText.ELLIPSIS``. A big paste is how a prompt gets
        that large, so an opening tag left in such a prompt starts a paste that
        runs to the end. In a prompt that was not cut, an unclosed tag is typed.
        """
        if not text.endswith(HookText.ELLIPSIS):
            return text
        tags = list(_OPENING_TAG.finditer(text))
        return f"{text[: tags[-1].start()]}{PASTE_NOTE}" if tags else text

    @staticmethod
    def _split(raw: str) -> tuple[str, bool]:
        text, has_paste = raw, False
        for shape in (_CLOSED_PASTE, _OPEN_PASTE, _STRAY_TAG, _PASTE_MARK):
            text, count = shape.subn(" ", text)
            has_paste = has_paste or count > 0
        text = _SPACES.sub(" ", text).strip()
        if len(PromptText._lines(text)) > _PASTE_LINES:
            words, long_paste = PromptText._long(text)
            return words, has_paste or long_paste
        return text, has_paste

    @staticmethod
    def _long(text: str) -> tuple[str, bool]:
        """Split an untagged prompt of many lines into its words and a paste flag.

        With a terminal prompt in it the prompt is taken for a pasted session and
        only a short lead paragraph counts. Without one it is typed text, so a
        lead that is too long falls back to its first lines rather than leaving
        the previous goal in place.
        """
        lines = PromptText._lines(text)
        is_terminal = _TERMINAL_LINE.search(text) is not None
        lead = PromptText._lead(text)
        words = lead or ("" if is_terminal else "\n".join(lines[:_LEAD_LINES]))
        logger.info(
            "Prompt text: the paste heuristic kept %d of %d lines",
            len(PromptText._lines(words)),
            len(lines),
        )
        return words, is_terminal or bool(lead)

    @staticmethod
    def _lines(text: str) -> list[str]:
        return [line for line in text.splitlines() if line.strip()]

    @staticmethod
    def _lead(text: str) -> str:
        """Return the short paragraph before the first blank line, if it is words."""
        lead = text.split("\n\n", 1)[0] if "\n\n" in text else ""
        if len(PromptText._lines(lead)) > _LEAD_LINES or _TERMINAL_LINE.search(lead):
            return ""
        return lead.strip()
