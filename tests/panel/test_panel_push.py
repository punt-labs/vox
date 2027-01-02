"""Tests for :mod:`punt_vox.panel.panel_push`.

The property that matters is the one the user sees: a refresh must not
reinstall, because an install replaces the whole tree where a patch leaves
focus and tab state alone -- everything else here is what has to hold for that
to stay safe. The panel is the user's: it opens only on ``install`` (the menu
click), a missing window closes it, and nothing -- no refresh, no correction, no outage
-- ever installs it behind the user's back.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Literal, cast, final

import pytest
from _lux_frame_fakes import RemovalRefusingClient
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok, OpError, RenderRequest, SceneShown

from punt_vox.panel.panel_push import PanelPush

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import UpdateRequest


# How the fake lux refuses every push; empty when it takes them.
type Refusal = Literal["", "rejected", "not_found"]


def _scene(content: str = "") -> RenderRequest:
    return RenderRequest(
        scene_id="vox.panel",
        elements=[{"kind": "text", "id": "vox.panel.status", "content": content}],
        title="Vox",
    )


@final
class _FakeSceneAccessor:
    def __init__(self, *, refuse: Refusal = "", down: bool = False) -> None:
        self.shown: list[RenderRequest] = []
        self.patched: list[list[dict[str, object]]] = []
        self._refuse: Refusal = refuse
        self._down = down

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        if self._down:
            raise HubUnavailableError("luxd is not running")
        if self._refuse:
            return OpError(code=self._refuse, reason="no display")
        self.shown.append(request)
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        if self._down:
            raise HubUnavailableError("luxd is not running")
        if self._refuse:
            return OpError(code=self._refuse, reason="no display")
        assert not isinstance(request, OpError)
        self.patched.append(request.to_wire())
        return SceneShown(scene_id=scene_id)


@final
class _FakeClient:
    def __init__(self, *, refuse: Refusal = "", down: bool = False) -> None:
        self.scene = _FakeSceneAccessor(refuse=refuse, down=down)


@final
class _GatedSceneAccessor:
    """Records every call in order and holds the first one open until released.

    The gate is what makes the interleaving deterministic: it parks one push
    mid-flight, exactly in the window between its plan and its confirmation,
    which is the window a second push must not be able to see through.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.patched: list[list[dict[str, object]]] = []
        self.released = asyncio.Event()
        self.first_call_started = asyncio.Event()

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self.calls.append("show")
        await self._gate()
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        self.calls.append("update")
        assert not isinstance(request, OpError)
        self.patched.append(request.to_wire())
        await self._gate()
        return SceneShown(scene_id=scene_id)

    async def _gate(self) -> None:
        if self.first_call_started.is_set():
            return
        self.first_call_started.set()
        await self.released.wait()


@final
class _GatedClient:
    def __init__(self) -> None:
        self.scene = _GatedSceneAccessor()


def _as_client(fake: object) -> LuxClient:
    """Cast a duck-typed client stand-in to the LuxClient type the seam wants."""
    return cast("LuxClient", fake)


class TestRefresh:
    async def test_a_refresh_of_a_closed_panel_puts_nothing_on_the_wire(self) -> None:
        push, client = PanelPush(), _FakeClient()
        await push.refresh(_as_client(client), _scene())
        assert (client.scene.shown, client.scene.patched) == ([], [])

    async def test_a_changed_value_patches_without_showing(self) -> None:
        push, client = PanelPush(), _FakeClient()
        await push.install(_as_client(client), _scene())
        await push.refresh(_as_client(client), _scene("voxd is not reachable"))

        assert len(client.scene.shown) == 1  # no second install
        assert client.scene.patched == [
            [{"id": "vox.panel.status", "set": {"content": "voxd is not reachable"}}]
        ]

    async def test_an_unchanged_render_puts_nothing_on_the_wire(self) -> None:
        push, client = PanelPush(), _FakeClient()
        await push.install(_as_client(client), _scene())
        await push.refresh(_as_client(client), _scene())

        assert len(client.scene.shown) == 1
        assert client.scene.patched == []


