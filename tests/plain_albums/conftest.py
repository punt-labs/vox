"""Real MP3 files with real ID3 tags, and stores that look at them."""

from __future__ import annotations

import io
import time
from functools import cache
from typing import TYPE_CHECKING

import pytest
from mutagen.id3 import ID3, TALB, TCON, TPOS, TRCK
from pydub import AudioSegment

from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.catalog import Album

__all__ = ["later", "looked", "write_mp3"]

_FRAMES = {"album": TALB, "genre": TCON, "track": TRCK, "disc": TPOS}


@cache
def silence(ms: int = 200) -> bytes:
    """Return ``ms`` of encoded silence."""
    out = io.BytesIO()
    AudioSegment.silent(duration=ms, frame_rate=44_100).export(out, format="mp3")
    return out.getvalue()


def write_mp3(path: Path, **tags: str) -> Path:
    """Write an MP3 whose only tags are the ``album``, ``genre``... given."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(silence())
    ID3(path).delete(path)
    if tags:
        frames = ID3()
        for field, value in tags.items():
            frames.add(_FRAMES[field](encoding=3, text=[value]))
        frames.save(path)
    return path


def looked(store: FilesystemProgramStore) -> tuple[Album, ...]:
    """Look at the folders, then return every album in them."""
    store.look()
    return store.scan()


def later() -> float:
    """Return a time by which every file written so far has gone quiet."""
    return time.time() + 60


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return an empty music root."""
    path = tmp_path / "music"
    path.mkdir()
    return path


@pytest.fixture
def store(root: Path) -> FilesystemProgramStore:
    """Return a store over ``root`` for which every folder is quiet."""
    return FilesystemProgramStore(root, later)
