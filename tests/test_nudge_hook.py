"""Tests for the auto-vibe nudge hook (plugins/claude_code/nudge_hook.py)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest
from punt_vox.plugins.claude_code.nudge_hook import NudgeHook

if TYPE_CHECKING:
    from punt_vox.client.sync_protocol import SyncClient

_ROOT = Path("/work/repo")
_DUE = NudgeReply(mode="auto", before=4, turns=0, due=True)


@final
class _Counter:
    """A voxd stand-in that records each request and gives one fixed answer."""

    __slots__ = ("_answer", "_asked")
    _answer: NudgeReply | Exception
    _asked: list[NudgeRequest]

    def __new__(cls, answer: NudgeReply | Exception) -> Self:
        self = super().__new__(cls)
        self._answer = answer
        self._asked = []
        return self

    @property
    def asked(self) -> list[NudgeRequest]:
        return self._asked

    def vibe_nudge(self, request: NudgeRequest) -> NudgeReply:
        self._asked.append(request)
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def _hook(counter: _Counter, session: str = "s") -> NudgeHook:
    # The hook makes one call of the client; the stand-in has just that one.
    return NudgeHook(lambda: cast("SyncClient", counter), _ROOT, session)


def _run(counter: _Counter) -> object:
    return _hook(counter).run()


def test_a_due_reminder_is_emitted_and_traced(hermetic_vibe_trace: Path) -> None:
    counter = _Counter(_DUE)
    assert _run(counter) == {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": NudgeHook.REMINDER,
        }
    }
    assert counter.asked == [NudgeRequest(repo="/work/repo", session="s")]
    trace = (hermetic_vibe_trace / "vibe-trace.log").read_text(encoding="utf-8")
    assert "[vibe-trace] nudge fired counter=5->0 mode=auto" in trace


def test_a_prompt_that_is_not_due_is_silent(hermetic_vibe_trace: Path) -> None:
    assert _run(_Counter(NudgeReply(mode="auto", before=0, turns=1))) is None
    assert not (hermetic_vibe_trace / "vibe-trace.log").exists()


@pytest.mark.parametrize(
    "failure",
    [VoxdConnectionError("voxd is not running"), VoxdProtocolError("no answer")],
)
def test_a_prompt_voxd_did_not_count_is_silent_and_never_sent_again(
    failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    counter = _Counter(failure)
    assert _run(counter) is None
    assert len(counter.asked) == 1
    assert f"vibe-nudge: prompt not counted: {failure}" in caplog.text


def test_a_payload_that_names_no_session_is_not_counted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    counter = _Counter(_DUE)
    assert _hook(counter, session="").run() is None
    assert counter.asked == []
    assert "prompt not counted: vibe_nudge requires a valid session_id" in caplog.text


def test_a_count_that_was_not_saved_is_silent(caplog: pytest.LogCaptureFixture) -> None:
    unsaved = NudgeReply(mode="auto", before=4, turns=4, error="read-only")
    assert _run(_Counter(unsaved)) is None
    assert "vibe-nudge: count not saved for /work/repo: read-only" in caplog.text


def test_reset_starts_the_count_over() -> None:
    counter = _Counter(NudgeReply(mode="auto", before=3, turns=0))
    _hook(counter).reset()
    assert counter.asked == [NudgeRequest(repo="/work/repo", session="s", reset=True)]
