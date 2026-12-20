"""Structural introspection of the vox Click command tree for CLI surface tests.

Rich soft-wraps the option-name column in rendered ``--help`` at the test
runner's 80-col width, so scraping a flag name out of ``result.output`` splits
it across lines -- the substring match then fails on Linux CI while passing on
macOS. The registered Click parameters are the platform-independent fact these
helpers expose, so surface tests assert against them rather than help text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import typer
import typer.main
from click import Group
from typer.core import TyperArgument, TyperGroup, TyperOption

from punt_vox.__main__ import app
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.speech_command import SpeechCommand
from punt_vox.core.output_formatter import OutputFormatter

if TYPE_CHECKING:
    from typer._click import Command, Parameter

# TyperGroup and click.Group each own a commands mapping; accept both so introspection
# works across supported Typer layouts.
_GroupType = Group | TyperGroup


def app_help_texts(built: typer.Typer) -> list[str]:
    """Every help string a Typer app renders: the group help, each verb's help,
    and each verb's option/argument help.

    Rich wraps these when it paints ``--help``, so a substring assertion on the
    rendered table is width-fragile. The Click objects carry the unwrapped
    source strings, which is what a help-cleanliness test should assert against.
    """
    group = typer.main.get_command(built)
    texts = [group.help or ""]
    if isinstance(group, _GroupType):
        for command in group.commands.values():
            texts.append(command.help or "")
            texts.extend(
                param.help or ""
                for param in command.params
                if isinstance(param, TyperOption | TyperArgument)
            )
    return texts


def _command_at(*path: str) -> Command:
    """The app command at ``path``, walking groups by name.

    Raises ``LookupError`` if a name on the path is not a group.
    """
    command = typer.main.get_command(app)
    for name in path:
        if not isinstance(command, _GroupType):
            raise LookupError(f"{name!r}: parent is not a command group")
        command = command.commands[name]
    return command


def speech_context(*args: str) -> typer.Context:
    """A speech verb's context with *args* parsed and folded, as Typer runs it.

    A test that calls a speech verb's callback directly passes this context,
    so the verb reads real parsed voice settings rather than hand-built ones.
    """
    flags = OutputFlags(OutputFormatter())
    command = SpeechCommand("speak", context_settings=SpeechCommand.context(flags))
    ctx = command.make_context("speak", list(args))
    command.invoke(ctx)
    return cast("typer.Context", ctx)


def _params_at(*path: str) -> list[Parameter]:
    """Every parameter the command at ``path`` parses, as its help lists them.

    A command class can add options beyond the callback's own (the output
    flags, the voice settings); ``get_params`` returns those too.
    """
    command = _command_at(*path)
    ctx = command.make_context(command.name or "", [], resilient_parsing=True)
    return command.get_params(ctx)


def command_opts(*path: str) -> set[str]:
    """Every option string (long and short) on the app command at ``path``.

    ``command_opts("install-desktop")`` returns the top-level command's flags;
    ``command_opts("rec", "get")`` walks the ``rec`` group to its ``get`` verb.
    Raises ``LookupError`` if a name on the path is not a group.
    """
    return {
        opt
        for param in _params_at(*path)
        for opt in (*param.opts, *param.secondary_opts)
    }


def option_help(*path: str, option: str) -> str:
    """The unwrapped help string of ``option`` on the app command at ``path``.

    ``option_help("say", option="--provider")`` is the source string Rich
    renders in ``vox say --help``, free of its 80-col soft-wrapping.
    Raises ``LookupError`` if the command has no such option.
    """
    for param in _params_at(*path):
        if isinstance(param, TyperOption) and option in param.opts:
            return param.help or ""
    raise LookupError(f"{option!r}: no such option on {' '.join(path)!r}")
