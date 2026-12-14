"""The volume voxd plays music at, and what that volume does to quiet passages.

Music plays under speech and chimes, so the player starts it at a reduced
volume -- the music half of the two-tier static rebalance. mpv's volume control
is cubic: ``--volume=60`` scales every sample by 0.6 cubed, about -13.3 dB. A
fade that is audible in the file can therefore play below the silence floor,
and anything that judges silence in a track file has to judge it at the level
the listener will hear.
"""

from __future__ import annotations

import math
from typing import Final, Self, final

__all__ = ["MUSIC_VOLUME", "MusicVolume"]

# The -50 dB floor below which the levels check counts what it hears as silence.
_HEARD_SILENCE_DBFS: Final = -50.0


@final
class MusicVolume:
    """An mpv volume percentage and the gain it applies to what it plays."""

    __slots__ = ("_percent",)
    _percent: int

    def __new__(cls, percent: int) -> Self:
        """Create a volume of ``percent``, 1 to 100.

        Raises:
            ValueError: ``percent`` is outside 1 to 100.
        """
        if not 1 <= percent <= 100:
            msg = f"music volume must be 1 to 100 percent, got {percent}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._percent = percent
        return self

    @property
    def percent(self) -> int:
        """The value mpv's ``--volume`` takes."""
        return self._percent

    @property
    def gain_db(self) -> float:
        """How much quieter, in dB, music plays than its file."""
        return 20 * math.log10((self._percent / 100) ** 3)

    @property
    def silence_floor_dbfs(self) -> float:
        """The file level below which a passage plays as silence."""
        return _HEARD_SILENCE_DBFS - self.gain_db


MUSIC_VOLUME: Final = MusicVolume(60)
