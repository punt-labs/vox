"""The music verbs through the installed command and the installed MCP server."""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import pytest
from _playback_rate import Reading, Stretch
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from punt_vox.core.dirs import DEFAULT_CONFIG_DIR

from .private_vox import PrivateVox
from .test_installed_mcp import _installed_binary

pytestmark = pytest.mark.e2e

_LONG = "long-tones"
_SHORT = "short-tones"
_SHORT_S = 2.0
_VERBS = (
    *("create", "play", "pause", "resume", "stop", "next", "prev", "back", "forward"),
    *("shuffle", "repeat", "speed", "status", "list", "show", "get", "remove"),
)


@contextmanager
def _private_vox() -> Generator[PrivateVox]:
    """Yield an installed vox with a home of its own; stop its daemon at the end."""
    # A Unix socket path holds about 100 bytes, so the home must be short.
    with tempfile.TemporaryDirectory(prefix="vox-", dir="/tmp") as home:
        private = PrivateVox(_installed_binary(), Path(home))
        try:
            yield private
        finally:
            private.stop()


@pytest.fixture(scope="module")
def shared_vox() -> Iterator[PrivateVox]:
    """Run one daemon for the file, with a long album and a short one."""
    with _private_vox() as private:
        private.album(_LONG, tracks=3, seconds=60)
        private.album(_SHORT, tracks=2, seconds=_SHORT_S)
        private.start()
        yield private


@pytest.fixture
def vox(shared_vox: PrivateVox) -> PrivateVox:
    """Return the shared daemon, silent and with every setting at its default."""
    shared_vox.silence()
    return shared_vox


@pytest.fixture
def own_vox() -> Iterator[PrivateVox]:
    """Run a daemon for one test that restarts it or breaks its files."""
    with _private_vox() as private:
        private.start()
        yield private


def _settings(vox: PrivateVox) -> tuple[object, object, object]:
    """Return shuffle, repeat and speed, each read with its own command."""
    return (
        vox.music("shuffle")["shuffle"],
        vox.music("repeat")["repeat"],
        vox.music("speed")["speed"],
    )


def _reading(vox: PrivateVox) -> Reading:
    """Return the position with the clock before and after the read.

    Each read starts a whole ``vox`` process, so the two can be a second apart.
    """
    asked = time.monotonic()
    position = vox.elapsed()
    return Reading(asked, position, time.monotonic())


def test_the_settings_are_read_and_changed_with_nothing_playing(
    vox: PrivateVox,
) -> None:
    assert _settings(vox) == (False, False, 1.0)

    assert vox.run("shuffle", "on").stdout.strip() == "Shuffle: On"
    assert vox.run("repeat", "on").stdout.strip() == "Repeat: On"
    assert vox.run("speed", "1.25").stdout.strip() == "Speed: 1.25x"

    assert _settings(vox) == (True, True, 1.25)
    shown = vox.run("status").stdout.splitlines()
    assert shown[:2] == [
        "Nothing playing.",
        "  Shuffle: On · Repeat: On · Speed: 1.25x",
    ]


def test_the_settings_survive_a_restart_both_on_and_off(own_vox: PrivateVox) -> None:
    vox = own_vox
    vox.music("shuffle", "on")
    vox.music("repeat", "on")
    vox.music("speed", "1.5")
    vox.stop()
    vox.start()
    assert _settings(vox) == (True, True, 1.5)

    vox.music("shuffle", "off")
    vox.music("repeat", "off")
    vox.music("speed", "1")
    vox.stop()
    vox.start()
    assert _settings(vox) == (False, False, 1.0)


def test_a_setting_that_cannot_be_saved_warns_when_changed_and_when_read(
    own_vox: PrivateVox,
) -> None:
    # A folder in place of the settings file: no save can land.
    (own_vox.home / DEFAULT_CONFIG_DIR / "playback-settings.json").mkdir()

    changed = own_vox.music("shuffle", "on")
    read = own_vox.music("shuffle")

    assert (changed["shuffle"], read["shuffle"]) == (True, True)
    assert "restart may undo" in str(changed["warning"])
    assert read["warning"] == changed["warning"]


@pytest.mark.parametrize("words", [("shuffle", "maybe"), ("speed", "1.22")])
def test_a_value_that_is_not_one_is_a_usage_error(
    vox: PrivateVox, words: tuple[str, str]
) -> None:
    assert vox.run(*words).returncode == 2
    assert _settings(vox) == (False, False, 1.0)


@pytest.mark.parametrize("skip", ["back", "forward"])
def test_a_skip_with_nothing_playing_says_so(vox: PrivateVox, skip: str) -> None:
    reply = vox.music(skip)

    assert (reply["applied"], reply["message"]) == (False, "Nothing playing.")


def test_the_skips_move_ten_seconds_and_keep_the_pause(vox: PrivateVox) -> None:
    vox.play(_LONG)
    vox.music("pause")
    vox.wait_for(lambda: vox.program()["paused"] is True, "the pause")
    before = vox.elapsed()

    assert vox.music("forward")["applied"] is True
    vox.wait_for(lambda: vox.elapsed() > before + 9, "the skip forward")
    assert vox.elapsed() == pytest.approx(before + 10, abs=1)

    assert vox.music("back")["applied"] is True
    vox.wait_for(lambda: vox.elapsed() < before + 1, "the skip back")
    assert vox.elapsed() == pytest.approx(before, abs=1)
    assert (vox.track(), vox.program()["paused"]) == (1, True)


