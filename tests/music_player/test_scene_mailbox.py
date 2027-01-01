"""Tests for SceneMailbox: latest-wins one-slot handoff, non-blocking submit.

The install intent is the interesting part. Coalescing is what keeps a slow luxd
from back-pressuring the writer, but a menu click swallowed by that coalescing
would silently become a refresh -- the window the user asked to see would stay
behind whatever it was behind. So the intent is sticky until the drain takes it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import pytest
from punt_lux.client.window_launch import WindowLaunch
from punt_lux.wire.operations import RenderRequest

from punt_vox.daemon.music_player.scene_mailbox import SceneMailbox
from punt_vox.daemon.music_player.window_look import WindowLook

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.ports import SceneWithLook


def _scene(scene_id: str) -> SceneWithLook:
    request = RenderRequest(scene_id=scene_id, elements=[], title="Music")
    return lambda _: request


async def test_get_returns_the_submitted_scene() -> None:
    mailbox = SceneMailbox()
    scene = _scene("vox.music")
    mailbox.submit(scene)
    assert (await mailbox.get()).scene is scene


async def test_get_coalesces_to_the_newest_scene() -> None:
    mailbox = SceneMailbox()
    mailbox.submit(_scene("first"))
    newest = _scene("second")
    mailbox.submit(newest)  # a burst of changes collapses to the latest
    assert (await mailbox.get()).scene is newest


async def test_get_blocks_until_a_scene_is_submitted() -> None:
    mailbox = SceneMailbox()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(mailbox.get(), timeout=0.05)


async def test_submit_never_blocks_the_caller() -> None:
    mailbox = SceneMailbox()
    # A thousand submits with no drainer must return at once (a stalled push can
    # never back-pressure the single-writer).
    for i in range(1000):
        mailbox.submit(_scene(f"s{i}"))
    assert (await mailbox.get()).scene(WindowLook()).scene_id == "s999"


class TestInstallIntent:
    async def test_a_plain_submit_asks_for_no_install(self) -> None:
        mailbox = SceneMailbox()
        mailbox.submit(_scene("vox.music"))
        assert (await mailbox.get()).install is False

    async def test_reinstall_asks_for_one(self) -> None:
        mailbox = SceneMailbox()
        mailbox.reinstall(_scene("vox.music"))
        assert (await mailbox.get()).install is True

    async def test_refreshes_after_a_click_do_not_swallow_its_intent(self) -> None:
        mailbox = SceneMailbox()
        mailbox.reinstall(_scene("clicked"))
        mailbox.submit(_scene("newest"))  # two change signals land before the drain
        mailbox.submit(_scene("newest"))

        delivery = await mailbox.get()

        assert delivery.install is True  # the click's intent survived, on the newest
        assert delivery.scene(WindowLook()).scene_id == "newest"

    async def test_the_intent_is_cleared_once_taken(self) -> None:
        mailbox = SceneMailbox()
        mailbox.reinstall(_scene("clicked"))
        await mailbox.get()
        mailbox.submit(_scene("refresh"))
        assert (await mailbox.get()).install is False


class TestTheLaunchOfAClick:
    """The launch a delivery carries is that of the newest click, or none."""

    @staticmethod
    def _click(mailbox: SceneMailbox, launch: str) -> None:
        with WindowLaunch(launch).serving():
            mailbox.reinstall(_scene(launch))

    @staticmethod
    async def _launch(mailbox: SceneMailbox) -> str:
        """Return the launch that the next scene sent would carry."""
        launch = (await mailbox.get()).launch
        assert launch is not None
        return launch.headers({}).get("X-Lux-Launch", "")

    async def test_a_newer_scene_keeps_it(self) -> None:
        mailbox = SceneMailbox()
        self._click(mailbox, "here")
        mailbox.submit(_scene("newer"))
        assert await self._launch(mailbox) == "here"

    async def test_a_newer_click_replaces_it(self) -> None:
        mailbox = SceneMailbox()
        self._click(mailbox, "here")
        self._click(mailbox, "there")
        assert await self._launch(mailbox) == "there"

    async def test_a_newer_click_without_a_launch_replaces_it_too(self) -> None:
        mailbox = SceneMailbox()
        self._click(mailbox, "here")
        mailbox.reinstall(_scene("clicked"))
        assert await self._launch(mailbox) == ""

    async def test_a_withdrawn_click_leaves_none(self) -> None:
        mailbox = SceneMailbox()
        self._click(mailbox, "here")
        mailbox.withdraw()
        assert (await mailbox.get()).launch is None

    async def test_a_refresh_from_the_task_of_a_click_has_none(self) -> None:
        mailbox = SceneMailbox()
        with WindowLaunch("here").serving():
            mailbox.submit(_scene("refresh"))
        assert (await mailbox.get()).launch is None


async def test_get_self_heals_from_a_wake_with_no_scene(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailbox = SceneMailbox()
    mailbox._ready.set()  # force the "unreachable" wake: event set, no scene stored

    async def _submit_soon() -> None:
        await asyncio.sleep(0.05)
        mailbox.submit(_scene("real"))

    submitter = asyncio.create_task(_submit_soon())
    with caplog.at_level(logging.WARNING):
        delivery = await asyncio.wait_for(mailbox.get(), timeout=1.0)
    await submitter  # join the helper so it is cleaned up before assertions

    assert delivery.scene(WindowLook()).scene_id == "real"  # recovered, never raised
    assert any("no scene" in r.getMessage() for r in caplog.records)


async def test_resend_delivers_the_held_scene_once_more_as_a_refresh() -> None:
    mailbox = SceneMailbox()
    scene = _scene("held")
    mailbox.reinstall(scene)
    await mailbox.get()

    mailbox.resend()

    delivery = await asyncio.wait_for(mailbox.get(), timeout=1)
    assert (delivery.scene, delivery.install) == (scene, False)


async def test_resend_before_any_scene_wakes_nobody() -> None:
    mailbox = SceneMailbox()
    mailbox.resend()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(mailbox.get(), timeout=0.01)
