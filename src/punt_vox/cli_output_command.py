"""A Typer command that carries the shared ``--json``/``--verbose``/``--quiet`` flags.

Every state-emitting verb accepts the three output flags after its name
(``vox enable --json``). Declaring them on each verb's signature repeats the
same three parameters dozens of times and pushes verbs past the parameter cap.
:class:`OutputCommand` adds them to the command instead: it lists them with the
verb's own parameters for parsing and help, then folds the parsed values into
the shared :class:`~punt_vox.cli_io.OutputFlags` before the verb runs, so the
verb's callback never sees them. A subclass adds further option bundles the
same way, each with the fold that turns its values into what the verb reads.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, override

import typer
from typer.core import TyperCommand

from punt_vox.cli_io import OutputFlags
from punt_vox.cli_option_bundle import OptionBundle

if TYPE_CHECKING:
    from typer._click import Context, Parameter

__all__ = ["OutputCommand"]


class OutputCommand(TyperCommand):
    """A verb that takes the output flags and applies them before it runs.

    The :class:`OutputFlags` to apply comes from the command's context object,
    which :meth:`context` sets at registration, so the verb works the same
    under the root ``vox`` app and when a sub-app is invoked on its own.
    """

    __slots__ = ()  # Stores nothing of its own; the flags live in OutputFlags.

    @staticmethod
    def context(flags: OutputFlags) -> dict[str, object]:
        """Return the context settings that bind a verb to *flags*."""
        return {"obj": flags}

    @override
    def get_params(self, ctx: Context) -> list[Parameter]:
        """Return the verb's own parameters, the bundles' options, then help."""
        # Click returns the verb's parameters then, when enabled, the help
        # option; the bundles go between them so --help stays the last row,
        # and the output flags come after every bundle a subclass adds.
        own = len(self.params)
        params = super().get_params(ctx)
        added = [param for bundle in self._bundles() for param in bundle.params()]
        return [*params[:own], *added, *params[own:]]

    @override
    def invoke(self, ctx: Context) -> object:
        """Fold every bundle's parsed values, then run the verb."""
        for bundle in self._bundles():
            bundle.fold(ctx)
        return super().invoke(ctx)

    def _bundles(self) -> tuple[OptionBundle, ...]:
        """Return every option bundle of the verb, the output flags last."""
        output = OptionBundle(OutputCommand._apply, OutputCommand._template)
        return (*self._added(), output)

    def _added(self) -> tuple[OptionBundle, ...]:
        """Return the bundles a subclass adds before the output flags; none here."""
        return ()

    @staticmethod
    # Any: the parsed flag values, each a bool as the template declares.
    def _apply(ctx: Context, values: dict[str, Any]) -> None:
        """Apply the parsed output flags to the verb's shared OutputFlags."""
        flags = {name: bool(value) for name, value in values.items()}
        OutputCommand._shared_flags(ctx).apply(**flags)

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
