"""Tests for ``LiveWindow``: who opens the window, and what follows a failed push."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Literal, cast, final

import pytest
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok, OpError, RenderRequest, SceneShown

from punt_vox.core.lux_common.live_window import LiveWindow
from test_lux_common.manual_clock import ManualClock, settle

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import UpdateRequest

_PROBE = "status"


def _scene(value: str = "one", *, extra: bool = False) -> RenderRequest:
    """Return a scene of a status line and a value, and maybe one more element."""
    elements: list[dict[str, object]] = [
        {"kind": "text", "id": _PROBE, "content": ""},
        {"kind": "text", "id": "value", "content": value},
    ]
    if extra:
        elements.append({"kind": "text", "id": "extra", "content": "more"})
    parsed = RenderRequest.parse(
        {"scene_id": "test.window", "title": "Test", "elements": elements}
    )
    assert isinstance(parsed, RenderRequest)
    return parsed


@final
class _Lux:
    """The scene and frame verbs of a ``LuxClient``, each failing on demand."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.has_window = False
        self.failure: OpError | Exception | None = None
        self.answers = asyncio.Event()
        self.answers.set()

    @property
    def scene(self) -> _Lux:
        return self

    @property
    def frame(self) -> _Lux:
        return self

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        if (refusal := await self._arrived("show")) is not None:
            return refusal
        self.has_window = True
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest
    ) -> SceneShown | OpError:
        ids = ",".join(str(patch["id"]) for patch in request.to_wire())
        refusal = await self._arrived(f"update {ids}")
        if not self.has_window:
            return OpError(code="not_found", reason="no such scene")
        return refusal or SceneShown(scene_id=scene_id)

    async def remove(self, frame_id: str) -> Ok:
        await self._arrived("remove")
        self.has_window = False
        return Ok()

    async def _arrived(self, call: str) -> OpError | None:
        self.calls.append(call)
        await self.answers.wait()
        if isinstance(self.failure, Exception):
            raise self.failure
        return self.failure


@final
class _Owner:
    """The owner of a window: it counts the times it is asked to send again."""

    def __init__(self) -> None:
        self.lux = _Lux()
        self.asked = 0
        self.window = LiveWindow(_PROBE, self._resend, 1.0)

    @property
    def client(self) -> LuxClient:
        return cast("LuxClient", self.lux)

    async def open(self) -> None:
        await self.window.install(self.client, _scene())
        self.lux.calls.clear()

    async def refresh(self, request: RenderRequest) -> None:
        await self.window.refresh(self.client, request)

    async def close(self) -> None:
        await self.window.close(lambda: self.client, "test.window")

    def _resend(self) -> None:
        self.asked += 1


@pytest.fixture
async def clock(monkeypatch: pytest.MonkeyPatch) -> ManualClock:
    """Return the clock the retries of the test wait on."""
    return ManualClock(monkeypatch)


@pytest.fixture
async def owner(clock: ManualClock) -> _Owner:
    """Return the owner of a window the user has opened."""
    opened = _Owner()
    await opened.open()
    return opened


async def test_a_closed_window_is_sent_nothing(clock: ManualClock) -> None:
    owner = _Owner()
    await owner.refresh(_scene())
    await owner.window.reassert(owner.client, _scene())
    await owner.window.lost(whole=True)
    assert (owner.lux.calls, owner.window.is_open, clock.is_idle) == ([], False, True)


@pytest.mark.parametrize("how", ["refresh", "reassert"])
async def test_a_whole_scene_nobody_asked_for_checks_for_the_window_first(
    owner: _Owner, how: Literal["refresh", "reassert"]
) -> None:
    if how == "refresh":
        await owner.refresh(_scene(extra=True))
    else:
        await owner.window.reassert(owner.client, _scene())
    assert owner.lux.calls == [f"update {_PROBE}", "show"]


