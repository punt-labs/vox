"""Tests for LandingAnnouncer: repaint requests posted back to the bound loop."""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import MagicMock, patch

from punt_vox.daemon.music_player.landing_announcer import LandingAnnouncer


class TestAnnounce:
    def test_before_a_loop_is_bound_nothing_is_called(self) -> None:
        observer = MagicMock()

        LandingAnnouncer(observer).announce()

        observer.assert_not_called()

    async def test_a_worker_thread_announcement_reaches_the_observer_on_the_loop(
        self,
    ) -> None:
        seen: list[threading.Thread] = []
        done = asyncio.Event()

        def _observer() -> None:
            seen.append(threading.current_thread())
            done.set()

        announcer = LandingAnnouncer(_observer)
        announcer.bind_running_loop()

        await asyncio.to_thread(announcer.announce)
        await asyncio.wait_for(done.wait(), timeout=2.0)

        assert seen == [threading.current_thread()]

    def test_a_closed_loop_is_swallowed(self) -> None:
        loop = asyncio.new_event_loop()
        announcer = LandingAnnouncer(MagicMock())

        async def _bind() -> None:
            announcer.bind_running_loop()

        loop.run_until_complete(_bind())
        loop.close()

        announcer.announce()  # raises nothing: the daemon is stopping

    async def test_a_closed_announcer_posts_nothing_to_the_loop(self) -> None:
        loop = asyncio.get_running_loop()
        announcer = LandingAnnouncer(MagicMock())
        announcer.bind_running_loop()
        announcer.close()

        with patch.object(loop, "call_soon_threadsafe") as post:
            announcer.announce()

        post.assert_not_called()
