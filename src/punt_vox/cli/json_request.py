"""Scan a command tree for JSON output intent before callbacks execute."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from typer.core import TyperGroup

from punt_vox.cli.usage_parser import UsageParser

if TYPE_CHECKING:
    from typer._click import Command, Context, Parameter


@final
class JsonRequest:
    """Follow raw parser results without conversions or option callbacks."""

    __slots__ = ("_command",)

    _command: Command

    def __new__(cls, command: Command) -> Self:
        """Bind the root command supplying the global JSON option."""
        self = super().__new__(cls)
        self._command = command
        return self

    def requested(self, ctx: Context, args: list[str]) -> bool:
        """Return whether this invocation requests machine-readable output.

        Each level of the command tree is parsed for the global JSON option;
        the walk descends into the subcommand the remaining arguments name.
        An argument that names no subcommand is parsed once more with options
        allowed after positionals, since it is the last level there is.
        """
        command = self._command
        json_option = next(
            p for p in command.get_params(ctx) if p.name == "json_output"
        )
        while True:
            scan = self._scan(command, ctx, interspersed=False)
            requested, rest = UsageParser(command, scan, json_option).parse(args)
            if requested or not isinstance(command, TyperGroup) or not rest:
                return requested
            child = command.get_command(scan, rest[0])
            if child is None:
                return self._requested_here(command, ctx, json_option, args)
            command, ctx, args = child, scan, rest[1:]

    @classmethod
    def _requested_here(
        cls, command: Command, ctx: Context, json_option: Parameter, args: list[str]
    ) -> bool:
        """Parse the last level, allowing options after positionals."""
        scan = cls._scan(command, ctx, interspersed=True)
        requested, _ = UsageParser(command, scan, json_option).parse(args)
        return requested

    @staticmethod
    def _scan(command: Command, ctx: Context, *, interspersed: bool) -> Context:
        """Return a context that parses without rejecting unknown options."""
        if interspersed:
            return command.context_class(
                command,
                parent=ctx,
                ignore_unknown_options=True,
                allow_interspersed_args=True,
            )
        return command.context_class(command, parent=ctx, ignore_unknown_options=True)
