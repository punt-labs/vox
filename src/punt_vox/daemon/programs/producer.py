"""The per-format generation seam: author one spec into one ready Part.

``Producer`` is the boundary between a creation's attempts at a track and the
format-specific generation call (ElevenLabs music, later dialogue and
narration). It raises one of three error types (``producer_errors``) so the
attempts decide cleanly: a refused prompt (bad prompt / ToS) becomes
``ProducerBadInputError`` and fails the track at once; a transient one
(429 / 5xx / timeout) becomes ``ProducerTransientError`` and is tried again,
up to the attempt limit; and a provider-wide one (rejected or missing key, host
misconfiguration, an empty plan) becomes ``ProducerUnavailableError``, which
fails no track -- every track would meet it -- and stops the creation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, final

from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.part_tags import PartTags

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["PartSpec", "Producer"]


@final
@dataclass(frozen=True, slots=True)
class PartSpec:
    """The authored input for producing one Part: prompt, index, and ID3 tags.

    ``prompt`` drives generation; ``tags`` is the player-facing metadata the
    Producer writes onto the mp3 once the audio lands (title, album, genre, and
    track position), authored where the variation clause is known.
    """

    prompt: str
    index: int
    tags: PartTags


class Producer(Protocol):
    """Author-to-audio backend for one Part (single-method strategy, PY-DP-11)."""

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        """Generate the Part's audio into ``target`` and return the ready Part.

        Raises:
            ProducerBadInputError: a refused prompt (bad_prompt / ToS).
            ProducerUnavailableError: no track can be made (key / host / plan).
            ProducerTransientError: a transient error (429 / quota / 5xx / timeout).
        """
        ...
