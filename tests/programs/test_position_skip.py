"""Tests for a skip in ``PositionReader``: where it lands, and what is shown."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.core.types.programs.mpv_event import MpvCommand
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.mpv import position_reader

from .test_position_reader import (
    _FIRST,
    _follow,
    _Listener,
    _Mpv,
    _settle,
    _shown,
    reader,
)

if TYPE_CHECKING:
    from punt_vox.daemon.programs.mpv.mpv_client import MpvClient
    from punt_vox.daemon.programs.mpv.position_reader import PositionReader

__all__ = ["reader"]


async def _playing(reader: PositionReader, elapsed: float) -> _Mpv:
    """Follow a part of 195 seconds that has played for *elapsed*."""
    mpv = _Mpv(elapsed=elapsed)
    _follow(reader, _FIRST, mpv)
    await _settle()
    return mpv


@pytest.mark.parametrize(
    ("elapsed", "seconds", "lands"),
    [(60.0, 10, 70.0), (60.0, -10, 50.0), (4.0, -10, 0.0), (190.0, 10, 194.0)],
)
async def test_a_skip_lands_within_the_part(
    reader: PositionReader, elapsed: float, seconds: int, lands: float
) -> None:
    mpv = await _playing(reader, elapsed)
    mpv.fall_silent()
    command = reader.skip(seconds)
    assert command is not None
    verb, place, how = command.args
    assert (verb, how) == ("seek", "absolute+exact")
    assert place == pytest.approx(lands, abs=0.05)
    assert _shown(reader).elapsed_ms == pytest.approx(lands * 1000, abs=50)


async def test_a_skip_forward_near_the_end_never_goes_back(
    reader: PositionReader,
) -> None:
    mpv = await _playing(reader, 194.5)  # of 195 seconds
    mpv.fall_silent()
    assert reader.skip(10) is None  # mpv is told nothing
    assert _shown(reader).elapsed_ms == 194_500
    assert reader.skip(-10) is not None
    assert _shown(reader).elapsed_ms == pytest.approx(184_500, abs=50)


async def test_three_quick_skips_add_up(reader: PositionReader) -> None:
    mpv = await _playing(reader, 60.0)
    mpv.fall_silent()
    for _ in range(3):
        reader.skip(10)
    assert _shown(reader).elapsed_ms == pytest.approx(90_000, abs=50)


async def test_a_skip_leaves_a_paused_part_paused(reader: PositionReader) -> None:
    mpv = await _playing(reader, 60.0)
    mpv.properties["core-idle"] = True
    reader.hold()
    reader.skip(10)
    shown = _shown(reader)
    assert shown.elapsed_ms == pytest.approx(70_000, abs=50)
    assert not shown.advancing


async def test_a_skip_is_announced_at_once(reader: PositionReader) -> None:
    await _playing(reader, 60.0)
    listener = _Listener()
    changes = ChangeSignal()
    changes.subscribe(listener)
    reader.attach_change_signal(changes)
    reader.skip(10)
    assert listener.count == 1


async def test_a_place_mpv_has_not_left_yet_is_not_shown(
    reader: PositionReader,
) -> None:
    """mpv goes on naming the old place until it has made the jump."""
    mpv = await _playing(reader, 60.0)
    mpv.fall_silent("time-pos")
    mpv.change()  # a question asked before the skip
    await _settle()
    reader.skip(10)
    mpv.answer()
    mpv.change()  # and one asked just after it
    await _settle()
    assert _shown(reader).elapsed_ms == pytest.approx(70_000, abs=50)


async def test_the_place_is_read_again_soon_after_a_skip(
    reader: PositionReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(position_reader, "_SETTLE_SECONDS", 0.02)
    mpv = await _playing(reader, 60.0)
    reader.skip(10)
    mpv.properties["time-pos"] = 71.25
    async with asyncio.timeout(5):
        while _shown(reader).elapsed_ms != 71_250:
            await asyncio.sleep(0.005)


async def test_a_resume_after_a_skip_is_asked_about_at_once(
    reader: PositionReader,
) -> None:
    mpv = await _playing(reader, 60.0)
    mpv.properties["core-idle"] = True
    reader.hold()
    await _settle()
    reader.skip(10)
    mpv.properties.update({"core-idle": False, "time-pos": 70.0})
    reader.release()
    await _settle()
    assert _shown(reader).advancing


async def test_mpv_works_out_a_skip_from_a_place_that_is_not_known(
    reader: PositionReader,
) -> None:
    by_mpv = MpvCommand.skip(10)
    assert reader.skip(10) == by_mpv  # nothing is loaded
    mpv = _Mpv()
    del mpv.properties["duration"]
    _follow(reader, _FIRST, mpv)
    await _settle()
    assert reader.skip(10) == by_mpv  # nobody knows where the part ends


async def test_a_part_can_be_skipped_in_once_mpv_plays_it_and_only_there(
    reader: PositionReader,
) -> None:
    mpv = _Mpv()
    before, after = cast("MpvClient", mpv), cast("MpvClient", _Mpv())
    assert not reader.can_skip_on(before)  # nothing is loaded
    del mpv.properties["time-pos"]
    reader.follow(_FIRST, before)
    await _settle()
    assert not reader.can_skip_on(before)  # mpv has not opened the file yet
    mpv.change(time_pos=0.1)
    await _settle()
    assert reader.can_skip_on(before)
    assert not reader.can_skip_on(after)  # mpv was started again
    reader.forget()
    assert not reader.can_skip_on(before)
