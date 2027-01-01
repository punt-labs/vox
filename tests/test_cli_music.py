"""Tests for the ``vox music`` CLI (cli_music.ProgramCli).

ProgramCli is a humble object: each playback verb is driven directly with an
in-memory FakeProgramGateway and a mock formatter -- no daemon, no store -- so
the surface behaviour (album list via the gateway, tag/id replay, next/status,
and the F7 applied/rejected result) is asserted without a wire. A couple of
CliRunner smoke tests confirm ProgramCli.build_app wires the Typer group.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import replace
from unittest.mock import MagicMock

import pytest
import typer
from _cli_introspect import app_help_texts
from _cli_text import plain
from _program_fakes import PROGRAM_VIEW, FakeProgramGateway
from typer.testing import CliRunner

from punt_vox.cli.io import OutputFlags
from punt_vox.cli.music import ProgramCli
from punt_vox.cli.output_command import OutputCommand
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
    StartRequest,
)
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying


def _cli(gateway: FakeProgramGateway) -> tuple[ProgramCli, MagicMock]:
    formatter = MagicMock(spec=OutputFormatter)
    return ProgramCli(formatter, lambda: gateway), formatter


def _summary(album_id: str, style: str, vibe: str, ready: int) -> ProgramSummary:
    return ProgramSummary(
        id=album_id, style=style, vibe=vibe, format="music", ready=ready, total=ready
    )


def _emitted(formatter: MagicMock) -> tuple[object, str]:
    payload, text = formatter.emit.call_args.args
    return payload, text


def _build_music_app() -> typer.Typer:
    """Build the music Typer group with a formatter and its OutputFlags."""
    fmt = OutputFormatter()
    return ProgramCli.build_app(fmt, OutputFlags(fmt))


def test_music_group_exposes_the_unified_verb_set() -> None:
    app = _build_music_app()
    names = {c.name for c in app.registered_commands if c.name is not None}
    assert names == {
        "create",
        "list",
        "show",
        "play",
        "stop",
        "get",
        "remove",
        "next",
        "prev",
        "back",
        "forward",
        "shuffle",
        "repeat",
        "speed",
        "pause",
        "resume",
        "status",
    }


# A design-decision label (D-1..D-9, DES-0xx) or the stale "consume-only" claim
# in user-facing help is a defect: help is the manual, so it must read plainly.
_INTERNAL_LABEL = re.compile(r"\bD-[0-9]\b|\bDES-|consume-only")


def test_music_help_carries_no_internal_labels() -> None:
    """No group/verb/option help leaks a design label or stale phrasing."""
    for text in app_help_texts(_build_music_app()):
        assert not _INTERNAL_LABEL.search(text), text


# ---------------------------------------------------------------------------
# list -- albums via the gateway catalog (no client-side store, R2)
# ---------------------------------------------------------------------------


def test_list_renders_albums_from_the_gateway() -> None:
    catalog = (
        _summary("a3f1c9", "trance", "calm", 5),
        _summary("7b2e04", "lofi", "focus", 1),
    )
    cli, formatter = _cli(FakeProgramGateway(catalog=catalog))

    cli.list_programs()

    payload, text = _emitted(formatter)
    ids = [p["id"] for p in payload["programs"]]  # type: ignore[index]
    assert ids == ["a3f1c9", "7b2e04"]
    assert "a3f1c9" in text


def test_list_empty() -> None:
    cli, formatter = _cli(FakeProgramGateway())

    cli.list_programs()

    payload, text = _emitted(formatter)
    assert payload == {"message": "No saved albums.", "programs": []}
    assert "No saved albums" in text


# ---------------------------------------------------------------------------
# play -- a Selection resolved by tags or id, and the F7 result
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("program", ["a3f1c9", "night-drive", "trance"])
def test_play_sends_the_program_as_typed(program: str) -> None:
    """voxd decides whether it is an id, a name, a style or a mood."""
    fake = FakeProgramGateway()
    cli, _ = _cli(fake)

    cli.play(program)

    assert fake.calls[0].selection == SelectionRequest(program)


def test_play_help_says_what_the_program_may_be() -> None:
    result = CliRunner().invoke(_build_music_app(), ["play", "--help"])
    assert "id, name, style or mood" in " ".join(plain(result.output).split())


@pytest.mark.parametrize(
    "verb",
    ["create", "play", "next", "prev", "back", "forward", "pause", "resume"],
)
def test_the_help_says_how_a_script_sees_a_refusal(verb: str) -> None:
    """The exit code of a refusal is 0, so the field is the only sign of it."""
    result = CliRunner().invoke(_build_music_app(), [verb, "--help"])
    assert 'with --json "applied" is false' in " ".join(plain(result.output).split())


def test_create_help_says_how_to_get_another_take() -> None:
    result = CliRunner().invoke(_build_music_app(), ["create", "--help"])
    text = " ".join(plain(result.output).split())
    assert "The same script makes nothing the second time" in text
    assert "give a new --title" in text


def test_create_help_says_a_retry_names_the_source_and_its_track() -> None:
    """A track records only its own call, so a retry must repeat both options."""
    result = CliRunner().invoke(_build_music_app(), ["create", "--help"])
    text = " ".join(plain(result.output).split())
    assert "Give the same --based-on and --based-on-track for those" in text


@pytest.mark.parametrize("option", ["--style", "--vibe", "--name"])
def test_play_has_no_tag_options(option: str) -> None:
    result = CliRunner().invoke(_build_music_app(), ["play", option, "x"])
    assert result.exit_code == 2


def test_play_reports_rejected() -> None:
    fake = FakeProgramGateway(applied=False)
    cli, formatter = _cli(fake)

    cli.play("trance")

    payload, _ = _emitted(formatter)
    assert payload["applied"] is False  # type: ignore[index]


def test_play_connection_error_is_clean_error() -> None:
    """A connection lost mid-request on play is a clean CLI error, not raw."""
    gateway = MagicMock()
    gateway.select.side_effect = VoxdConnectionError("connection closed")
    cli = ProgramCli(MagicMock(spec=OutputFormatter), lambda: gateway)

    with pytest.raises(typer.Exit):
        cli.play("a3f1c9")


def test_play_no_argument_replays_the_last_played() -> None:
    """A bare `vox music play` sends the empty request the daemon replays."""
    fake = FakeProgramGateway()
    cli, formatter = _cli(fake)

    cli.play()

    assert fake.calls[0].verb == "select"
    assert fake.calls[0].selection is not None
    assert fake.calls[0].selection.is_empty
    payload, _ = _emitted(formatter)
    assert payload == {
        "music": "play",
        "applied": True,
        "message": "Playing selection.",
    }


def test_play_no_argument_without_history_errors_and_lists(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare play with no history fails with the message AND the album list."""
    fake = FakeProgramGateway(
        catalog=(_summary("a3f1c9", "trance", "calm", 3),),
        select_error="no album played yet; specify an album by id, name, or style/vibe",
    )
    cli = ProgramCli(OutputFormatter(), lambda: fake)

    with pytest.raises(typer.Exit):
        cli.play()

    text = capsys.readouterr().err
    assert "no album played yet" in text
    assert "a3f1c9" in text  # the saved-album list is printed
    assert fake.verbs() == ["select", "catalog"]  # never a play of album #1


