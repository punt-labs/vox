"""A track's audio while it is made, outside the album's folder."""

from __future__ import annotations

import shutil
import tempfile
import weakref
from pathlib import Path
from typing import Self, final

__all__ = ["StagedTrack"]


@final
class StagedTrack:
    """Hold one track's audio in a temporary folder until it is saved in its album.

    A request takes minutes, and the album's folder can be renamed meanwhile: only
    a finished track is written there. The temporary folder goes with this object,
    unless :meth:`keep` leaves it to the user.
    """

    __slots__ = ("__weakref__", "_cleanup", "_path")
    _path: Path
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
        return self

    @property
    def path(self) -> Path:
        """Return where the audio is to be written."""
        return self._path

    def keep(self) -> Path:
        """Leave the audio on disk for good; return where it is."""
        self._cleanup.detach()
        return self._path

    def save_as(self, target: Path) -> None:
        """Copy the audio to ``target``, which is always a whole file.

        Raises:
            OSError: If the audio cannot be read or ``target`` written.
        """
        partial = target.with_name(f".{target.name}.part")
        try:
            shutil.copyfile(self._path, partial)
            partial.replace(target)
        except OSError:
            if partial.parent.is_dir():
                partial.unlink(missing_ok=True)
            raise
