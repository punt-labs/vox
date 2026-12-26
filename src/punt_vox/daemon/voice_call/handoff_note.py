"""One thing the person said on a briefed call, as the agent reported it."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Final, Self

__all__ = ["HandoffNote", "NoteFields", "NoteKind"]

# Control (Cc), line separator (Zl) and paragraph separator (Zp): the characters
# that end a line or move a terminal, whichever way a reader splits text.
_BREAKING: Final = frozenset({"Cc", "Zl", "Zp"})


class NoteKind(StrEnum):
    """What a note is; the session carries out the first three."""

    ANSWER = "answer"  # To one of the brief's questions.
    DECISION = "decision"  # Settled, and not one of the questions.
    INSTRUCTION = "instruction"  # Something the person wants done.
    OPEN = "open"  # A point left open, or a question postponed.


@dataclass(frozen=True, slots=True)
class NoteFields:
    """The fields of one ``note_handoff`` call, checked for shape."""

    TEXT_CHARS: ClassVar[int] = 400
    ID_CHARS: ClassVar[int] = 32  # The brief's own limit for a question id.

    kind: NoteKind
    text: str
    question: (
        str | None
    )  # The brief's question id; None for a note about nothing asked.
    choice: str | None  # An offered option id; None for a free answer.
    supersedes: int | None  # The earlier note this one replaces.

    @classmethod
    def read(cls, arguments: dict[str, object]) -> Self:
        """Read the tool's arguments.

        Raises:
            ValueError: Naming the field that is missing or malformed.
        """
        kind = arguments.get("kind")
        kinds = {k.value: k for k in NoteKind}
        if not isinstance(kind, str) or kind not in kinds:
            raise ValueError(f"kind must be one of {', '.join(kinds)}")
        note_kind = kinds[kind]
        text = arguments.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        cls._no_brackets("text", text)
        cls._one_line("text", text.strip())
        if len(text) > cls.TEXT_CHARS:
            raise ValueError(
                f"text is {len(text)} characters; the limit is {cls.TEXT_CHARS}"
            )
        return cls(
            note_kind,
            text.strip(),
            cls._optional_text(arguments, "question"),
            cls._optional_text(arguments, "choice"),
            cls._optional_number(arguments),
        )

    @classmethod
    def identity(cls, arguments: dict[str, object]) -> dict[str, object]:
        """Return what a note says, trimmed, as the identity a re-ask shares.

        Arguments that do not read as a note are their own identity: the tool
        refuses them, and nothing is recorded under it.
        """
        try:
            fields = cls.read(arguments)
        except ValueError:
            return arguments
        return {
            "kind": fields.kind.value,
            "text": fields.text,
            "question": fields.question,
            "choice": fields.choice,
            "supersedes": fields.supersedes,
        }

    @staticmethod
    def _no_brackets(field: str, value: str) -> None:
        """Refuse ``[`` and ``]``: bracketed spans are tags a reply never voices."""
        if "[" in value or "]" in value:
            raise ValueError(f"{field} must not contain brackets")

    @staticmethod
    def _one_line(field: str, value: str) -> None:
        """Refuse a character that breaks a line or controls a terminal.

        Notes carry the person's words into a block of ``handoff ...`` lines the
        session acts on, so one that holds a line break could print a line that
        looks like an instruction of its own.
        """
        if any(unicodedata.category(c) in _BREAKING for c in value):
            raise ValueError(
                f"{field} must be one line, with no control or line-break characters"
            )

    @classmethod
    def _optional_text(cls, arguments: dict[str, object], field: str) -> str | None:
        value = arguments.get(field)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError(f"{field} must be a string")
        if len(value) > cls.ID_CHARS:
            raise ValueError(f"{field} is longer than {cls.ID_CHARS} characters")
        cls._no_brackets(field, value)
        cls._one_line(field, value)
        return value

    @staticmethod
    def _optional_number(arguments: dict[str, object]) -> int | None:
        value = arguments.get("supersedes")
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("supersedes must be a note number")
        return value


@dataclass(frozen=True, slots=True)
class HandoffNote:
    """A recorded note and the number the agent was given for it."""

    number: int
    fields: NoteFields
