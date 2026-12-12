r"""The Part value object, its lifecycle status, and the failed-Part map.

Realises the Z ``[PART]`` basic type together with the ``PartStatus`` free type
and the ``failedParts : PART \pfun REASON`` finite map. The resolved surface
reference behind ``playlist:2`` lives in ``identifiers`` as
:class:`PartRef`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

__all__ = ["Part", "PartStatus"]


class PartStatus(StrEnum):
    """The lifecycle status of a stored Part (Z free type ``PartStatus``).

    Only ``READY`` and ``FAILED`` are ever written -- atomic delivery hides
    ``PENDING``/``GENERATING``; the two in-flight statuses are declared now so
    the spoken formats promote them to stored per-Part state without a
    signature change.
    """

    PENDING = "pending"
    GENERATING = "generating"
    READY = "ready"
    FAILED = "failed"


class Part:
    """A stored, playable unit of a Program (Z ``[PART]``) with its intrinsic index.

    ``identity`` is the opaque content-addressed identifier (the saved-audio
    file token); ``index`` is the 1-based manifest position assigned once at
    record time and never reused -- the stable basis for ``playlist:2``
    addressing across daemon restarts and across processes. Identity is the
    ``identity`` alone: two Parts naming the same audio are equal, so a pool
    modelled as a ``frozenset[Part]`` dedups by audio, faithful to the Z ``pool``.
    """

    __slots__ = ("_identity", "_index")
    _identity: str
    _index: int

    def __new__(cls, identity: str, index: int) -> Self:
        """Create a part.

        Raises:
            ValueError: If identity is empty or index is less than one.
        """
        if not identity:
            msg = "part identity must be non-empty"
            raise ValueError(msg)
        if index < 1:
            msg = f"part index must be >= 1, got {index}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._identity = identity
        self._index = index
        return self

    @property
    def identity(self) -> str:
        """Return the opaque content-addressed identifier."""
        return self._identity

    @property
    def index(self) -> int:
        """Return the 1-based intrinsic manifest index."""
        return self._index

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Part):
            return NotImplemented
        return self._identity == other._identity

    def __hash__(self) -> int:
        return hash((Part, self._identity))

    def __repr__(self) -> str:
        return f"Part(identity={self._identity!r}, index={self._index})"
