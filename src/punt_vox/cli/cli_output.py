"""Pair the formatter every command writes to with the flags that configure it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.cli.io import OutputFlags
    from punt_vox.core.output_formatter import OutputFormatter

__all__ = ["CliOutput"]


@final
@dataclass(frozen=True, slots=True)
class CliOutput:
    """The formatter every command writes to, with the flags that configure it.

    Commands read the formatter to report and hand the flags to
    ``OutputCommand`` so ``--json``, ``-v`` and ``-q`` work after the command
    name too.
    """

    formatter: OutputFormatter
    flags: OutputFlags
