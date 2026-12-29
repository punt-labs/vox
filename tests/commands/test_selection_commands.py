"""``vox provider``, ``vox model`` and ``vox voice`` are thin clients of the daemon.

Each builds one partial ``select_voice`` request, sends it with the repo root,
and shows the daemon's reply: the whole triple and the result code. The fake
daemon below records what it was sent and answers what it is told to.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import punt_vox.cli.commands as commands_package
from punt_vox.cli.commands import CommandResult, Ctx, model, provider, voice
from punt_vox.core.client_errors import VoxdConnectionError, VoxdRejectionError
from punt_vox.core.models import MODEL_TABLE
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.voice_target import VoiceTarget

REPO = "/work/repo"
HELD = VoiceTriple("elevenlabs", "eleven_v3", "matilda")

Command = Callable[..., Awaitable[CommandResult]]


@dataclass
class FakeDaemon:
    """The two daemon calls a command makes, recording what each was sent."""

    reply: VoiceSelection | Exception
    roster: list[str] = field(default_factory=lambda: ["matilda", "roger"])
    requests: list[SelectionRequest] = field(default_factory=list)
    targets: list[VoiceTarget] = field(default_factory=list)

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def voices(self, target: VoiceTarget, /) -> list[str]:
        self.targets.append(target)
        return self.roster


class RosterDown(FakeDaemon):
    """A daemon that answers selection but cannot list a roster."""

    def voices(self, target: VoiceTarget, /) -> list[str]:
        raise VoxdConnectionError("roster unavailable")


def _reply(
    result: SelectionResult = SelectionResult.ok,
    triple: VoiceTriple | None = HELD,
    *,
    reselected: bool = False,
    message: str = "",
) -> VoiceSelection:
    return VoiceSelection(triple, result, reselected, message)


def _ctx(daemon: FakeDaemon, repo: str | None = REPO) -> Ctx:
    return Ctx(client=daemon, repo=repo)


_SET: tuple[tuple[str, Command, str, SelectionRequest], ...] = (
    ("provider", provider, "openai", SelectionRequest(provider="openai", repo=REPO)),
    ("model", model, "v3", SelectionRequest(model="v3", repo=REPO)),
    ("voice", voice, "roger", SelectionRequest(voice="roger", repo=REPO)),
)
_NAMES = [row[0] for row in _SET]
_COMMANDS = [row[1] for row in _SET]

_REFUSALS = (
    SelectionResult.no_credentials,
    SelectionResult.empty_roster,
    SelectionResult.unknown_model,
    SelectionResult.unknown_voice,
)


async def _run(command: Command, ctx: Ctx, name: str | None) -> CommandResult:
    """Call *command*; ``voice`` also takes the ``--provider`` flag, absent here."""
    if command is voice:
        return await command(ctx, name, None)
    return await command(ctx, name)


@pytest.mark.parametrize(("_", "command", "name", "request_"), _SET, ids=_NAMES)
class TestSet:
    async def test_sends_one_partial_request_with_the_repo_root(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        daemon = FakeDaemon(_reply())

        await _run(command, _ctx(daemon), name)

        assert daemon.requests == [request_]

    async def test_ok_shows_the_whole_triple_and_the_code(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        result = await _run(command, _ctx(FakeDaemon(_reply())), name)

        assert (result.error, result.exit_code) == (False, 0)
        assert result.text.splitlines() == [
            "provider: elevenlabs",
            "model: eleven_v3",
            "Speaker: matilda",
            "result: ok",
        ]
        assert result.json_data == {
            "provider": "elevenlabs",
            "model": "eleven_v3",
            "voice": "matilda",
            "result": "ok",
            "reselected": False,
            "message": "",
        }

    async def test_reselected_succeeds_and_says_so(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        reply = _reply(
            SelectionResult.reselected,
            reselected=True,
            message="openai lost its credentials; chose elevenlabs",
        )

        result = await _run(command, _ctx(FakeDaemon(reply)), name)

        assert (result.error, result.exit_code) == (False, 0)
        assert "result: reselected" in result.text
        assert "openai lost its credentials; chose elevenlabs" in result.text
        assert result.json_data is not None
        assert result.json_data["reselected"] is True

    @pytest.mark.parametrize("code", _REFUSALS, ids=lambda c: c.value)
    async def test_a_refusal_fails_with_the_message_and_the_unchanged_triple(
        self,
        _: str,
        command: Command,
        name: str,
        request_: SelectionRequest,
        code: SelectionResult,
    ) -> None:
        reply = _reply(code, message=f"refused: {code.value}")

        result = await _run(command, _ctx(FakeDaemon(reply)), name)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.text.splitlines()[0] == f"Error: refused: {code.value}"
        assert "Speaker: matilda" in result.text
        assert f"result: {code.value}" in result.text
        assert result.json_data is not None
        assert result.json_data["error"] == f"refused: {code.value}"
        assert result.json_data["result"] == code.value
        assert result.json_data["voice"] == "matilda"

    async def test_nothing_usable_fails_and_shows_no_triple(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        reply = _reply(SelectionResult.nothing_usable, None, message="no voice")

        result = await _run(command, _ctx(FakeDaemon(reply)), name)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.text.splitlines() == ["Error: no voice", "result: nothingUsable"]
        assert result.json_data is not None
        assert "provider" not in result.json_data

    async def test_a_daemon_fault_fails_with_its_message(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        daemon = FakeDaemon(VoxdConnectionError("voxd unreachable"))

        result = await _run(command, _ctx(daemon), name)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.json_data == {"error": "voxd unreachable"}

    async def test_a_daemon_rejection_fails_with_its_message(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        daemon = FakeDaemon(VoxdRejectionError("unknown provider 'nope'"))

        result = await _run(command, _ctx(daemon), name)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.json_data == {"error": "unknown provider 'nope'"}

    async def test_outside_a_repo_the_request_acts_on_the_machine_default(
        self, _: str, command: Command, name: str, request_: SelectionRequest
    ) -> None:
        daemon = FakeDaemon(_reply())

        await _run(command, _ctx(daemon, repo=None), name)

        assert [r.repo for r in daemon.requests] == [None]


class TestList:
    async def test_provider_lists_the_five_and_marks_the_daemons_choice(self) -> None:
        daemon = FakeDaemon(_reply())

        result = await provider(_ctx(daemon), None)

        assert daemon.requests == [SelectionRequest(repo=REPO)]
        assert result.json_data == {
            "names": list(PROVIDER_NAMES),
            "current": "elevenlabs",
        }
        assert "elevenlabs (current)" in result.text.splitlines()

    async def test_model_lists_the_providers_models_and_marks_the_choice(self) -> None:
        daemon = FakeDaemon(_reply())

        result = await model(_ctx(daemon), None)

        assert daemon.requests == [SelectionRequest(repo=REPO)]
        assert result.json_data == {
            "names": list(MODEL_TABLE.available("elevenlabs")),
            "current": "eleven_v3",
        }

    async def test_model_of_a_modelless_provider_is_an_empty_listing(self) -> None:
        daemon = FakeDaemon(_reply(triple=VoiceTriple("polly", "", "joanna")))

        result = await model(_ctx(daemon), None)

        assert result.json_data == {"names": [], "current": ""}
        assert result.text == "No models for this provider."

    async def test_voice_lists_the_roster_of_the_daemons_provider_and_model(
        self,
    ) -> None:
        daemon = FakeDaemon(_reply())

        result = await voice(_ctx(daemon), None, None)

        assert daemon.targets == [VoiceTarget("elevenlabs", "eleven_v3")]
        assert result.text.splitlines() == ["matilda (current)", "roger"]
        assert result.json_data == {
            "names": ["matilda", "roger"],
            "current": "matilda",
            "provider": "elevenlabs",
        }

    async def test_voice_provider_flag_lists_another_providers_voices(self) -> None:
        daemon = FakeDaemon(_reply(), roster=["joanna"])

        result = await voice(_ctx(daemon), None, "polly")

        assert daemon.targets == [VoiceTarget("polly")]
        assert result.json_data == {
            "names": ["joanna"],
            "current": None,
            "provider": "polly",
        }

    @pytest.mark.parametrize("command", _COMMANDS, ids=_NAMES)
    async def test_nothing_usable_fails_instead_of_listing(
        self, command: Command
    ) -> None:
        reply = _reply(SelectionResult.nothing_usable, None, message="no voice")

        result = await _run(command, _ctx(FakeDaemon(reply)), None)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.text.splitlines()[0] == "Error: no voice"

    @pytest.mark.parametrize("command", _COMMANDS, ids=_NAMES)
    async def test_a_daemon_fault_fails_instead_of_listing(
        self, command: Command
    ) -> None:
        daemon = FakeDaemon(VoxdConnectionError("voxd unreachable"))

        result = await _run(command, _ctx(daemon), None)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.json_data == {"error": "voxd unreachable"}

    async def test_a_voice_roster_fault_fails(self) -> None:
        result = await voice(_ctx(RosterDown(_reply())), None, None)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.json_data == {"error": "roster unavailable"}


class TestVoiceInput:
    async def test_a_leading_at_sign_is_stripped(self) -> None:
        daemon = FakeDaemon(_reply())

        await voice(_ctx(daemon), "@Matilda", None)

        assert [r.voice for r in daemon.requests] == ["Matilda"]

    async def test_a_blank_name_is_refused_without_asking_the_daemon(self) -> None:
        daemon = FakeDaemon(_reply())

        result = await voice(_ctx(daemon), "@", None)

        assert (result.error, result.exit_code) == (True, 1)
        assert result.json_data == {"error": "voice name is empty"}
        assert daemon.requests == []

    async def test_a_provider_flag_cannot_ride_with_a_voice_to_set(self) -> None:
        daemon = FakeDaemon(_reply())

        result = await voice(_ctx(daemon), "roger", "openai")

        assert (result.error, result.exit_code) == (True, 2)
        assert "vox provider" in result.text
        assert daemon.requests == []


def test_the_commands_hold_no_cascade_roster_check_or_config_write() -> None:
    forbidden = (
        "core.cascade",
        "core.voice_roster",
        "RosterError",
        "write_fields",
        "ctx.store",
    )
    package = Path(commands_package.__file__).parent
    for name in ("provider.py", "model.py", "voice.py"):
        source = (package / name).read_text()
        assert [word for word in forbidden if word in source] == [], name