def test_a_speed_changes_what_plays_without_interrupting_it(vox: PrivateVox) -> None:
    vox.play(_LONG)

    vox.music("speed", "1.5")
    time.sleep(1)  # a buffer filled at the old speed plays out first
    first = _reading(vox)
    time.sleep(10)
    # Each position may be 0.25 s off, which tests/levels/test_position.py allows.
    played = Stretch(first, _reading(vox), margin=0.5)

    assert played.tells_apart(1.0, 1.5), f"the readings took too long: {played}"
    assert played.fits(1.5), played
    assert vox.track() == 1


def test_an_album_stops_after_its_last_track(vox: PrivateVox) -> None:
    vox.play(_SHORT)

    vox.wait_for(lambda: vox.track() is None, "the album to end")

    assert vox.run("status").stdout.splitlines()[0] == "Nothing playing."


def test_repeat_starts_the_album_again(vox: PrivateVox) -> None:
    vox.music("repeat", "on")
    vox.play(_SHORT)

    vox.wait_for(lambda: vox.track() == 2, "the last track")
    vox.wait_for(lambda: vox.track() == 1, "the first track again")


def test_next_is_refused_after_the_last_track_until_repeat_is_on(
    vox: PrivateVox,
) -> None:
    vox.play(_LONG)
    vox.music("next")
    vox.music("next")
    vox.wait_for(lambda: vox.track() == 3, "the last track")

    refused = vox.music("next")
    assert (refused["applied"], refused["message"]) == (False, "No next track.")

    vox.music("repeat", "on")
    assert vox.track() == 3
    assert vox.music("next")["applied"] is True
    vox.wait_for(lambda: vox.track() == 1, "the first track")


def test_shuffle_plays_every_track_once_and_leaves_the_playing_one_alone(
    vox: PrivateVox,
) -> None:
    vox.play(_LONG)
    vox.music("shuffle", "on")
    heard = [vox.track()]

    for _ in range(2):
        assert vox.music("next")["applied"] is True
        vox.wait_for(lambda: vox.track() not in heard, "another track")
        heard.append(vox.track())

    assert heard[0] == 1
    assert sorted(track or 0 for track in heard) == [1, 2, 3]
    assert vox.music("next")["message"] == "No next track."


def test_the_command_has_exactly_the_agreed_verbs(vox: PrivateVox) -> None:
    refused = {verb for verb in _VERBS if vox.run(verb, "--help").returncode != 0}

    assert refused == set()
    assert [vox.run(old).returncode for old in ("on", "new")] == [2, 2]


def test_show_lists_the_parts_under_the_numbers_that_play_takes(
    vox: PrivateVox,
) -> None:
    shown = vox.music("show", _LONG)
    parts = cast("list[dict[str, object]]", shown["parts"])
    assert [part["part"] for part in parts] == [1, 2, 3]

    assert vox.music("play", _LONG, "--part", "3")["applied"] is True
    vox.wait_for(lambda: vox.track() == 3, "the third track")


def test_show_reads_titles_and_lengths_from_the_files(vox: PrivateVox) -> None:
    parts = cast("list[dict[str, object]]", vox.music("show", _SHORT)["parts"])

    assert [part["title"] for part in parts] == ["220 Hz", "440 Hz"]
    # An MP3 holds whole frames of 26 ms, and the encoder may pad by one or two.
    length = pytest.approx(_SHORT_S * 1000, abs=60)
    assert [part["duration_ms"] for part in parts] == [length, length]


def test_get_copies_an_album_and_remove_deletes_it(own_vox: PrivateVox) -> None:
    own_vox.stop()
    own_vox.album(_SHORT, tracks=2, seconds=_SHORT_S)
    own_vox.start()
    target = own_vox.home / "copies"
    target.mkdir()

    copy = Path(str(own_vox.music("get", _SHORT, str(target))["path"]))
    assert copy.is_relative_to(target)
    assert len(list(copy.glob("*.mp3"))) == 2

    own_vox.music("remove", _SHORT)
    assert own_vox.music("list")["programs"] == []
    assert len(list(copy.glob("*.mp3"))) == 2


def _agent_server(vox: PrivateVox) -> StdioServerParameters:
    """Return how to start the installed MCP server against this daemon."""
    return StdioServerParameters(
        command=str(_installed_binary()),
        args=["mcp", "--sessionless"],
        env=vox.env,
        cwd=vox.home,
    )


async def test_the_agent_has_exactly_one_tool_for_each_agreed_verb(
    vox: PrivateVox,
) -> None:
    async with (
        stdio_client(_agent_server(vox)) as (rx, tx),
        ClientSession(rx, tx) as client,
    ):
        await client.initialize()
        names = [tool.name for tool in (await client.list_tools()).tools]

    music = sorted(name for name in names if name.startswith("music"))
    assert music == sorted(f"music_{verb}" for verb in _VERBS)


async def test_the_agent_tool_changes_the_same_settings(vox: PrivateVox) -> None:
    server = _agent_server(vox)
    calls: tuple[tuple[str, dict[str, object]], ...] = (
        ("music_shuffle", {"enabled": True}),
        ("music_repeat", {"enabled": True}),
        ("music_speed", {"speed": 1.25}),
        ("music_back", {}),
    )
    messages: list[str] = []
    async with stdio_client(server) as (rx, tx), ClientSession(rx, tx) as client:
        await client.initialize()
        for tool, arguments in calls:
            reply = (await client.call_tool(tool, arguments)).content[0]
            assert reply.type == "text"
            messages.append(json.loads(reply.text)["message"])

    assert messages == [
        "♪ Shuffle: On",
        "♪ Repeat: On",
        "♪ Speed: 1.25x",
        "♪ Nothing playing.",
    ]
    assert _settings(vox) == (True, True, 1.25)
