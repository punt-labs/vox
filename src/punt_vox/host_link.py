"""Decide whether a write to a host file may follow the link the host may be.

A ``CLAUDE.md`` that is a symlink is followed only when its target lies in the
host's own directory or below it (``CLAUDE.md -> AGENTS.md``,
``CLAUDE.md -> docs/AGENTS.md``). Any other link is refused, so a checkout
cannot make vox rewrite a file outside it -- ``CLAUDE.md -> ../victim.txt`` or
``CLAUDE.md -> ~/.bashrc`` -- by linking the host there
(``tool-enable-disable.md`` TED-15).
"""

from __future__ import annotations

import errno
import unicodedata
from collections import deque
from pathlib import Path
from typing import ClassVar, Self, final

__all__ = ["HostLink"]


@final
class HostLink:
    """The file a write to one host path replaces, checked for containment."""

    __slots__ = ("_host",)

    _host: Path

    # A chain longer than the kernel follows is a loop; strict resolution
    # already refused any real loop before a chain is walked.
    _MAX_HOPS: ClassVar[int] = 40

    def __new__(cls, host: Path) -> Self:
        """Bind the host path as written, never its resolved target."""
        self = super().__new__(cls)
        self._host = host
        return self

    @property
    def host(self) -> Path:
        """Return the host path as written."""
        return self._host

    def write_target(self) -> Path:
        """Return the file a write to the host replaces: it, or the file it links to.

        Only the host itself is checked; a linked parent directory is resolved
        on both sides of the comparison, so it neither escapes nor refuses.

        Raises:
            ValueError: The host is a link whose target leaves its directory,
                a loop, or a dangling chain whose destination cannot be known;
                or the file it names exists and is not a regular file.
        """
        if not self._host.is_symlink():
            return self._regular(self._host)
        target = self._resolved()
        directory = self._host.parent.resolve()
        if not target.is_relative_to(directory) and not self._within(
            target, directory
        ):
            msg = (
                f"{self._name} links outside its directory to {str(target)!r}; "
                "refusing to write through it"
            )
            raise ValueError(msg)
        return self._regular(target)

    def refuse_inside(self, directories: tuple[Path, ...], action: str) -> None:
        """Raise ``ValueError`` if the write target is unsafe or in *directories*.

        When the host is a link, the refusal ends with the way out: replace
        the link with a regular file and run *action* again.

        Raises:
            ValueError: :meth:`write_target` refuses the host, or the file it
                names lies inside one of *directories*.
        """
        try:
            self._refuse_inside(directories)
        except ValueError as exc:
            if not self._host.is_symlink():
                raise
            msg = (
                f"{exc}; replace the link with a regular file, then run {action} again"
            )
            raise ValueError(msg) from exc

    def refuse_at(self, path: Path, action: str) -> None:
        """Raise ``ValueError`` if the write target is the file at *path*.

        Another writer owns *path* and reparses it after this one, so a host
        link that names it would leave that file corrupted. The comparison is
        by identity where both exist, and by folded spelling otherwise.

        Raises:
            ValueError: :meth:`write_target` refuses the host, or it names *path*.
        """
        target = self.write_target()
        if target.exists() and path.exists():
            same = target.samefile(path)
        else:
            same = self._folded(target) == self._folded(
                path.parent.resolve() / path.name
            )
        if same:
            msg = (
                f"{self._name} links to {str(path)!r}, another file vox writes; "
                f"refusing to write through it; replace the link with a regular "
                f"file, then run {action} again"
            )
            raise ValueError(msg)

    def _refuse_inside(self, directories: tuple[Path, ...]) -> None:
        """Raise ``ValueError`` if the write target is unsafe or in *directories*."""
        target = self.write_target()
        for directory in directories:
            if self._lies_in(target, directory):
                msg = (
                    f"{self._host.name!r} links into vox's own directory "
                    f"{str(directory)!r}; refusing to write through it"
                )
                raise ValueError(msg)

    @classmethod
    def _lies_in(cls, target: Path, directory: Path) -> bool:
        """Return whether *target* is inside *directory* under any spelling.

        A disk that ignores case and normal form opens ``.punt-labs/VOX`` as
        ``.punt-labs/vox``, and resolving a link keeps the link's spelling, so
        the path is compared folded, and every existing parent of *target* is
        compared with *directory* by file identity.
        """
        if cls._folded(target).is_relative_to(cls._folded(directory.resolve())):
            return True
        return cls._within(target, directory)

    @staticmethod
    def _within(target: Path, directory: Path) -> bool:
        """Return whether an existing parent of *target* is *directory* itself.

        Compared by file identity alone, so a spelling that differs only in case
        on a case-insensitive disk is recognised, while a distinct checkout that
        merely shares a folded name is not.
        """
        return directory.is_dir() and any(
            parent.is_dir() and parent.samefile(directory) for parent in target.parents
        )

    @staticmethod
    def _folded(path: Path) -> Path:
        """Return *path* in one case and normal form, as such a disk compares it."""
        composed = unicodedata.normalize("NFC", str(path))
        return Path(unicodedata.normalize("NFC", composed.casefold()))

    @property
    def _name(self) -> str:
        """Return the host's file name, control characters escaped."""
        return repr(self._host.name)[1:-1]

    def _regular(self, target: Path) -> Path:
        """Return *target* unless it exists and is not a regular file.

        A directory (``CLAUDE.md -> docs``, ``CLAUDE.md -> .``) would fail only at
        the final rename, after other files had changed and with the temp file
        placed beside the directory -- outside the checkout for ``-> .``.

        Raises:
            ValueError: *target* exists and is not a regular file.
        """
        if target.exists() and not target.is_file():
            msg = (
                f"{self._name} resolves to {str(target)!r}, which is not a "
                "regular file; refusing to write through it"
            )
            raise ValueError(msg)
        return target

    def _resolved(self) -> Path:
        """Return the file the host link ends at, refusing a loop on the way.

        Strict resolution raises on a loop in any component. Only a target that
        does not exist yet falls back to the non-strict result, which a new
        file is written to. Past a missing directory (``missing/../AGENTS.md``)
        non-strict resolution collapses ``..`` lexically and names a file the
        link never reaches, so a dangling target is refused when that named
        file exists, and when any link in the host's chain climbs with ``..``.

        Raises:
            ValueError: The link loops, cannot be resolved, or dangles past a
                missing directory.
        """
        try:
            return self._host.resolve(strict=True)
        except FileNotFoundError:
            return self._dangling(self._host.resolve())
        except RuntimeError as exc:
            raise ValueError(self._loop) from exc
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError(self._loop) from exc
            msg = (
                f"{self._name} links to a path that cannot be resolved "
                f"({exc.strerror}); refusing to write through it"
            )
            raise ValueError(msg) from exc

    @property
    def _loop(self) -> str:
        """Return the refusal for a link chain that never ends at a file."""
        return f"{self._name} is a symlink loop; refusing to write through it"

    def _dangling(self, target: Path) -> Path:
        """Return the not-yet-existing *target* a dangling link names, or refuse it.

        Raises:
            ValueError: *target* is itself a link, already exists past a missing
                directory, or the chain reaching it climbs with ``..``.
        """
        if target.is_symlink():
            raise ValueError(self._loop)
        if target.exists():
            msg = (
                f"{self._name} links through a missing directory onto "
                f"{str(target)!r}; refusing to write through it"
            )
            raise ValueError(msg)
        if self._climbs():
            msg = (
                f"{self._name} is a dangling link whose chain contains '..' or "
                "a trailing slash; refusing to write through it"
            )
            raise ValueError(msg)
        return target

    def _climbs(self) -> bool:
        """Return whether the host's chain meets a ``..`` component anywhere.

        The walk expands every link it passes through, the host's own and any
        directory link inside a target (``CLAUDE.md -> d/new.md`` with
        ``d -> e/missing/..``), one component at a time, as the kernel would.
        A chain longer than the kernel follows counts as climbing, since its
        destination cannot be known either, and so does a link ending in a
        slash, which demands a directory no regular file can be.
        """
        path = self._host.parent.resolve()
        pending = deque([self._host.name])
        hops = 0
        while pending:
            part = pending.popleft()
            if part == "..":
                return True
            candidate = path / part
            if not candidate.is_symlink():
                path = candidate
                continue
            hops += 1
            if hops > self._MAX_HOPS:
                return True
            text = candidate.readlink()
            if str(text).endswith("/"):
                # A trailing slash requires the terminal entry to be a directory,
                # which ``Path`` drops; no regular file can satisfy the link.
                return True
            if text.is_absolute():
                path = Path(text.anchor)
            pending.extendleft(reversed(text.parts[len(text.anchor) > 0 :]))
        return False
