"""Real MP3 files with real ID3 tags, in folders to be indexed."""

from __future__ import annotations

import io
import os
import time
from functools import cache
from typing import TYPE_CHECKING

import pytest
from mutagen.id3 import ID3, TALB, TCON, TPOS, TRCK
from pydub import AudioSegment

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["settle", "write_broken", "write_mp3"]

_FRAMES = {"album": TALB, "genre": TCON, "track": TRCK, "disc": TPOS}


@cache
def silence(ms: int = 200) -> bytes:
    """Return ``ms`` of encoded silence, with no header that says its length.

    A made track has none either: cut short, it is a valid, shorter MP3.
    """
    out = io.BytesIO()
    sound = AudioSegment.silent(duration=ms, frame_rate=44_100)
    sound.export(out, format="mp3", parameters=["-write_xing", "0"])
    return out.getvalue()


def settle(path: Path, age: float = 60) -> Path:
    """Date the file's last write ``age`` seconds ago; return its path."""
    then = time.time() - age
    os.utime(path, (then, then))
    return path


def write_broken(path: Path) -> Path:
    """Write a settled file that is named as an MP3 and holds no audio."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("no audio")
    return settle(path)


def write_mp3(path: Path, **tags: str) -> Path:
    """Write a settled MP3 whose only tags are the ``album``... given."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(silence())
    ID3(path).delete(path)
    if tags:
        frames = ID3()
        for field, value in tags.items():
            frames.add(_FRAMES[field](encoding=3, text=[value]))
        frames.save(path)
    return settle(path)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return an empty music root."""
    path = tmp_path / "music"
    path.mkdir()
    return path
