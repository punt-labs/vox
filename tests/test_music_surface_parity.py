"""Parity tests: the ``vox music`` CLI and the ``music_*`` MCP tools agree.

Both surfaces are thin adapters over the same two gateways, so driving each
against one :class:`FakeProgramGateway` (and one catalog fake) puts the same
underlying daemon state behind both and lets the two answers be compared field
for field. A field one surface reports and the other omits is the bug this file
exists to catch.

What is compared is the *field set and its values*, never the prose: the tools
speak in their ``♪`` DJ voice and the CLI plainly, which is a deliberate
difference of voice, not of state.
"""

from __future__ import annotations

import io
import json
from dataclasses import replace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest
from _program_fakes import (
    PROGRAM_VIEW,
    FakeCatalogGateway,
    FakeProgramGateway,
    music_tools,
)
from fastmcp import Client

import punt_vox.mcp.server as srv
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.music import ProgramCli
from punt_vox.cli.music_catalog import CatalogCli
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.core.types.programs import PlaybackSettings, ProgramName, ProgramStatus
from punt_vox.core.types.programs.control import ProgramSummary
from punt_vox.core.types.programs.status_views import NowPlaying

if TYPE_CHECKING:
    from collections.abc import Callable

# The verb key the CLI adds to name which command produced a payload. The MCP
# caller already knows -- it called the verb's own tool -- so this is CLI-only
# context, not a field the tool is missing.
_CLI_ONLY = frozenset({"music"})

_VERBS = {
    "create",
    "play",
    "pause",
    "resume",
    "stop",
    "next",
    "prev",
    "back",
    "forward",
    "shuffle",
    "repeat",
    "speed",
    "status",
    "list",
    "show",
    "get",
    "remove",
}


def _cli(program: FakeProgramGateway) -> tuple[ProgramCli, MagicMock]:
    """Return the playback CLI bound to *program*, plus its recording formatter."""
    formatter = MagicMock(spec=OutputFormatter)
    return ProgramCli(formatter, lambda: program), formatter


def _catalog_cli(catalog: FakeCatalogGateway) -> tuple[CatalogCli, MagicMock]:
    """Return the catalog CLI bound to *catalog*, plus its recording formatter."""
    formatter = MagicMock(spec=OutputFormatter)
    return CatalogCli(formatter, lambda: catalog), formatter


def _call(
    verb: str,
    gateway: FakeProgramGateway,
    catalog: FakeCatalogGateway | None = None,
    /,
    **arguments: object,
) -> dict[str, object]:
    """Call the tool of *verb* over the same gateways; return its reply."""
    reply = music_tools(gateway, catalog)[f"music_{verb}"](**arguments)
    return cast("dict[str, object]", json.loads(reply))


def _cli_payload(formatter: MagicMock) -> dict[str, object]:
    """Return the JSON payload the CLI emitted, minus its CLI-only verb key."""
    payload = cast("dict[str, object]", formatter.emit.call_args.args[0])
    return {key: value for key, value in payload.items() if key not in _CLI_ONLY}


def _catalog() -> tuple[ProgramSummary, ...]:
    return (
        ProgramSummary(
            id="a3f1c9",
            style="trance",
            vibe="calm",
            format="music",
            ready=5,
            total=6,
            name="Night Drive",
        ),
        ProgramSummary(
            id="7b2e04", style="lofi", vibe="focus", format="music", ready=1, total=1
        ),
    )


# ---------------------------------------------------------------------------
# The verb sets themselves must match
# ---------------------------------------------------------------------------


def test_the_cli_exposes_exactly_the_agreed_verbs() -> None:
    formatter = OutputFormatter()
    app = ProgramCli.build_app(formatter, OutputFlags(formatter))

    assert {command.name for command in app.registered_commands} == _VERBS


async def test_the_server_has_exactly_one_tool_for_each_agreed_verb() -> None:
    async with Client(srv.mcp) as client:
        names = [tool.name for tool in await client.list_tools()]

    music = sorted(name for name in names if name.startswith("music"))
    assert music == sorted(f"music_{verb}" for verb in _VERBS)


# ---------------------------------------------------------------------------
# list and show -- the saved programs read identically on both surfaces
# ---------------------------------------------------------------------------


def test_list_reports_the_same_album_records() -> None:
    """The ``programs`` records match field for field, ``format`` included."""
    catalog = _catalog()
    cli, formatter = _cli(FakeProgramGateway(catalog=catalog))
    cli.list_programs()

    tool_result = _call("list", FakeProgramGateway(catalog=catalog))
    cli_result = _cli_payload(formatter)

    assert cli_result["programs"] == tool_result["programs"]
    assert set(cli_result) == set(tool_result)


