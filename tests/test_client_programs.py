"""Tests for punt_vox.client.programs -- the Program verbs on the voxd wire."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self, cast, final

import pytest

from punt_vox.client.command import CommandChannel
from punt_vox.client.programs import ProgramClient
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.programs.control import SelectionRequest, StartRequest
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingChange,
)
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.track_origin import BasedOn

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from punt_vox.client.transport import VoxdTransport


@final
class _Transport:
    """Answer every command with one canned reply and keep what was sent."""

    __slots__ = ("_reply", "_sent")

    _reply: dict[str, object]
    _sent: list[dict[str, object]]

    def __new__(cls, reply: dict[str, object]) -> Self:
        self = super().__new__(cls)
        self._reply = reply
        self._sent = []
        return self

    @property
    def sent(self) -> list[dict[str, object]]:
        return self._sent

    # Any: the channel's reply type is the daemon's JSON object.
    async def send_and_recv(
        self, msg: dict[str, object], *, timeout: float
    ) -> dict[str, Any]:
        assert timeout > 0
        self._sent.append(msg)
        return dict(self._reply)

    def client(self) -> ProgramClient:
        return ProgramClient(CommandChannel(cast("VoxdTransport", self)))


async def test_status_parses_into_program_status() -> None:
    transport = _Transport(
        {"type": "program_status", "id": "x", "status": ProgramStatus.idle().to_dict()}
    )

    status = await transport.client().status()

    assert status.is_idle
    assert transport.sent[0]["type"] == "program_status"


async def test_a_bare_ack_reads_as_an_applied_outcome() -> None:
    outcome = await _Transport({"type": "program_stop", "id": "x"}).client().stop()

    assert outcome.applied is True
    assert outcome.message == ""
    assert outcome.started is None


async def test_an_explicit_refusal_keeps_its_reason() -> None:
    transport = _Transport(
        {"type": "program_next", "id": "x", "applied": False, "message": "lost race"}
    )

    outcome = await transport.client().advance()

    assert (outcome.applied, outcome.message) == (False, "lost race")


async def test_a_refusal_without_a_message_still_says_it_was_rejected() -> None:
    transport = _Transport({"type": "program_pause", "id": "x", "applied": False})

    outcome = await transport.client().pause()

    assert (outcome.applied, outcome.message) == (False, "command rejected")


@pytest.mark.parametrize(
    ("verb", "wire"),
    [
        ("stop", "program_stop"),
        ("advance", "program_next"),
        ("prev", "program_prev"),
        ("pause", "program_pause"),
        ("resume", "program_resume"),
        ("skip_back", "program_back"),
        ("skip_forward", "program_forward"),
    ],
)
async def test_each_transport_verb_sends_its_own_command(verb: str, wire: str) -> None:
    transport = _Transport({"type": wire, "id": "x"})
    client = transport.client()

    await getattr(client, verb)()

    assert transport.sent[0]["type"] == wire


async def test_start_sends_every_authored_field_and_reads_what_it_started() -> None:
    prompts = PromptSet(base="calm", variations=tuple(f"v{i}" for i in range(12)))
    transport = _Transport(
        {
            "type": "program_create",
            "id": "x",
            "started": [0, 1],
            "album": "mix",
            "album_id": "a3f1c9",
        }
    )

    outcome = await transport.client().start(
        StartRequest(style="trance", vibe="calm", name="mix", prompts=prompts)
    )

    sent = transport.sent[0]
    assert sent["type"] == "program_create"
    assert (sent["style"], sent["vibe"], sent["name"]) == ("trance", "calm", "mix")
    assert sent["base_prompt"] == "calm"
    assert sent["variations"] == list(prompts.variations)
    assert outcome.started == (0, 1)
    assert (outcome.album, outcome.album_id) == ("mix", "a3f1c9")


async def test_start_reads_back_the_request_and_the_source() -> None:
    source = BasedOn("a3f1c9", "Night Drive", 3, "Dawn")
    transport = _Transport(
        {
            "type": "program_create",
            "id": "x",
            "started": [1],
            "user_request": "slower",
            "based_on": source.to_wire(),
        }
    )

    outcome = await transport.client().start(
        StartRequest(user_request="slower", based_on="a3f1c9", based_on_track=3)
    )

    sent = transport.sent[0]
    assert (sent["user_request"], sent["based_on"]) == ("slower", "a3f1c9")
    assert sent["based_on_track"] == 3
    assert (outcome.user_request, outcome.based_on) == ("slower", source)


async def test_start_leaves_absent_fields_off_the_wire() -> None:
    transport = _Transport({"type": "program_create", "id": "x"})

    await transport.client().start(StartRequest())

    assert set(transport.sent[0]) == {"type", "id"}


async def test_started_holding_a_non_integer_is_a_protocol_error() -> None:
    transport = _Transport({"type": "program_create", "id": "x", "started": [0, True]})

    with pytest.raises(VoxdProtocolError, match="started"):
        await transport.client().start(StartRequest())


async def test_select_sends_the_program_and_the_part() -> None:
    transport = _Transport({"type": "program_play", "id": "x"})

    await transport.client().select(SelectionRequest("a3f1c9", 3))

    sent = transport.sent[0]
    assert sent["type"] == "program_play"
    assert (sent["program"], sent["part"]) == ("a3f1c9", 3)


async def test_select_leaves_absent_fields_off_the_wire() -> None:
    transport = _Transport({"type": "program_play", "id": "x"})

    await transport.client().select(SelectionRequest("trance"))

    assert set(transport.sent[0]) == {"type", "id", "program"}


async def test_select_reads_the_style_that_plays() -> None:
    reply: dict[str, object] = {
        "type": "program_play",
        "id": "x",
        "message": "",
        "style": "trance",
    }
    outcome = await _Transport(reply).client().select(SelectionRequest("trance"))
    assert outcome.style == "trance"


async def test_catalog_parses_summaries() -> None:
    transport = _Transport(
        {
            "type": "program_list",
            "id": "x",
            "programs": [
                {
                    "id": "a3f1c9",
                    "style": "trance",
                    "vibe": "calm",
                    "name": "mix",
                    "format": "music",
                    "ready": 5,
                    "total": 12,
                    "failed": 2,
                    "last_failure": "bad_prompt",
                    "unrecorded": ["track 4 was made but not recorded: x"],
                    "making": True,
                    "unmade": 3,
                }
            ],
        }
    )

    (summary,) = await transport.client().catalog()

    assert (summary.id, summary.ready, summary.total) == ("a3f1c9", 5, 12)
    assert summary.name == "mix"
    assert (summary.failed, summary.last_failure) == (2, "bad_prompt")
    assert summary.unrecorded == ("track 4 was made but not recorded: x",)
    assert (summary.making, summary.unmade) == (True, 3)


async def test_malformed_status_raises_protocol_error() -> None:
    """A wire-parse ValueError surfaces as VoxdProtocolError, never bare.

    The client promises every failure is a VoxError; an MCP tool catching only
    the Voxd* errors would otherwise leak a raw traceback.
    """
    transport = _Transport(
        {"type": "program_status", "id": "x", "status": {"mode": "off"}}
    )

    with pytest.raises(VoxdProtocolError, match="malformed reply"):
        await transport.client().status()


async def test_malformed_catalog_row_raises_protocol_error() -> None:
    transport = _Transport(
        {"type": "program_list", "id": "x", "programs": [{"id": "a3f1c9"}]}
    )

    with pytest.raises(VoxdProtocolError, match="malformed reply"):
        await transport.client().catalog()


def _settings_reply(warning: str | None = None) -> dict[str, object]:
    return {
        "type": "program_settings",
        "id": "x",
        "kind": "audiobook",
        "shuffle": True,
        "repeat": False,
        "speed": 1.25,
        "warning": warning,
    }


async def test_asking_for_the_settings_changes_none() -> None:
    transport = _Transport(_settings_reply())

    kept = await transport.client().playback_settings(Format.AUDIOBOOK)

    assert kept.settings == PlaybackSettings(shuffle=True, repeat=False, speed=1.25)
    assert kept.warning is None
    assert set(transport.sent[0]) == {"type", "id", "kind"}
    assert transport.sent[0]["kind"] == "audiobook"


async def test_reading_settings_that_are_not_saved_carries_the_warning() -> None:
    transport = _Transport(_settings_reply("a restart may undo this"))

    kept = await transport.client().playback_settings(Format.AUDIOBOOK)

    assert kept.warning == "a restart may undo this"


type _Setter = Callable[[ProgramClient], Coroutine[object, object, SettingChange]]
_SETTERS: tuple[tuple[_Setter, str, float], ...] = (
    (lambda c: c.set_shuffle(Format.AUDIOBOOK, on=False), "shuffle", False),
    (lambda c: c.set_repeat(Format.AUDIOBOOK, on=True), "repeat", True),
    (lambda c: c.set_speed(Format.AUDIOBOOK, 1.25), "speed", 1.25),
)


@pytest.mark.parametrize(("setter", "field", "value"), _SETTERS)
async def test_each_setter_sends_its_own_setting_and_reads_the_warning(
    setter: _Setter, field: str, value: float
) -> None:
    transport = _Transport(_settings_reply("a restart may undo this"))

    change = await setter(transport.client())

    sent = transport.sent[0]
    assert set(sent) == {"type", "id", "kind", field}
    assert (sent["type"], sent["kind"]) == ("program_settings", "audiobook")
    assert sent[field] == value
    assert change.settings.speed == 1.25
    assert change.warning == "a restart may undo this"


async def test_malformed_settings_raise_a_protocol_error() -> None:
    transport = _Transport({"type": "program_settings", "id": "x", "speed": 9})

    with pytest.raises(VoxdProtocolError, match="malformed reply"):
        await transport.client().playback_settings(Format.PLAYLIST)
