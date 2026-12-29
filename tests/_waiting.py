"""Wait for a result in a test, however slow the machine is."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["until"]


async def until(done: Callable[[], bool], within_s: float = 30.0) -> None:
    """Return once ``done()`` holds; raise ``TimeoutError`` after ``within_s``."""
    async with asyncio.timeout(within_s):
        while not done():
            await asyncio.sleep(0.005)
