"""A file under ``.punt-labs/vox/`` that vox writes without following a symlink."""

from __future__ import annotations

import contextlib
import os
import secrets
import stat
from pathlib import Path
from typing import ClassVar, Self, final

__all__ = ["ToolOwnedFile"]

# The temp is created as a new file of its own, never through a link, and
# private: a handle another user opened on it would stay writable after the
# rename makes it the real file.
_TEMP_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
_TEMP_MODE = 0o600
_NEW_FILE_MODE = 0o666
_TEMP_TOKEN_BYTES = 8


@final
class ToolOwnedFile:
    """A tool-owned path vox writes only when it is not a symlink.

    Both the ``enabled`` marker and the deposited guide live inside vox's own
    ``.punt-labs/vox/`` directory, so vox -- never the user -- owns their bytes.
    A symlink at either path is therefore never legitimate: it can only be an
    untrusted repo trying to redirect vox's write onto a file it should not
    touch. Every write refuses such a path rather than following it.
    """

    # The ignore rule for a temp file a killed process leaves behind; it
    # matches exactly the names _replace gives them: ``.<name>.<16 hex>.tmp``.
    TEMP_GLOB: ClassVar[str] = f".*.{'[0-9a-f]' * (2 * _TEMP_TOKEN_BYTES)}.tmp"

    __slots__ = ("_base", "_path")

    _path: Path
    _base: Path

    def __new__(cls, path: Path, base: Path) -> Self:
        """Create a tool owned file."""
        self = super().__new__(cls)
        self._path = path
        self._base = base
        return self

    @property
    def path(self) -> Path:
        """Return the managed path."""
        return self._path

    def sibling(self, name: str) -> ToolOwnedFile:
        """Return the tool-owned file *name* beside this one, under the same base."""
        return ToolOwnedFile(self._path.parent / name, self._base)

    def is_present(self) -> bool:
        """Return whether the path is a regular file (a symlink counts as absent)."""
        return self._path.is_file() and not self._path.is_symlink()

    def write(self, text: str) -> bool:
        """Write *text* wholesale, making the parent dir, refusing a symlink.

        Skips the write (no new file, no mtime change) when the existing regular
        file already holds the exact bytes (TED-12). Returns ``True`` if the
        file was written and ``False`` when bytes were already identical.

        The whole path from the trusted *base* to the leaf is checked for
        symlinks **before** any directory is created. The text then goes to a
        temp file beside the leaf, which is renamed over it. A rename replaces
        the name, never the file it named, so a hard link to the old file keeps
        its bytes, and a symlink planted at the leaf after the check is itself
        replaced rather than followed.
        """
        self.refuse_symlinks()
        encoded = text.encode("utf-8")
        if self.is_present():
            try:
                if self._path.read_bytes() == encoded:
                    return False
            except OSError:
                pass
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._replace(encoded)
        return True

    def _replace(self, encoded: bytes) -> None:
        """Rename a temp file holding *encoded* over the leaf; leave no temp behind.

        The temp is 0o600 while it is written. Only after the bytes are on disk
        does it take its final mode -- the mode of the file it replaces, or
        for a new file the mode the umask gives -- and then the rename.
        """
        temp = self._path.with_name(
            f".{self._path.name}.{secrets.token_hex(_TEMP_TOKEN_BYTES)}.tmp"
        )
        fd = os.open(temp, _TEMP_FLAGS, _TEMP_MODE)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
                os.fchmod(handle.fileno(), self._final_mode())
            temp.replace(self._path)
        except BaseException:
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)
            raise

    def _final_mode(self) -> int:
        """Return the mode the written file ends with: its own, or the umask's."""
        if self.is_present():
            return stat.S_IMODE(self._path.stat().st_mode)
        # Reading the umask means setting it; it is put straight back.
        umask = os.umask(0)
        os.umask(umask)
        return _NEW_FILE_MODE & ~umask

    def remove(self) -> None:
        """Delete the path; an already-absent path is a clean no-op.

        ``unlink`` removes the link itself, never its target, so no symlink guard
        is needed here -- a planted symlink is destroyed, not followed.
        """
        self._path.unlink(missing_ok=True)

    def refuse_symlinks(self) -> None:
        """Raise ``ValueError`` if any component from *base* to the leaf is a symlink.

        :meth:`write` calls this first; a caller that reads the path, or removes
        its siblings, calls it too, so neither follows a planted link.

        ``O_NOFOLLOW`` guards only the final component, and it fires only at open
        time -- after ``mkdir`` has already run. An untrusted repo that plants an
        *ancestor* (``.punt-labs`` -> outside the repo) would otherwise have the
        ``mkdir`` create directories, and the write land, in the symlink's target.
        Walk every component below the trusted real *base* down to the leaf and
        refuse -- before any directory is created -- if one is a symlink.
        """
        relative = self._path.relative_to(self._base)
        ancestor = self._base
        for part in relative.parts[:-1]:
            ancestor = ancestor / part
            if ancestor.is_symlink():
                msg = (
                    f"refusing to write {self._path}: a symlinked ancestor "
                    f"{ancestor} would redirect the write outside the repo"
                )
                raise ValueError(msg)
        self._reject_symlink()

    def refuse_unwritable(self) -> None:
        """Raise ``ValueError`` unless the path can be written or removed safely.

        That is: no symlink from *base* to the leaf, and nothing at the leaf
        but a regular file. A directory there reads as absent and fails only
        at the final rename or unlink, after other files have changed; a FIFO
        would block the write's open forever.
        """
        self.refuse_symlinks()
        if self._path.exists() and not self._path.is_file():
            msg = (
                f"{str(self._path)!r} exists and is not a regular file; "
                "refusing to write it"
            )
            raise ValueError(msg)

    def _reject_symlink(self) -> None:
        """Raise ``ValueError`` if a symlink sits at the tool-owned leaf path."""
        if self._path.is_symlink():
            msg = (
                f"refusing to write {self._path}: a symlink at a tool-owned path "
                "would redirect the write to its target"
            )
            raise ValueError(msg)