class TestInstall:
    async def test_shows_even_when_the_render_is_unchanged(self) -> None:
        push, client = PanelPush(), _FakeClient()
        await push.install(_as_client(client), _scene())
        await push.install(_as_client(client), _scene())

        assert len(client.scene.shown) == 2
        assert client.scene.patched == []


class TestConcurrentPushes:
    """The panel's leg spawns a bare task per click and per control event.

    Nothing orders those tasks, so two pushes can be in flight at once. Planning
    a push claims a render as installed and applying it is a separate await; a
    second push that plans inside that window diffs against a tree luxd has not
    got yet, and if the two land out of order the screen and this object disagree
    permanently -- every later diff skips the fields they disagree about.
    """

    async def test_a_second_push_cannot_plan_while_the_first_is_in_flight(
        self,
    ) -> None:
        push, client = PanelPush(), _GatedClient()

        first = asyncio.create_task(push.install(_as_client(client), _scene("first")))
        await asyncio.wait_for(client.scene.first_call_started.wait(), timeout=1.0)

        second = asyncio.create_task(push.refresh(_as_client(client), _scene("second")))
        await asyncio.sleep(0.05)  # ample time for an unserialized push to run

        # The whole assertion: while the install is still in flight, the second
        # push has touched the client not at all. Unserialized, it would already
        # have sent an `update` diffed against a scene luxd has never seen.
        assert client.scene.calls == ["show"]

        client.scene.released.set()
        await asyncio.gather(first, second)

    async def test_the_second_push_patches_against_what_actually_landed(
        self,
    ) -> None:
        push, client = PanelPush(), _GatedClient()

        first = asyncio.create_task(push.install(_as_client(client), _scene("first")))
        await asyncio.wait_for(client.scene.first_call_started.wait(), timeout=1.0)
        second = asyncio.create_task(push.refresh(_as_client(client), _scene("second")))
        client.scene.released.set()
        await asyncio.gather(first, second)

        # Install then patch, in that order, with the patch carrying the field
        # that actually differs from the render that landed.
        assert client.scene.calls == ["show", "update"]
        assert client.scene.patched == [
            [{"id": "vox.panel.status", "set": {"content": "second"}}]
        ]


@final
class _HeldClient:
    """A client that holds the first ``update`` back, then ends it as told."""

    def __init__(self, ending: str) -> None:
        self.calls: list[str] = []
        self.started = asyncio.Event()
        self.released = asyncio.Event()
        self._ending = ending

    @property
    def scene(self) -> _HeldClient:
        return self

    @property
    def frame(self) -> _HeldClient:
        return self

    async def show(self, request: RenderRequest) -> SceneShown:
        self.calls.append("show")
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest
    ) -> SceneShown | OpError:
        self.calls.append("update")
        self.started.set()
        await self.released.wait()
        if self._ending == "lost":
            raise HubUnavailableError("luxd went away")
        if self._ending == "refused":
            return OpError(code="rejected", reason="no display")
        return SceneShown(scene_id=scene_id)

    async def remove(self, frame_id: str) -> Ok:
        self.calls.append("remove")
        return Ok()


