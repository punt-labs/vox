"""The notes one briefed call collects, sealed complete or partial when it ends."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.daemon.voice_call.handoff_note import NoteFields
from punt_vox.daemon.voice_call.handoff_report import HandoffReport
from punt_vox.daemon.voice_call.handoff_writer import HandoffWriter
from punt_vox.daemon.voice_call.note_ledger import NoteLedger
from punt_vox.daemon.voice_call.note_rules import NoteRules
from punt_vox.daemon.voice_call.partial_reason import PartialReason

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.call_outcome import CallOutcome
    from punt_vox.daemon.voice_call.handoff_file import HandoffFile
    from punt_vox.daemon.voice_call.handoff_note import HandoffNote

__all__ = ["Handoff"]

type Phase = Literal["waiting", "collecting", "complete", "partial"]


@final
class Handoff:
    """Collect a briefed call's notes while it is live, then seal them once.

    A note is the person's own word, recorded the moment the agent sends it.
    Once sealed the handoff never changes.
    """

    __slots__ = (
        "_brief",
        "_call_id",
        "_ledger",
        "_phase",
        "_reason",
        "_writer",
    )
    _brief: CallBrief
    _call_id: str
    _writer: HandoffWriter
    _phase: Phase  # Waiting for the conversation, collecting, or sealed.
    _reason: str | None  # None unless the seal found a reason for partial.
    _ledger: NoteLedger

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Start collecting the notes of ``call_id`` for the questions of ``brief``."""
        self = super().__new__(cls)
        self._brief, self._call_id = brief, call_id
        self._writer = HandoffWriter(brief, call_id, store)
        self._phase, self._reason = "waiting", None
        self._ledger = NoteLedger()
        return self

    def go_live(self) -> None:
        """Start taking notes: the conversation is open.

        The file is written now, so a daemon that dies before the first note
        still leaves a handoff the session reads as partial.
        """
        if self._phase == "waiting":
            self._phase = "collecting"
            self._persist()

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
        self._finish(outcome, is_stored=True)  # What this write will carry.
        self._persist()
        self._finish(outcome, is_stored=self._writer.stored)  # What it did carry.

    def _finish(self, outcome: CallOutcome, *, is_stored: bool) -> None:
        self._reason = PartialReason(
            outcome,
            self._report().unanswered(),
            is_stored=is_stored,
        ).text()
        self._phase = "complete" if self._reason is None else "partial"

    def wire(self) -> dict[str, object]:
        """Return the handoff as the session reads it."""
        report = self._report()
        sealed = self._phase in {"complete", "partial"}
        return {
            "call_id": self._call_id,
            "status": self._phase if sealed else "collecting",
            "partial_reason": self._reason,
            "stored": self._writer.stored,
            "answers": report.answers(),
            "decisions": report.decisions(),
            "instructions": report.instructions(),
            "unresolved": report.unresolved(sealed=sealed),
        }

    def _report(self) -> HandoffReport:
        return HandoffReport(self._brief, self._ledger.standing())

    def _persist(self) -> None:
        """Rewrite the private file; losing it never costs the call a note."""
        self._writer.write(self.wire())
