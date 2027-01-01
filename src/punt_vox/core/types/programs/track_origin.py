"""The record of how a track was made: its script, its model and what asked for it.

Every field may be unknown: a text is then ``""`` and a number is ``0``. What is
not known is left out wherever the record is written or shown, never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["NO_ORIGIN", "NO_SOURCE", "BasedOn", "TrackOrigin"]


@final
@dataclass(frozen=True, slots=True)
class BasedOn:
    """The album, or the one track of it, that new music was based on.

    ``album`` and ``title`` are the names at the time, so the record still reads
    well once the source is renamed or removed.
    """

    id: str = ""
    album: str = ""
    track: int = 0  # the track's number in its album; 0: the album as a whole
    title: str = ""

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse a source.

        Raises:
            ValueError: If a field has the wrong type.
        """
        return cls(
            obj.opt_str("id") or "",
            obj.opt_str("album") or "",
            obj.opt_int("track") or 0,
            obj.opt_str("title") or "",
        )

    def to_wire(self) -> dict[str, object]:
        """Return the fields that are known."""
        fields: dict[str, object] = {
            "id": self.id,
            "album": self.album,
            "track": self.track,
            "title": self.title,
        }
        return {key: value for key, value in fields.items() if value}

    @property
    def is_known(self) -> bool:
        """Return whether there is a source at all."""
        return self != NO_SOURCE

    def display(self) -> str:
        """Return the source as text: ``Dawn Patrol (1a2b3c), track 3 "Dawn"``."""
        album = f"{self.album} ({self.id})" if self.album else self.id
        track = f", track {self.track}" if self.track else ""
        title = f' "{self.title}"' if self.title else ""
        return f"{album}{track}{title}"


NO_SOURCE: Final = BasedOn()
"""The source of music that was based on nothing in the library."""


@final
@dataclass(frozen=True, slots=True)
class TrackOrigin:
    """How a track was made, apart from its own prompt.

    The tracks of one creation share it. ``style`` and ``mood`` are what was asked
    for, so each is empty where the album's own tag is a stand-in.
    """

    base_prompt: str = ""
    style: str = ""
    mood: str = ""
    model: str = ""
    date: str = ""  # when the request was accepted, in UTC: 2026-12-31T16:54:00Z
    user_request: str = ""  # what the user asked for, in their own words
    based_on: BasedOn = NO_SOURCE

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Parse a record.

        Raises:
            ValueError: If a field has the wrong type.
        """
        return cls(
            base_prompt=obj.opt_str("base_prompt") or "",
            style=obj.opt_str("style") or "",
            mood=obj.opt_str("mood") or "",
            model=obj.opt_str("model") or "",
            date=obj.opt_str("date") or "",
            user_request=obj.opt_str("user_request") or "",
            based_on=obj.opt_built("based_on", BasedOn.from_wire) or NO_SOURCE,
        )

    def to_wire(self) -> dict[str, object]:
        """Return the fields that are known."""
        fields: dict[str, object] = {
            "base_prompt": self.base_prompt,
            "style": self.style,
            "mood": self.mood,
            "model": self.model,
            "date": self.date,
            "user_request": self.user_request,
            "based_on": self.based_on.to_wire(),
        }
        return {key: value for key, value in fields.items() if value}

    @property
    def is_known(self) -> bool:
        """Return whether anything is known of how the track was made."""
        return self != NO_ORIGIN

    def display_lines(self) -> tuple[str, ...]:
        """Return a ``name: value`` text for each field that is known."""
        fields = {
            "request": self.user_request,
            "based on": self.based_on.display(),
            "style": self.style,
            "mood": self.mood,
            "model": self.model,
            "date": self.date,
            "base prompt": self.base_prompt,
        }
        return tuple(f"{name}: {value}" for name, value in fields.items() if value)


NO_ORIGIN: Final = TrackOrigin()
"""The record of a track that has none."""
