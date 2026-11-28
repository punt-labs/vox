"""The notes one briefed call collects, sealed complete or partial when it ends."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Literal, Self, final

from punt_vox.voxd.log_text import LogText
from punt_vox.voxd.voice_call.call_outcome import CallEnd
from punt_vox.voxd.voice_call.handoff_report import HandoffReport
from punt_vox.voxd.voice_call.note_ledger import NoteLedger
from punt_vox.voxd.voice_call.note_rules import NoteRules
from punt_vox.voxd.voice_call.pending_notes import PendingNotes

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome
    from punt_vox.voxd.voice_call.handoff_file import HandoffFile
    from punt_vox.voxd.voice_call.handoff_note import HandoffNote, NoteFields

__all__ = ["Handoff"]

logger = logging.getLogger(__name__)

type Phase = Literal["waiting", "collecting", "complete", "partial"]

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
        "_ledger",
        "_pending",
        "_phase",
        "_reason",
        "_store",
        "_unconfirmed",
    )
    _brief: CallBrief
    _call_id: str
    _store: HandoffFile
    _phase: Phase  # Waiting for the conversation, collecting, or sealed.
    _reason: str | None  # None unless the seal found a reason for partial.
    _ledger: NoteLedger
    _pending: PendingNotes  # Sent by the agent, not yet recorded.
    _unconfirmed: list[dict[str, object]]  # What was still pending at the seal.

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Start collecting the notes of ``call_id`` for the questions of ``brief``."""
        self = super().__new__(cls)
        self._brief, self._call_id, self._store = brief, call_id, store
        self._phase, self._reason = "waiting", None
        self._ledger = NoteLedger()
        self._pending, self._unconfirmed = PendingNotes(), []
        return self

    def go_live(self) -> None:
        """Start taking notes: the conversation is open."""
        if self._phase == "waiting":
            self._phase = "collecting"

    def receive(self, key: str, parameters: dict[str, object]) -> None:
        """Note that the agent sent a note, before anything answers it."""
        if self._phase == "collecting":
            self._pending.add(key, parameters)

    def settle(self, key: str, *, held: bool) -> None:
        """Forget a received note once it was answered, unless it waits for a yes."""
        self._pending.settle(key, held=held)

    def decline(self, key: str) -> None:
        """Forget a held note the person said no to."""
        self._pending.drop(key)

    def validate(self, fields: NoteFields) -> None:
        """Raise why the note cannot be recorded, naming the valid choices."""
        if self._phase == "waiting":
            raise ValueError("there are no notes to take: the call is not live")
        if self._phase != "collecting":
            raise ValueError("there are no notes to take: the call has ended")
        NoteRules(self._brief, self._ledger.standing()).check(fields)

    def record(self, fields: NoteFields) -> HandoffNote:
        """Record a note, rewrite the private file, and return the numbered note."""
        self.validate(fields)
        note = self._ledger.add(fields)
        self._persist()
        return note

    def seal(self, outcome: CallOutcome) -> None:
        """Seal the handoff once the call is final; a sealed handoff stays."""
        if outcome.state not in {"ended", "failed"}:
            raise ValueError("the call has not ended")
        if self._phase in {"complete", "partial"}:
            return
        self._unconfirmed = self._pending.drain()
        self._reason = self._why_partial(outcome)
        self._phase = "complete" if self._reason is None else "partial"
        self._persist()

    def wire(self) -> dict[str, object]:
        """Return the handoff as the session reads it."""
        report = self._report()
        sealed = self._phase in {"complete", "partial"}
        return {
            "call_id": self._call_id,
            "status": self._phase if sealed else "collecting",
            "partial_reason": self._reason,
            "answers": report.answers(),
            "decisions": report.decisions(),
            "instructions": report.instructions(),
            "unresolved": [*report.unresolved(sealed=sealed), *self._unconfirmed],
        }

    def _report(self) -> HandoffReport:
        standing = self._ledger.standing()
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

    def _persist(self) -> None:
        """Rewrite the private file; losing it never costs the call a note."""
        asked = [{"question": q.id, "ask": q.ask} for q in self._brief.questions]
        try:
            self._store.write({**self.wire(), "asked": asked})
        except OSError as exc:
            logger.warning("Call handoff file not written (%s)", LogText.failure(exc))
