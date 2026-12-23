"""Program formats and their fixed capacities (Z ``Format``, ``poolSize``)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Self

__all__ = ["Format"]


@dataclass(frozen=True, slots=True)
class _FormatTraits:
    """What a format fixes besides its wire name: capacity and surface label."""

    pool_size: int
    label: str


class Format(StrEnum):
    """One of the three Program formats (Z free type ``Format``).

    Only ``PLAYLIST`` is realised today; ``PODCAST`` and ``AUDIOBOOK`` are
    named so that ``pool_size`` and the operations branching on it are total
    from the start. The string values are the wire/JSON form.
    """

    _traits: _FormatTraits

    PLAYLIST = ("playlist", 12, "music")
    PODCAST = ("podcast", 6, "podcast")
    AUDIOBOOK = ("audiobook", 6, "audiobook")

    def __new__(cls, wire: str, pool_size: int, label: str) -> Self:
        """Bind the wire name as the value and the traits beside it."""
        self = str.__new__(cls, wire)
        self._value_ = wire
        self._traits = _FormatTraits(pool_size, label)
        return self

    @property
    def pool_size(self) -> int:
        """Return the full-pool Part count for this format (Z ``poolSize``)."""
        return self._traits.pool_size

    @property
    def label(self) -> str:
        """Return the human surface label -- ``playlist`` renders as ``music``."""
        return self._traits.label
