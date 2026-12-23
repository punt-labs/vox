"""What of caller, peer, device and worker text may reach one line of the daemon log."""

from __future__ import annotations

import re
from typing import Final, Self, final

__all__ = ["LogText"]

# A POSIX absolute path: a slash, then anything up to whitespace or a quote.
_ABSOLUTE_PATH: Final = re.compile(r"(?<![\w.])/[^\s'\"]+")


@final
class LogText:
    """Rewrite text so it cannot forge a log line or leak a filesystem path."""

    __slots__ = ("_exc",)
    _exc: BaseException

    def __new__(cls, exc: BaseException) -> Self:
        """Render the exception *exc* for logs and status replies."""
        self = super().__new__(cls)
        self._exc = exc
        return self

    @staticmethod
    def reason(text: str) -> str:
        """Collapse line breaks to spaces and replace absolute paths by ``<path>``."""
        return _ABSOLUTE_PATH.sub("<path>", " ".join(text.splitlines()))

    def failure(self) -> str:
        """Name an exception as ``Type: message``, the message made safe.

        An ``OSError`` that carries an errno has it appended, so a line whose
        path was redacted still says which system failure it was. Notes added
        to the exception follow in brackets, so a secondary failure noted
        during cleanup is not lost.
        """
        exc = self._exc
        named = LogText.reason(f"{type(exc).__name__}: {exc}").removesuffix(": ")
        if isinstance(exc, OSError) and exc.errno is not None:
            named = f"{named}, errno {exc.errno}"
        return named + self.notes()

    def status_text(self) -> str:
        """Render *exc* for a status reply: its text, else its type, then its notes.

        The notes carry what cleanup could not do, so the caller must see them.
        """
        exc = self._exc
        return (str(exc) or type(exc).__name__) + self.notes()

    def notes(self) -> str:
        """Render the notes added to *exc*, each in brackets, each made safe."""
        return "".join(
            f" [{LogText.reason(note)}]" for note in getattr(self._exc, "__notes__", ())
        )
