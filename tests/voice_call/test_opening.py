"""Tests for the session options built from one worker snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.daemon.voice_call.brief import CallBrief
from punt_vox.daemon.voice_call.greeting import call_greeting
from punt_vox.daemon.voice_call.return_brief import ReturnBrief
from punt_vox.daemon.voice_call.seed import CallSeed

from .fakes import payload

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.workers.types import WorkerPayload

_AWAY = "While you were away, the worker in repo finished: Done."


def _finished(folder: Path) -> tuple[Path, WorkerPayload]:
    """Return a departure file and a worker that has finished since it was written."""
    path = folder / "departure.json"
    path.write_text('{"worker": 1}')
    return path, payload("worker", last_assistant_message="Done.", result_seq=3)


def test_opening_speaks_the_greeting_alone_when_nothing_happened_away(
    tmp_path: Path,
) -> None:
    opener = ReturnBrief(tmp_path / "departure.json")
    options = opener.options([], ("/repo",), ("tool",))

    assert options.first_message == call_greeting(("/repo",))
    assert options.tool_ids == ("tool",)
    assert options.prompt == CallSeed(("/repo",), []).prompt()


def test_opening_puts_the_greeting_before_the_unchanged_away_text(
    tmp_path: Path,
) -> None:
    path, worker = _finished(tmp_path)

    options = ReturnBrief(path).options([worker], ("/repo",), ())

    labels = {"The worker in repo": "worker"}
    assert options.first_message == f"{call_greeting(('/repo',))} {_AWAY}"
    assert options.prompt == CallSeed(("/repo",), [worker]).prompt(labels)


def test_opening_keeps_the_prompt_within_the_seed_limit(tmp_path: Path) -> None:
    workers = [payload(f"w{i:03d}", "t" * 380, goal="g" * 380) for i in range(40)]
    opener = ReturnBrief(tmp_path / "departure.json")
    options = opener.options(workers, ("/a", "/b"), ())
    assert len(options.prompt.encode()) <= CallSeed.LIMIT


def test_a_briefed_opening_names_the_topic_and_carries_the_notes(
    tmp_path: Path,
) -> None:
    brief = CallBrief.from_wire({"topic": "the importer database"})
    opener = ReturnBrief(tmp_path / "departure.json", brief=brief)
    options = opener.options([], ("/repo",), ())

    assert options.first_message == call_greeting(("/repo",), topic=brief.topic)
    assert options.prompt == CallSeed(("/repo",), [], brief=brief).prompt()
    assert brief.render() in options.prompt


def test_a_briefed_opening_keeps_the_away_text_after_the_topic(tmp_path: Path) -> None:
    brief = CallBrief.from_wire({"topic": "the importer database"})
    path, worker = _finished(tmp_path)
    options = ReturnBrief(path, brief=brief).options([worker], ("/repo",), ())

    assert options.first_message is not None
    assert options.first_message.endswith(f" {_AWAY}")
