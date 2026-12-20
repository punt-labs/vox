"""Track which recorded note of each question a later note has replaced."""

from __future__ import annotations

from typing import Self, final

__all__ = ["NoteSupersession"]


@final
class NoteSupersession:
    """Remember each question's latest note key and the keys it retired."""

    __slots__ = ("_latest", "_retired")
    _latest: dict[str, str]  # Each question to the key of its latest recorded note.
    _retired: list[str]  # Keys of notes a later note of their question replaced.

    def __new__(cls) -> Self:
        """Start with no note recorded."""
        self = super().__new__(cls)
        self._latest, self._retired = {}, []
        return self

    def note(self, question: str | None, key: str) -> None:
        """Record ``key`` as the latest note of ``question``, retiring the last."""
        if question is None:
            return
        old = self._latest.get(question)
        if old is not None and old != key:
            self._retired.append(old)
        self._latest[question] = key

    def take_retired(self) -> list[str]:
        """Return, once, the keys of notes a later note of their question replaced."""
        retired, self._retired = self._retired, []
        return retired
