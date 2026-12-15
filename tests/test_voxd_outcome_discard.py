"""Tests for :class:`OutcomeDiscard` -- removing a synthesis outcome's audio."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from punt_vox.voxd.outcome_discard import OutcomeDiscard
from punt_vox.voxd.synthesis_result import SynthesisOutcome

if TYPE_CHECKING:
    import pytest


def _outcome(tmp_path: Path) -> SynthesisOutcome:
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"audio")
    return SynthesisOutcome(audio, cached=False)


def test_now_removes_the_audio(tmp_path: Path) -> None:
    outcome = _outcome(tmp_path)
    OutcomeDiscard(outcome).now()
    assert not outcome.path.exists()


def test_now_on_an_absent_file_is_quiet(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    OutcomeDiscard(SynthesisOutcome(tmp_path / "gone.mp3", cached=True)).now()
    assert caplog.text == ""


def test_a_failed_delete_is_logged_not_raised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A directory cannot be unlinked as a file: the OSError is logged.
    directory = tmp_path / "dir.mp3"
    directory.mkdir()
    OutcomeDiscard(SynthesisOutcome(directory, cached=False)).now()
    assert directory.exists()
    assert "Could not remove synthesized audio" in caplog.text


async def test_callback_removes_the_audio_and_logs_the_worker_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    outcome = _outcome(tmp_path)
    work: asyncio.Future[Path] = asyncio.get_running_loop().create_future()
    work.set_exception(OSError("disk full"))
    OutcomeDiscard(outcome, operation="cache write")(work)
    assert not outcome.path.exists()
    assert "Abandoned cache write failed: disk full" in caplog.text


async def test_callback_after_a_cancelled_worker_logs_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    outcome = _outcome(tmp_path)
    work: asyncio.Future[Path] = asyncio.get_running_loop().create_future()
    work.cancel()
    OutcomeDiscard(outcome)(work)
    assert not outcome.path.exists()
    assert "Abandoned" not in caplog.text
