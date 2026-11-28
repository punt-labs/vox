"""The notes one briefed call collects, sealed complete or partial when it ends."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Literal, Self, final

from punt_vox.voxd.log_text import LogText
from punt_vox.voxd.voice_call.call_outcome import CallEnd
from punt_vox.voxd.voice_call.handoff_note import HandoffNote
from punt_vox.voxd.voice_call.handoff_report import HandoffReport
from punt_vox.voxd.voice_call.note_rules import NoteRules

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome
    from punt_vox.voxd.voice_call.handoff_file import HandoffFile
    from punt_vox.voxd.voice_call.handoff_note import NoteFields

__all__ = ["Handoff"]

logger = logging.getLogger(__name__)

type HandoffStatus = Literal["collecting", "complete", "partial"]

_HUNG_UP: Final = "the caller hung up before the agent closed the call"


@final
class Handoff:
    """Collect a briefed call's notes while it is live, then seal them once.

    A note the agent sent that was not recorded when the call ended is kept as
    unconfirmed, so a hang-up never turns a discussed point into a skipped one.
    Once sealed the handoff never changes.
    """

    __slots__ = (
        "_brief",
        "_call_id",
        "_live",
        "_notes",
        "_pending",
        "_reason",
        "_status",
        "_store",
        "_superseded",
        "_unconfirmed",
    )
    _brief: CallBrief
    _call_id: str
    _store: HandoffFile
    _live: bool
    _status: HandoffStatus
    _reason: str | None  # None unless the seal found a reason for partial.
    _notes: list[HandoffNote]
    _superseded: set[int]
    _pending: dict[str, dict[str, object]]  # Sent by the agent, not yet recorded.
    _unconfirmed: list[dict[str, object]]  # What was still pending at the seal.

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Start collecting the notes of ``call_id`` for the questions of ``brief``."""
        self = super().__new__(cls)
        self._brief, self._call_id, self._store = brief, call_id, store
        self._live, self._status, self._reason = False, "collecting", None
        self._notes, self._superseded = [], set()
        self._pending, self._unconfirmed = {}, []
        return self

    @property
    def status(self) -> HandoffStatus:
        """Return whether the handoff is still collecting, or sealed how."""
        return self._status

    def go_live(self) -> None:
        """Start taking notes: the conversation is open."""
        self._live = True

    def receive(self, key: str, parameters: dict[str, object]) -> None:
        """Note that the agent sent a note, before anything answers it."""
        if self._status == "collecting":
            self._pending[key] = dict(parameters)

    def settle(self, key: str, *, held: bool) -> None:
        """Forget a received note once it was answered, unless it waits for a yes."""
        if not held:
            self._pending.pop(key, None)

    def decline(self, key: str) -> None:
        """Forget a held note the person said no to."""
        self._pending.pop(key, None)

    def validate(self, fields: NoteFields) -> None:
        """Raise why the note cannot be recorded, naming the valid choices."""
        if not self._live:
            raise ValueError("there are no notes to take: the call is not live")
        if self._status != "collecting":
            raise ValueError("there are no notes to take: the call has ended")
        NoteRules(self._brief, self._standing()).check(fields)

    def record(self, fields: NoteFields) -> HandoffNote:
        """Record a note, rewrite the private file, and return the numbered note."""
        self.validate(fields)
        note = HandoffNote(len(self._notes) + 1, fields)
        self._notes.append(note)
        if fields.supersedes is not None:
            self._superseded.add(fields.supersedes)
        self._persist()
        return note

    def seal(self, outcome: CallOutcome) -> None:
        """Seal the handoff once the call is final; a sealed handoff stays."""
        if outcome.state not in {"ended", "failed"}:
            raise ValueError("the call has not ended")
        if self._status != "collecting":
            return
        self._unconfirmed = [self._unconfirmed_item(p) for p in self._pending.values()]
        self._pending.clear()
        self._reason = self._why_partial(outcome)
        self._status = "complete" if self._reason is None else "partial"
        self._persist()

    def wire(self) -> dict[str, object]:
        """Return the handoff as the session reads it."""
        report = self._report()
        sealed = self._status != "collecting"
        return {
            "call_id": self._call_id,
            "status": self._status,
            "partial_reason": self._reason,
            "answers": report.answers(),
            "decisions": report.decisions(),
            "instructions": report.instructions(),
            "unresolved": [*report.unresolved(sealed=sealed), *self._unconfirmed],
        }

    def _standing(self) -> tuple[HandoffNote, ...]:
        return tuple(n for n in self._notes if n.number not in self._superseded)

    def _report(self) -> HandoffReport:
        standing = self._standing()
        held = frozenset(
            q for item in self._unconfirmed if isinstance(q := item["question"], str)
        )
        return HandoffReport(self._brief, standing, held)

    def _why_partial(self, outcome: CallOutcome) -> str | None:
        if outcome.state == "failed":
            return f"the call failed: {outcome.error}"
        if outcome.ended_by is not CallEnd.AGENT:
            return _HUNG_UP
        if unanswered := self._report().unanswered():
            return f"questions not answered: {', '.join(unanswered)}"
        if self._unconfirmed:
            return "a note was not confirmed before the call ended"
        return None

    @staticmethod
    def _unconfirmed_item(parameters: dict[str, object]) -> dict[str, object]:
        text, kind, question = (
            parameters.get("text"),
            parameters.get("kind"),
            parameters.get("question"),
        )
        return {
            "why": "unconfirmed",
            "kind": kind if isinstance(kind, str) else None,
            "text": text if isinstance(text, str) else "",
            "question": question if isinstance(question, str) else None,
        }

    def _persist(self) -> None:
        """Rewrite the private file; losing it never costs the call a note."""
        asked = [{"question": q.id, "ask": q.ask} for q in self._brief.questions]
        try:
            self._store.write({**self.wire(), "asked": asked})
        except OSError as exc:
            logger.warning("Call handoff file not written (%s)", LogText.failure(exc))
