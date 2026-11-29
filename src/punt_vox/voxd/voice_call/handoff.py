"""The notes one briefed call collects, sealed complete or partial when it ends."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Literal, Self, cast, final

from punt_vox.voxd.voice_call.handoff_note import NoteFields
from punt_vox.voxd.voice_call.handoff_report import HandoffReport
from punt_vox.voxd.voice_call.handoff_writer import HandoffWriter
from punt_vox.voxd.voice_call.note_ledger import NoteLedger
from punt_vox.voxd.voice_call.note_readback import NoteReadBack
from punt_vox.voxd.voice_call.note_rules import NoteRules
from punt_vox.voxd.voice_call.partial_reason import PartialReason
from punt_vox.voxd.voice_call.pending_notes import PendingNotes

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome
    from punt_vox.voxd.voice_call.handoff_file import HandoffFile
    from punt_vox.voxd.voice_call.handoff_note import HandoffNote

__all__ = ["Handoff"]

type Phase = Literal["waiting", "collecting", "complete", "partial"]


@final
class Handoff:
    """Collect a briefed call's notes while it is live, then seal them once.

    A note the agent sent that was not recorded when the call ended is kept as
    unconfirmed, so a hang-up never turns a discussed point into a skipped one.
    Once sealed the handoff never changes.
    """

    MAX_PENDING: ClassVar[int] = 12  # Twice the brief's six questions at most.

    __slots__ = (
        "_brief",
        "_call_id",
        "_ledger",
        "_pending",
        "_phase",
        "_reason",
        "_unconfirmed",
        "_writer",
    )
    _brief: CallBrief
    _call_id: str
    _writer: HandoffWriter
    _phase: Phase  # Waiting for the conversation, collecting, or sealed.
    _reason: str | None  # None unless the seal found a reason for partial.
    _ledger: NoteLedger
    _pending: PendingNotes  # Sent by the agent, not yet recorded.
    _unconfirmed: list[dict[str, object]]  # What was still pending at the seal.

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Start collecting the notes of ``call_id`` for the questions of ``brief``."""
        self = super().__new__(cls)
        self._brief, self._call_id = brief, call_id
        self._writer = HandoffWriter(brief, call_id, store)
        self._phase, self._reason = "waiting", None
        self._ledger, self._pending = NoteLedger(), PendingNotes()
        self._unconfirmed = []
        return self

    def go_live(self) -> None:
        """Start taking notes: the conversation is open.

        The file is written now, so a daemon that dies before the first note
        still leaves a handoff the session reads as partial.
        """
        if self._phase == "waiting":
            self._phase = "collecting"
            self._persist()

    def receive(self, key: str, parameters: dict[str, object]) -> None:
        """Note that the agent sent a note, before anything answers it."""
        if self._phase == "collecting" and self._is_holdable(key, parameters):
            self._pending.add(key, parameters)
            self._persist()

    def refuse_if_crowded(self, key: str) -> None:
        """Raise when the note under ``key`` has no place among the waiting notes."""
        if not self._pending.holds(key) and self._pending.count >= self.MAX_PENDING:
            raise ValueError(
                f"too many notes are waiting ({self.MAX_PENDING}); "
                "confirm or drop one before sending another"
            )

    def settle(self, key: str, *, held: bool) -> None:
        """Forget a received note once it was answered, unless it waits for a yes."""
        if not held:
            self.decline(key)

    def decline(self, key: str) -> None:
        """Forget a held note the person said no to, and the file's copy of it."""
        self._pending.drop(key)
        if self._phase == "collecting":
            self._persist()

    def validate(self, fields: NoteFields) -> None:
        """Raise why the note cannot be recorded, naming the valid choices."""
        if self._phase == "waiting":
            raise ValueError("there are no notes to take: the call is not live")
        if self._phase != "collecting":
            raise ValueError("there are no notes to take: the call has ended")
        NoteRules(self._brief, self._ledger.standing()).check(fields)

    def readback(self, fields: NoteFields) -> str:
        """Return what the agent must read aloud before the note is recorded."""
        return NoteReadBack(self._brief, self._ledger.standing()).of(fields)

    def substance(self, fields: NoteFields) -> str:
        """Return the part of the read-back that a yes must have heard."""
        return NoteReadBack(self._brief, self._ledger.standing()).substance(fields)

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
        self._finish(outcome, is_stored=True)  # What this write will carry.
        self._persist()
        self._finish(outcome, is_stored=self._writer.stored)  # What it did carry.

    def _finish(self, outcome: CallOutcome, *, is_stored: bool) -> None:
        self._reason = PartialReason(
            outcome,
            self._report().unanswered(),
            has_unconfirmed=bool(self._unconfirmed),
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
            "unresolved": [*report.unresolved(sealed=sealed), *self._unconfirmed],
        }

    def _is_holdable(self, key: str, parameters: dict[str, object]) -> bool:
        """Return whether a note could be recorded and has room to wait.

        An unreadable or oversized note is refused by the tool anyway; holding it
        would only grow the file the daemon rewrites for each note.
        """
        try:
            NoteFields.read(parameters)
        except ValueError:
            return False
        return self._pending.holds(key) or self._pending.count < self.MAX_PENDING

    def _report(self) -> HandoffReport:
        standing = self._ledger.standing()
        held = frozenset(
            q for item in self._unconfirmed if isinstance(q := item["question"], str)
        )
        return HandoffReport(self._brief, standing, held)

    def _persist(self) -> None:
        """Rewrite the private file; losing it never costs the call a note."""
        wire = self.wire()
        # A crash before the answer leaves the file as the only trace of a
        # note that has not been recorded yet.
        unresolved = [*cast("list[object]", wire["unresolved"]), *self._pending.items()]
        self._writer.write({**wire, "unresolved": unresolved})
