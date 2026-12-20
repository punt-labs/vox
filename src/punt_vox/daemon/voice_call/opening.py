"""What the agent knows and says first: the prompt and the opening message."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_agent.contracts import SessionOptions
from punt_vox.daemon.voice_call.greeting import CallGreeting
from punt_vox.daemon.voice_call.seed import CallSeed
from punt_vox.daemon.voice_call.session_greeting import SessionGreeting

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.session_block import SessionBlock
    from punt_vox.daemon.workers.types import WorkerPayload

__all__ = ["CallOpening"]


@final
class CallOpening:
    """Build one call's session options from one worker snapshot."""

    __slots__ = ("_brief", "_projects", "_session", "_workers")
    _projects: tuple[str, ...]
    _workers: list[WorkerPayload]
    _brief: CallBrief | None  # None: an unbriefed call.
    _session: SessionBlock | None  # None: a fresh call, so the hello greets.

    def __new__(
        cls,
        projects: tuple[str, ...],
        workers: list[WorkerPayload],
        *,
        brief: CallBrief | None = None,
        session: SessionBlock | None = None,
    ) -> Self:
        """Bind the allowlisted repositories, the registry snapshot and the brief.

        A ``session`` makes this a session call: it opens mid-thread, not with
        the hello.
        """
        self = super().__new__(cls)
        self._projects = projects
        self._workers = workers
        self._brief = brief
        self._session = session
        return self

    def options(
        self, tool_ids: tuple[str, ...], labels: dict[str, str], away: str
    ) -> SessionOptions:
        """Greet first, then say what happened away; the agent always speaks first."""
        topic = None if self._brief is None else self._brief.topic
        if self._session is None:
            greeting = CallGreeting(self._projects, topic=topic).spoken()
        else:
            greeting = SessionGreeting(self._session, topic=topic).spoken()
        seed = CallSeed(
            self._projects, self._workers, brief=self._brief, session=self._session
        )
        return SessionOptions(
            seed.prompt(labels),
            tool_ids,
            first_message=" ".join(filter(None, (greeting, away))),
        )
