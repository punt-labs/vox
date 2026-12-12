"""Report expected failures at the root CLI boundary."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, final

import typer
from typer._click.exceptions import UsageError

from punt_vox.config_text import ConfigEncodingError
from punt_vox.output_formatter import OutputFormatter
from punt_vox.tracked_paths import TrackedSpellingError

if TYPE_CHECKING:
    from collections.abc import Generator


@final
class CliFailures:
    """Map parser, unreadable-config and refused-write errors to CLI output."""

    @staticmethod
    @contextmanager
    def report(*, json_output: bool) -> Generator[None]:
        """Handle the expected failures while leaving other faults untouched."""
        formatter = OutputFormatter(json_output=json_output)
        try:
            yield
        except UsageError as exc:
            if not json_output:
                raise
            formatter.error(exc.format_message(), "")
            raise typer.Exit(exc.exit_code) from exc
        except (ConfigEncodingError, TrackedSpellingError, OSError) as exc:
            message = CliFailures._refusal(exc)
            formatter.error(message, f"Error: {message}")
            raise typer.Exit(code=1) from exc

    @staticmethod
    def _refusal(exc: ConfigEncodingError | TrackedSpellingError | OSError) -> str:
        """Name why a settings file was refused, before it touched a file."""
        # A decode error's own text quotes the offending bytes; name the file.
        if isinstance(exc, ConfigEncodingError):
            return f"{exc.path} is not valid UTF-8"
        # An unreadable file or one with no closing fence: the file, then why.
        if isinstance(exc, OSError):
            return f"{exc.filename}: {exc.strerror}" if exc.filename else str(exc)
        # The refusal already names the spelling git tracks.
        return str(exc)