def test_list_reports_the_format_of_every_album() -> None:
    cli, formatter = _cli(FakeProgramGateway(catalog=_catalog()))
    cli.list_programs()

    programs = cast("list[dict[str, object]]", _cli_payload(formatter)["programs"])
    assert [album["format"] for album in programs] == ["music", "music"]


def test_list_of_an_empty_crate_matches() -> None:
    cli, formatter = _cli(FakeProgramGateway())
    cli.list_programs()

    tool_result = _call("list", FakeProgramGateway())

    assert _cli_payload(formatter)["programs"] == tool_result["programs"] == []


def test_show_reports_the_same_parts_and_faults() -> None:
    cli, formatter = _cli(FakeProgramGateway(view=PROGRAM_VIEW))
    cli.show("a3f1c9")

    tool_result = _call("show", FakeProgramGateway(view=PROGRAM_VIEW), program="a3f1c9")
    cli_result = _cli_payload(formatter)

    assert tool_result.pop("message") == f"♪ {cli_result.pop('message')}"
    assert cli_result == tool_result


# ---------------------------------------------------------------------------
# status -- the same program block and the same derived mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    [
        ProgramStatus.idle(),
        ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(index=1, of=3)),
    ],
    ids=["idle", "playing"],
)
def test_status_reports_the_same_program_and_mode(status: ProgramStatus) -> None:
    cli, formatter = _cli(FakeProgramGateway(status=status))
    cli.status()

    tool_result = _call("status", FakeProgramGateway(status=status))
    cli_result = _cli_payload(formatter)

    assert cli_result["program"] == tool_result["program"]
    assert cli_result["music_mode"] == tool_result["music_mode"]


def test_status_carries_the_music_mode_label_on_both_surfaces() -> None:
    playing = ProgramStatus.radio(ProgramName("x"), NowPlaying(index=1, of=2))
    cli, formatter = _cli(FakeProgramGateway(status=playing))
    cli.status()

    assert _cli_payload(formatter)["music_mode"] == "on"


def test_status_reports_the_same_field_set() -> None:
    cli, formatter = _cli(FakeProgramGateway())
    cli.status()

    assert set(_cli_payload(formatter)) == set(_call("status", FakeProgramGateway()))


@pytest.mark.parametrize(
    "status",
    [
        ProgramStatus.idle(),
        ProgramStatus.radio(ProgramName("x"), NowPlaying(index=1, of=2)),
    ],
    ids=["idle", "playing"],
)
def test_status_shows_the_settings_in_one_line_on_both_surfaces(
    status: ProgramStatus,
) -> None:
    chosen = replace(status, settings=PlaybackSettings(repeat=True, speed=1.25))
    cli, formatter = _cli(FakeProgramGateway(status=chosen))
    cli.status()
    tool_result = _call("status", FakeProgramGateway(status=chosen))

    for message in (_cli_payload(formatter)["message"], tool_result["message"]):
        shown = cast("str", message).splitlines()[1]
        assert shown == "  Shuffle: Off · Repeat: On · Speed: 1.25x"


# ---------------------------------------------------------------------------
# shuffle, repeat, speed -- the same settings, read and changed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "verb", "arguments"),
    [
        ((ProgramCli.shuffle, None), "shuffle", {}),
        ((ProgramCli.shuffle, "on"), "shuffle", {"enabled": True}),
        ((ProgramCli.repeat, None), "repeat", {}),
        ((ProgramCli.repeat, "on"), "repeat", {"enabled": True}),
        ((ProgramCli.speed, None), "speed", {}),
        ((ProgramCli.speed, 1.25), "speed", {"speed": 1.25}),
    ],
)
def test_a_setting_reads_and_changes_alike_on_both_surfaces(
    words: tuple[Callable[[ProgramCli, object], None], object],
    verb: str,
    arguments: dict[str, object],
) -> None:
    command, value = words
    cli_gateway = FakeProgramGateway(setting_warning="not saved")
    cli, formatter = _cli(cli_gateway)
    command(cli, value)

    tool_gateway = FakeProgramGateway(setting_warning="not saved")
    tool_result = _call(verb, tool_gateway, None, **arguments)
    cli_result = _cli_payload(formatter)

    assert cli_gateway.calls == tool_gateway.calls
    assert tool_result.pop("message") == f"♪ {cli_result.pop('message')}"
    assert cli_result == tool_result


