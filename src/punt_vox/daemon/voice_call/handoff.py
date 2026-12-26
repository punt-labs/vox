"""The notes one briefed call collects, sealed complete or partial when it ends."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.daemon.log_text import LogText
from punt_vox.daemon.voice_call.handoff_note import NoteFields, NoteKind
from punt_vox.daemon.voice_call.note_ledger import NoteLedger
from punt_vox.daemon.voice_call.note_rules import check_note

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.call_outcome import CallOutcome
    from punt_vox.daemon.voice_call.handoff_file import HandoffFile
    from punt_vox.daemon.voice_call.handoff_note import HandoffNote

__all__ = ["Handoff"]

logger = logging.getLogger(__name__)

type Phase = Literal["waiting", "collecting", "complete", "partial"]


@final
class _HandoffWriter:
    """Write the private file without ever costing the call a note.

    A failed write is logged with the call's id and remembered, so the handoff
    can tell the session its notes may not be on disk.
    """

    __slots__ = ("_asked", "_call_id", "_store", "_stored")
    _asked: list[dict[str, str]]  # What the brief asked: file readers need it.
    _call_id: str
    _store: HandoffFile
    _stored: bool  # False from a failed write until the next one works.

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Write ``call_id``'s handoff through ``store``, with ``brief``'s asks."""
        self = super().__new__(cls)
        self._asked = [{"question": q.id, "ask": q.ask} for q in brief.questions]
        self._call_id, self._store, self._stored = call_id, store, True
        return self

    @property
    def stored(self) -> bool:
        """Return whether the latest write reached the file."""
        return self._stored

    def write(self, document: dict[str, object]) -> None:
        """Replace the file with ``document``; a failure is logged, not raised."""
        try:
            # A write that lands is a stored handoff, whatever the last write did.
            self._store.write({**document, "asked": self._asked, "stored": True})
        except OSError as exc:
            self._stored = False
            logger.warning(
                "Handoff file of call %s not written (%s)",
                self._call_id,
                LogText(exc).failure(),
            )
        else:
            self._stored = True


@final
class _HandoffReport:
    """Read the notes that still stand against the questions the brief asked."""

    __slots__ = ("_brief", "_by_kind", "_notes")
    _brief: CallBrief
    _notes: tuple[HandoffNote, ...]
    # Every kind has an entry, in note order, so a reader never misses a key.
    _by_kind: dict[NoteKind, tuple[HandoffNote, ...]]

    def __new__(cls, brief: CallBrief, notes: tuple[HandoffNote, ...]) -> Self:
        """Bind the brief and the notes no later note replaced."""
        self = super().__new__(cls)
        self._brief, self._notes = brief, notes
        self._by_kind = {
            kind: tuple(n for n in notes if n.fields.kind is kind) for kind in NoteKind
        }
        return self

    def answers(self) -> list[dict[str, object]]:
        """Return each answer with the ask and options copied from the brief."""
        found: list[dict[str, object]] = []
        for note in self._by_kind[NoteKind.ANSWER]:
            if note not in self._latest_per_question:
                continue
            question = self._brief.question(str(note.fields.question))
            found.append(
                {
                    "question": question.id,
                    "ask": question.ask,
                    "options": [{"id": o.id, "text": o.text} for o in question.options],
                    "choice": note.fields.choice,
                    "said": note.fields.text,
                }
            )
        return found

    def decisions(self) -> list[str]:
        """Return what the person settled that was not a question."""
        return [n.fields.text for n in self._by_kind[NoteKind.DECISION]]

    def instructions(self) -> list[str]:
        """Return what the person wants done."""
        return [n.fields.text for n in self._by_kind[NoteKind.INSTRUCTION]]

    def unanswered(self) -> list[str]:
        """Return the asked questions the person neither answered nor postponed."""
        settled = {n.fields.question for n in self._notes if n.fields.question}
        return [q.id for q in self._brief.questions if q.id not in settled]

    def unresolved(self, *, sealed: bool) -> list[dict[str, object]]:
        """Return the postponed and open points, and once sealed the undiscussed."""
        # A question's latest answer or deferral decides: one answered after it
        # was deferred is no longer open, one deferred after it was answered no
        # longer has an answer to apply.
        items: list[dict[str, object]] = [
            self._open(note)
            for note in self._by_kind[NoteKind.OPEN]
            if note.fields.question is None or note in self._latest_per_question
        ]
        if sealed:
            for question_id in self.unanswered():
                question = self._brief.question(question_id)
                items.append(
                    {
                        "question": question.id,
                        "ask": question.ask,
                        "why": "not discussed",
                    }
                )
        return items

    @property
    def _latest_per_question(self) -> tuple[HandoffNote, ...]:
        """Return the answers and deferrals that are the last word on a question."""
        latest = {
            n.fields.question: n
            for n in self._notes
            if n.fields.question is not None
            and n.fields.kind in {NoteKind.ANSWER, NoteKind.OPEN}
        }
        return tuple(latest.values())

    def _open(self, note: HandoffNote) -> dict[str, object]:
        if note.fields.question is None:
            return {"why": "open", "text": note.fields.text}
        question = self._brief.question(note.fields.question)
        return {"question": question.id, "ask": question.ask, "why": "deferred"}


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
    _writer: _HandoffWriter
    _phase: Phase  # Waiting for the conversation, collecting, or sealed.
    _reason: str | None  # None unless the seal found a reason for partial.
    _ledger: NoteLedger

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Start collecting the notes of ``call_id`` for the questions of ``brief``."""
        self = super().__new__(cls)
        self._brief, self._call_id = brief, call_id
        self._writer = _HandoffWriter(brief, call_id, store)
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
        check_note(fields, self._brief, self._ledger.standing())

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
        self._reason = outcome.partial_reason(
            self._report().unanswered(), is_stored=is_stored
        )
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

    def _report(self) -> _HandoffReport:
        return _HandoffReport(self._brief, self._ledger.standing())

    def _persist(self) -> None:
        """Rewrite the private file; losing it never costs the call a note."""
        self._writer.write(self.wire())
