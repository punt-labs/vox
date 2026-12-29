"""CLI output formatting strategy."""

from __future__ import annotations

import json
from typing import Self

import typer

__all__ = ["OutputFormatter"]


class OutputFormatter:
    """Emit CLI output as JSON or human-readable text."""

    __slots__ = ("_json", "_quiet")

    _json: bool
    _quiet: bool

    def __new__(cls, *, json_output: bool = False, quiet: bool = False) -> Self:
        """Create an output formatter."""
        self = super().__new__(cls)
        self._json = json_output
        self._quiet = quiet
        return self

    def set_json(self, *, value: bool) -> None:
        """Enable or disable JSON output mode."""
        self._json = value

    def set_quiet(self, *, value: bool) -> None:
        """Enable or disable quiet mode."""
        self._quiet = value

    def emit(self, payload: object, text: str, *, warning: str | None = None) -> None:
        """Write the result and, outside quiet mode, its stderr advisory."""
        if not self._quiet and warning is not None:
            typer.echo(f"Warning: {warning}", err=True)
        if self._json:
            typer.echo(json.dumps(payload))
        elif not self._quiet:
            typer.echo(text)

    def error(
        self,
        detail: object,
        text: str,
        *,
        warning: str | None = None,  # None: the failure left nothing else to say.
    ) -> None:
        """Report a failure: an ``{"error": detail}`` object, else *text* to stderr.

        Unlike :meth:`emit`, the machine branch wraps *detail* under an ``error``
        key on stdout so a --json consumer parses one object instead of a blank
        stdout plus plain-text stderr; the human branch goes to stderr. A
        *warning* is a ``warning`` key there and a second line here; quiet mode
        keeps both, as it keeps the error. Callers pair this with a non-zero
        ``typer.Exit``.
        """
        if self._json:
            told = {} if warning is None else {"warning": warning}
            typer.echo(json.dumps({"error": detail, **told}))
            return
        typer.echo(text, err=True)
        if warning is not None:
            typer.echo(f"Warning: {warning}", err=True)
