"""Tests for punt_vox.daemon.temp_synthesis -- a temp file no failure strands.

The cancel paths run through the pipeline in ``test_voxd_synthesis.py``; these
drive the function directly.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import threading
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.temp_synthesis import synthesize_to_temp

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.fixture(autouse=True)
def temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


async def _synthesis(write: bytes, voice: str = "matilda") -> Path:
    """Synthesize with a client that writes *write* to the output file."""

    def synthesize(_request: object, path: Path) -> None:
        path.write_bytes(write)

    return await _synthesis_running(synthesize, voice)


async def _synthesis_running(
    synthesize: Callable[[object, Path], None], voice: str = "matilda"
) -> Path:
    """Synthesize with a client that runs *synthesize* in the worker thread."""
    with patch("punt_vox.daemon.temp_synthesis.TTSClient") as client_cls:
        client_cls.return_value.synthesize.side_effect = synthesize
        return await synthesize_to_temp(
            MagicMock(), MagicMock(voice=voice), 5, OutputDiscard
        )


class _UnprintableError(Exception):
    """An error whose message cannot be rendered: ``str()`` itself raises."""

    def __str__(self) -> str:
        msg = "this error cannot be rendered"
        raise RuntimeError(msg)


def test_returns_the_written_file() -> None:
    path = asyncio.run(_synthesis(b"mp3 bytes"))

    assert path.read_bytes() == b"mp3 bytes"


def test_a_provider_failure_propagates_and_leaves_no_file(temp_dir: Path) -> None:
    def synthesize(_request: object, path: Path) -> None:
        path.write_bytes(b"half a file")
        raise ConnectionError("provider hung up")

    with pytest.raises(ConnectionError, match="provider hung up"):
        asyncio.run(_synthesis_running(synthesize))

    assert list(temp_dir.iterdir()) == []


def test_empty_output_raises_and_leaves_no_file(temp_dir: Path) -> None:
    """Caching an empty file would poison every identical request."""
    with pytest.raises(RuntimeError, match="missing or empty output file"):
        asyncio.run(_synthesis(b""))

    assert list(temp_dir.iterdir()) == []


def test_empty_output_names_the_caller_s_length() -> None:
    with pytest.raises(RuntimeError, match=r"size=0, chars_in=5"):
        asyncio.run(_synthesis(b""))


def test_empty_output_error_omits_private_voice() -> None:
    """The error the daemon logs must not include the caller's voice."""
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(_synthesis(b"", voice="x\nERROR forged record\ry"))

    message = str(caught.value)
    assert "\n" not in message
    assert "\r" not in message
    assert "forged record" not in message
    assert "voice=" not in message


@pytest.mark.parametrize("level", [logging.DEBUG, logging.WARNING])
def test_cancelled_then_unprintable_failure_leaves_no_file(
    temp_dir: Path, caplog: pytest.LogCaptureFixture, level: int
) -> None:
    """An abandoned worker's error whose ``str()`` raises cannot keep the
    done-callback from removing the file, whether or not the log line renders."""
    entered, release = threading.Event(), threading.Event()

    def synthesize(_request: object, path: Path) -> None:
        entered.set()
        release.wait(timeout=5)
        path.write_bytes(b"written after the cancel")
        raise _UnprintableError

    async def _drive() -> None:
        task = asyncio.create_task(_synthesis_running(synthesize))
        await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        for _ in range(200):  # the thread finishes, then the loop cleans up
            if not list(temp_dir.iterdir()):
                return
            await asyncio.sleep(0.01)

    with caplog.at_level(level, logger="punt_vox.daemon.output_discard"):
        asyncio.run(_drive())

    assert list(temp_dir.iterdir()) == []
