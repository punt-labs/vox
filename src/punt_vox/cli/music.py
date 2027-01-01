"""The ``vox music`` CLI -- make programs, play them, and manage the saved ones.

``create`` starts making a program and plays nothing; the playback verbs (play,
stop, next, prev, back, forward, pause, resume, status) drive what plays;
shuffle, repeat and speed choose how it plays; list, show, get and remove read
and change the saved programs.
:class:`ProgramCli` is a humble object -- every read and command crosses to
``voxd`` via a gateway; the daemon owns the catalog, the CLI never touches it.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Annotated, Literal, Self, final

import typer

from punt_vox.cli.music_catalog import CatalogCli, SavedProgram, given
from punt_vox.cli.music_control import ProgramControl
from punt_vox.cli.music_control_verb import (
    BACK,
    CREATE,
    FORWARD,
    PAUSE,
    PLAY,
    PREV,
    RESUME,
    STEP,
    STOP,
)
from punt_vox.cli.output_command import OutputCommand
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.core.music_catalog_view import SavedAlbums
from punt_vox.core.music_state_view import MusicStateView
from punt_vox.core.program_gateway import ProgramGateway
from punt_vox.core.types.programs import (
    Format,
    PlaybackSettings,
    SelectionRequest,
    StartRequest,
)

if TYPE_CHECKING:
    from punt_vox.cli.io import OutputFlags

__all__ = ["ProgramCli"]


def _playable_speed(speed: float | None) -> float | None:
    """Return *speed* (None: the user gave none), or refuse it as a usage error."""
    if speed is None:
        return None
    try:
        return PlaybackSettings(speed=speed).speed
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


# None: the user gave no value and asks what the setting is.
_Switch = Annotated[
    Literal["on", "off"] | None,
    typer.Argument(help="'on' or 'off'; leave it out to see the setting."),
]
_Speed = Annotated[
    float | None,
    typer.Argument(
        help="1.0 to 1.5 in steps of 0.05; leave it out to see the speed.",
        callback=_playable_speed,
    ),
]


def _piped_script() -> StartRequest:
    """Return the script on stdin.

    Raises:
        ValueError: If nothing is piped in, or it is not a usable script.
    """
    raw = "" if sys.stdin.isatty() else sys.stdin.read().strip()
    try:
        return StartRequest.from_script(json.loads(raw or "{}"))
    except json.JSONDecodeError as exc:
        msg = f"the script on stdin is not valid JSON: {exc}"
        raise ValueError(msg) from exc


@final
class ProgramCli:
    """The verbs of one kind of program: ``vox music`` for the music kind.

    The verbs that copy and delete saved programs live in :class:`CatalogCli`;
    :meth:`build_app` registers both into one Typer group.
    """

    __slots__ = ("_control", "_formatter", "_kind")
    _formatter: OutputFormatter
    _control: ProgramControl
    _kind: Format

    def __new__(
        cls,
        formatter: OutputFormatter,
        gateway_factory: Callable[[], ProgramGateway] | None = None,
        kind: Format = Format.PLAYLIST,
    ) -> Self:
        """Create the verbs of *kind*; the output flags arrive via OutputCommand."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._kind = kind
        self._control = ProgramControl(
            formatter, gateway_factory or cls._default_gateway, kind
        )
        return self

    @staticmethod
    def _default_gateway() -> ProgramGateway:
        """Build the production gateway -- a fresh WebSocket client per command."""
        return ClientProgramGateway.to_daemon()

    @staticmethod
    def build_app(
        formatter: OutputFormatter,
        flags: OutputFlags,
        gateway_factory: Callable[[], ProgramGateway] | None = None,
    ) -> typer.Typer:
        """Return the ``vox music`` Typer group with bound methods (no wrappers).

        The verb set must match the MCP tools exactly, which the parity tests
        assert.
        """
        cli = ProgramCli(formatter, gateway_factory)
        catalog = CatalogCli(formatter)
        app = typer.Typer(
            help="Make programs of background music, and play them.",
            no_args_is_help=True,
        )
        settings = OutputCommand.context(flags)
        for name, verb in (
            ("create", cli.create),
            ("play", cli.play),
            ("pause", cli.pause),
            ("resume", cli.resume),
            ("stop", cli.stop),
            ("next", cli.advance),
            ("prev", cli.prev),
            ("back", cli.back),
            ("forward", cli.forward),
            ("shuffle", cli.shuffle),
            ("repeat", cli.repeat),
            ("speed", cli.speed),
            ("status", cli.status),
            ("list", cli.list_programs),
            ("show", cli.show),
            ("get", catalog.get),
            ("remove", catalog.remove),
        ):
            app.command(name, cls=OutputCommand, context_settings=settings)(verb)
        return app

    def create(
        self,
        program: Annotated[
            str | None,
            typer.Option(
                "--program", help="Id or name of a program to add to.", callback=given
            ),
        ] = None,
        title: Annotated[
            str | None,
            typer.Option("--title", help="Title of a new program.", callback=given),
        ] = None,
        *,
        based_on: Annotated[
            str | None,
            typer.Option(
                "--based-on",
                help="Id or name of a program that this music starts from.",
                callback=given,
            ),
        ] = None,
        based_on_track: Annotated[
            int | None,
            typer.Option(
                "--based-on-track",
                help="One track of it, by the track number that 'show' gives.",
            ),
        ] = None,
    ) -> None:
        """Make a program from the script on stdin; play nothing.

        The script is a JSON object. "base_prompt" describes the music, and
        alone it makes one track. "variations", a list of 12, makes 12 tracks.
        "style" and "vibe" are the program's genre and mood. "user_request" is
        what you asked for, in your own words.

        Each track's file keeps a record of how it was made: the script, what it
        was based on, the model and the date. Anyone given a copy can read it,
        and 'vox music show' prints it.

        The tracks are made in the background: see them with
        'vox music show <program>'. With --program, each prompt that no track of
        the program was made from makes a new track. Its number comes after those
        of the program's own script. The tracks and files that are there stay as
        they are.

        The same script makes nothing the second time, except tracks that an
        outage left unmade. Give the same --based-on and --based-on-track for
        those, as a track records only what its own call was given. For another
        take, give a new --title.

        Exit code 0: voxd read the script. The tracks may still fail. "No tracks
        to make" means that nothing was started, and with --json "applied" is
        false.

        Example: vox music create --title "Night Drive" < script.json
        """
        request = self._control.guarded(
            lambda: replace(
                _piped_script(),
                program=program,
                name=title,
                based_on=based_on,
                based_on_track=based_on_track,
            )
        )
        self._control.command(CREATE, lambda g: g.start(request), request.notes)

    def list_programs(self) -> None:
        """List the saved programs, with their finished, failed and unmade tracks.

        Exit code 0: the list was read; it may be empty.
        """
        albums = SavedAlbums(self._control.read(lambda g: g.catalog()))
        summary = albums.announced()
        payload = {"message": summary, "programs": albums.to_wire()}
        self._formatter.emit(payload, summary)

    def show(self, program: SavedProgram) -> None:
        """Show one program: its parts, how each was made, and which tracks failed.

        A part's number is the one that 'play --part' takes. Where its track
        number differs, that is shown too: 'create --based-on-track' takes it.

        Exit code 0: the program exists.
        """
        view = self._control.read(lambda g: g.show(program))
        text = view.display()
        told = {} if view.warning is None else {"warning": view.warning}
        self._formatter.emit(
            {"message": text, **told, **view.to_wire()}, text, warning=view.warning
        )

    def play(
        self,
        program: Annotated[
            str | None,
            typer.Argument(
                help="What to play: an id, name, style or mood, tried in that order.",
                callback=given,
            ),
        ] = None,
        *,
        part: Annotated[
            int | None,
            typer.Option("--part", help="Number of the finished track to start at."),
        ] = None,
    ) -> None:
        """Play a saved program, or the last one again.

        PROGRAM is an id, name, style or mood. The first of these that matches
        decides; a style or mood plays every program that has it.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.

        Example: vox music play "Night Drive" --part 3
        """
        request = SelectionRequest(program, part)
        if request.is_empty:
            self._control.replay_last(PLAY, request)
            return
        self._control.command(PLAY, lambda g: g.select(request))

    def stop(self) -> None:
        """Stop what plays. A program that is being made carries on.

        Exit code 0: nothing plays any more, or nothing did.
        """
        self._control.command(STOP, lambda g: g.stop())

    def advance(self) -> None:
        """Go to the next track; refused after the last one unless repeat is on.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.
        """
        self._control.command(STEP, lambda g: g.advance())

    def prev(self) -> None:
        """Go to the previous track, or start this one again if there is none.

        With shuffle on, the previous track is the one heard before.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.
        """
        self._control.command(PREV, lambda g: g.prev())

    def back(self) -> None:
        """Go back 10 seconds in the track, at most to its start.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.
        """
        self._control.command(BACK, lambda g: g.skip_back())

    def forward(self) -> None:
        """Go forward 10 seconds in the track, at most to its end.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.
        """
        self._control.command(FORWARD, lambda g: g.skip_forward())

    def pause(self) -> None:
        """Pause what plays, and keep its place.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.
        """
        self._control.command(PAUSE, lambda g: g.pause())

    def resume(self) -> None:
        """Go on from where 'pause' stopped.

        Exit code 0: voxd answered. If it refused, the reply says why, and with
        --json "applied" is false.
        """
        self._control.command(RESUME, lambda g: g.resume())

    def shuffle(self, state: _Switch = None) -> None:
        """Play tracks in random order, or in the program's order.

        The choice is saved and never interrupts what plays. With repeat off,
        each track plays once and then the music stops.

        Exit code 0: the setting was read or changed; a warning says if the
        change was not saved.

        Example: vox music shuffle on
        """
        self._control.setting(
            "shuffle",
            None
            if state is None
            else lambda g: g.set_shuffle(self._kind, on=state == "on"),
        )

    def repeat(self, state: _Switch = None) -> None:
        """Start the program again after its last track, or stop there.

        The choice is saved and never interrupts what plays.

        Exit code 0: the setting was read or changed; a warning says if the
        change was not saved.

        Example: vox music repeat on
        """
        self._control.setting(
            "repeat",
            None
            if state is None
            else lambda g: g.set_repeat(self._kind, on=state == "on"),
        )

    def speed(self, speed: _Speed = None) -> None:
        """Play faster at the same pitch, 1.0 to 1.5 in steps of 0.05.

        The choice is saved and never interrupts what plays.

        Exit code 0: the setting was read or changed; a warning says if the
        change was not saved.

        Example: vox music speed 1.25
        """
        self._control.setting(
            "speed",
            None if speed is None else lambda g: g.set_speed(self._kind, speed),
        )

    def status(self) -> None:
        """Show what plays, the settings, and what is being made or went wrong.

        Exit code 0: voxd answered; it may be playing nothing.
        """
        report = self._control.read(lambda g: g.status())
        summary = report.summary()
        state = MusicStateView.of(report).to_dict()
        self._formatter.emit({"message": summary, **state}, summary)