# ---------------------------------------------------------------------------
# get and remove -- the same locator fields
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing", [(), ("002.mp3",)], ids=["complete", "partial"])
def test_get_reports_the_same_fields(missing: tuple[str, ...]) -> None:
    albums = {"7f3a91": "warm-pads-7f3a91"}
    cli, formatter = _catalog_cli(FakeCatalogGateway(albums, missing=missing))
    cli.get("7f3a91", "/out")

    tool_result = _call(
        "get",
        FakeProgramGateway(),
        FakeCatalogGateway(albums, missing=missing),
        program="7f3a91",
        directory="/out",
    )

    assert _cli_payload(formatter) == tool_result
    assert tool_result.get("missing", []) == list(missing)


def test_remove_reports_the_same_fields() -> None:
    cli, formatter = _catalog_cli(FakeCatalogGateway({"7f3a91": "a"}))
    cli.remove("7f3a91")

    tool_result = _call(
        "remove",
        FakeProgramGateway(),
        FakeCatalogGateway({"7f3a91": "a"}),
        program="7f3a91",
    )

    assert _cli_payload(formatter) == tool_result


# ---------------------------------------------------------------------------
# Canonicalisation -- a blank argument is absent on both surfaces, or neither
# ---------------------------------------------------------------------------


def test_both_surfaces_ask_for_the_same_track() -> None:
    cli_gateway = FakeProgramGateway()
    cli, _ = _cli(cli_gateway)
    cli.play("a3f1c9", part=3)

    tool_gateway = FakeProgramGateway()
    _call("play", tool_gateway, None, program="a3f1c9", part=3)

    assert cli_gateway.calls == tool_gateway.calls
    selection = cli_gateway.calls[0].selection
    assert selection is not None
    assert (selection.program, selection.part) == ("a3f1c9", 3)


def test_a_blank_program_replays_the_last_played_on_both_surfaces() -> None:
    """``play "  "`` names nothing, so it is the bare replay-last request."""
    cli_gateway = FakeProgramGateway()
    cli, _ = _cli(cli_gateway)
    cli.play("   ")

    tool_gateway = FakeProgramGateway()
    _call("play", tool_gateway, program="   ")

    for gateway in (cli_gateway, tool_gateway):
        selection = gateway.calls[0].selection
        assert selection is not None
        assert selection.is_empty


def test_a_blank_style_and_title_are_absent_on_both_surfaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = {"base_prompt": "warm pads", "style": "   "}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(script)))
    cli_gateway = FakeProgramGateway()
    cli, _ = _cli(cli_gateway)
    cli.create(title="  ")

    tool_gateway = FakeProgramGateway()
    _call("create", tool_gateway, base_prompt="warm pads", style="   ", title="  ")

    assert cli_gateway.calls[0].request == tool_gateway.calls[0].request


def test_both_surfaces_add_to_the_same_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = {"base_prompt": "warm pads"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(script)))
    cli_gateway = FakeProgramGateway()
    cli, _ = _cli(cli_gateway)
    cli.create(program="a3f1c9")

    tool_gateway = FakeProgramGateway()
    _call("create", tool_gateway, base_prompt="warm pads", program="a3f1c9")

    assert cli_gateway.calls[0].request == tool_gateway.calls[0].request


# ---------------------------------------------------------------------------
# Control verbs -- the daemon's own reason reaches a JSON consumer on both
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "verb"),
    [
        (ProgramCli.stop, "stop"),
        (ProgramCli.advance, "next"),
        (ProgramCli.prev, "prev"),
        (ProgramCli.pause, "pause"),
        (ProgramCli.resume, "resume"),
        (ProgramCli.back, "back"),
        (ProgramCli.forward, "forward"),
    ],
    ids=["stop", "next", "prev", "pause", "resume", "back", "forward"],
)
def test_a_rejected_control_verb_reports_its_reason_on_both_surfaces(
    command: Callable[[ProgramCli], None], verb: str
) -> None:
    """A reject that explains itself in prose and not in JSON is undiagnosable."""
    reason = "nothing is playing"
    cli, formatter = _cli(FakeProgramGateway(applied=False, reason=reason))
    command(cli)

    tool_result = _call(verb, FakeProgramGateway(applied=False, reason=reason))
    cli_result = _cli_payload(formatter)

    assert cli_result["applied"] is tool_result["applied"] is False
    assert cli_result["message"] == reason
    assert reason in cast("str", tool_result["message"])
