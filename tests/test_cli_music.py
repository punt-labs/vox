"""Tests for the ``vox music`` CLI (cli_music.MusicCli).

MusicCli is a humble object: each playback verb is driven directly with an
in-memory FakeProgramGateway and a mock formatter -- no daemon, no store -- so
the surface behaviour (album list via the gateway, tag/id replay, next/status,
and the F7 applied/rejected result) is asserted without a wire. A couple of
CliRunner smoke tests confirm MusicCli.build_app wires the Typer group.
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
from _program_fakes import FakeProgramGateway
from typer.testing import CliRunner
from websockets.exceptions import WebSocketException

from punt_vox.cli.io import OutputFlags
from punt_vox.cli.music import MusicCli
from punt_vox.cli.music_control_verb import ON
from punt_vox.cli.output_command import OutputCommand
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.core.types.programs.control import ProgramSummary, StartRequest
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying


def _cli(gateway: FakeProgramGateway) -> tuple[MusicCli, MagicMock]:
    formatter = MagicMock(spec=OutputFormatter)
    return MusicCli(formatter, lambda: gateway), formatter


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
    return MusicCli.build_app(fmt, OutputFlags(fmt))


def test_music_group_exposes_the_unified_verb_set() -> None:
    app = _build_music_app()
    names = {c.name for c in app.registered_commands if c.name is not None}
    assert names == {
        "on",
        "new",
        "list",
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


def test_play_by_tags_forwards_the_query() -> None:
    """The --style/--vibe tag radio still resolves a union Selection (D-3)."""
    fake = FakeProgramGateway()
    cli, _ = _cli(fake)

    cli.play(style="trance", vibe="calm")

    assert fake.calls[0].verb == "select"
    assert fake.calls[0].selection is not None
    assert fake.calls[0].selection.style == "trance"
    assert fake.calls[0].selection.vibe == "calm"


def test_play_by_bare_id_positional_forwards_the_album_id() -> None:
    """The bare <id> positional is the unified-verb primary form (D-3)."""
    fake = FakeProgramGateway()
    cli, _ = _cli(fake)

    cli.play("a3f1c9")

    assert fake.calls[0].selection is not None
    assert fake.calls[0].selection.id == "a3f1c9"
    assert fake.calls[0].selection.style is None


def test_play_reports_rejected() -> None:
    fake = FakeProgramGateway(applied=False)
    cli, formatter = _cli(fake)

    cli.play(style="trance")

    payload, _ = _emitted(formatter)
    assert payload["applied"] is False  # type: ignore[index]


def test_play_websocket_error_is_clean_error() -> None:
    """A mid-request WebSocket close on play is a clean CLI error, not raw."""
    gateway = MagicMock()
    gateway.select.side_effect = WebSocketException("connection closed")
    cli = MusicCli(MagicMock(spec=OutputFormatter), lambda: gateway)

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
    cli = MusicCli(OutputFormatter(), lambda: fake)

    with pytest.raises(typer.Exit):
        cli.play()

    text = capsys.readouterr().err
    assert "no album played yet" in text
    assert "a3f1c9" in text  # the saved-album list is printed
    assert fake.verbs() == ["select", "catalog"]  # never a play of album #1


def test_status_websocket_handshake_error_is_clean_error() -> None:
    """A stale-token handshake failure on status surfaces cleanly, not raw."""
    gateway = MagicMock()
    gateway.status.side_effect = WebSocketException("invalid status 401")
    cli = MusicCli(MagicMock(spec=OutputFormatter), lambda: gateway)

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


def test_stop_websocket_error_is_clean_error() -> None:
    """A mid-request WebSocket close on stop is a clean CLI error, not raw."""
    gateway = MagicMock()
    gateway.stop.side_effect = WebSocketException("connection closed")
    cli = MusicCli(MagicMock(spec=OutputFormatter), lambda: gateway)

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
# MusicCli.build_app wiring (CliRunner smoke)
# ---------------------------------------------------------------------------


def test_app_no_subcommand_shows_help() -> None:
    app = _build_music_app()

    result = CliRunner().invoke(app, [])

    assert result.exit_code != 0 or "Usage" in result.output


def test_list_accepts_json_flag_after_the_subcommand() -> None:
    """: --json parses AFTER the subcommand, not only before it."""
    fmt = OutputFormatter()
    flags = OutputFlags(fmt)
    cli = MusicCli(fmt, lambda: FakeProgramGateway())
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
# on -- start music from an authored pool piped on stdin
# ---------------------------------------------------------------------------


def _on_cli(gateway: FakeProgramGateway) -> MusicCli:
    """Build a MusicCli over *gateway* with a silent formatter."""
    return MusicCli(MagicMock(spec=OutputFormatter), lambda: gateway)


def test_on_pipes_the_authored_pool_into_the_start_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = {"base_prompt": "deep techno", "variations": [f"v{i}" for i in range(12)]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pool)))
    fake = FakeProgramGateway()

    _on_cli(fake).on(style="trance")

    request = fake.calls[0].request
    assert request is not None and request.prompts is not None
    assert request.prompts.base == "deep techno"
    assert request.prompts.variations == tuple(f"v{i}" for i in range(12))
    assert request.style == "trance"


def test_on_reports_the_started_tracks_in_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    cli, formatter = _cli(FakeProgramGateway(started=(1, 2, 3)))

    cli.on()

    payload, _ = _emitted(formatter)
    assert payload == {
        "music": "on",
        "applied": True,
        "message": ON.phrase,
        "started": [1, 2, 3],
        "note": _NO_VIBE_NOTE,
    }


_NO_VIBE_NOTE = StartRequest.NO_VIBE_NOTE


def test_on_without_a_vibe_prints_the_note(monkeypatch: pytest.MonkeyPatch) -> None:
    """A mood-less album is not silent: the human line says how it is tagged."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    cli, formatter = _cli(FakeProgramGateway())

    cli.on(style="trance")

    payload, text = _emitted(formatter)
    assert isinstance(payload, dict)
    assert payload["note"] == _NO_VIBE_NOTE
    assert text == f"{ON.phrase}\nnote: {_NO_VIBE_NOTE}"


