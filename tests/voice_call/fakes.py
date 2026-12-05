"""Test doubles for the voice call's worker surface and playback stream."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, cast

from punt_vox.voxd.pcm_loss import DeviceLoss
from punt_vox.voxd.pcm_output import OutputDeviceLostError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from punt_vox.voxd.hook_exchanges import Exchange
    from punt_vox.voxd.hook_snapshot import HookContextSnapshot
    from punt_vox.voxd.workers.steering_types import DecisionChoice, SteerReceipt
    from punt_vox.voxd.workers.types import WorkerPayload


def payload(worker_id: str, task: str = "edit", **report: object) -> WorkerPayload:
    return {
        "id": worker_id,
        "provider": "tmux",
        "harness": "claude",
        "session": f"vox-{worker_id}",
        "project": "/repo",
        "worktree": f"/wt/{worker_id}",
        "branch": f"vox/{worker_id}",
        "task": task,
        "state": "ready",
        "created_at": f"2026-11-22T00:00:{len(worker_id):02d}Z",
        "last_report": dict(report),
    }


class FakeWorkers:
    """Record calls; ``gate`` holds start open to model a slow worker launch."""

    def __init__(self, projects: tuple[str, ...] = ("/repo",)) -> None:
        self.allowed = projects
        self.started: list[tuple[str, str]] = []
        self.steered: list[tuple[str, str, bool]] = []
        self.choices: list[DecisionChoice | None] = []  # None records ordinary text.
        self.stopped: list[str] = []
        self.known: list[WorkerPayload] = []
        self.gate = asyncio.Event()
        self.gate.set()

    def repos(self) -> tuple[str, ...]:
        return self.allowed

    async def start(self, task: str, project: str) -> WorkerPayload:
        self.started.append((task, project))
        await self.gate.wait()
        worker = payload(f"w{len(self.started)}-0000-aaaa", task)
        self.known.append(worker)
        return worker

    async def stop(self, worker_id: str) -> WorkerPayload:
        self.stopped.append(worker_id)
        worker = next(w for w in self.known if w["id"] == worker_id)
        return {**worker, "state": "stopped"}

    async def workers(self) -> list[WorkerPayload]:
        return list(self.known)

    async def steer(
        self,
        worker_id: str,
        words: str,
        *,
        urgent: bool,
        prompt_epoch: int,
        choice: DecisionChoice | None = None,  # None submits ordinary follow-up text.
        prompt_seq: int
        | None = None,  # None is ordinary text, not a permission answer.
    ) -> SteerReceipt:
        assert prompt_epoch >= 0
        self.steered.append((worker_id, words, urgent))
        self.choices.append(choice)
        return {
            "worker_id": worker_id,
            "heard": True,
            "receipt_seq": 1,
            "urgent": urgent,
            "choice": choice,
        }


class FakeSink:
    def __init__(self) -> None:
        self.fed: list[bytes] = []
        self.starts: list[bool] = []  # Whether each chunk began an utterance.
        self.flushed = 0
        self.finished = False
        self.note: str | None = None

    def feed(self, pcm: bytes, *, starts_utterance: bool = False) -> None:
        self.fed.append(pcm)
        self.starts.append(starts_utterance)

    def flush(self) -> None:
        self.flushed += 1

    def finish(self) -> None:
        self.finished = True

    async def wait(self) -> None:
        assert self.finished


class FakePlayback:
    """Hand out one fake sink per stream and count releases of the mutex."""

    def __init__(self) -> None:
        self.sinks: list[FakeSink] = []
        self.released = 0
        self.mutex = asyncio.Lock()
        self.play_out_s = 0.0  # How long the last reply takes to play out.

    @asynccontextmanager
    async def stream_pcm(self, *, locked: bool = False) -> AsyncGenerator[FakeSink]:
        assert locked
        assert self.mutex.locked()
        sink = FakeSink()
        self.sinks.append(sink)
        try:
            yield sink
        finally:
            self.released += 1


class UnconfirmedPlayback(FakePlayback):
    """A device that never confirms a finished stream played out: exit raises."""

    @asynccontextmanager
    async def stream_pcm(self, *, locked: bool = False) -> AsyncGenerator[FakeSink]:
        async with super().stream_pcm(locked=locked) as sink:
            yield sink
        await asyncio.sleep(self.play_out_s)
        msg = "output device stopped before the PCM stream played out"
        raise OutputDeviceLostError(msg)


class LatePlayback(FakePlayback):
    """A device that confirmed after the bound: the reply played, a note is kept."""

    @asynccontextmanager
    async def stream_pcm(self, *, locked: bool = False) -> AsyncGenerator[FakeSink]:
        async with super().stream_pcm(locked=locked) as sink:
            yield sink
        await asyncio.sleep(self.play_out_s)
        sink.note = DeviceLoss.UNCONFIRMED.message


class FakeSessions:
    """A hook store holding the snapshots a test gives it, by session ID."""

    def __init__(self, **snapshots: HookContextSnapshot) -> None:
        self._snapshots = snapshots
        self._exchanges: dict[str, tuple[Exchange, ...]] = {}
        self._lost: dict[str, str] = {}

    def lost(self, session: str, reason: str) -> FakeSessions:
        """Say *session* no longer holds its earliest turns, for *reason*."""
        self._lost[session] = reason
        return self

    def earlier_lost(self, session: str) -> str:
        return self._lost.get(session, "")

    def said(self, session: str, *turns: Exchange) -> FakeSessions:
        """Give *session* these recent exchanges, oldest first."""
        self._exchanges[session] = turns
        return self

    def exchanges(self, session: str) -> tuple[Exchange, ...]:
        return self._exchanges.get(session, ())

    def snapshot(self, session: str) -> HookContextSnapshot:
        if session not in self._snapshots:
            raise LookupError("no hook context for that session")
        return self._snapshots[session]


def snapshot(**fields: object) -> HookContextSnapshot:
    """Return a hook snapshot with a goal, overridden by *fields*."""
    base: dict[str, object] = {
        "session_started": True,
        "goal": "fix the flaky importer test",
        "active_files": [],
        "in_flight_tool": None,
        "last_results": [],
        "open_failure": None,
        "last_assistant_message": None,
        "gaps": {
            "highest_seen": 0,
            "missing_ranges": [],
            "missing_count": 0,
            "untracked_through": 0,
        },
        "pending_decision": None,
        "prompt_epoch": 0,
        "turn_seq": 0,
        "last_event_at": 0.0,
    }
    return cast("HookContextSnapshot", {**base, **fields})
