"""Real MP3 files with real ID3 tags, in folders to be indexed."""

from __future__ import annotations

import io
from functools import cache
from typing import TYPE_CHECKING

import pytest
from mutagen.id3 import ID3, TALB, TCON, TPOS, TRCK
from pydub import AudioSegment

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["write_mp3"]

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


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return an empty music root."""
    path = tmp_path / "music"
    path.mkdir()
    return path