_TITLED_NO_VIBE_NOTE = StartRequest.NO_VIBE_TITLED_NOTE


def test_on_with_a_title_and_no_vibe_says_the_title_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A title names the album, so the note must not claim the style does."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    cli, formatter = _cli(FakeProgramGateway())

    cli.on(style="trance", title="Midnight Drive")

    payload, text = _emitted(formatter)
    assert isinstance(payload, dict)
    assert payload["note"] == _TITLED_NO_VIBE_NOTE
    assert text == f"{ON.phrase}\nnote: {_TITLED_NO_VIBE_NOTE}"


def test_on_refuses_the_hint_placeholder_as_a_vibe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A placeholder copied literally from the hint is a clean CLI error."""
    fake = FakeProgramGateway()
    monkeypatch.setattr(MusicCli, "_default_gateway", staticmethod(lambda: fake))

    result = CliRunner().invoke(
        _build_music_app(),
        ["on", "--style", "trance", "--vibe", "<the new mood in one or two words>"],
    )

    assert result.exit_code == 1, result.output
    assert "placeholder" in result.output
    assert fake.calls == []


@pytest.mark.parametrize("vibe_args", [[], ["--vibe", "wintery"]])
def test_on_refuses_a_style_with_no_usable_text(
    monkeypatch: pytest.MonkeyPatch, vibe_args: list[str]
) -> None:
    """A punctuation-only style cannot tag or name an album: a clean CLI error."""
    fake = FakeProgramGateway()
    monkeypatch.setattr(MusicCli, "_default_gateway", staticmethod(lambda: fake))

    result = CliRunner().invoke(
        _build_music_app(), ["on", "--style", "!!!", *vibe_args]
    )

    assert result.exit_code == 1, result.output
    assert "style '!!!' has no usable text" in result.output
    assert fake.calls == []


def test_on_with_a_vibe_voxd_reduces_to_nothing_prints_the_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A punctuation-only vibe has no usable text, so it is no vibe at all."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    cli, formatter = _cli(FakeProgramGateway())

    cli.on(style="trance", vibe="!!! ... ???")

    payload, text = _emitted(formatter)
    assert isinstance(payload, dict)
    assert payload["note"] == _NO_VIBE_NOTE
    assert text == f"{ON.phrase}\nnote: {_NO_VIBE_NOTE}"


def test_on_with_a_vibe_prints_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    cli, formatter = _cli(FakeProgramGateway())

    cli.on(style="trance", vibe="wintery")

    payload, text = _emitted(formatter)
    assert isinstance(payload, dict)
    assert "note" not in payload
    assert text == ON.phrase


def test_on_without_a_vibe_prints_the_note_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the Typer app and the real formatter, the note reaches stdout."""
    fake = FakeProgramGateway()
    monkeypatch.setattr(MusicCli, "_default_gateway", staticmethod(lambda: fake))

    result = CliRunner().invoke(_build_music_app(), ["on", "--style", "trance"])

    assert result.exit_code == 0, result.output
    assert f"note: {_NO_VIBE_NOTE}" in result.output


