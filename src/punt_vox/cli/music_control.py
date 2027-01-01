"""``ProgramControl`` -- how a ``vox music`` verb reaches the daemon and reports.

Every playback verb does the same three things: open a gateway, run one call
under the :class:`~punt_vox.cli.guard.CliGuard` fault policy, and emit what came
back. Holding those on one object keeps each verb to the call it makes, and keeps
the gateway, the guard and the formatter together where they are used.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn, Self, final

from punt_vox.cli.guard import GATEWAY_ERRORS, CliGuard
from punt_vox.core.music_catalog_view import SavedAlbums

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from punt_vox.cli.music_control_verb import ControlVerb
    from punt_vox.cli.output_formatter import OutputFormatter
    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.types.programs import Format, SettingChange
    from punt_vox.core.types.programs.control import CommandOutcome, SelectionRequest

__all__ = ["ProgramControl"]


def _no_notes(_outcome: CommandOutcome) -> Mapping[str, str]:
    """Return no advisories: most verbs have nothing to add to the outcome."""
    return {}


@final
class ProgramControl:
    """Run one daemon call per verb, under the CLI fault policy, and report it.

    The gateway arrives as a factory called per call, so a caller that re-points
    the daemon connection between verbs is honoured on the next one.
    """

    __slots__ = ("_formatter", "_gateway_factory", "_guard", "_kind")
    _formatter: OutputFormatter
    _gateway_factory: Callable[[], ProgramGateway]
    _guard: CliGuard
    _kind: Format

    def __new__(
        cls,
        formatter: OutputFormatter,
        gateway_factory: Callable[[], ProgramGateway],
        kind: Format,
    ) -> Self:
        """Bind the formatter, the gateway, and the *kind* the verbs are for."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._gateway_factory = gateway_factory
        self._guard = CliGuard(formatter)
        self._kind = kind
        return self

    def guarded[T](self, op: Callable[[], T]) -> T:
        """Return *op*'s result, or exit cleanly on a fault it raises."""
        return self._guard.run(op)

    def read[T](self, op: Callable[[ProgramGateway], T]) -> T:
        """Return the result of daemon call *op* on a fresh gateway."""
        return self._guard.run(lambda: op(self._gateway_factory()))

    def command(
        self,
        verb: ControlVerb,
        op: Callable[[ProgramGateway], CommandOutcome],
        notes: Callable[[CommandOutcome], Mapping[str, str]] = _no_notes,
    ) -> None:
        """Run control verb *op* against the daemon and report its outcome.

        The one body every control verb shares -- create, stop, play, and the
        transport steps -- so a new verb is a two-line method rather than another
        copy of the guard-and-render shape. *notes* gives the request's advisories
        on the outcome, reported beside it.
        """
        outcome = self.read(op)
        self._formatter.emit(*verb.payload(self._kind, outcome, notes(outcome)))

    def setting(
        self,
        name: str,
        # None when the user gave no value and only asks what the setting is.
        change: Callable[[ProgramGateway], SettingChange] | None,
    ) -> None:
        """Make a *change* to how the kind plays, or report the setting *name*.

        Settings that are not saved, or not read yet, carry a warning, which goes
        to stderr beside the text and into the JSON record.
        """
        done = self.read(change or (lambda g: g.playback_settings(self._kind)))
        line = done.settings.labels[name]
        record = {self._kind.label: name, "message": line, **done.to_dict()}
        self._formatter.emit(record, line, warning=done.warning)

    def replay_last(self, verb: ControlVerb, request: SelectionRequest) -> None:
        """Replay the last-played album; with no history, list the catalog and fail.

        A bare ``play`` repeats the daemon's last-played album. When none has
        played yet the daemon rejects the empty request, and this prints that
        message beside the saved-album list rather than starting an arbitrary
        album, so the caller can pick one.
        """
        gateway = self._gateway_factory()
        try:
            outcome = gateway.select(request)
        except GATEWAY_ERRORS as exc:
            ProgramControl._fail_with_catalog(self._guard, str(exc), gateway)
        self._formatter.emit(*verb.payload(self._kind, outcome))

    @staticmethod
    def _fail_with_catalog(
        guard: CliGuard, message: str, gateway: ProgramGateway
    ) -> NoReturn:
        """Fail with *message* and the saved-album list, when the daemon is reachable.

        The album list is best-effort: a second daemon fault (an unreachable
        daemon, not a missing history) drops it, so the caller still sees the
        original error rather than a masking one.
        """
        try:
            albums = gateway.catalog()
        except GATEWAY_ERRORS:
            guard.fail(message)
        guard.fail(SavedAlbums(albums).appended_to(message))
