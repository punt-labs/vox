"""A click on a row of the Playing tab, from what Lux sends to what mpv loads."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, cast

import pytest
from programs.conftest import seed_album

from punt_vox.core.types.programs.mpv_event import EndFileReason

from .live_window import ScriptedEngine, Window, playing, settled, until
from .lux_text import shown

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.service import ProgramService

# The table has another id with each set of columns; a seeded track has a length.
_TABLE = "music.playing", "music.playing.timed"


def _key(window: Window, place: int) -> str:
    """Return the key of the row at ``place``, counted from 1."""
    rows = cast("list[list[object]]", window.element(*_TABLE)["rows"])
    return str(rows[place - 1][0])


def _marked(window: Window) -> list[int]:
    """Return the places of the rows that are highlighted."""
    table = window.element(*_TABLE)
    styles = cast("list[dict[str, object]]", table["cell_styles"])
    marked = {style["row_id"] for style in styles}
    rows = cast("list[list[object]]", table["rows"])
    return [place for place, row in enumerate(rows, 1) if str(row[0]) in marked]


async def _listed(window: Window, tracks: int = 3) -> None:
    """Wait until the Playing tab lists the tracks."""
    await until(
        lambda: (
            len(cast("list[object]", window.element(*_TABLE).get("rows", []))) == tracks
        )
    )


def _loaded(engine: ScriptedEngine) -> list[str]:
    """Return the files mpv was told to load, in order."""
    return [part.identity for part in engine.speaker.parts]


async def test_the_clicked_track_plays_and_the_next_ones_follow(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, _service):
        await engine.speaker.wait_for(1)
        await _listed(window)
        assert _marked(window) == [1]

        window.click(window.element(*_TABLE), _key(window, 2))
        await engine.speaker.wait_for(2)
        await until(lambda: _marked(window) == [2])

        for loads in (3, 4):
            engine.speaker.handles[-1].finish(EndFileReason.EOF)
            await engine.speaker.wait_for(loads)

    assert _loaded(engine) == [
        "a3f1c9/001.mp3",
        "a3f1c9/002.mp3",
        "a3f1c9/003.mp3",
        "a3f1c9/001.mp3",
    ]


async def test_each_click_on_the_same_track_starts_it_again(tmp_path: Path) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, _service):
        await _listed(window)
        keys = []
        for loads in (2, 3):
            await engine.speaker.wait_for(loads - 1)
            keys.append(_key(window, 1))
            window.click(window.element(*_TABLE), keys[-1])
            await engine.speaker.wait_for(loads)

    assert _loaded(engine) == ["a3f1c9/001.mp3"] * 3
    # Lux says nothing of a click on the row it still holds selected.
    assert keys[0] != keys[1]


async def test_a_click_while_paused_plays(tmp_path: Path) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        await _listed(window)
        service.pause()

        window.click(window.element(*_TABLE), _key(window, 3))
        await engine.speaker.wait_for(2)

    assert _loaded(engine)[1] == "a3f1c9/003.mp3"
    assert engine.speaker.paused_flags == [False, False]


async def test_a_track_that_moved_to_another_place_is_the_one_that_plays(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        await _listed(window)
        seen = _key(window, 3)
        shutil.rmtree(tmp_path / service.catalog_albums()[0].locator)
        seed_album(tmp_path, 1, 3, 4, name="Night Drive")

        window.click(window.element(*_TABLE), seen)
        await engine.speaker.wait_for(2)

    assert _loaded(engine)[1] == "a3f1c9/003.mp3"


async def test_a_click_on_a_row_of_the_last_album_plays_its_track(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    seed_album(tmp_path, 1, 2, name="Dawn", album_id="0bbbbb")
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        first = engine.speaker.parts[0].identity.partition("/")[0]
        await until(lambda: bool(window.element(*_TABLE).get("rows")))
        await until(lambda: shown(_key(window, 1)) != "")
        seen = _key(window, 2)
        other = next(a for a in service.catalog_albums() if a.id.value != first)
        service.replay_album(other.id)
        await engine.speaker.wait_for(2)

        window.click(window.element(*_TABLE), seen)
        await engine.speaker.wait_for(3)

    loaded = _loaded(engine)
    assert loaded[2] == loaded[0].replace("001", "002")
    assert loaded[1] != loaded[0]


def _lose_the_track(root: Path, service: ProgramService) -> None:
    """Take the second track out of the album."""
    shutil.rmtree(root / service.catalog_albums()[0].locator)
    seed_album(root, 1, 3, name="Night Drive")


def _lose_the_file(root: Path, service: ProgramService) -> None:
    """Delete only the audio file of the second track."""
    (root / service.catalog_albums()[0].locator / "002.mp3").unlink()


@pytest.mark.parametrize("lose", [_lose_the_track, _lose_the_file])
async def test_a_track_that_is_gone_is_refused_and_the_music_goes_on(
    tmp_path: Path, lose: Callable[[Path, ProgramService], None]
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        await _listed(window)
        seen = _key(window, 2)
        lose(tmp_path, service)

        window.click(window.element(*_TABLE), seen)
        await settled()

        assert window.status == "⚠ couldn't play Night Drive — that track is gone"
        assert _loaded(engine) == ["a3f1c9/001.mp3"]
        assert _marked(window) == [1]
