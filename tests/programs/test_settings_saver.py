"""Tests for ``SettingsSaver`` -- when it tries again, and when it stops."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.playback_choices import SettingsSaver

if TYPE_CHECKING:
    from collections.abc import Mapping

_ON = {Format.PLAYLIST: PlaybackSettings(shuffle=True)}
_OFF = {Format.PLAYLIST: PlaybackSettings()}


@final
class _Disk:
    """A store that refuses a number of reads and saves before it takes one."""

    __slots__ = ("kept", "refusals", "saved")
    kept: dict[Format, PlaybackSettings]  # what it holds before any save
    refusals: int
    saved: list[dict[Format, PlaybackSettings]]

    def __new__(cls, refusals: int) -> Self:
        self = super().__new__(cls)
        self.refusals = refusals
        self.saved = []
        self.kept = {}
        return self

    def load(self) -> dict[Format, PlaybackSettings]:
        self._refuse()
        return dict(self.kept)

    def save(self, settings: Mapping[Format, PlaybackSettings]) -> None:
        self._refuse()
        self.saved.append(dict(settings))

    def _refuse(self) -> None:
        if self.refusals:
            self.refusals -= 1
            raise OSError(5, "Input/output error")


@final
class _Clock:
    """A sleeper that records each wait and never waits."""

    __slots__ = ("waits",)
    waits: list[float]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.waits = []
        return self

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        await asyncio.sleep(0)


async def _pass_time() -> None:
    """Let the retries run until they have nothing left to do."""
    for _ in range(100):
        await asyncio.sleep(0)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _run(saver: SettingsSaver) -> None:
    """Run the retries to their end, then stop them."""
    task = asyncio.create_task(saver.run())
    await _pass_time()
    await _stop(task)


async def test_it_tries_again_ever_more_slowly_until_the_save_lands() -> None:
    disk, clock = _Disk(refusals=9), _Clock()
    saver = SettingsSaver(disk, clock)
    saver.save(_ON)
    warned = [saver.warning is not None]
    await _run(saver)
    warned.append(saver.warning is not None)
    assert warned == [True, False]
    assert disk.saved == [_ON]
    assert clock.waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]


async def test_a_later_outage_starts_with_a_short_wait_again() -> None:
    disk, clock = _Disk(refusals=3), _Clock()
    saver = SettingsSaver(disk, clock)
    saver.save(_ON)
    task = asyncio.create_task(saver.run())
    await _pass_time()
    disk.refusals = 1
    saver.save(_OFF)
    await _pass_time()
    await _stop(task)
    assert clock.waits == [1, 2, 4, 1]
    assert disk.saved == [_ON, _OFF]


async def test_only_the_latest_choice_is_saved() -> None:
    disk = _Disk(refusals=2)
    saver = SettingsSaver(disk, _Clock())
    saver.save(_ON)
    saver.save(_OFF)
    await _run(saver)
    assert disk.saved == [_OFF]


async def test_nothing_is_written_when_nothing_changed() -> None:
    disk, clock = _Disk(refusals=0), _Clock()
    await _run(SettingsSaver(disk, clock))
    assert disk.saved == []
    assert clock.waits == []


async def test_kinds_not_read_through_an_outage_are_saved_and_taken_up() -> None:
    disk, book = _Disk(refusals=4), PlaybackSettings(speed=1.5)
    disk.kept = {Format.AUDIOBOOK: book, Format.PLAYLIST: PlaybackSettings(repeat=True)}
    saver = SettingsSaver(disk, _Clock())
    assert saver.load() == {}
    chosen = dict(_ON)
    saver.save(chosen)
    assert disk.saved == []
    await _run(saver)
    assert disk.saved == [{**_ON, Format.AUDIOBOOK: book}]
    assert chosen == disk.saved[0]
