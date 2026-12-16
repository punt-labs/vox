"""A Typer command that carries the shared ``--json``/``--verbose``/``--quiet`` flags.

Every state-emitting verb accepts the three output flags after its name
(``vox enable --json``). Declaring them on each verb's signature repeats the
same three parameters dozens of times and pushes verbs past the parameter cap.
:class:`OutputCommand` adds them to the command instead: it lists them with the
verb's own parameters for parsing and help, then folds the parsed values into
the shared :class:`~punt_vox.cli_io.OutputFlags` before the verb runs, so the
verb's callback never sees them.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Annotated, ClassVar, final, override

import typer
from typer.core import TyperCommand

from punt_vox.cli_io import OutputFlags

if TYPE_CHECKING:
    from typer._click import Context, Parameter

__all__ = ["OutputCommand"]


@final
class OutputCommand(TyperCommand):
    """A verb that takes the output flags and applies them before it runs.

    The :class:`OutputFlags` to apply comes from the command's context object,
    which :meth:`context` sets at registration, so the verb works the same
    under the root ``vox`` app and when a sub-app is invoked on its own.
    """

    __slots__ = ()  # Stores nothing of its own; the flags live in OutputFlags.

    FLAG_NAMES: ClassVar[tuple[str, str, str]] = ("json_output", "verbose", "quiet")

    @staticmethod
    def context(flags: OutputFlags) -> dict[str, object]:
        """Return the context settings that bind a verb to *flags*."""
        return {"obj": flags}

    @override
    def get_params(self, ctx: Context) -> list[Parameter]:
        """Return the verb's own parameters followed by the output flags."""
        # Click returns the verb's parameters then, when enabled, the help
        # option; the flags go between them so --help stays the last row.
        own = len(self.params)
        params = super().get_params(ctx)
        return [*params[:own], *self._flag_params(), *params[own:]]

    @override
    def invoke(self, ctx: Context) -> object:
        """Apply the parsed output flags, then run the verb without them."""
        json_output, verbose, quiet = (
            bool(ctx.params.pop(name)) for name in OutputCommand.FLAG_NAMES
        )
        OutputCommand._shared_flags(ctx).apply(
            json_output=json_output, verbose=verbose, quiet=quiet
        )
        return super().invoke(ctx)

    @staticmethod
    def _shared_flags(ctx: Context) -> OutputFlags:
        """Return the OutputFlags the verb was registered with, or name the mistake.

        Raises:
            TypeError: The verb was registered without
                ``OutputCommand.context(flags)``, so no flags are in reach.
        """
        flags = ctx.find_object(OutputFlags)
        if flags is None:
            msg = (
                f"verb {ctx.info_name!r} uses OutputCommand but was registered "
                "without context_settings=OutputCommand.context(flags)"
            )
            raise TypeError(msg)
        return flags

    @staticmethod
    @cache
    def _flag_params() -> tuple[Parameter, ...]:
        """Build the three flag options once, the way Typer builds any option.

        A single-command app also carries Typer's shell-completion options;
        only the three flags are kept.
        """
        template = typer.Typer()
        template.command()(OutputCommand._template)
        return tuple(
            param
            for param in typer.main.get_command(template).params
            if param.name in OutputCommand.FLAG_NAMES
        )

    @staticmethod
    def _template(
        *,
        json_output: Annotated[
            bool, typer.Option("--json", help="Output JSON.")
        ] = False,
        verbose: Annotated[
            bool, typer.Option("--verbose", "-v", help="Enable debug logging.")
        ] = False,
        quiet: Annotated[
            bool, typer.Option("--quiet", "-q", help="Suppress non-JSON output.")
        ] = False,
    ) -> None:
        """Declare the output flags; never called, only read for its options."""
