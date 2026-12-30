"""Tests for ``SettingsSaver`` -- when it tries again, and when it stops."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingsRequest,
)
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.playback_choices import PlaybackChoices, SettingsSaver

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


@final
class _Window:
    """A client that asks for the settings each time it hears of a change."""

    __slots__ = ("_choices", "warnings")
    _choices: PlaybackChoices
    warnings: list[str | None]  # one for each signal; None when all is saved

    def __new__(cls, choices: PlaybackChoices) -> Self:
        self = super().__new__(cls)
        self._choices = choices
        self.warnings = []
        return self

    def notify_changed(self) -> None:
        question = SettingsRequest(Format.PLAYLIST)
        self.warnings.append(self._choices.change(question).warning)


def _ignore() -> None:
    """Hear that a late save landed, and do nothing."""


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
    saver = SettingsSaver(disk, clock, _ignore)
    saver.save(_ON)
    warned = [saver.warning is not None]
    await _run(saver)
    warned.append(saver.warning is not None)
    assert warned == [True, False]
    assert disk.saved == [_ON]
    assert clock.waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]


async def test_a_later_outage_starts_with_a_short_wait_again() -> None:
    disk, clock = _Disk(refusals=3), _Clock()
    saver = SettingsSaver(disk, clock, _ignore)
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
    saver = SettingsSaver(disk, _Clock(), _ignore)
    saver.save(_ON)
    saver.save(_OFF)
    await _run(saver)
    assert disk.saved == [_OFF]


async def test_nothing_is_written_when_nothing_changed() -> None:
    disk, clock = _Disk(refusals=0), _Clock()
    await _run(SettingsSaver(disk, clock, _ignore))
    assert disk.saved == []
    assert clock.waits == []


_KEPT = PlaybackSettings(shuffle=True, speed=1.25)
_BOOK = PlaybackSettings(speed=1.5)
_REPEAT_ON = SettingsRequest(Format.PLAYLIST, repeat=True)
_SHUFFLE_OFF = SettingsRequest(Format.PLAYLIST, shuffle=False)


@pytest.mark.parametrize("refused_later", [0, 3], ids=["read at change", "read later"])
@pytest.mark.parametrize(
    ("requests", "wanted"),
    [
        ([_REPEAT_ON], PlaybackSettings(shuffle=True, repeat=True, speed=1.25)),
        ([_SHUFFLE_OFF], PlaybackSettings(speed=1.25)),
        (
            [SettingsRequest(Format.PLAYLIST, shuffle=True), _REPEAT_ON, _SHUFFLE_OFF],
            PlaybackSettings(repeat=True, speed=1.25),
        ),
    ],
    ids=["one field", "back to the default", "the last one wins"],
)
async def test_a_change_to_settings_not_read_yet_keeps_what_it_does_not_name(
    requests: list[SettingsRequest], wanted: PlaybackSettings, refused_later: int
) -> None:
    disk, choices = _Disk(refusals=1), PlaybackChoices()
    disk.kept = {Format.PLAYLIST: _KEPT, Format.AUDIOBOOK: _BOOK}
    retry = choices.keep_in(disk, _Clock())
    disk.refusals = refused_later
    warnings = [choices.change(request).warning for request in requests]
    assert [warning is None for warning in warnings] == [not refused_later] * len(
        requests
    )
    task = asyncio.create_task(retry())
    await _pass_time()
    await _stop(task)
    assert disk.saved[-1] == {Format.PLAYLIST: wanted, Format.AUDIOBOOK: _BOOK}
    assert choices.of(Format.PLAYLIST) == wanted
    assert choices.of(Format.AUDIOBOOK) == _BOOK
    assert choices.change(SettingsRequest(Format.PLAYLIST)).warning is None


def test_a_question_does_not_read_or_save_settings_not_read_yet() -> None:
    disk, choices = _Disk(refusals=1), PlaybackChoices()
    choices.keep_in(disk, _Clock())
    disk.refusals = 1
    assert choices.change(SettingsRequest(Format.PLAYLIST)).warning is None
    assert disk.refusals == 1


async def _warnings_after_a_refused_save(*, change_again: bool) -> list[str | None]:
    """Refuse one save, let the retry run, and return what each signal brought."""
    disk, choices, changes = _Disk(refusals=0), PlaybackChoices(), ChangeSignal()
    choices.attach_change_signal(changes)
    retry = choices.keep_in(disk, _Clock())
    disk.refusals = 1
    refused = choices.change(SettingsRequest(Format.PLAYLIST, shuffle=True))
    assert refused.warning is not None
    window = _Window(choices)
    changes.subscribe(window)
    task = asyncio.create_task(retry())
    await asyncio.sleep(0)
    if change_again:
        choices.change(SettingsRequest(Format.PLAYLIST, repeat=True))
    await _pass_time()
    await _stop(task)
    return window.warnings


async def test_a_retry_that_saves_is_signalled_once_with_the_warning_gone() -> None:
    assert await _warnings_after_a_refused_save(change_again=False) == [None]


async def test_a_change_that_saves_after_a_failure_is_signalled_only_once() -> None:
    assert await _warnings_after_a_refused_save(change_again=True) == [None]
