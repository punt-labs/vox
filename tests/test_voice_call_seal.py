"""Tests for :class:`SealWait`: a bounded wait for a handoff to be final."""

from __future__ import annotations

import asyncio
import time

from punt_vox.cli.commands.voice_call_seal import SealWait


async def _never_final() -> int:
    await asyncio.sleep(0.2)  # A slow daemon: each read costs real time.
    return 0


def test_a_slow_read_cannot_stretch_the_wait_past_its_deadline() -> None:
    wait = SealWait(0.3, 0.05)
    started = time.monotonic()
    result = asyncio.run(wait.until(0, _never_final, lambda value: False))
    assert result == 0
    # Counting sleeps alone allows 6 reads of 0.2 s (1.2 s); the deadline holds
    # it to the bound plus at most the read in flight.
    assert time.monotonic() - started < 0.7


def test_a_read_in_flight_at_the_deadline_is_cut_off() -> None:
    async def stuck() -> int:
        await asyncio.sleep(30)
        return 1

    wait = SealWait(0.2, 0.05)
    started = time.monotonic()
    assert asyncio.run(wait.until(0, stuck, lambda value: value == 1)) == 0
    assert time.monotonic() - started < 1.0


def test_a_final_read_returns_at_once() -> None:
    async def sealed() -> int:
        return 7

    wait = SealWait(5.0, 0.01)
    assert asyncio.run(wait.until(0, sealed, lambda value: value == 7)) == 7


def test_the_first_value_is_returned_without_reading_when_it_is_final() -> None:
    reads: list[int] = []

    async def read() -> int:
        reads.append(1)
        return 0

    assert asyncio.run(SealWait(5.0, 0.01).until(9, read, lambda v: v == 9)) == 9
    assert reads == []
