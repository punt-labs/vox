"""Tests for the transport verbs (punt_vox.mcp.music_transport.TransportVerbs).

Each verb is driven directly with the in-memory ``FakeProgramGateway`` -- no
daemon, no socket -- so the gateway call each verb makes, the phrase it reports,
the fault envelope, and the per-call gateway lookup are asserted without a wire.

The verbs are parametrised through an explicit call table rather than
``getattr``-by-name, matching the dispatch discipline of the code under test.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast, final

import pytest
from _program_fakes import FakeProgramGateway

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.mcp.music_args import MusicArgs
from punt_vox.mcp.music_phrases import MusicMarquee
from punt_vox.mcp.music_transport import TransportVerbs

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.types.programs import Format, SettingChange
    from punt_vox.core.types.programs.control import CommandOutcome


@final
class _BrokenGateway:
    """A :class:`ProgramGateway` whose transport commands all fail."""

    __slots__ = ()

    def advance(self) -> CommandOutcome:
        raise VoxdConnectionError(self._msg())

    def prev(self) -> CommandOutcome:
        raise VoxdConnectionError(self._msg())

    def pause(self) -> CommandOutcome:
        raise VoxdConnectionError(self._msg())

    def resume(self) -> CommandOutcome:
        raise VoxdConnectionError(self._msg())

    def skip_back(self) -> CommandOutcome:
        raise VoxdConnectionError(self._msg())

    def skip_forward(self) -> CommandOutcome:
        raise VoxdConnectionError(self._msg())

    def playback_settings(self, kind: Format) -> SettingChange:
        raise VoxdConnectionError(self._msg())

    def _msg(self) -> str:
        return "voxd is not running"


def _verbs(gateway: FakeProgramGateway | _BrokenGateway) -> TransportVerbs:
    """Build the verbs over *gateway*; the fakes serve the commands used."""
    return TransportVerbs(lambda: cast("ProgramGateway", gateway), MusicMarquee())


type _VerbCall = Callable[[TransportVerbs], str]

# The transport verbs, named for the daemon command each must drive.
VERB_CALLS: tuple[tuple[str, _VerbCall], ...] = (
    ("advance", lambda verbs: verbs.advance()),
    ("prev", lambda verbs: verbs.prev()),
    ("pause", lambda verbs: verbs.pause()),
    ("resume", lambda verbs: verbs.resume()),
    ("skip_back", lambda verbs: verbs.back()),
    ("skip_forward", lambda verbs: verbs.forward()),
)


class TestGatewayRouting:
    """Each verb drives its own daemon command, never another's."""

    @pytest.mark.parametrize(("command", "call"), VERB_CALLS)
    def test_verb_calls_its_own_command(self, command: str, call: _VerbCall) -> None:
        gateway = FakeProgramGateway()
        call(_verbs(gateway))
        assert [recorded.verb for recorded in gateway.calls] == [command]


class TestRendering:
    """Every verb answers with the applied flag and a marquee-marked message."""

    @pytest.mark.parametrize(("command", "call"), VERB_CALLS)
    def test_reports_the_applied_flag(self, command: str, call: _VerbCall) -> None:
        assert json.loads(call(_verbs(FakeProgramGateway())))["applied"] is True

    @pytest.mark.parametrize(("command", "call"), VERB_CALLS)
    def test_message_is_marquee_marked(self, command: str, call: _VerbCall) -> None:
        payload = json.loads(call(_verbs(FakeProgramGateway())))
        assert payload["message"].startswith("♪ ")

    @pytest.mark.parametrize(
        ("call", "phrase"),
        [
            (VERB_CALLS[1][1], "Previous."),
            (VERB_CALLS[2][1], "Paused."),
            (VERB_CALLS[3][1], "Resumed."),
            (VERB_CALLS[4][1], "Back 10 seconds."),
            (VERB_CALLS[5][1], "Forward 10 seconds."),
        ],
        ids=["prev", "pause", "resume", "back", "forward"],
    )
    def test_fixed_phrase_verbs_announce_themselves(
        self, call: _VerbCall, phrase: str
    ) -> None:
        """The fixed-phrase verbs name the transport move they made."""
        payload = json.loads(call(_verbs(FakeProgramGateway())))
        assert phrase in payload["message"]


