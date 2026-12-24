"""The menu schedule belongs to one listener and ends when it does."""

import asyncio

from punt_vox.core.lux_common.hub_retry import HubBackoff, MenuRetry


def test_fault_resume_recovered() -> None:
    first = HubBackoff(2)
    second = HubBackoff(5)
    assert [first.next_delay() for _ in range(6)] == [2, 4, 8, 16, 30, 30]
    assert second.next_delay() == 5
    first.reset()
    assert first.next_delay() == 2
    assert second.next_delay() == 10
    assert second.after_run(29) == 20
    assert second.after_run(30) == 5


async def test_stop_and_new_handshake_retire_pending_attempts() -> None:
    attempts = 0

    async def register() -> bool:
        nonlocal attempts
        attempts += 1
        return attempts == 2

    menu = MenuRetry()
    await menu.connected(register, 0)
    await menu.connected(register, 0)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert attempts == 2
    await menu.connected(register, 0)
    await menu.stop()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert attempts == 3
