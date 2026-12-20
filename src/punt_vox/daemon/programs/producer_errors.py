"""The errors a Producer raises, one per way a track can fail to be made."""

from __future__ import annotations

__all__ = [
    "ProducerBadInputError",
    "ProducerTransientError",
    "ProducerUnavailableError",
]


class ProducerBadInputError(Exception):
    """A refused prompt -- retrying it will not help, and the prompt is the fault."""


class ProducerUnavailableError(Exception):
    """The provider cannot make any track now: a key, the host, or the plan.

    Not the prompt's fault, so no track is recorded failed; a later creation
    makes the tracks once the cause is fixed.
    """


class ProducerTransientError(Exception):
    """A transient generation error -- a later retry may succeed."""
