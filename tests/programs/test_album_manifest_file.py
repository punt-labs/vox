"""Tests for bounded album manifest reads that never wait."""

from __future__ import annotations

import contextlib
import logging
import os
from threading import Thread
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.programs.album_manifest_file import (
    _MAX_MANIFEST_BYTES,
    AlbumManifestFile,
)
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore

from .conftest import seed_album

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _run_beside_a_pipe(work: Callable[[], None], pipe: Path) -> None:
    """Run *work* on a thread, and fail if it waits for a writer on *pipe*.

    The daemon reads manifests on its event loop, where a blocked open stops
    everything, an asyncio timeout included.
    """
    thread = Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout=20)
    if thread.is_alive():
        # A writer lets the stuck open return, so the thread ends.
        with contextlib.suppress(OSError):
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        thread.join(timeout=20)
        pytest.fail(f"opening the pipe blocked; thread left: {thread.is_alive()}")


def test_manifest_at_the_ceiling_is_read_in_full(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(b"x" * _MAX_MANIFEST_BYTES)
    assert len(AlbumManifestFile(manifest).read_text()) == _MAX_MANIFEST_BYTES


def test_the_scan_skips_an_album_whose_manifest_is_a_pipe(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The scan runs as the daemon starts, so a wait here keeps it from starting.
    healthy = seed_album(tmp_path, 1)
    planted = tmp_path / "planted"
    planted.mkdir()
    os.mkfifo(planted / "manifest.json")
    found: list[str] = []

    def scan() -> None:
        found.extend(a.locator for a in FilesystemProgramStore(tmp_path).scan())

    with caplog.at_level(logging.ERROR):
        _run_beside_a_pipe(scan, planted / "manifest.json")
    assert found == [healthy]
    assert "skipping corrupt manifest in planted" in caplog.text
    assert "not a regular file" in caplog.text


def test_a_pipe_swapped_in_after_the_type_check_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locator = seed_album(tmp_path, 1)
    manifest = tmp_path / locator / "manifest.json"
    check = AlbumManifestFile._require_regular_file

    def checked_then_swapped(file: AlbumManifestFile) -> None:
        check(file)
        manifest.unlink()
        os.mkfifo(manifest)

    monkeypatch.setattr(
        AlbumManifestFile, "_require_regular_file", checked_then_swapped
    )
    refusals: list[str] = []

    def open_album() -> None:
        try:
            FilesystemProgramStore(tmp_path).open(locator)
        except OSError as exc:
            refusals.append(str(exc.strerror))

    _run_beside_a_pipe(open_album, manifest)
    assert refusals == ["not a regular file"]