class TestCloseDuringAPush:
    """The user closes the panel while a push is on its way to Lux."""

    @staticmethod
    async def _pushing(
        ending: str,
    ) -> tuple[PanelPush, _HeldClient, asyncio.Task[bool]]:
        """Return an open panel with an update on the wire."""
        push, client = PanelPush(), _HeldClient(ending)
        await push.install(_as_client(client), _scene("first"))
        update = asyncio.create_task(push.refresh(_as_client(client), _scene("second")))
        await asyncio.wait_for(client.started.wait(), timeout=1.0)
        return push, client, update

    @pytest.mark.parametrize("ending", ["landed", "refused", "lost"])
    async def test_the_panel_stays_closed_however_the_push_ends(
        self, ending: str
    ) -> None:
        push, client, update = await self._pushing(ending)
        close = asyncio.create_task(push.close(lambda: _as_client(client), "vox.panel"))
        await asyncio.sleep(0)
        assert client.calls == ["show", "update"]  # the removal waits its turn

        client.released.set()
        await asyncio.gather(update, close, return_exceptions=True)
        await push.refresh(_as_client(client), _scene("third"))
        await push.reassert(_as_client(client), _scene("third"))

        assert client.calls == ["show", "update", "remove"]
        assert not push.has_confirmed_scene

    async def test_a_push_queued_before_the_close_is_not_sent(self) -> None:
        push, client, update = await self._pushing("landed")
        queued = asyncio.create_task(push.refresh(_as_client(client), _scene("third")))
        await asyncio.sleep(0)
        close = asyncio.create_task(push.close(lambda: _as_client(client), "vox.panel"))
        await asyncio.sleep(0)

        client.released.set()
        await asyncio.gather(update, queued, close)

        assert client.calls == ["show", "update", "remove"]

    async def test_a_menu_click_queued_before_the_close_leaves_the_panel_closed(
        self,
    ) -> None:
        push, client, update = await self._pushing("landed")
        click = asyncio.create_task(push.install(_as_client(client), _scene("third")))
        await asyncio.sleep(0)
        close = asyncio.create_task(push.close(lambda: _as_client(client), "vox.panel"))
        await asyncio.sleep(0)

        client.released.set()
        await asyncio.gather(update, click, close)
        await push.refresh(_as_client(client), _scene("fourth"))

        assert client.calls == ["show", "update", "show", "remove"]
        assert not push.has_confirmed_scene

    async def test_a_menu_click_after_the_close_opens_the_panel(self) -> None:
        push, client, update = await self._pushing("landed")
        close = asyncio.create_task(push.close(lambda: _as_client(client), "vox.panel"))
        await asyncio.sleep(0)
        click = asyncio.create_task(push.install(_as_client(client), _scene("third")))
        await asyncio.sleep(0)

        client.released.set()
        await asyncio.gather(update, close, click)

        assert client.calls == ["show", "update", "remove", "show"]
        assert push.has_confirmed_scene


class TestReassert:
    async def test_reasserts_an_open_panel_in_full(self) -> None:
        push, client = PanelPush(), _FakeClient()
        await push.install(_as_client(client), _scene())
        await push.reassert(_as_client(client), _scene())
        assert len(client.scene.shown) == 2

    async def test_never_opens_a_closed_panel(self) -> None:
        push, client = PanelPush(), _FakeClient()
        await push.reassert(_as_client(client), _scene())
        assert client.scene.shown == []


