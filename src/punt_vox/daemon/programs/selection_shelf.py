"""The albums a ``Selection`` draws from, read at the moment playback picks."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part import Part

__all__ = ["AlbumShelf", "FixedShelf", "Shelf"]

logger = logging.getLogger(__name__)


class Shelf(Protocol):
    """One album's finished parts, as playback sees them when it asks."""

    @property
    def locator(self) -> str:
        """Return the album's opaque directory locator."""
        ...

    @property
    def album(self) -> str:
        """Return the album's id, which no rename changes."""
        ...

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's finished parts, ordered by index."""
        ...

    # None is the documented "read cleanly" contract: there is no fault.
    @property
    def fault(self) -> str | None:
        """Return why the last read failed, or ``None`` when it succeeded."""
        ...


@final
class AlbumShelf:
    """A catalog album read live, so a track finished mid-play is there next pick.

    Playback never hears that a track was made: it reads the manifest each
    time it chooses, and a creation writing into the album is invisible to it
    except through what the manifest holds. Two failures are told apart. An
    album deleted underneath is gone: an empty contributor, and once it has
    played :attr:`fault` says it is gone. A manifest that cannot be read right
    now -- a permission change, a file mid-replace -- is a fault, not an empty
    album: the shelf keeps serving the parts it last read, so playback carries
    on, and :attr:`fault` names the album and the error until a read succeeds
    again.
    """

    __slots__ = ("_album", "_fault", "_last")
    _album: Album
    _last: tuple[Part, ...]
    _fault: str | None  # None while the last read succeeded

    def __new__(cls, album: Album) -> Self:
        """Create a live shelf over ``album``."""
        self = super().__new__(cls)
        self._album = album
        self._last = ()
        self._fault = None
        return self

    @property
    def locator(self) -> str:
        """Return the album's opaque directory locator."""
        return self._album.locator

    @property
    def album(self) -> str:
        """Return the album's id, which no rename changes."""
        return self._album.id.value

    # None is the documented "read cleanly" contract: there is no fault.
    @property
    def fault(self) -> str | None:
        """Return why the last read failed, or ``None`` when it succeeded."""
        return self._fault

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's finished parts as the manifest holds them now."""
        try:
            self._last = self._album.ready_parts()
        except AlbumNotFoundError as exc:
            self._gone(exc)
            return self._last
        except (OSError, ValueError) as exc:
            fault = f"could not read album {self._album.id.value}: {self._cause(exc)}"
            # With nothing read before, there is nothing to keep playing.
            self._note(fault if self._last else f"{fault}; no parts read yet")
            return self._last
        self._note(None)
        return self._last

    def _gone(self, exc: AlbumNotFoundError) -> None:
        """Record that the album's folder is gone; nothing is left to play.

        An album that was playing, or was being reported, gets a fault, so
        ``music status`` says why its music stopped. One never read is only
        skipped: it never played, and a selection names what it can play. One
        deleted on request leaves without a fault.
        """
        album_id = self._album.id.value
        if self._album.is_deleted:
            self._last = ()
            self._fault = None
        elif self._last or self._fault is not None:
            self._last = ()
            self._note(f"album {album_id} is gone: {exc}")
        else:
            logger.warning("skipping missing album %s: %s", album_id, exc)

    @staticmethod
    def _cause(exc: OSError | ValueError) -> str:
        """Return why a read failed, without the file path an ``OSError`` carries.

        The fault reaches clients in ``music status``, which must not show where
        the daemon keeps its files.
        """
        if isinstance(exc, OSError) and exc.strerror:
            return f"[Errno {exc.errno}] {exc.strerror}"
        return str(exc)

    # None records a clean read.
    def _note(self, fault: str | None) -> None:
        """Record the latest read's fault, logging only when it changes.

        Every pick and status poll reads again, so a standing fault is logged
        once, not once per read; a recovery is logged once too.
        """
        if fault != self._fault:
            if fault is None:
                logger.info("album %s reads again", self._album.id.value)
            elif self._last:
                logger.error("%s; playing the parts last read", fault)
            else:
                logger.error("%s", fault)
        self._fault = fault

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AlbumShelf):
            return NotImplemented
        return self._album == other._album

    def __hash__(self) -> int:
        return hash((AlbumShelf, self._album))

    def __repr__(self) -> str:
        return f"AlbumShelf({self._album!r})"


@final
@dataclass(frozen=True, slots=True)
class FixedShelf:
    """A shelf whose parts never change -- a known set, as tests and tools give."""

    locator: str
    parts: tuple[Part, ...]

    @property
    def album(self) -> str:
        """Return the locator: a fixed set has no other name."""
        return self.locator

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the fixed parts."""
        return self.parts

    # None is the documented "read cleanly" contract: a fixed set never fails.
    @property
    def fault(self) -> str | None:
        """Return ``None``: fixed parts are never read from disk."""
        return None
