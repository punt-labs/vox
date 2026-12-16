"""The ``vox music`` CLI -- make albums, play them, and author the catalog.

``on`` starts a creation and plays nothing; the playback verbs (play, stop,
next, prev, pause, resume, status) drive what plays; the catalog verbs (list,
new, get, remove) read and mutate the saved albums.
:class:`MusicCli` is a humble object -- every read and command crosses to
``voxd`` via a gateway; the daemon owns the catalog, the CLI never touches it.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Annotated, Final, Self, cast, final

import typer

from punt_vox import music_control_verb as control
from punt_vox.cli_music_catalog import CatalogCli
from punt_vox.cli_music_control import ProgramControl
from punt_vox.cli_output_command import OutputCommand
from punt_vox.client_gateway import ClientProgramGateway
from punt_vox.config import ConfigStore
from punt_vox.dirs import resolve_config_dir
from punt_vox.music_catalog_view import SavedAlbums
from punt_vox.music_state_view import MusicStateView
from punt_vox.output_formatter import OutputFormatter
from punt_vox.program_gateway import ProgramGateway
from punt_vox.types_programs.control import (
    SelectionRequest,
    StartRequest,
)
from punt_vox.types_programs.prompts import PromptSet

if TYPE_CHECKING:
    from punt_vox.cli_io import OutputFlags

__all__ = ["MusicCli"]


@final
class MusicCli:
    """The playback verbs of ``vox music``: on, stop, play, transport, and status.

    The catalog-authoring verbs live in :class:`CatalogCli`; :meth:`build_app`
    registers both into one Typer group. The split follows the seam the MCP
    surface already draws between ``MusicTool`` and ``CatalogVerbs``.
    """

    __slots__ = ("_control", "_formatter", "_vibe_source")
    _INCOMPLETE_POOL: Final = "pool must have a non-empty base_prompt and 12 variations"
    _formatter: OutputFormatter
    _control: ProgramControl
    _vibe_source: Callable[[], str | None]

    def __new__(
        cls,
        formatter: OutputFormatter,
        gateway_factory: Callable[[], ProgramGateway] | None = None,
        vibe_source: Callable[[], str | None] | None = None,
    ) -> Self:
        """Create a music cli; the output flags arrive via OutputCommand."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._control = ProgramControl(
            formatter, gateway_factory or cls._default_gateway
        )
        self._vibe_source = vibe_source or cls._default_vibe
        return self

    @staticmethod
    def _default_gateway() -> ProgramGateway:
        """Build the production gateway -- a fresh WebSocket client per command."""
        return ClientProgramGateway.to_daemon()

    @staticmethod
    def _default_vibe() -> str | None:
        """Return the session mood from config, so ``on`` sends the same vibe.

        Reads the same ``vibe`` field the MCP tool sends from the session, so the
        CLI ``on`` and the ``music`` tool file an album under one mood contract.
        """
        return ConfigStore(resolve_config_dir()).read().vibe

    @staticmethod
    def build_app(formatter: OutputFormatter, flags: OutputFlags) -> typer.Typer:
        """Return the ``vox music`` Typer group with bound methods (no wrappers).

        The playback verbs come from :class:`MusicCli` and the authoring verbs
        from :class:`CatalogCli`; the caller sees one group either way. The verb
        set must match the MCP tool's subcommands exactly -- asserted in the
        parity tests.
        """
        cli = MusicCli(formatter)
        catalog = CatalogCli(formatter)
        app = typer.Typer(
            help="Make albums of background music, and play them.",
            no_args_is_help=True,
        )
        settings = OutputCommand.context(flags)
        for name, verb in (
            ("on", cli.on),
            ("new", catalog.new),
            ("list", cli.list_programs),
            ("play", cli.play),
            ("stop", cli.stop),
            ("get", catalog.get),
            ("remove", catalog.remove),
            ("next", cli.advance),
            ("prev", cli.prev),
            ("pause", cli.pause),
            ("resume", cli.resume),
            ("status", cli.status),
        ):
            app.command(name, cls=OutputCommand, context_settings=settings)(verb)
        return app

    def on(
        self,
        style: Annotated[
            str | None, typer.Option("--style", help="Style tag, e.g. 'trance'.")
        ] = None,
        title: Annotated[
            str | None, typer.Option("--title", help="Human album title.")
        ] = None,
    ) -> None:
        """Make an album from authored prompts piped in on stdin; play nothing.

        Pipe the wire-form prompts JSON (``{"base_prompt": ..., "variations":
        [...]}``, 12 variations) on stdin: ``cat pool.json | vox music on --style
        trance``. The command starts making the album's tracks and returns at
        once; once ``vox music list`` shows a finished track, play it with
        ``vox music play <album_id>``. With nothing piped the daemon refuses:
        vox writes no music prompt. A malformed pool is a clean CLI error. The
        vibe comes from config, so the CLI and the ``music`` tool file the album
        under the same mood.
        """
        prompts = self._control.guarded(MusicCli._read_pool)
        request = StartRequest(
            style=style, vibe=self._vibe_source(), name=title, prompts=prompts
        )
        self._control.command(control.ON, lambda g: g.start(request))

    @staticmethod
    def _read_pool() -> PromptSet | None:
        """Return the stdin pool as a PromptSet, or None when nothing is piped.

        The ``isatty`` gate is the Unix pipeline convention: a pipe supplies the
        pool; an interactive ``vox music on`` with no pipe, or empty stdin, sends
        ``None``, which the daemon refuses with "music needs prompts". A piped
        payload is parsed and validated by :meth:`_pool_from_wire`.
        """
        if sys.stdin.isatty():
            return None
        raw = sys.stdin.read().strip()
        if not raw:
            return None
        return MusicCli._pool_from_wire(json.loads(raw))

    @staticmethod
    def _pool_from_wire(payload: object) -> PromptSet:
        """Return the piped *payload* as a PromptSet, or raise on a malformed pool.

        A piped payload must be a *complete* pool. ``from_wire`` maps an absent
        ``base_prompt`` to ``None`` -- "no prompts", which the daemon refuses --
        but here stdin clearly supplied a payload, so a Mapping lacking a
        non-empty ``base_prompt`` is a malformed pool: raise ``ValueError`` (as
        ``json.loads`` and ``from_wire`` also do) so the caller's guard
        renders a clean CLI error before any request is sent. A non-object
        payload (list/string/number) is rejected by ``from_wire`` itself.
        """
        MusicCli._require_base(payload)
        pool = PromptSet.from_wire(payload)
        # A piped payload always carries prompts: from_wire only returns None for
        # an absent base, which _require_base already rejected.
        if pool is None:
            raise ValueError(MusicCli._INCOMPLETE_POOL)
        return pool

    @staticmethod
    def _require_base(payload: object) -> None:
        """Raise when a piped object has no non-empty ``base_prompt``.

        A non-object payload is left to ``from_wire``, which rejects it.
        """
        if not isinstance(payload, Mapping):
            return
        base = cast("Mapping[str, object]", payload).get("base_prompt")
        if not (isinstance(base, str) and base.strip()):
            raise ValueError(MusicCli._INCOMPLETE_POOL)

    def list_programs(
        self,
    ) -> None:
        """List catalog albums via the daemon, with their ready/total counts.

        The records go out through the one :class:`SavedAlbums` projection the
        ``music`` MCP tool reports, so neither surface can describe an album with
        a field the other omits.
        """
        albums = SavedAlbums(self._control.read(lambda g: g.catalog()))
        summary = albums.announced()
        payload = {"message": summary, "programs": albums.to_wire()}
        self._formatter.emit(payload, summary)

    def play(
        self,
        album_id: Annotated[
            str | None, typer.Argument(help="Album id or saved name to replay.")
        ] = None,
        *,
        style: Annotated[
            str | None, typer.Option("--style", help="Style tag radio, e.g. 'trance'.")
        ] = None,
        vibe: Annotated[
            str | None, typer.Option("--vibe", help="Vibe tag radio, e.g. 'calm'.")
        ] = None,
        name: Annotated[
            str | None, typer.Option("--name", help="Curated album name to replay.")
        ] = None,
    ) -> None:
        """Replay an album by its bare id or name, or a tag radio by style/vibe.

        The bare positional is *id-or-name* (a saved id, else the saved-name
        radio); the ``--style``/``--vibe``/``--name`` selectors keep the shipped
        per-vibe, cross-genre union radio -- both resolve. With no argument at all
        it repeats the last-played album (:meth:`ProgramControl.replay_last`).
        """
        request = SelectionRequest(style=style, vibe=vibe, name=name, id=album_id)
        if request.is_empty:
            self._control.replay_last(control.PLAY, request)
            return
        self._control.command(control.PLAY, lambda g: g.select(request))

    def stop(self) -> None:
        """Stop the music program (halt playback); a no-op when already stopped.

        The one CLI halt verb, matching ``mic:music stop``: both route the same
        daemon program-stop op. A stop against an already-idle Program is
        idempotent -- the daemon acks and the CLI prints a clean confirmation.
        """
        self._control.command(control.STOP, lambda g: g.stop())

    def advance(
        self,
    ) -> None:
        """Step the active source forward one part (transport next)."""
        self._control.command(control.STEP, lambda g: g.advance())

    def prev(
        self,
    ) -> None:
        """Step the active source back one part (transport prev)."""
        self._control.command(control.PREV, lambda g: g.prev())

    def pause(
        self,
    ) -> None:
        """Suspend the active source in place (transport pause)."""
        self._control.command(control.PAUSE, lambda g: g.pause())

    def resume(
        self,
    ) -> None:
        """Continue a suspended source (transport resume)."""
        self._control.command(control.RESUME, lambda g: g.resume())

    def status(
        self,
    ) -> None:
        """Show the active source's authoritative status.

        Reports the same ``message``/``program``/``music_mode`` fields
        ``mic:music status`` returns, through the one :class:`MusicStateView`
        projection, so no surface can tell a caller a different music state.
        """
        report = self._control.read(lambda g: g.status())
        summary = report.summary()
        state = MusicStateView.of(report).to_dict()
        self._formatter.emit({"message": summary, **state}, summary)
