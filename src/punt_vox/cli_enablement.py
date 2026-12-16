"""The ``vox enable`` / ``disable`` / ``notify`` / ``speak`` CLI verbs.

``enable`` / ``disable`` turn vox on and off in the repo the CLI runs from --
pure file operations over :class:`~punt_vox.enablement.RepoEnablement`, never a
daemon round-trip. Both default to ``--scope local`` (personal, gitignored);
``--scope project`` writes the shared committed marker, guide, import, and
grants. ``notify`` sets the personal notification level (``normal`` or
``continuous``) and ``speak`` the spoken-or-chime toggle, in gitignored
``vox.local.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, ClassVar, Self, cast, final

import typer

from punt_vox.config import ConfigStore, SpeakMode
from punt_vox.dirs import writable_config_dir
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_status import EffectiveEnablement, EnablementScope
from punt_vox.enablement_wiring import RepoEnablements
from punt_vox.repo_config import RepoConfig
from punt_vox.seed_notices import SeedNotices

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.cli_io import OutputFlags
    from punt_vox.output_formatter import OutputFormatter

__all__ = ["EnablementCli", "build_enablement_commands"]

_JsonOutput = Annotated[bool, typer.Option("--json", help="Output JSON.")]
_Verbose = Annotated[
    bool, typer.Option("--verbose", "-v", help="Enable debug logging.")
]
_Quiet = Annotated[
    bool, typer.Option("--quiet", "-q", help="Suppress non-JSON output.")
]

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
            "'normal' fires on task completion + permission prompts; "
            "'continuous' also announces real-time signals."
        ),
    ),
]


@final
class EnablementCli:
    """The enable/disable/notify verbs, bound onto the top-level ``vox`` app."""

    __slots__ = ("_flags", "_formatter")

    _formatter: OutputFormatter
    _flags: OutputFlags

    _NOTIFY_VALUES: ClassVar[dict[str, str]] = {"normal": "y", "continuous": "c"}
    _VALID_SCOPES: ClassVar[frozenset[str]] = frozenset({"local", "project"})

    def __new__(cls, formatter: OutputFormatter, flags: OutputFlags) -> Self:
        """Create an enablement cli."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._flags = flags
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
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Turn vox on in this repo for the chosen scope (default: local).

        Plain ``enable`` deposits the guide only when absent; pass ``--refresh``
        to update an existing deposited guide. Writes no personal preferences to
        tracked ``vox.md``. Never runs git.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        parsed_scope = self._parse_scope(scope)
        with SeedNotices.collected() as notices:
            enablement, state = self._transition(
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
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Turn vox off in this repo for the chosen scope (default: local).

        In ``--scope local`` when the repo is project-enabled, writes
        ``.punt-labs/local/vox/disabled`` so vox is off for this checkout while
        leaving tracked files untouched. Pass ``--scope project --opt-out`` to
        commit ``.punt-labs/vox/opt-out``.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        parsed_scope = self._parse_scope(scope)
        verb, action = EnablementCli._disable_action(purge=purge, opt_out=opt_out)
        enablement, state = self._transition(parsed_scope, action)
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

    def notify(
        self,
        mode: _NotifyMode,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Set the personal notification level within "on" (normal or continuous).

        Writes to gitignored ``vox.local.md``. Distinct from the enablement
        marker: ``off`` is not a level; use ``vox disable`` to turn vox off.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        if mode not in self._NOTIFY_VALUES:
            raise typer.BadParameter("mode must be normal or continuous")
        value = self._NOTIFY_VALUES[mode]

        # Read first: a refused change must not seed the nested repo's config.
        RepoConfig().read_what_a_write_starts_from()
        store = ConfigStore(writable_config_dir())
        updates: dict[str, str] = {"notify": value}
        if self._speech_follows(store, value):
            updates["speak"] = "y"
        store.write_fields(updates)
        self._formatter.emit(updates, f"Notify: {mode}.")

    @staticmethod
    def _speech_follows(store: ConfigStore, value: str) -> bool:
        """Return whether this notify change also turns spoken notifications on.

        Continuous always does.  A first "normal" does only when no layer sets
        speak, so an inherited or tracked speak "n" is never overridden; only
        that case reads the settings, and it reads them strictly.
        """
        if value == "c":
            return True
        return (
            value == "y"
            and store.read_field("notify", strict=True) is None
            and store.read_field("speak", strict=True) is None
        )

    def speak(
        self,
        mode: Annotated[
            str,
            typer.Argument(
                help=(
                    "'y' plays notifications as spoken voice; "
                    "'n' plays them as chimes only (muted voice)."
                )
            ),
        ],
    ) -> None:
        """Toggle whether notifications are spoken or chimed.

        Sets the per-repo ``speak`` field. When 'n', the daemon still plays a
        chime for each notification event but does not synthesize speech --
        useful when the room is shared or the mic budget is tight.

        Example: vox speak y
        Example: vox speak n

        See also: vox notify (level within 'on'), mic:speak (MCP peer).

        Raises:
            typer.Exit: If mode is not y or n.
        """
        if not SpeakMode.accepts(mode):
            typer.echo("Error: mode must be y or n.", err=True)
            raise typer.Exit(code=1)

        RepoConfig(strict=True).write_field("speak", mode)
        label = "Voice on." if mode == "y" else "Muted — chimes only."
        self._formatter.emit({"speak": mode}, label)

    @staticmethod
    def _transition(
        scope: EnablementScope,
        action: Callable[[RepoEnablement], EffectiveEnablement],
    ) -> tuple[RepoEnablement, EffectiveEnablement]:
        """Wire *scope*, run *action*, and map boundary faults to exit 1."""
        try:
            enablement = RepoEnablements.for_cwd(scope)
            state = action(enablement)
        except (OSError, ValueError) as exc:
            typer.echo(f"vox: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        return enablement, state


def build_enablement_commands(
    app: typer.Typer, formatter: OutputFormatter, flags: OutputFlags
) -> None:
    """Register ``enable``, ``disable``, ``notify``, ``speak`` as ``vox`` commands."""
    cli = EnablementCli(formatter, flags)
    app.command("enable")(cli.enable)
    app.command("disable")(cli.disable)
    app.command("notify")(cli.notify)
    app.command("speak")(cli.speak)
