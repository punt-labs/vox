"""Report expected failures at the root CLI boundary."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Self, final

import typer
from typer._click.exceptions import UsageError

from punt_vox.core.config_text import ConfigEncodingError
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.core.tracked_paths import TrackedSpellingError

if TYPE_CHECKING:
    from collections.abc import Generator


@final
class CliFailures:
    """Map parser, unreadable-config and refused-write errors to CLI output."""

    __slots__ = ("_formatter", "_json_output")

    _formatter: OutputFormatter
    _json_output: bool

    def __new__(cls, *, json_output: bool) -> Self:
        """Report in JSON when *json_output*, else as plain text."""
        self = super().__new__(cls)
        self._json_output = json_output
        self._formatter = OutputFormatter(json_output=json_output)
        return self

    @contextmanager
    def report(self) -> Generator[None]:
        """Handle the expected failures while leaving other faults untouched."""
        formatter = self._formatter
        try:
            yield
        except UsageError as exc:
            if not self._json_output:
                raise
            formatter.error(exc.format_message(), "")
            raise typer.Exit(exc.exit_code) from exc
        except (
            ConfigEncodingError,
            ConfigUnreadableError,
            TrackedSpellingError,
        ) as exc:
            message = CliFailures._refusal(exc)
            formatter.error(message, f"Error: {message}")
            raise typer.Exit(code=1) from exc

    @staticmethod
    def _refusal(
        exc: ConfigEncodingError | ConfigUnreadableError | TrackedSpellingError,
    ) -> str:
        """Name why a settings file or edit was refused, before it was touched."""
        # A decode error's own text quotes the offending bytes; name the file.
        if isinstance(exc, ConfigEncodingError | ConfigUnreadableError):
            return exc.summary
        # The refusal already names the spelling git tracks.
        return str(exc)
