"""``FakeDisplay`` -- a lux window that says how large the user's text is."""

from __future__ import annotations

import asyncio
from typing import final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import OpError, WindowSettings


@final
class FakeDisplay:
    """The ``display`` accessor of a ``LuxClient`` stand-in."""

    def __init__(self, font_scale: float = 1.0) -> None:
        self.font_scale = font_scale
        self.refusal: OpError | None = None
        self.down = False
        self.asked = 0
        # Cleared by a test whose window is slow to answer.
        self.answers = asyncio.Event()
        self.answers.set()

    async def get_window(self) -> WindowSettings | OpError:
        """Return the window's settings, or fail as the test asked."""
        self.asked += 1
        await self.answers.wait()
        if self.down:
            raise HubUnavailableError("luxd is not running")
        return self.refusal or WindowSettings(
            opacity=1.0, font_scale=self.font_scale, decorated=True, fps_idle=30.0
        )