class TestFaults:
    """A daemon fault reaches the caller as the shared error envelope."""

    @pytest.mark.parametrize(("command", "call"), VERB_CALLS)
    def test_fault_becomes_the_error_envelope(
        self, command: str, call: _VerbCall
    ) -> None:
        assert json.loads(call(_verbs(_BrokenGateway()))) == {
            "error": "voxd is not running"
        }

    @pytest.mark.parametrize(("command", "call"), VERB_CALLS)
    def test_fault_carries_no_applied_flag(self, command: str, call: _VerbCall) -> None:
        assert "applied" not in json.loads(call(_verbs(_BrokenGateway())))


class TestGatewayLifetime:
    """The gateway is resolved per call, never pinned at construction."""

    def test_each_verb_call_asks_the_factory_again(self) -> None:
        served: list[FakeProgramGateway] = []

        def factory() -> ProgramGateway:
            served.append(gateway := FakeProgramGateway())
            return gateway

        verbs = TransportVerbs(factory, MusicMarquee())
        verbs.pause()
        verbs.resume()
        assert len(served) == 2


type _Reader = Callable[[TransportVerbs], str]

# Each setting read, with the line it answers from the default settings.
_READS: tuple[tuple[_Reader, str], ...] = (
    (lambda verbs: verbs.shuffle(MusicArgs("shuffle")), "♪ Shuffle: Off"),
    (lambda verbs: verbs.repeat(MusicArgs("repeat")), "♪ Repeat: Off"),
    (lambda verbs: verbs.speed(MusicArgs("speed")), "♪ Speed: 1.0x"),
)


class TestSettings:
    """``shuffle``, ``repeat`` and ``speed`` report without a value, else change."""

    @pytest.mark.parametrize(("read", "message"), _READS)
    def test_without_a_value_it_reports(self, read: _Reader, message: str) -> None:
        gateway = FakeProgramGateway()
        reply = json.loads(read(_verbs(gateway)))
        assert reply["message"] == message
        assert gateway.verbs() == ["playback_settings"]

    @pytest.mark.parametrize("on", [True, False])
    def test_shuffle_and_repeat_turn_on_and_off(self, on: bool) -> None:
        gateway = FakeProgramGateway()
        verbs = _verbs(gateway)
        verbs.shuffle(MusicArgs("shuffle", enabled=on))
        reply = json.loads(verbs.repeat(MusicArgs("repeat", enabled=on)))
        assert (reply["shuffle"], reply["repeat"]) == (on, on)
        assert gateway.verbs() == ["set_shuffle", "set_repeat"]

    def test_the_speed_changes(self) -> None:
        gateway = FakeProgramGateway()
        reply = json.loads(_verbs(gateway).speed(MusicArgs("speed", speed=1.25)))
        assert (reply["message"], reply["speed"]) == ("♪ Speed: 1.25x", 1.25)

    def test_a_speed_that_is_not_one_is_told_the_steps(self) -> None:
        reply = _verbs(FakeProgramGateway()).speed(MusicArgs("speed", speed=2.0))
        assert "1.00 to 1.50 in steps of 0.05" in json.loads(reply)["error"]

    # None reads the setting.
    @pytest.mark.parametrize("on", [True, None])
    def test_a_setting_that_is_not_saved_carries_the_warning(
        self, on: bool | None
    ) -> None:
        gateway = FakeProgramGateway(setting_warning="a restart may undo this")
        reply = _verbs(gateway).shuffle(MusicArgs("shuffle", enabled=on))
        assert json.loads(reply)["warning"] == "a restart may undo this"

    def test_a_daemon_fault_is_the_error_envelope(self) -> None:
        reply = _verbs(_BrokenGateway()).shuffle(MusicArgs("shuffle"))
        assert json.loads(reply) == {"error": "voxd is not running"}