def test_status_handshake_error_is_clean_error() -> None:
    """A stale-token handshake failure on status surfaces cleanly, not raw."""
    gateway = MagicMock()
    gateway.status.side_effect = VoxdConnectionError("invalid status 401")
    cli = ProgramCli(MagicMock(spec=OutputFormatter), lambda: gateway)

    with pytest.raises(typer.Exit):
        cli.status()


# ---------------------------------------------------------------------------
# stop -- the one CLI halt verb, routed to the daemon program-stop op
# ---------------------------------------------------------------------------


def test_stop_invokes_the_program_stop_op() -> None:
    """`vox music stop` issues the gateway stop() -- the daemon program-stop path."""
    fake = FakeProgramGateway()
    cli, formatter = _cli(fake)

    cli.stop()

    assert fake.verbs() == ["stop"]
    payload, text = _emitted(formatter)
    assert payload == {"music": "stop", "applied": True, "message": "Music stopped."}
    assert text == "Music stopped."


def test_stop_is_idempotent_when_already_stopped() -> None:
    """Stopping an already-idle Program is a clean no-op, not an error."""
    fake = FakeProgramGateway(status=ProgramStatus.idle())
    cli, formatter = _cli(fake)

    cli.stop()
    cli.stop()

    assert fake.verbs() == ["stop", "stop"]
    _, text = _emitted(formatter)
    assert text == "Music stopped."


def test_stop_connection_error_is_clean_error() -> None:
    """A connection lost mid-request on stop is a clean CLI error, not raw."""
    gateway = MagicMock()
    gateway.stop.side_effect = VoxdConnectionError("connection closed")
    cli = ProgramCli(MagicMock(spec=OutputFormatter), lambda: gateway)

    with pytest.raises(typer.Exit):
        cli.stop()


# ---------------------------------------------------------------------------
# next / status
# ---------------------------------------------------------------------------


