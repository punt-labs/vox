"""A set of Typer options declared once and read back as one keyword mapping.

Several verbs take the same group of options (the output flags, the voice
settings, the API-key sources). Declaring the group on each verb's signature
repeats it and pushes the verb past the parameter cap. An :class:`OptionBundle`
declares the group on template functions that are never called: Typer reads
their signatures exactly as it reads a verb's, so the options parse, validate
and print in help the same way. A command class adds the bundle's parameters
to the verb, and before the verb runs the bundle takes its parsed values back
out and hands them to its fold, which turns them into what the verb reads.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any, Self, final

import typer

if TYPE_CHECKING:
    from collections.abc import Callable

    from typer._click import Context, Parameter

    # Any: click stores parsed values untyped; each value's type is the one
    # its template declares, which the fold's receiving type restates.
    type Fold = Callable[[Context, dict[str, Any]], None]

__all__ = ["OptionBundle"]


@final
class OptionBundle:
    """The options a few template functions declare, built once and folded."""

    __slots__ = ("_fold", "_templates")
    _fold: Fold
    _templates: tuple[Callable[..., None], ...]

    def __new__(cls, fold: Fold, *templates: Callable[..., None]) -> Self:
        """Bundle the options *templates* declare, in order, for *fold* to use."""
        self = super().__new__(cls)
        self._fold = fold
        self._templates = templates
        return self

    def fold(self, ctx: Context) -> None:
        """Take the bundle's parsed values out of *ctx* and hand them to the fold.

        The values leave ``ctx.params``, so the verb's callback never sees them.
        """
        built = OptionBundle._built(self._templates)
        self._fold(ctx, {param.name: ctx.params.pop(param.name) for param in built})

    def params(self) -> tuple[Parameter, ...]:
        """Return the bundle's options, built the way Typer builds any option."""
        return OptionBundle._built(self._templates)

    @staticmethod
    @cache
    def _built(templates: tuple[Callable[..., None], ...]) -> tuple[Parameter, ...]:
        """Build each template's options once.

        A single-command app also carries Typer's shell-completion options;
        only the options the template declares are kept.
        """
        return tuple(
            param
            for template in templates
            for param in OptionBundle._declared_by(template)
        )

    @staticmethod
    def _declared_by(template: Callable[..., None]) -> list[Parameter]:
        """Return the options Typer builds from *template*'s signature."""
        app = typer.Typer()
        app.command()(template)
        command = typer.main.get_command(app)
        completion = {"install_completion", "show_completion"}
        return [param for param in command.params if param.name not in completion]