def test_on_says_no_tracks_to_make_with_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    reason = "no tracks to make: mix has 10 finished and 2 failed tracks"
    cli, formatter = _cli(FakeProgramGateway(applied=False, reason=reason, started=()))

    cli.on(vibe="calm")

    _, text = _emitted(formatter)
    assert text == reason


def test_on_success_line_says_nothing_plays_yet() -> None:
    assert "list" in ON.phrase


def test_on_with_empty_stdin_sends_no_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No pipe (empty stdin) sends prompts=None; the daemon refuses it."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fake = FakeProgramGateway()

    _on_cli(fake).on()

    request = fake.calls[0].request
    assert request is not None and request.prompts is None


def test_on_carries_the_vibe_option(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fake = FakeProgramGateway()

    _on_cli(fake).on(vibe="focused")

    request = fake.calls[0].request
    assert request is not None and request.vibe == "focused"


def test_on_without_a_vibe_option_sends_no_vibe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The album's mood is never filled in from the session vibe in config."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fake = FakeProgramGateway()

    _on_cli(fake).on()

    request = fake.calls[0].request
    assert request is not None and request.vibe is None


def test_on_malformed_pool_is_a_clean_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("{not json"))
    fake = FakeProgramGateway()

    with pytest.raises(typer.Exit):
        _on_cli(fake).on()
    assert fake.calls == []  # rejected before the gateway start


def test_on_wrong_variation_count_is_a_clean_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = {"base_prompt": "x", "variations": ["only one"]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pool)))
    fake = FakeProgramGateway()

    with pytest.raises(typer.Exit):
        _on_cli(fake).on()
    assert fake.calls == []


@pytest.mark.parametrize("payload", ["[1, 2]", '"a bare string"', "42"])
def test_on_non_object_pool_is_a_clean_error(
    monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    """Valid JSON that is not an object is a clean CLI error, not a traceback."""
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    fake = FakeProgramGateway()

    with pytest.raises(typer.Exit):
        _on_cli(fake).on()
    assert fake.calls == []  # rejected before the gateway start


@pytest.mark.parametrize(
    "payload",
    ["{}", '{"style": "trance"}', '{"variations": ["a", "b"]}'],
)
def test_on_incomplete_object_pool_is_a_clean_error(
    monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    """A piped object lacking a non-empty base_prompt is a malformed pool.

    Nothing piped sends no prompts (None), which the daemon refuses; but a
    piped object -- empty, or with variations and no base_prompt -- clearly
    supplied a payload, so the CLI rejects it before any request is sent.
    """
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    fake = FakeProgramGateway()

    with pytest.raises(typer.Exit):
        _on_cli(fake).on()
    assert fake.calls == []  # rejected before the gateway start


def test_on_blank_style_and_title_reach_the_daemon_as_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A blank/whitespace style or title is canonicalised to None in the request,
    matching the MCP tool so the two surfaces build one StartRequest."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fake = FakeProgramGateway()

    _on_cli(fake).on(style="   ", title="  ")

    request = fake.calls[0].request
    assert request is not None
    assert request.style is None
    assert request.name is None


def test_on_title_becomes_the_request_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The authored ``--title`` becomes the album ``name`` on the StartRequest."""
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fake = FakeProgramGateway()

    _on_cli(fake).on(title="  Midnight Drive  ")

    request = fake.calls[0].request
    assert request is not None
    assert request.name == "Midnight Drive"
