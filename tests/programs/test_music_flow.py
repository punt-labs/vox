"""The music flow end to end through the daemon's wire handlers.

``on`` -> ``list`` -> an outage -> a second ``on`` -> ``play``, driven through
the handlers a connected client reaches (``ProgramSubsystem.handlers``) with a
fake provider standing in for ElevenLabs. No tier above this one has a fake music
provider, so the provider here is the smallest one that can answer, fail, and
recover: a :class:`ScriptedProducer` whose script flips with the test.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs import wiring
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.wiring import ProgramSubsystem

from .conftest import FakeSleeper
from .creation_fakes import GatedProducer, ScriptedProducer, unavailable

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.types import MessageHandler

_PROMPTS: dict[str, object] = {
    "base_prompt": "warm pads",
    "variations": [f"variation {i}" for i in range(1, 13)],
}


@final
class _Socket:
    """Record what a handler sends back."""

    __slots__ = ("sent",)
    sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.sent = []
        return self

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)


@final
class _Outage:
    """A provider that rejects every request until it is told it is back."""

    __slots__ = ("_up", "producer")
    producer: ScriptedProducer
    _up: bool

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._up = False
        self.producer = ScriptedProducer(self._script)
        return self

    def recover(self) -> None:
        """Answer every request from now on."""
        self._up = True

    def _script(self, track: int, call: int) -> Exception | None:
        return None if self._up else unavailable(track, call)


async def _ask(
    handlers: dict[str, MessageHandler], wire_type: str, **fields: object
) -> dict[str, object]:
    socket = _Socket()
    await handlers[wire_type]({"id": "1", **fields}, cast("WebSocket", socket))
    (reply,) = socket.sent
    return reply


async def _albums(handlers: dict[str, MessageHandler]) -> list[dict[str, object]]:
    """List the albums once no creation is making a track, as a client polls."""
    for _ in range(500):
        rows = cast(
            "list[dict[str, object]]",
            (await _ask(handlers, "program_list"))["programs"],
        )
        if not any(row["making"] for row in rows):
            return rows
        await asyncio.sleep(0.01)
    pytest.fail("a creation never finished")


@pytest.fixture(autouse=True)
def _no_real_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wiring, "RealSleeper", FakeSleeper)


def _subsystem(root: Path, producer: Producer) -> ProgramSubsystem:
    return ProgramSubsystem(
        root, producer, MpvEngine.production(root / "mpv.sock"), DaemonSettings
    )


async def test_an_outage_is_visible_then_recovered_then_played(tmp_path: Path) -> None:
    outage = _Outage()
    subsystem = _subsystem(tmp_path / "programs", outage.producer)
    handlers = subsystem.handlers()

    first = await _ask(
        handlers, "program_create", style="trance", vibe="calm", **_PROMPTS
    )
    (stuck,) = await _albums(handlers)
    status = await _ask(handlers, "program_status")
    outage.recover()
    second = await _ask(
        handlers, "program_create", style="trance", vibe="calm", **_PROMPTS
    )
    (done,) = await _albums(handlers)
    await _ask(handlers, "program_play", program=first["album_id"])
    await subsystem.service.run_once()

    notes = cast("dict[str, list[str]]", status["status"])["creation"]
    assert first["applied"] is True
    assert (stuck["ready"], stuck["unmade"], stuck["last_unmade"]) == (
        0,
        12,
        "401 unauthorized",
    )
    assert [note.split(": ", 1)[1] for note in notes] == [
        "12 track(s) not made (401 unauthorized); run music create to retry"
    ]
    assert second["album_id"] == first["album_id"]
    assert (done["ready"], done["unmade"]) == (12, 0)
    assert subsystem.service.status().now_playing is not None


async def test_a_running_creation_is_listed_as_being_made(tmp_path: Path) -> None:
    producer = GatedProducer()
    subsystem = _subsystem(tmp_path / "programs", producer)
    handlers = subsystem.handlers()

    await _ask(handlers, "program_create", style="trance", vibe="calm", **_PROMPTS)
    rows = cast(
        "list[dict[str, object]]", (await _ask(handlers, "program_list"))["programs"]
    )
    producer.release_all()
    await _albums(handlers)

    assert [row["making"] for row in rows] == [True]
