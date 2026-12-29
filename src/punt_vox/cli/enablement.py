"""The ``vox enable`` / ``disable`` / ``notify`` / ``speak`` CLI verbs.

``enable`` / ``disable`` turn vox on and off in the repo the CLI runs from --
pure file operations over :class:`~punt_vox.setup.enablement.RepoEnablement`, never a
daemon round-trip. Both default to ``--scope local`` (personal, gitignored);
``--scope project`` writes the shared committed marker, guide, import, and
grants. ``notify`` sets the personal notification level (``off``, ``on`` or
``continuous``) and ``speak`` the spoken-or-chime toggle, in gitignored
``vox.local.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, ClassVar, Self, cast, final

import typer

from punt_vox.cli.output_command import OutputCommand
from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.enablement_status import EffectiveEnablement, EnablementScope
from punt_vox.core.seed_notices import collected_notices
from punt_vox.core.types.session_settings import (
    NotifyLevel,
    SettingsReply,
    SpeakMode,
)
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.installer_registry import InstallerMissingError, InstallerRegistry

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.cli.io import OutputFlags
    from punt_vox.cli.output_formatter import OutputFormatter

__all__ = ["EnablementCli", "build_enablement_commands"]

_ScopeOption = Annotated[
    str,
    typer.Option(
        "--scope",
        help=(
            "Target scope: 'local' (personal, gitignored; default) "
            "or 'project' (shared, committed)."
        ),
    ),
]
_RefreshFlag = Annotated[
    bool,
    typer.Option(
        "--refresh",
        help="Rewrite the deposited guide from the installed package.",
    ),
]
_ClearOptOutFlag = Annotated[
    bool,
    typer.Option(
        "--clear-opt-out",
        help="Remove .punt-labs/vox/opt-out and enable (requires --scope project).",
    ),
]
_OptOutFlag = Annotated[
    bool,
    typer.Option(
        "--opt-out",
        help=(
            "Write committed .punt-labs/vox/opt-out to refuse enablement "
            "(requires --scope project)."
        ),
    ),
]
_PurgeFlag = Annotated[
    bool,
    typer.Option("--purge", help="Also remove the scope's vox subtree."),
]
_NotifyMode = Annotated[
    str,
    typer.Argument(
        help=(
            "'off' silences notifications; 'on' covers task completion and "
            "permission prompts; 'continuous' also announces real-time signals."
        ),
    ),
]


@final
class EnablementCli:
    """The enable/disable/notify verbs, bound onto the top-level ``vox`` app."""

    __slots__ = ("_formatter", "_installers")

    _formatter: OutputFormatter
    _installers: InstallerRegistry

    _VALID_SCOPES: ClassVar[frozenset[str]] = frozenset({"local", "project"})

    def __new__(cls, formatter: OutputFormatter, installers: InstallerRegistry) -> Self:
        """Create an enablement cli; the output flags arrive via OutputCommand.

        *installers* holds the AI tool installer each transition looks up.
        """
        self = super().__new__(cls)
        self._formatter = formatter
        self._installers = installers
        return self

    @classmethod
    def _parse_scope(cls, scope: str) -> EnablementScope:
        """Validate *scope* and narrow it to :data:`EnablementScope`."""
        if scope not in cls._VALID_SCOPES:
            raise typer.BadParameter("scope must be 'local' or 'project'")
        return cast("EnablementScope", scope)

    def enable(
        self,
        *,
        scope: _ScopeOption = "local",
        refresh: _RefreshFlag = False,
        clear_opt_out: _ClearOptOutFlag = False,
    ) -> None:
        """Turn vox on in this repo for the chosen scope (default: local).

        Plain ``enable`` deposits the guide only when absent; pass ``--refresh``
        to update an existing deposited guide. Writes no personal preferences to
        tracked ``vox.md``. Never runs git.
        """
        parsed_scope = self._parse_scope(scope)
        with collected_notices() as notices:
            enablement, state = self._transition(
                self._installers,
                parsed_scope,
                lambda e: e.enable(refresh=refresh, clear_opt_out=clear_opt_out),
            )
        rules = enablement.permission_rules
        settings_rel = enablement.settings_path.relative_to(enablement.root)
        payload: dict[str, object] = {
            "enabled": state.on,
            "status": state.status,
            "scope": parsed_scope,
            "repo": str(enablement.root),
            "marker": str(enablement.marker_path),
            "deciding_file": EnablementCli._deciding_file(state),
            "allowed": list(rules.get("allow", ())),
            "ask": list(rules.get("ask", ())),
        }
        if notices:
            # The text form already carries each notice on stderr through the
            # log handler; the JSON form needs it in the payload, as MCP has.
            payload["warning"] = "; ".join(notices)
        text = (
            f"vox enabled ({parsed_scope}) in {enablement.root}\n"
            f"allowed in {settings_rel}: {', '.join(rules.get('allow', ()))}\n"
            f"still prompts: {', '.join(rules.get('ask', ()))}"
        )
        self._formatter.emit(payload, text)

    def disable(
        self,
        *,
        scope: _ScopeOption = "local",
        purge: _PurgeFlag = False,
        opt_out: _OptOutFlag = False,
    ) -> None:
        """Turn vox off in this repo for the chosen scope (default: local).

        In ``--scope local`` when the repo is project-enabled, writes
        ``.punt-labs/local/vox/disabled`` so vox is off for this checkout while
        leaving tracked files untouched. Pass ``--scope project --opt-out`` to
        commit ``.punt-labs/vox/opt-out``.
        """
        parsed_scope = self._parse_scope(scope)
        verb, action = EnablementCli._disable_action(purge=purge, opt_out=opt_out)
        enablement, state = self._transition(self._installers, parsed_scope, action)
        removed = EnablementCli._removed_rules(enablement)
        settings_rel = enablement.settings_path.relative_to(enablement.root)
        lines = [
            f"vox {verb} ({parsed_scope}) in {enablement.root}",
            f"removed from {settings_rel}: {', '.join(removed)}",
        ]
        if state.shared_guide_loads:
            lines.append(
                "note: shared .punt-labs/vox/CLAUDE.md still loads in Claude Code"
            )
        self._formatter.emit(
            {
                "enabled": state.on,
                "status": state.status,
                "scope": parsed_scope,
                "purged": purge,
                "opt_out": opt_out,
                "repo": str(enablement.root),
                "deciding_file": EnablementCli._deciding_file(state),
                "shared_guide_loads": state.shared_guide_loads,
                "removed": removed,
            },
            "\n".join(lines),
        )

    @staticmethod
    def _disable_action(
        *, purge: bool, opt_out: bool
    ) -> tuple[str, Callable[[RepoEnablement], EffectiveEnablement]]:
        """Return the past-tense verb and the transition a disable runs."""
        verb = "purged" if purge else ("opted out" if opt_out else "disabled")
        if purge:
            return verb, lambda e: e.purge()
        return verb, lambda e: e.disable(opt_out=opt_out)

    @staticmethod
    def _removed_rules(enablement: RepoEnablement) -> list[str]:
        """Return every permission rule a disable takes out of the settings file."""
        return [r for tier in enablement.permission_rules.values() for r in tier]

    @staticmethod
    def _deciding_file(state: EffectiveEnablement) -> str | None:
        """Return the file that decided the state; ``None`` when no file did."""
        return str(state.deciding_file) if state.deciding_file is not None else None

    def notify(self, mode: _NotifyMode) -> None:
        """Set when Vox notifies you: off, on or continuous.

        'off' silences notifications and leaves Vox enabled, so 'vox say' and
        the slash commands still work. 'vox disable' turns all of Vox off.
        The choice is personal: it is saved in gitignored vox.local.md.

        Example: vox notify on
        Example: vox notify off

        See also: vox speak (whether notifications are spoken).
        """
        try:
            level = NotifyLevel.from_word(mode)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc

        reply = self._apply("notify", level.value)
        self._formatter.emit(reply.written(), f"{level.reply}.", warning=reply.warning)

    def _apply(self, setting: str, value: str) -> SettingsReply:
        """Ask voxd to write *value* as *setting*; a refusal or no daemon exits 1."""
        reply = SettingsExchange.local().send(setting, value)
        if reply.error is not None:
            self._formatter.error(reply.error, f"Error: {reply.error}")
            raise typer.Exit(code=1)
        return reply

    def speak(
        self,
        mode: Annotated[
            str,
            typer.Argument(
                help=(
                    "'y' turns Voice on: notifications are spoken; "
                    "'n' turns it off: chimes still play."
                )
            ),
        ],
    ) -> None:
        """Turn Voice on or off: whether notifications are spoken.

        When off, Vox still plays a chime for each notification but does not
        synthesize speech -- useful when the room is shared or the speech
        budget is tight.

        Example: vox speak y
        Example: vox speak n

        See also: vox notify (when notifications happen), vox voice (who speaks).

        Raises:
            typer.Exit: If mode is not y or n.
        """
        if not SpeakMode.accepts(mode):
            typer.echo("Error: mode must be y or n.", err=True)
            raise typer.Exit(code=1)

        reply = self._apply("speak", mode)
        label = f"{SpeakMode(mode).reply}."
        self._formatter.emit(reply.written(), label, warning=reply.warning)

    @staticmethod
    def _transition(
        installers: InstallerRegistry,
        scope: EnablementScope,
        action: Callable[[RepoEnablement], EffectiveEnablement],
    ) -> tuple[RepoEnablement, EffectiveEnablement]:
        """Wire *scope*, run *action*, and map boundary faults to exit 1."""
        try:
            enablement = RepoEnablements.for_cwd(installers, scope)
            state = action(enablement)
        except (InstallerMissingError, OSError, ValueError) as exc:
            typer.echo(f"vox: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        return enablement, state


def build_enablement_commands(
    app: typer.Typer,
    formatter: OutputFormatter,
    flags: OutputFlags,
    installers: InstallerRegistry,
) -> None:
    """Register ``enable``, ``disable``, ``notify``, ``speak`` as ``vox`` commands."""
    cli = EnablementCli(formatter, installers)
    settings = OutputCommand.context(flags)
    for name, verb in (
        ("enable", cli.enable),
        ("disable", cli.disable),
        ("notify", cli.notify),
    ):
        app.command(name, cls=OutputCommand, context_settings=settings)(verb)
    app.command("speak")(cli.speak)
