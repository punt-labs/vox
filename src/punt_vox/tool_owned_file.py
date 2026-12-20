"""A file under ``.punt-labs/vox/`` that vox writes without following a symlink."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Self, final

from punt_vox.core.new_file_mode import NewFileMode
from punt_vox.core.pinned_directory import PinnedDirectory

__all__ = ["ToolOwnedFile"]


@final
class ToolOwnedFile:
    """A tool-owned path vox writes only when it is not a symlink.

    Both the ``enabled`` marker and the deposited guide live inside vox's own
    ``.punt-labs/vox/`` directory, so vox -- never the user -- owns their bytes.
    A symlink at either path is therefore never legitimate: it can only be an
    untrusted repo trying to redirect vox's write onto a file it should not
    touch. Every write refuses such a path rather than following it.
    """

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
        symlinks first, for a clear message. The write itself then reaches the
        leaf's directory by descending from *base* one directory descriptor at
        a time without following a link, so a directory swapped for a link after
        the check is refused rather than written through. The text goes to a
        temp file in that directory, renamed over the leaf: a rename replaces
        the name, never the file it named, so a hard link to the old file keeps
        its bytes, and a symlink planted at the leaf is itself replaced rather
        than followed.
        """
        self.refuse_symlinks()
        parts = self._path.relative_to(self._base).parts
        with PinnedDirectory.walked(self._base, parts[:-1]) as directory:
            # A missing file reads as "", so presence is asked first.
            # An unreadable file, or one that is not text, cannot be compared:
            # it is replaced, which needs no permission to read it.
            with contextlib.suppress(
                FileNotFoundError, PermissionError, UnicodeDecodeError
            ):
                if self.is_present() and directory.read_text(self._path.name) == text:
                    return False
            directory.replace_text(
                self._path.name, text, new_file_mode=NewFileMode.for_path(self._path)
            )
        return True

    def remove(self) -> None:
        """Delete the path; an already-absent path is a no-op.

        The leaf's directory is reached from *base* one descriptor at a time
        without following a link, and the leaf is unlinked inside it, so a link
        planted at an ancestor is refused rather than followed to a file
        outside the repository. A symlink at the leaf is itself removed, never
        its target.

        Raises:
            ValueError: If a directory between *base* and the leaf is a symlink.
        """
        parts = self._path.relative_to(self._base).parts
        with (
            contextlib.suppress(FileNotFoundError),
            PinnedDirectory.walked(self._base, parts[:-1], create=False) as directory,
        ):
            directory.unlink(self._path.name)

    def purge_directory(self, keeping: str | None) -> None:
        """Delete the directory holding this file, and all it holds.

        *keeping* names one member to leave in place; ``None`` keeps none, which
        is the whole-directory case. The directory is reached from *base* one
        descriptor at a time without following a link and removed relative to
        its parent's descriptor, so a directory swapped for a link after a check
        is refused, never emptied wherever it leads. An absent directory is a
        no-op.

        Raises:
            ValueError: If a directory from *base* down to the one purged is a
                symlink.
        """
        parts = self._path.relative_to(self._base).parts[:-1]
        with (
            contextlib.suppress(FileNotFoundError),
            PinnedDirectory.walked(self._base, parts[:-1], create=False) as parent,
        ):
            if keeping is None:
                parent.discard_directory(parts[-1])
                return
            with parent.below((parts[-1],), create=False) as directory:
                for name in directory.names():
                    if name != keeping:
                        # One entry gone since the listing is not the end of it.
                        with contextlib.suppress(FileNotFoundError):
                            directory.discard(name)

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
