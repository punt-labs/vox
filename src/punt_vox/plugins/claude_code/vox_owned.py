"""The directories and files vox writes itself, which a host write must not land on."""

from __future__ import annotations

from pathlib import Path
from typing import Self, final

from punt_vox.core.folded_name import FoldedName
from punt_vox.core.host_rule import HostRule
from punt_vox.core.path_containment import Containment
from punt_vox.core.pinned_directory import PinnedDirectory

__all__ = ["VoxOwned"]


@final
class VoxOwned:
    """What vox owns, and the refusal for a host that is linked onto it.

    A host link that ends in one of the *directories* or on one of the *files*
    would have the Markdown import written into a file vox writes itself.
    :meth:`refuse_path` asks by path, for a clear message before anything is
    locked; :meth:`refuse_pinned` asks again of the directory the write will
    land in, by identity, because a path can be made to name another directory
    for as long as a check takes.
    """

    __slots__ = ("_directories", "_files", "_host")

    _host: Path
    _directories: tuple[Path, ...]
    _files: tuple[Path, ...]

    def __new__(
        cls, host: Path, directories: tuple[Path, ...], files: tuple[Path, ...]
    ) -> Self:
        """Bind the *host* the refusals name and the paths vox owns."""
        self = super().__new__(cls)
        self._host = host
        self._directories = directories
        self._files = files
        return self

    @classmethod
    def of(cls, host: Path, rule: HostRule) -> Self:
        """Return what *rule* says vox owns, asked again for each call.

        The files only git can name are asked each time, so a file staged while
        a lock was awaited is the one refused.
        """
        asked = rule.asked_files() if rule.asked_files is not None else ()
        return cls(host, rule.directories, (*rule.files, *asked))

    def refuse_path(self, target: Path) -> None:
        """Raise ``ValueError`` if *target* is owned or lies in an owned directory."""
        for directory in self._directories:
            if self._lies_in(target, directory):
                raise self._directory_refusal(directory)
        for file in self._files:
            if self._is_same(target, file):
                raise self._file_refusal(file)

    def refuse_pinned(
        self, directory: PinnedDirectory, name: str, *, root: tuple[int, int]
    ) -> None:
        """Raise ``ValueError`` if entry *name* of *directory* is owned, by identity.

        The entry is looked up through the directory's descriptor, and the
        directory is climbed through its own ``..`` up to *root*, the identity
        of the pinned repository root; neither goes through a path a swap could
        have changed. What vox owns is named by path, which is the one lookup
        left. Raises ``ValueError`` if *root* cannot be reached by the climb.
        """
        owned = (*self._directories, *self._files)
        if not owned:
            return  # nothing to match, so no ancestor is opened for it
        holder = directory.claimed_by(name, owned, root=root)
        if holder is None:
            return
        if holder in self._directories:
            raise self._directory_refusal(holder)
        raise self._file_refusal(holder)

    def _directory_refusal(self, directory: Path) -> ValueError:
        """Return the refusal for the host linked into vox's own *directory*."""
        return ValueError(
            f"{self._host.name!r} links into vox's own directory "
            f"{str(directory)!r}; refusing to write through it"
        )

    def _file_refusal(self, file: Path) -> ValueError:
        """Return the refusal for the host linked to *file*, which vox writes."""
        return ValueError(
            f"{self._host.name!r} links to {str(file)!r}, a file vox "
            "writes; refusing to write through it"
        )

    @classmethod
    def _is_same(cls, target: Path, file: Path) -> bool:
        """Return whether *target* is *file* under any spelling or by identity."""
        if cls._folded(target) == cls._folded(file.resolve()):
            return True
        try:
            return target.samefile(file)
        except (FileNotFoundError, NotADirectoryError):
            return False

    @classmethod
    def _lies_in(cls, target: Path, directory: Path) -> bool:
        """Return whether *target* is inside *directory* under any spelling.

        A disk that ignores case and normal form opens ``.punt-labs/VOX`` as
        ``.punt-labs/vox``, and resolving a link keeps the link's spelling, so
        the path is compared folded, and then by file identity.
        """
        if cls._folded(target).is_relative_to(cls._folded(directory.resolve())):
            return True
        return Containment(directory).holds(target)

    @staticmethod
    def _folded(path: Path) -> Path:
        """Return *path* in one case and normal form, as such a disk compares it."""
        return Path(FoldedName(str(path)).text)
