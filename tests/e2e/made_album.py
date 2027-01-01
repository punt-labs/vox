"""Albums that a private daemon makes, and what their MP3s say of how."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

from mutagen.id3 import ID3, TXXX

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from .private_vox import PrivateVox

__all__ = [
    "complete_prompts",
    "finished",
    "library",
    "make",
    "record",
    "rows",
    "tracks",
    "vox_frames",
]

# Each frame of the record, and the field of an origin that holds it.
_FIELDS = {
    "vox base prompt": "base_prompt",
    "vox style": "style",
    "vox mood": "mood",
    "vox model": "model",
    "vox date": "date",
    "vox request": "user_request",
}
_SOURCE_FIELDS = {
    "vox based on id": "id",
    "vox based on album": "album",
    "vox based on track": "track",
    "vox based on title": "title",
}


def library(vox: PrivateVox) -> Path:
    """Return the folder that holds the daemon's albums."""
    return vox.home / "Music" / "vox"


def make(vox: PrivateVox, script: Mapping[str, object], *options: str) -> str:
    """Make an album with the command line; return its id once it is finished."""
    made = vox.music("create", *options, stdin=json.dumps(script))
    assert made["applied"] is True, made
    album = str(made["album_id"])
    finished(vox, album)
    return album


def finished(vox: PrivateVox, album: str) -> dict[str, object]:
    """Return what ``vox music show`` says once the album is no longer being made."""

    def making() -> object:
        program = cast("dict[str, object]", vox.music("show", album)["program"])
        return program["making"]

    vox.wait_for(lambda: making() is False, "the tracks to be made")
    return vox.music("show", album)


def tracks(vox: PrivateVox, album: str) -> list[Path]:
    """Return the MP3s in the folder that vox named for the album, in order."""
    return sorted(library(vox).glob(f"*-{album}/*.mp3"))


def rows(reply: Mapping[str, object], field: str) -> list[dict[str, object]]:
    """Return the objects that a reply lists under ``field``."""
    return cast("list[dict[str, object]]", reply[field])


def vox_frames(audio: Path) -> dict[str, str]:
    """Return the text of each frame that vox alone writes, by its name."""
    frames = [f for f in ID3(audio).getall("TXXX") if isinstance(f, TXXX)]
    return {f.desc: str(f) for f in frames if f.desc.startswith("vox ")}


def record(audio: Path) -> dict[str, object]:
    """Return the origin that the frames of ``audio`` hold, as a reply spells it."""
    frames = vox_frames(audio)
    origin: dict[str, object] = {
        field: frames[name] for name, field in _FIELDS.items() if name in frames
    }
    source: dict[str, object] = {
        field: int(frames[name]) if field == "track" else frames[name]
        for name, field in _SOURCE_FIELDS.items()
        if name in frames
    }
    return origin | ({"based_on": source} if source else {})


def complete_prompts(reply: Mapping[str, object]) -> dict[int, str]:
    """Rebuild each part's prompt by the rule that the text of the tool states."""
    bases = {
        number: str(origin["base_prompt"])
        for origin in rows(reply, "origins")
        for number in cast("list[int]", origin["parts"])
    }
    prompts: dict[int, str] = {}
    for part in rows(reply, "parts"):
        number = cast("int", part["part"])
        if "prompt" in part:
            prompts[number] = str(part["prompt"])
        elif "variation" in part:
            variation = str(part["variation"])
            base = bases[number]
            prompts[number] = f"{base} {variation}" if variation else base
    return prompts