def test_next_advances() -> None:
    fake = FakeProgramGateway()
    cli, _ = _cli(fake)

    cli.advance()

    assert fake.verbs() == ["advance"]


def test_next_rejected_surfaces_reason() -> None:
    """A rejected advance shows the daemon's reason, not a canned line (F4/F7)."""
    fake = FakeProgramGateway(applied=False, reason="nothing is playing")
    cli, formatter = _cli(fake)

    cli.advance()

    payload, text = _emitted(formatter)
    assert payload["applied"] is False  # type: ignore[index]
    assert text == "nothing is playing"


def test_status_renders_now_playing() -> None:
    status = ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(1, 1))
    cli, formatter = _cli(FakeProgramGateway(status=status))

    cli.status()

    _, text = _emitted(formatter)
    assert "ambient_techno" in text
    assert "playing 1 of 1" in text


def test_status_renders_paused_when_the_source_is_suspended() -> None:
    playing = ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(1, 1))
    status = replace(playing, paused=True)
    cli, formatter = _cli(FakeProgramGateway(status=status))

    cli.status()

    _, text = _emitted(formatter)
    assert "paused 1 of 1" in text  # not the misleading "playing" for a held source
    assert "playing 1 of 1" not in text


def test_status_idle() -> None:
    cli, formatter = _cli(FakeProgramGateway(status=ProgramStatus.idle()))

    cli.status()

    _, text = _emitted(formatter)
    assert text.splitlines()[0] == "Nothing playing."


# ---------------------------------------------------------------------------
# ProgramCli.build_app wiring (CliRunner smoke)
# ---------------------------------------------------------------------------


def test_app_no_subcommand_shows_help() -> None:
    app = _build_music_app()

    result = CliRunner().invoke(app, [])

    assert result.exit_code != 0 or "Usage" in result.output


def test_list_accepts_json_flag_after_the_subcommand() -> None:
    """: --json parses AFTER the subcommand, not only before it."""
    fmt = OutputFormatter()
    flags = OutputFlags(fmt)
    cli = ProgramCli(fmt, lambda: FakeProgramGateway())
    settings = OutputCommand.context(flags)
    # A second command makes this a multi-command group (as `vox music` is), so
    # the runner treats "list" as the subcommand -- where --json failed.
    app = typer.Typer()
    app.command("list", cls=OutputCommand, context_settings=settings)(cli.list_programs)
    app.command("stop", cls=OutputCommand, context_settings=settings)(cli.stop)

    result = CliRunner().invoke(app, ["list", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"message": "No saved albums.", "programs": []}


# ---------------------------------------------------------------------------
# create -- start making a program from the script piped on stdin
# ---------------------------------------------------------------------------

_VARIATIONS = tuple(f"v{i}" for i in range(12))
_MAKING = "Making tracks; `vox music show <program>` lists the finished ones."
_NO_VIBE_NOTE = StartRequest.NO_VIBE_NOTE
_TITLED_NO_VIBE_NOTE = StartRequest.NO_VIBE_TITLED_NOTE


def _pipe(monkeypatch: pytest.MonkeyPatch, **script: object) -> None:
    """Pipe a one-track script on stdin, with *script*'s keys on top."""
    text = json.dumps({"base_prompt": "deep techno", **script})
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def _created(
    monkeypatch: pytest.MonkeyPatch,
    script: dict[str, object],
    *,
    program: str | None = None,
    title: str | None = None,
) -> StartRequest:
    """Return the request ``create`` sends for *script*."""
    _pipe(monkeypatch, **script)
    fake = FakeProgramGateway()
    _cli(fake)[0].create(program=program, title=title)
    request = fake.calls[0].request
    assert request is not None
    return request


def test_create_sends_every_variation_of_the_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _created(monkeypatch, {"variations": list(_VARIATIONS)})
    assert request.prompts == PromptSet("deep techno", _VARIATIONS)


def test_create_sends_a_script_of_one_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    request = _created(monkeypatch, {})
    assert request.prompts == PromptSet("deep techno", ())


def test_create_takes_the_style_and_the_mood_from_the_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _created(monkeypatch, {"style": "trance", "vibe": "wintery"})
    assert (request.style, request.vibe) == ("trance", "wintery")


def test_create_without_a_mood_never_reads_the_session_vibe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _created(monkeypatch, {}).vibe is None


def test_create_title_names_the_new_program(monkeypatch: pytest.MonkeyPatch) -> None:
    request = _created(monkeypatch, {}, title="  Midnight Drive  ")
    assert request.name == "Midnight Drive"


def test_create_program_names_the_one_to_add_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _created(monkeypatch, {}, program=" a3f1c9 ")
    assert (request.program, request.name) == ("a3f1c9", None)


def test_create_treats_a_blank_style_as_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _created(monkeypatch, {"style": "   "}).style is None


@pytest.mark.parametrize("blank", ["", "  "])
@pytest.mark.parametrize(
    "args",
    [
        ("create", "--program"),
        ("create", "--title"),
        ("create", "--based-on"),
        ("play",),
        ("show",),
        ("remove",),
        ("get", "--", "/out"),
    ],
)
def test_a_blank_program_or_title_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...], blank: str
) -> None:
    """A script whose variable is empty must not buy or play something else."""
    fake = FakeProgramGateway()
    monkeypatch.setattr(ProgramCli, "_default_gateway", staticmethod(lambda: fake))
    line = [args[0], blank, args[2]] if args[0] == "get" else [*args, blank]
    result = CliRunner().invoke(_build_music_app(), line, input='{"base_prompt": "x"}')
    assert result.exit_code == 2, result.output
    assert "is blank" in result.output
    assert fake.calls == []


