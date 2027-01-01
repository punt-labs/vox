"""The record of how each track was made, through the installed command.

Each test makes albums with a private daemon whose ElevenLabs is a stand-in, then
reads the MP3s with mutagen or copies them to the library of a second daemon.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from typing import TYPE_CHECKING, cast

import pytest
from mutagen.id3 import ID3

from .made_album import (
    complete_prompts,
    library,
    make,
    record,
    rows,
    tracks,
    vox_frames,
)
from .private_vox import PrivateVox
from .test_installed_mcp import _installed_binary

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from .fake_elevenlabs import FakeElevenLabs

pytestmark = pytest.mark.e2e

# Every frame that vox writes for a player to show.
_STANDARD = ("TALB", "TBPM", "TCON", "TIT2", "TKEY", "TPE1", "TPE2", "TRCK")
_BASE = "Warm analog synthwave, instrumental, loopable"
_VARIATIONS = [f"Night street number {n}, slow arpeggio" for n in range(1, 13)]
_DAWN: dict[str, object] = {
    "base_prompt": _BASE,
    "variations": _VARIATIONS,
    "style": "synthwave",
    "vibe": "calm",
}
_SLOWER: dict[str, object] = {
    "base_prompt": "Slow synthwave, instrumental, 70 BPM",
    "style": "synthwave",
    "vibe": "sleepy",
    "user_request": "something like Dawn Patrol, but slower — très lent",
}


@pytest.fixture
def other() -> Iterator[PrivateVox]:
    """Run a second daemon, with an empty library and no ElevenLabs."""
    with PrivateVox.temporary(_installed_binary()) as private:
        private.start()
        yield private


def _listed(vox: PrivateVox, name: str, ready: int = 1) -> dict[str, object]:
    """Return the row of the album called ``name`` once it has ``ready`` tracks.

    The daemon may list a folder that is being copied in before all of it is there.
    """
    seen: list[dict[str, object]] = []

    def is_ready() -> bool:
        seen[:] = [a for a in rows(vox.music("list"), "programs") if a["name"] == name]
        return any(album["ready"] == ready for album in seen)

    try:
        vox.wait_for(is_ready, f"{name} to be listed with {ready} ready")
    except pytest.fail.Exception as exc:
        exc.add_note(f"last listed as {name}: {seen}")
        raise
    return next(album for album in seen if album["ready"] == ready)


def _origins(shown: dict[str, object]) -> list[dict[str, object]]:
    """Return the records of a reply without the numbers of their parts."""
    return [
        {key: value for key, value in origin.items() if key != "parts"}
        for origin in rows(shown, "origins")
    ]


def test_each_track_says_how_it_was_made(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")
    title = str(rows(vox.music("show", dawn), "parts")[2]["title"])
    options = ("--based-on", "Dawn Patrol", "--based-on-track", "3")
    slower = make(vox, _SLOWER, *options)

    assert elevenlabs.refused == []
    assert {asked["model_id"] for asked in elevenlabs.music_requests} == {"music_v1"}
    first = vox_frames(tracks(vox, dawn)[2])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", first.pop("vox date"))
    assert first == {
        "vox prompt": f"{_BASE} {_VARIATIONS[2]}",
        "vox base prompt": _BASE,
        "vox style": "synthwave",
        "vox mood": "calm",
        "vox model": "music_v1",
    }
    (audio,) = tracks(vox, slower)
    second = vox_frames(audio)
    assert second.pop("vox date")
    assert second == {
        "vox prompt": _SLOWER["base_prompt"],
        "vox base prompt": _SLOWER["base_prompt"],
        "vox style": "synthwave",
        "vox mood": "sleepy",
        "vox model": "music_v1",
        "vox request": _SLOWER["user_request"],
        "vox based on id": dawn,
        "vox based on album": "Dawn Patrol",
        "vox based on track": "3",
        "vox based on title": title,
    }


def test_the_frames_that_players_show_are_as_before(vox: PrivateVox) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")

    tags = ID3(tracks(vox, dawn)[2])

    title = rows(vox.music("show", dawn), "parts")[2]["title"]
    standard = {name: str(tags[name]) for name in _STANDARD if name in tags}
    assert standard == {
        "TALB": "Dawn Patrol",
        "TCON": "synthwave",
        "TIT2": title,
        "TPE1": "vox",
        "TPE2": "vox",
        "TRCK": "3/12",
    }


def test_show_gives_back_what_the_files_hold(vox: PrivateVox) -> None:
    dawn = make(vox, _DAWN | {"user_request": "music for a night drive"})
    files = tracks(vox, dawn)

    shown = vox.music("show", dawn)

    frames = [vox_frames(audio)["vox prompt"] for audio in files]
    assert complete_prompts(shown) == dict(enumerate(frames, start=1))
    assert [origin["parts"] for origin in rows(shown, "origins")] == [
        list(range(1, 13))
    ]
    assert _origins(shown) == [record(files[0])]
    lines = vox.run("show", dawn).stdout.splitlines()
    assert f"    prompt: {_VARIATIONS[0]}" in lines
    made = lines.index("  made from (parts 1-12):")
    assert lines[made + 1 :] == [
        "    request: music for a night drive",
        "    style: synthwave",
        "    mood: calm",
        "    model: music_v1",
        f"    date: {record(files[0])['date']}",
        f"    base prompt: {_BASE}",
    ]


def test_one_track_shows_its_prompt_once(vox: PrivateVox) -> None:
    text = vox.run("show", make(vox, _SLOWER)).stdout
    assert f"    base prompt: {_SLOWER['base_prompt']}\n" in text
    assert "    prompt:" not in text


def test_an_exported_album_keeps_its_record_in_another_library(
    vox: PrivateVox, other: PrivateVox
) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")
    here = vox.music("show", dawn)
    vox.music("get", dawn, str(vox.home / "out"))
    (exported,) = (vox.home / "out").iterdir()
    assert exported.name.endswith(f"_{dawn}")

    shutil.copytree(exported, library(other) / exported.name)

    row = _listed(other, "Dawn Patrol", ready=12)
    there = other.music("show", "Dawn Patrol")
    assert row["id"] != dawn
    assert complete_prompts(there) == complete_prompts(here)
    assert _origins(there) == _origins(here)


def test_a_folder_that_a_sync_brings_waits_for_its_index(
    vox: PrivateVox, other: PrivateVox
) -> None:
    album = make(vox, _SLOWER, "--title", "Slow Drive")
    source = tracks(vox, album)[0].parent
    target = library(other) / source.name
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("manifest.json"))
    other.wait_for(lambda: "waiting for the manifest" in other.log(), "the wait")
    assert other.music("list")["programs"] == []

    shutil.copy(source / "manifest.json", target)

    assert _listed(other, "Slow Drive")["id"] == album


def test_copied_files_keep_their_record_in_a_folder_of_the_users(
    vox: PrivateVox,
) -> None:
    album = make(vox, _SLOWER, "--title", "Slow Drive")
    (audio,) = tracks(vox, album)
    mine = library(vox) / "My Copy"
    mine.mkdir()
    shutil.copy(audio, mine)

    def copies() -> list[dict[str, object]]:
        albums = rows(vox.music("list"), "programs")
        return [row for row in albums if row["id"] != album]

    vox.wait_for(lambda: bool(copies()), "the copy to be listed")

    shown = vox.music("show", str(copies()[0]["id"]))
    assert _origins(shown) == [record(audio)]
    assert complete_prompts(shown) == {1: _SLOWER["base_prompt"]}


def test_the_record_outlives_the_source(vox: PrivateVox) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")
    slower = make(vox, _SLOWER, "--based-on", dawn)

    vox.music("remove", dawn)

    (origin,) = _origins(vox.music("show", slower))
    assert origin["based_on"] == {"id": dawn, "album": "Dawn Patrol"}
    assert f"based on: Dawn Patrol ({dawn})" in vox.run("show", slower).stdout


def test_what_was_not_given_is_not_recorded(vox: PrivateVox) -> None:
    (audio,) = tracks(vox, make(vox, {"base_prompt": _BASE}))
    assert vox_frames(audio).keys() == {
        "vox prompt",
        "vox base prompt",
        "vox model",
        "vox date",
    }


def test_an_album_without_records_shows_what_its_index_has(vox: PrivateVox) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")
    files = tracks(vox, dawn)
    for audio in files:
        tags, kept = ID3(audio), ID3()
        for name in ("TALB", "TCON", "TIT2", "TRCK"):
            kept.add(tags[name])
        kept.save(audio)
        assert vox_frames(audio) == {}
    before = [audio.read_bytes() for audio in files]

    shown = vox.music("show", dawn)
    text = vox.run("show", dawn).stdout

    prompts = [f"{_BASE} {variation}" for variation in _VARIATIONS]
    assert [part["prompt"] for part in rows(shown, "parts")] == prompts
    assert shown["origins"] == []
    assert f"    prompt: {prompts[0]}\n" in text
    assert text.endswith("  album tags: style synthwave, mood calm\n")
    assert [audio.read_bytes() for audio in files] == before


def test_music_from_elsewhere_has_no_record_and_plays(vox: PrivateVox) -> None:
    vox.album("Tones", 1, 5.0)
    album = str(_listed(vox, "Tones")["id"])

    shown = vox.music("show", album)

    (part,) = rows(shown, "parts")
    assert not {"prompt", "variation"} & part.keys()
    assert shown["origins"] == []
    vox.play(album)


@pytest.mark.parametrize(
    ("change", "options", "reason"),
    [
        ({}, ("--based-on", "No Such Album"), "no album named 'No Such Album'"),
        ({}, ("--based-on", " "), "blank"),
        ({}, ("--based-on", "Tones", "--based-on-track", "9"), "no finished track 9"),
        ({}, ("--based-on-track", "1"), "based_on_track needs based_on"),
        ({"based_on": "Tones"}, (), "use the option --based-on"),
        ({"user_request": "slow\0er"}, (), "user_request has a NUL"),
        ({"user_request": "slower \ud83d"}, (), "user_request has a NUL"),
        ({"base_prompt": "pads\0"}, (), "base_prompt has a NUL"),
        ({"style": "amb\0ient"}, (), "style has a NUL"),
        ({"vibe": "calm\ud83d"}, (), "vibe has a NUL"),
        (
            {"variations": ["drums\0", *_VARIATIONS[1:]]},
            (),
            "variation 1 has a NUL",
        ),
    ],
)
def test_a_refused_request_makes_and_spends_nothing(
    vox: PrivateVox,
    elevenlabs: FakeElevenLabs,
    change: dict[str, object],
    options: tuple[str, ...],
    reason: str,
) -> None:
    vox.album("Tones", 1, 1.0)
    _listed(vox, "Tones")

    done = vox.run("create", *options, stdin=json.dumps(_SLOWER | change))

    assert done.returncode != 0
    assert reason in " ".join((done.stdout + done.stderr).split())
    assert len(rows(vox.music("list"), "programs")) == 1
    assert (elevenlabs.music_requests, elevenlabs.refused) == ([], [])


def test_the_source_is_the_track_that_was_named(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    """Track 2 is still being made, so track 3 is part 2 and part 3 is track 4."""
    released = elevenlabs.hold("number 2,")
    made = vox.music("create", stdin=json.dumps(_DAWN))
    dawn = str(made["album_id"])

    def titles() -> dict[tuple[object, object], object]:
        parts = rows(vox.music("show", dawn), "parts")
        return {(part["part"], part["track"]): part["title"] for part in parts}

    try:
        vox.wait_for(lambda: {(2, 3), (3, 4)} <= titles().keys(), "tracks 3 and 4")
        assert "  part 2 (track 3): " in vox.run("show", dawn).stdout
        slower = make(vox, _SLOWER, "--based-on", dawn, "--based-on-track", "3")
        title = titles()[2, 3]
    finally:
        released.set()

    source = cast("dict[str, object]", record(tracks(vox, slower)[0])["based_on"])
    assert (source["track"], source["title"]) == (3, title)


def _damage(audio: Path) -> None:
    """Give the file an ID3 header of a version that does not exist."""
    audio.write_bytes(b"ID3\x09" + audio.read_bytes()[4:])


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_a_part_that_cannot_be_read_says_why(vox: PrivateVox) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")
    files = tracks(vox, dawn)
    _damage(files[1])
    # Not removed: the daemon drops a track whose file is gone when it next looks.
    files[3].chmod(0)
    files[5].write_bytes(bytes(10) + files[5].read_bytes()[10:])  # no header

    shown = vox.music("show", dawn)

    faults = {
        part["part"]: str(part["unreadable"])
        for part in rows(shown, "parts")
        if "unreadable" in part
    }
    assert faults.keys() == {2, 4, 6}, faults
    assert faults[4] == "Permission denied"
    assert faults[6] == "the file has no tags"
    assert str(vox.home) not in json.dumps(faults)
    assert complete_prompts(shown) == {
        n: f"{_BASE} {variation}" for n, variation in enumerate(_VARIATIONS, start=1)
    }
    text = vox.run("show", dawn).stdout
    assert "(tags not readable: Permission denied)" in text
