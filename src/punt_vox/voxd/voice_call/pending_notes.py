"""The notes the agent sent that were not recorded yet, and why they wait."""

from __future__ import annotations

from typing import Self, final

from punt_vox.voxd.voice_call.plain_text import PlainText

__all__ = ["PendingNotes"]


@final
class PendingNotes:
    """Hold each note from the moment the agent sends it until it is answered.

    A note waits while its answer is in flight, or held for the person's yes. A
    call that ends with notes still here reports them as unconfirmed.
    """

    __slots__ = ("_notes",)
    _notes: dict[str, dict[str, object]]

    def __new__(cls) -> Self:
        """Start with nothing pending."""
        self = super().__new__(cls)
        self._notes = {}
        return self

    @property
    def count(self) -> int:
        """Return how many notes are pending."""
        return len(self._notes)

    def holds(self, key: str) -> bool:
        """Return whether the note under ``key`` is pending."""
        return key in self._notes

    def add(self, key: str, parameters: dict[str, object]) -> None:
        """Hold a note the agent just sent under its request key."""
        self._notes[key] = dict(parameters)

    def settle(self, key: str, *, held: bool) -> None:
        """Forget a note once it was answered, unless the answer holds it."""
        if not held:
            self._notes.pop(key, None)

    def drop(self, key: str) -> None:
        """Forget a held note the person said no to."""
        self._notes.pop(key, None)

    def items(self) -> list[dict[str, object]]:
        """Return every pending note as an unconfirmed item, keeping them."""
        return [self._item(parameters) for parameters in self._notes.values()]

    def drain(self) -> list[dict[str, object]]:
        """Return every pending note as an unconfirmed item, and forget them."""
        items = self.items()
        self._notes.clear()
        return items

    @staticmethod
    def _item(parameters: dict[str, object]) -> dict[str, object]:
        text, kind, question = (
            parameters.get("text"),
            parameters.get("kind"),
            parameters.get("question"),
        )
        # A pending note was not read as a note yet, so its text is the agent's
        # raw string: it is one line before it reaches the file or the session.
        return {
            "why": "unconfirmed",
            "kind": PlainText(kind).one_line() if isinstance(kind, str) else None,
            "text": PlainText(text).one_line() if isinstance(text, str) else "",
            "question": (
                PlainText(question).one_line() if isinstance(question, str) else None
            ),
        }