def test_create_reports_the_started_tracks_in_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _pipe(monkeypatch)
    cli, formatter = _cli(FakeProgramGateway(started=(1, 2, 3)))

    cli.create()

    payload, _ = _emitted(formatter)
    assert payload == {
        "music": "create",
        "applied": True,
        "message": _MAKING,
        "started": [1, 2, 3],
        "note": _NO_VIBE_NOTE,
    }


def test_create_prints_the_id_that_show_and_play_take(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _pipe(monkeypatch, vibe="calm")
    gateway = MagicMock()
    gateway.start.return_value = CommandOutcome(
        applied=True, message="", started=(1,), album="calm-mix", album_id="a3f1c9"
    )
    formatter = MagicMock(spec=OutputFormatter)

    ProgramCli(formatter, lambda: gateway).create()

    _, text = _emitted(formatter)
    assert text == f"{_MAKING}\nprogram: calm-mix [a3f1c9]"


@pytest.mark.parametrize("script", [{}, {"vibe": "!!! ... ???"}])
def test_create_without_a_usable_mood_prints_the_note(
    monkeypatch: pytest.MonkeyPatch, script: dict[str, object]
) -> None:
    """A mood-less album is not silent: the human line says how it is tagged."""
    _pipe(monkeypatch, style="trance", **script)
    cli, formatter = _cli(FakeProgramGateway())

    cli.create()

    payload, text = _emitted(formatter)
    assert isinstance(payload, dict)
    assert payload["note"] == _NO_VIBE_NOTE
    assert text == f"{_MAKING}\nnote: {_NO_VIBE_NOTE}"


def test_create_with_a_title_and_no_mood_says_the_title_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A title names the album, so the note must not claim the style does."""
    _pipe(monkeypatch, style="trance")
    cli, formatter = _cli(FakeProgramGateway())

    cli.create(title="Midnight Drive")

    _, text = _emitted(formatter)
    assert text == f"{_MAKING}\nnote: {_TITLED_NO_VIBE_NOTE}"


@pytest.mark.parametrize(
    ("script", "program"), [({"vibe": "wintery"}, None), ({}, "a3f1c9")]
)
def test_create_prints_no_note_when_the_tags_are_settled(
    monkeypatch: pytest.MonkeyPatch, script: dict[str, object], program: str | None
) -> None:
    """A mood was given, or the program already has its tags."""
    _pipe(monkeypatch, **script)
    cli, formatter = _cli(FakeProgramGateway())

    cli.create(program=program)

    payload, text = _emitted(formatter)
    assert isinstance(payload, dict)
    assert "note" not in payload
    assert text == _MAKING


def test_create_says_no_tracks_to_make_with_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _pipe(monkeypatch, vibe="calm")
    reason = "no tracks to make: mix has 10 finished and 2 failed tracks"
    cli, formatter = _cli(FakeProgramGateway(applied=False, reason=reason, started=()))

    cli.create()

    _, text = _emitted(formatter)
    assert text == reason


def _create_line(
    monkeypatch: pytest.MonkeyPatch, fake: FakeProgramGateway, *args: str
) -> str:
    """Run ``create`` with a user request in the script; return what it prints."""
    monkeypatch.setattr(ProgramCli, "_default_gateway", staticmethod(lambda: fake))
    script = json.dumps(
        {"base_prompt": "x", "vibe": "calm", "user_request": "like that, but slower"}
    )
    result = CliRunner().invoke(_build_music_app(), ["create", *args], input=script)
    assert result.exit_code == 0, result.output
    return result.stdout


def test_create_sends_the_request_and_the_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeProgramGateway(started=(1,))
    args = ("--based-on", " a3f1c9 ", "--based-on-track", "3")
    reply = json.loads(_create_line(monkeypatch, fake, *args, "--json"))
    request = fake.calls[0].request
    assert request is not None
    assert request.user_request == "like that, but slower"
    assert (request.based_on, request.based_on_track) == ("a3f1c9", 3)
    assert reply["user_request"] == "like that, but slower"
    assert reply["based_on"] == {"id": "a3f1c9", "album": "Night Drive", "track": 3}
    assert "warning" not in reply


def test_create_prints_what_the_program_is_based_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeProgramGateway(started=(1,))
    text = _create_line(monkeypatch, fake, "--based-on", "a3f1c9")
    assert "based on: Night Drive (a3f1c9)" in text


def test_create_warns_when_an_older_voxd_drops_the_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeProgramGateway(started=(1,), records=False)
    text = _create_line(monkeypatch, fake, "--based-on", "a3f1c9")
    assert f"warning: {StartRequest.NOT_RECORDED}" in " ".join(text.split())


def test_create_refuses_a_source_track_without_its_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = _refused(monkeypatch, '{"base_prompt": "x"}', ("--based-on-track", "3"))
    assert "based_on_track needs based_on" in output


def _refused(
    monkeypatch: pytest.MonkeyPatch, stdin: str, args: tuple[str, ...] = ()
) -> str:
    """Run ``create`` on *stdin*; return the error, which no request came before."""
    fake = FakeProgramGateway()
    monkeypatch.setattr(ProgramCli, "_default_gateway", staticmethod(lambda: fake))
    result = CliRunner().invoke(_build_music_app(), ["create", *args], input=stdin)
    assert result.exit_code == 1, result.output
    assert fake.calls == []
    return result.output


@pytest.mark.parametrize(
    ("stdin", "reason"),
    [
        ("", "base_prompt"),
        ("{not json", "the script on stdin is not valid JSON: Expecting property"),
        ("{not json", "line 1 column 2"),
        ('{"base_prompt": "x", "variation": ["a"]}', "no key 'variation'"),
        ('{"base_prompt": "x", "title": "Mix"}', "use the option --title"),
        ('{"base_prompt": "x", "program": "a3f1c9"}', "use the option --program"),
        ('{"base_prompt": "x", "name": "Mix"}', "no key 'name'"),
        ("[1, 2]", "must be a JSON object"),
        ('"a bare string"', "must be a JSON object"),
        ("42", "must be a JSON object"),
        ("{}", "base_prompt"),
        ('{"style": "trance"}', "base_prompt"),
        ('{"variations": ["a", "b"]}', "base_prompt"),
        ('{"base_prompt": "x", "variations": ["one"]}', "exactly 12 entries, got 1"),
        ('{"base_prompt": "x", "style": 4}', "'style' must be a string"),
        ('{"base_prompt": "x", "style": "!!!"}', "style '!!!' has no usable text"),
        (
            '{"base_prompt": "x", "vibe": "<the new mood in one or two words>"}',
            "placeholder",
        ),
    ],
)
def test_create_refuses_a_bad_script_before_any_request(
    monkeypatch: pytest.MonkeyPatch, stdin: str, reason: str
) -> None:
    assert reason in " ".join(_refused(monkeypatch, stdin).split())


def test_create_refuses_a_program_and_a_title_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = ("--program", "a3f1c9", "--title", "New")
    output = _refused(monkeypatch, '{"base_prompt": "x"}', args)
    assert "a program or a title, not both" in output


# ---------------------------------------------------------------------------
# show -- the parts of one program, and what went wrong with the others
# ---------------------------------------------------------------------------


def test_show_lists_the_parts_and_the_faults() -> None:
    cli, formatter = _cli(FakeProgramGateway(view=PROGRAM_VIEW))

    cli.show("a3f1c9")

    payload, text = _emitted(formatter)
    assert payload == {"message": text, **PROGRAM_VIEW.to_wire()}
    assert text == PROGRAM_VIEW.display()


def test_show_warns_when_voxd_is_too_old_to_send_the_records() -> None:
    view = replace(PROGRAM_VIEW, has_records=False)
    cli, formatter = _cli(FakeProgramGateway(view=view))

    cli.show("a3f1c9")

    payload, _ = _emitted(formatter)
    assert isinstance(payload, dict)
    assert payload["warning"] == view.warning
    assert formatter.emit.call_args.kwargs == {"warning": view.warning}


def test_show_an_unknown_program_is_a_clean_error() -> None:
    cli, _ = _cli(FakeProgramGateway())

    with pytest.raises(typer.Exit):
        cli.show("nothing")
