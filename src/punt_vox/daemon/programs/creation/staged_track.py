"""A track's audio while it is made, outside the album's folder."""

from __future__ import annotations

import os
import shutil
import tempfile
import weakref
from itertools import chain, count
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["StagedTrack", "unused"]


def _names(target: Path) -> Iterator[Path]:
    """Yield ``NNN.mp3``, then ``NNN-1.mp3`` and so on, beside each other."""
    others = (target.with_stem(f"{target.stem}-{n}") for n in count(1))
    return chain((target,), others)


def unused(target: Path) -> Path:
    """Return ``target``, or the first name like it when a file has that one."""
    return next(path for path in _names(target) if not os.path.lexists(path))


def _is_created(path: Path) -> bool:
    """Create an empty file at ``path``; return whether no other file was there.

    The user may put a file in the folder at any time, so asking first and writing
    then could still write over one.

    Raises:
        OSError: If the folder has gone or cannot be written.
    """
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


@final
class StagedTrack:
    """Hold one track's audio in a temporary folder until it is saved in its album.

    A request takes minutes, and the album's folder can be renamed meanwhile: only
    a finished track is written there. The temporary folder goes with this object,
    unless :meth:`keep` leaves it to the user.
    """

    __slots__ = ("__weakref__", "_cleanup", "_path", "_saved")
    _path: Path
    _saved: str  # the name of its file in the album; empty until it is saved
    _cleanup: weakref.finalize[..., Self]

    def __new__(cls, name: str) -> Self:
        """Make an empty temporary folder for the audio file ``name``.

        Raises:
            OSError: If the temporary folder cannot be made.
        """
        self = super().__new__(cls)
        folder = tempfile.mkdtemp(prefix="vox-track-")
        self._cleanup = weakref.finalize(
            self, shutil.rmtree, folder, ignore_errors=True
        )
        self._path = Path(folder) / name
        self._saved = ""
        return self

    @property
    def path(self) -> Path:
        """Return where the audio is to be written."""
        return self._path

    @property
    def file(self) -> str:
        """Return the name of its file in the album, or the one it asks for."""
        return self._saved or self._path.name

    def keep(self) -> Path:
        """Leave the audio on disk for good; return where it is."""
        self._cleanup.detach()
        return self._path

    def save_as(self, target: Path) -> None:
        """Copy the audio to ``target``, or beside it when another file is there.

        :attr:`file` is the name it got. Audio that is saved already stays as it
        is, so this can be called again when the album could not be written.

        Raises:
            OSError: If the audio cannot be read or the album's folder written.
        """
        if self._saved and target.with_name(self._saved).exists():
            return
        partial = target.with_name(f".{target.name}.part")
        try:
            shutil.copyfile(self._path, partial)
            self._saved = self._give_name(partial, target)
        except OSError:
            if partial.parent.is_dir():
                partial.unlink(missing_ok=True)
            raise

    @staticmethod
    def _give_name(partial: Path, target: Path) -> str:
        """Move ``partial`` to a name like ``target``'s that is free; return it."""
        own = next(filter(_is_created, _names(target)))
        try:
            partial.replace(own)
        except OSError:
            own.unlink(missing_ok=True)
            raise
        return own.name