async def test_a_window_lux_lost_is_closed_with_no_retry(
    owner: _Owner, clock: ManualClock
) -> None:
    owner.lux.has_window = False
    await owner.refresh(_scene(extra=True))
    assert owner.lux.calls == [f"update {_PROBE}"]
    assert (owner.window.is_open, clock.is_idle) == (False, True)


async def test_a_refused_scene_goes_out_whole_until_lux_takes_it(
    owner: _Owner, clock: ManualClock
) -> None:
    owner.lux.failure = OpError(code="rejected", reason="bad field")
    await owner.refresh(_scene("two"))
    assert (owner.window.is_open, owner.window.is_current) == (True, False)
    await clock.advance(1)
    assert owner.asked == 1

    owner.lux.failure = None
    owner.lux.calls.clear()
    await owner.refresh(_scene("two"))

    assert owner.lux.calls == [f"update {_PROBE}", "show"]
    assert (owner.window.is_current, clock.is_idle) == (True, True)


async def test_a_patch_lux_missed_goes_out_again_as_a_patch(
    owner: _Owner, clock: ManualClock
) -> None:
    owner.lux.failure = HubUnavailableError("down")
    with pytest.raises(HubUnavailableError):
        await owner.refresh(_scene("two"))
    owner.lux.failure = None
    await clock.advance(1)
    owner.lux.calls.clear()
    await owner.refresh(_scene("two"))
    assert (owner.asked, owner.lux.calls) == (1, ["update value"])


@pytest.mark.parametrize("cause", ["missed", "said"])
async def test_a_scene_that_may_be_half_there_goes_out_whole(
    owner: _Owner, cause: str
) -> None:
    if cause == "missed":
        owner.lux.failure = HubUnavailableError("down")
        with pytest.raises(HubUnavailableError):
            await owner.refresh(_scene(extra=True))
        owner.lux.failure = None
    else:
        await owner.window.lost(whole=True)
    owner.lux.calls.clear()
    await owner.refresh(_scene())
    assert owner.lux.calls == [f"update {_PROBE}", "show"]


async def test_the_lock_is_free_while_a_retry_waits(owner: _Owner) -> None:
    owner.lux.failure = HubUnavailableError("down")
    with pytest.raises(HubUnavailableError):
        await owner.refresh(_scene("two"))
    assert not owner.window.is_busy


async def test_a_click_behind_a_not_found_refusal_opens_the_window(
    owner: _Owner,
) -> None:
    owner.lux.has_window = False
    owner.lux.answers.clear()
    update = asyncio.create_task(owner.refresh(_scene("two")))
    await settle()
    click = asyncio.create_task(owner.window.install(owner.client, _scene("two")))
    await settle()
    owner.lux.answers.set()
    await asyncio.gather(update, click)
    assert (owner.window.is_open, owner.lux.has_window) == (True, True)


async def test_the_close_counts_before_the_push_in_flight_ends(
    owner: _Owner, clock: ManualClock
) -> None:
    owner.lux.answers.clear()
    update = asyncio.create_task(owner.refresh(_scene("two")))
    await settle()
    close = asyncio.create_task(owner.close())
    await settle()
    assert (owner.window.is_open, owner.lux.calls) == (False, ["update value"])
    owner.lux.failure = OpError(code="rejected", reason="bad field")
    owner.lux.answers.set()
    await asyncio.gather(update, close)
    assert owner.lux.calls == ["update value", "remove"]
    assert (owner.window.is_open, clock.is_idle) == (False, True)


async def test_a_close_with_no_luxd_still_closes_and_raises(
    owner: _Owner, clock: ManualClock
) -> None:
    await owner.window.lost()

    def _no_luxd() -> LuxClient:
        raise HubUnavailableError("no port")

    with pytest.raises(HubUnavailableError):
        await owner.window.close(_no_luxd, "test.window")
    assert (owner.window.is_open, clock.is_idle) == (False, True)
