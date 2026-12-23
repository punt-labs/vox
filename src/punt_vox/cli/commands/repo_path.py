"""A repository PATH as typed on the worker CLI, and the fields voxd is sent."""

from __future__ import annotations

from pathlib import Path
from typing import Self, final

__all__ = ["RepoPath"]


@final
class RepoPath:
    """Resolve PATH in the caller's directory, where voxd cannot.

    allow sends the resolved path. disallow sends it too, plus the text as
    typed when that differs, so a stored entry that does not resolve (one
    written by hand) can still be removed by typing it exactly.
    """

    __slots__ = ("_resolved", "_typed")
    _typed: str
    _resolved: str | None  # None: this host cannot resolve the typed text.

    def __new__(cls, typed: str) -> Self:
        """Hold the typed text and its resolved form; refuse a blank one.

        Resolved, a blank PATH would name the current directory.

        Raises:
            ValueError: If *typed* is blank.
        """
        if not typed.strip():
            raise ValueError("PATH must not be blank")
        self = super().__new__(cls)
        self._typed = typed
        self._resolved = cls._resolve(typed)
        return self

    def allow_fields(self) -> dict[str, str]:
        """Return the fields of an allow: the resolved path alone.

        Raises:
            ValueError: If the typed text has no resolved form on this host.
        """
        if self._resolved is None:
            raise ValueError(f"cannot resolve PATH: {self._typed}")
        return {"project": self._resolved}

    def disallow_fields(self) -> dict[str, str]:
        """Return the fields of a disallow: ``project``, and ``spelling`` if differs.

        With no resolved form the typed text is the only spelling voxd can
        match, so it goes as the project itself.
        """
        if self._resolved is None:
            return {"project": self._typed}
        if self._resolved == self._typed:
            return {"project": self._resolved}
        return {"project": self._resolved, "spelling": self._typed}

    @staticmethod
    def _resolve(typed: str) -> str | None:  # None: no resolved form here.
        """Return *typed* resolved, or ``None`` when the filesystem refuses.

        ``~user`` for an unknown account has no resolved form on this host.
        """
        try:
            return str(Path(typed).expanduser().resolve())
        except (RuntimeError, OSError):
            return None