class TestRecovery:
    async def test_a_refusal_is_logged_at_warning_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The common cause is lux restarting under an open panel, which is
        # expected, so a refusal reads at WARNING, not ERROR.
        push = PanelPush()
        await push.install(_as_client(_FakeClient()), _scene())
        with caplog.at_level(logging.DEBUG):
            await push.refresh(
                _as_client(_FakeClient(refuse="rejected")), _scene("changed")
            )
        levels = [
            r.levelno
            for r in caplog.records
            if "luxd rejected the scene" in r.getMessage()
        ]
        assert levels == [logging.WARNING]

    async def test_a_refusal_log_names_its_code_and_reason(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            await PanelPush().install(
                _as_client(_FakeClient(refuse="rejected")), _scene()
            )
        assert any("(rejected: no display)" in r.getMessage() for r in caplog.records)


class TestClose:
    @staticmethod
    async def _close_refused(
        refusal: OpError, caplog: pytest.LogCaptureFixture
    ) -> logging.LogRecord:
        client = _as_client(RemovalRefusingClient(refusal))
        with caplog.at_level(logging.INFO):
            await PanelPush().close(lambda: client, "vox.panel")
        [record] = [r for r in caplog.records if "removal refused" in r.getMessage()]
        return record

    async def test_a_refused_removal_warns_with_code_and_reason(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        refusal = OpError(code="fault", reason="frame store unwritable")
        record = await self._close_refused(refusal, caplog)
        assert (
            record.levelno,
            "fault: frame store unwritable" in record.getMessage(),
        ) == (logging.WARNING, True)

    async def test_content_already_gone_logs_at_info(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        refusal = OpError(code="not_found", reason="no frame vox.panel")
        record = await self._close_refused(refusal, caplog)
        assert (
            record.levelno,
            "not_found: no frame vox.panel" in record.getMessage(),
        ) == (logging.INFO, True)

    async def test_a_window_lux_no_longer_has_closes_the_panel(self) -> None:
        # Lux restarted: the next change must not install the panel back on screen.
        push = PanelPush()
        await push.install(_as_client(_FakeClient()), _scene())
        await push.refresh(
            _as_client(_FakeClient(refuse="not_found")), _scene("changed")
        )

        client = _FakeClient()
        await push.refresh(_as_client(client), _scene("changed again"))

        assert (client.scene.shown, client.scene.patched) == ([], [])

    async def test_an_absent_luxd_propagates_to_the_callers_outage_guard(self) -> None:
        with pytest.raises(HubUnavailableError):
            await PanelPush().install(_as_client(_FakeClient(down=True)), _scene())

    async def test_a_click_lost_to_an_absent_luxd_opens_nothing_later(self) -> None:
        push = PanelPush()
        with pytest.raises(HubUnavailableError):
            await push.install(_as_client(_FakeClient(down=True)), _scene())
        await push.refresh(_as_client(_FakeClient(refuse="not_found")), _scene())

        client = _FakeClient()
        await push.refresh(_as_client(client), _scene())

        assert (client.scene.shown, client.scene.patched) == ([], [])

    async def test_an_unexpected_error_propagates(self) -> None:
        # _complete only has answers for HubUnavailableError and a refusal --
        # an unrelated bug from push.apply must still reach the caller rather
        # than being silently absorbed.
        @final
        class _BoomSceneAccessor:
            async def show(self, request: RenderRequest) -> SceneShown | OpError:
                msg = "boom"
                raise RuntimeError(msg)

            async def update(
                self, scene_id: str, request: UpdateRequest | OpError
            ) -> SceneShown | OpError:
                msg = "boom"
                raise RuntimeError(msg)

        @final
        class _BoomClient:
            def __init__(self) -> None:
                self.scene = _BoomSceneAccessor()

        with pytest.raises(RuntimeError, match="boom"):
            await PanelPush().install(_as_client(_BoomClient()), _scene())

    async def test_an_unexpected_error_steps_back_to_what_landed(self) -> None:
        @final
        class _BoomOnceOnUpdateSceneAccessor:
            def __init__(self) -> None:
                self.shown = 0
                self.patched: list[list[dict[str, object]]] = []
                self.boom = True

            async def show(self, request: RenderRequest) -> SceneShown | OpError:
                self.shown += 1
                return SceneShown(scene_id=request.scene_id)

            async def update(
                self, scene_id: str, request: UpdateRequest | OpError
            ) -> SceneShown | OpError:
                if self.boom:
                    self.boom = False
                    msg = "boom"
                    raise RuntimeError(msg)
                assert not isinstance(request, OpError)
                self.patched.append(request.to_wire())
                return SceneShown(scene_id=scene_id)

        @final
        class _BoomOnceOnUpdateClient:
            def __init__(self) -> None:
                self.scene = _BoomOnceOnUpdateSceneAccessor()

        push = PanelPush()
        client = _BoomOnceOnUpdateClient()
        await push.install(_as_client(client), _scene())
        with pytest.raises(RuntimeError, match="boom"):
            await push.refresh(_as_client(client), _scene("changed"))

        # What the panel shows is unknown, so the next push checks that the window is
        # there and then writes every field.
        await push.refresh(_as_client(client), _scene("changed"))

        assert (client.scene.shown, len(client.scene.patched)) == (2, 1)
