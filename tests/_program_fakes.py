"""An in-memory ``ProgramGateway`` fake shared by the server and CLI surface tests.

The surfaces are thin adapters over
:class:`~punt_vox.core.program_gateway.ProgramGateway`, so their tests inject
this fake instead of a live daemon: it records every call, returns a
caller-controlled :class:`ProgramStatus`, and lets a test flip the
applied/rejected result or mutate the status between calls (to prove the surface
re-reads authoritatively rather than caching a stale shadow). It is a structural
stand-in (no inheritance), matching the Protocol by shape.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.album_export import AlbumExport
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
    StartRequest,
)
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingChange,
    SettingsRequest,
)
from punt_vox.core.types.programs.program_view import (
    FaultState,
    PartFault,
    PartView,
    ProgramView,
)
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.track_origin import NO_SOURCE, BasedOn
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.music_tool import ProgramTools
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.core.program_gateway import ProgramGateway

PROGRAM_VIEW = ProgramView(
    ProgramSummary(
        id="a3f1c9",
        style="trance",
        vibe="calm",
        format="music",
        ready=2,
        total=3,
        name="Night Drive",
        failed=1,
        last_failure="bad_prompt",
        unmade=1,
    ),
    (PartView(1, 1, "Opening", 192_000), PartView(2, 3, "Track 3", None)),
    (
        PartFault(2, FaultState.FAILED, "bad_prompt"),
        PartFault(4, FaultState.UNMADE, "no connection"),
    ),
)
"""A program with a gap: track 2 failed, so part 2 is track 3."""


@final
@dataclass(slots=True)
class GatewayCall:
    """One recorded call against the fake: the verb and its salient argument."""

    verb: str
    request: StartRequest | None = None
    selection: SelectionRequest | None = None
    settings: SettingsRequest | None = None


@final
class FakeProgramGateway:
    """A stateful, filesystem-free ``ProgramGateway`` for surface tests."""

    __slots__ = (
        "_applied",
        "_catalog",
        "_catalog_error",
        "_reason",
        "_records",
        "_select_error",
        "_select_style",
        "_setting_warning",
        "_settings",
        "_started",
        "_status",
        "_status_error",
        "_view",
        "calls",
    )
    # What :meth:`show` returns; None models a program the daemon does not have.
    _view: ProgramView | None
    _status: ProgramStatus
    # The indices a ``start`` reports; None models a reply without them.
    _started: tuple[int, ...] | None
    _catalog: tuple[ProgramSummary, ...]
    _applied: bool
    _reason: str | None
    # False models an older voxd, which drops the user's request and the source.
    _records: bool
    # When set, :meth:`select` raises this as a daemon reject -- the empty-request
    # "no album played yet" path the bare-``play`` surfaces render with the list.
    _select_error: str | None
    # The style :meth:`select` says plays; None models albums of several styles.
    _select_style: str | None
    # When set, :meth:`status` raises it -- an unreachable daemon, the fault a
    # status surface must report rather than swallow.
    _status_error: str | None
    # When set, :meth:`catalog` raises it -- an unreachable daemon, so a surface
    # can prove a failed lookup is told apart from a genuine answer.
    _catalog_error: str | None
    _settings: dict[Format, PlaybackSettings]
    # What a change and a read both warn of; None models a save that worked.
    _setting_warning: str | None
    calls: list[GatewayCall]

    def __new__(
        cls,
        status: ProgramStatus | None = None,
        catalog: tuple[ProgramSummary, ...] = (),
        *,
        applied: bool = True,
        reason: str | None = None,
        select_error: str | None = None,
        select_style: str | None = None,
        status_error: str | None = None,
        catalog_error: str | None = None,
        started: tuple[int, ...] | None = None,
        setting_warning: str | None = None,
        view: ProgramView | None = None,
        records: bool = True,
    ) -> Self:
        self = super().__new__(cls)
        self._view = view
        self._records = records
        self._started = started
        self._status = status if status is not None else ProgramStatus.idle()
        self._catalog = catalog
        self._applied = applied
        self._reason = reason
        self._select_error = select_error
        self._select_style = select_style
        self._status_error = status_error
        self._catalog_error = catalog_error
        self._settings = dict.fromkeys(Format, PlaybackSettings())
        self._setting_warning = setting_warning
        self.calls = []
        return self

    def set_status(self, status: ProgramStatus) -> None:
        """Replace the status a subsequent :meth:`status` call returns."""
        self._status = status

    def _outcome(self, message: str) -> CommandOutcome:
        """Model the daemon's F7 reply shape.

        An applied command reports no reason of its own -- the surface authors
        the success line (a personalised ``generating`` message, ``Music off.``,
        etc.); a rejected command carries the reason it was refused. Mirroring
        that here keeps the surface tests honest about which line comes from
        where (findings F4/F7). A test may pin the daemon's ``reason`` to assert
        it reaches the caller instead of a canned line.
        """
        if self._applied:
            return CommandOutcome.ok("")
        return CommandOutcome.rejected(self._reason or message)

    def status(self) -> ProgramStatus:
        self.calls.append(GatewayCall("status"))
        if self._status_error is not None:
            raise VoxdProtocolError(self._status_error)
        return self._status

    def start(self, request: StartRequest) -> CommandOutcome:
        self.calls.append(GatewayCall("start", request=request))
        outcome = replace(self._outcome("on"), started=self._started)
        if not (self._started and self._records):
            return outcome
        source = BasedOn(
            request.based_on or "", "Night Drive", request.based_on_track or 0
        )
        return replace(
            outcome,
            user_request=request.user_request or "",
            based_on=source if request.based_on else NO_SOURCE,
        )

    def stop(self) -> CommandOutcome:
        self.calls.append(GatewayCall("stop"))
        return self._outcome("off")

    def advance(self) -> CommandOutcome:
        self.calls.append(GatewayCall("advance"))
        return self._outcome("advanced")

    def prev(self) -> CommandOutcome:
        self.calls.append(GatewayCall("prev"))
        return self._outcome("stepped back")

    def pause(self) -> CommandOutcome:
        self.calls.append(GatewayCall("pause"))
        return self._outcome("paused")

    def resume(self) -> CommandOutcome:
        self.calls.append(GatewayCall("resume"))
        return self._outcome("resumed")

    def skip_back(self) -> CommandOutcome:
        self.calls.append(GatewayCall("skip_back"))
        return self._outcome("skipped back")

    def skip_forward(self) -> CommandOutcome:
        self.calls.append(GatewayCall("skip_forward"))
        return self._outcome("skipped forward")

    def playback_settings(self, kind: Format) -> SettingChange:
        self.calls.append(
            GatewayCall("playback_settings", settings=SettingsRequest(kind))
        )
        return SettingChange(self._settings[kind], self._setting_warning)

    def set_shuffle(self, kind: Format, *, on: bool) -> SettingChange:
        return self._change("set_shuffle", SettingsRequest(kind, shuffle=on))

    def set_repeat(self, kind: Format, *, on: bool) -> SettingChange:
        return self._change("set_repeat", SettingsRequest(kind, repeat=on))

    def set_speed(self, kind: Format, speed: float) -> SettingChange:
        return self._change("set_speed", SettingsRequest(kind, speed=speed))

    def _change(self, verb: str, request: SettingsRequest) -> SettingChange:
        """Make the change as the daemon does, with the warning a test gave."""
        self.calls.append(GatewayCall(verb, settings=request))
        after = request.applied_to(self._settings[request.kind])
        self._settings[request.kind] = after
        return SettingChange(after, self._setting_warning)

    def select(self, request: SelectionRequest) -> CommandOutcome:
        self.calls.append(GatewayCall("select", selection=request))
        if self._select_error is not None:
            raise VoxdProtocolError(self._select_error)
        return replace(self._outcome("playing selection"), style=self._select_style)

    def catalog(self) -> tuple[ProgramSummary, ...]:
        self.calls.append(GatewayCall("catalog"))
        if self._catalog_error is not None:
            raise VoxdProtocolError(self._catalog_error)
        return self._catalog

    def show(self, program: str) -> ProgramView:
        self.calls.append(GatewayCall("show"))
        if self._view is None:
            raise VoxdProtocolError(f"no album named {program!r}")
        return self._view

    def verbs(self) -> list[str]:
        """Return the recorded call verbs in order (a test-readability helper)."""
        return [call.verb for call in self.calls]


@final
class FakeCatalogGateway:
    """A filesystem-free ``CatalogGateway``: records calls, serves albums by id."""

    __slots__ = ("_albums", "_missing", "calls")
    # Each album's id and the name of its directory.
    _albums: dict[str, str]
    _missing: tuple[str, ...]
    calls: list[tuple[str, ...]]

    def __new__(
        cls, albums: dict[str, str] | None = None, missing: tuple[str, ...] = ()
    ) -> Self:
        self = super().__new__(cls)
        self._albums = dict(albums or {})
        self._missing = missing
        self.calls = []
        return self

    def get(self, program: str, directory: str) -> AlbumExport:
        self.calls.append(("get", program, directory))
        album = self._require(program)
        return AlbumExport(program, Path(directory) / album, self._missing)

    def remove(self, program: str) -> None:
        self.calls.append(("remove", program))
        self._require(program)
        del self._albums[program]

    def _require(self, program: str) -> str:
        if program not in self._albums:
            raise ValueError(f"no album named '{program}'")
        return self._albums[program]


def music_tools(
    program: ProgramGateway,
    catalog: CatalogGateway | None = None,
    pref: MusicPreference | None = None,
) -> dict[str, Callable[..., str]]:
    """Return the music tools the server registers, by name, over these fakes."""
    saved = catalog or FakeCatalogGateway()
    style = pref or MusicPreference(VibeTraceLog.default())
    tools = ProgramTools(Format.PLAYLIST, lambda: program, lambda: saved, lambda: style)
    return {tool.value: function for tool, function in tools.registrations()}
