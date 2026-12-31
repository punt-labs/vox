"""Shared music-pool prompt value object -- importable by client and daemon alike.

Genre understanding lives in the calling agent (an LLM), never in vox. The agent
authors a base prompt plus one literal, genre-accurate variation per pool slot
and hands them to voxd; vox composes ``base + variation[i]`` for track ``i`` and
pipes the string to the provider. vox holds no prompt text of its own: a
creation with no prompts is refused, never filled with a generic one.

This module is dependency-free (stdlib only) so the lightweight ``client`` layer
can bundle prompts into a :class:`PromptSet` without importing the daemon's
music subsystem.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar, Self, cast

__all__ = ["POOL_SIZE", "PromptSet"]

POOL_SIZE = 12


@dataclass(frozen=True, slots=True)
class PromptSet:
    """A pool's generation prompts: an agent base plus per-track variations.

    ``variations`` is empty for a one-track set (the track uses ``base``) and
    holds ``POOL_SIZE`` entries for an agent set (track ``i`` uses variation
    ``i``).
    """

    MAX_CHARS: ClassVar[int] = 4000
    """The longest base or variation text. Each composed prompt is kept in its
    album's manifest, which the reader refuses past 1 MiB, so one oversized
    prompt would make the whole album unreadable."""

    base: str
    variations: tuple[str, ...]

    @classmethod
    def from_wire(cls, msg: object) -> Self | None:
        """Return the agent's prompt set parsed from a wire message, or None.

        A missing, JSON-null, or empty ``base_prompt`` (or ``variations``) is
        normalised to ``None`` so this shares the one validation funnel in
        :meth:`from_tool_args` (DRY): variations without a base raise, both absent
        is ``None`` (which a creation refuses), and a null base never seeds
        garbage.

        Reject a non-object payload with ``ValueError`` -- valid JSON that is a
        list, string, or number (``echo '[1,2]' | vox music create``) would
        otherwise fail ``.get`` with an ``AttributeError``. The parameter is
        ``object`` so this owns the type check at the wire boundary rather than
        trusting the caller's ``json.loads`` result.

        Raises:
            ValueError: If the payload is not a mapping or the base prompt is not text.
        """
        if not isinstance(msg, Mapping):
            detail = "a script must be a JSON object with a base_prompt"
            raise ValueError(detail)
        # isinstance narrows to Mapping[Unknown, Unknown]; restore the wire shape.
        mapping = cast("Mapping[str, object]", msg)
        # Match voxd's wire rule (WireMessage.optional_str): a PRESENT base_prompt must
        # be a string -- reject a numeric/other JSON value rather than
        # str()-coercing it. An absent base (None/missing) stays None.
        raw_base = mapping.get("base_prompt")
        if raw_base is not None and not isinstance(raw_base, str):
            detail = "base_prompt must be a string"
            raise ValueError(detail)
        variations = cls._wire_variations(mapping.get("variations"))
        return cls.from_tool_args(raw_base or None, variations)

    @staticmethod
    def _wire_variations(raw: object) -> list[str] | None:
        """Return the wire ``variations`` as strings, or None when absent.

        A null or empty value is absent (None). Any other type is rejected, for the
        list as for its entries (voxd's wire rule -- no str() coercion).
        """
        if raw is None or raw == []:
            return None
        if not isinstance(raw, list):
            detail = "variations must be a list of strings"
            raise ValueError(detail)
        items = cast("list[object]", raw)
        if not all(isinstance(v, str) for v in items):
            detail = "every variation must be a string"
            raise ValueError(detail)
        return cast("list[str]", items)

    @classmethod
    def from_tool_args(
        cls, base_prompt: str | None, variations: list[str] | None
    ) -> Self | None:
        """Build a prompt set from the MCP tool's args, or None when both unset.

        A base alone makes one track; with ``variations`` it makes one for each.
        Raises ``ValueError`` on a malformed shape, so the tool surfaces the error at
        the MCP boundary rather than the daemon.
        """
        if base_prompt is None and not variations:
            return None
        if not variations:
            return cls.single(base_prompt or "")
        return cls.from_agent(base_prompt or "", variations)

    @classmethod
    def from_agent(cls, base: str, variations: Sequence[str]) -> Self:
        """Build a validated agent prompt set: a base plus ``POOL_SIZE`` variations.

        Raise ``ValueError`` on any shape the agent got wrong -- an empty base, a
        wrong variation count, or a blank variation -- so the tool surfaces a
        clear message rather than silently generating a degenerate pool.

        Raises:
            ValueError: If the base or variants are empty, or the variant count is
                wrong.
        """
        clean_base = base.strip()
        if not clean_base:
            msg = "base_prompt must be a non-empty string"
            raise ValueError(msg)
        cleaned = tuple(v.strip() for v in variations)
        if len(cleaned) != POOL_SIZE:
            msg = f"variations must be exactly {POOL_SIZE} entries, got {len(cleaned)}"
            raise ValueError(msg)
        if any(not v for v in cleaned):
            msg = "every variation must be a non-empty string"
            raise ValueError(msg)
        cls._require_short_all(clean_base, cleaned)
        return cls(base=clean_base, variations=cleaned)

    @classmethod
    def _require_short_all(cls, base: str, variations: tuple[str, ...]) -> None:
        """Raise ``ValueError`` naming the first prompt that is too long."""
        labelled = [("base_prompt", base)]
        labelled += [(f"variation {n}", v) for n, v in enumerate(variations, start=1)]
        for label, text in labelled:
            cls._require_short(label, text)

    @classmethod
    def _require_short(cls, label: str, text: str) -> None:
        """Raise ``ValueError`` when ``text`` is longer than a prompt may be."""
        if len(text) > cls.MAX_CHARS:
            msg = (
                f"{label} is too long: {len(text)} characters, at most {cls.MAX_CHARS}"
            )
            raise ValueError(msg)

    @classmethod
    def single(cls, prompt: str) -> Self:
        """Return a one-track set: the verbatim prompt as base, no variations.

        Raises:
            ValueError: If prompt is blank or too long.
        """
        clean = prompt.strip()
        if not clean:
            msg = "base_prompt must be a non-empty string"
            raise ValueError(msg)
        cls._require_short("base_prompt", clean)
        return cls(base=clean, variations=())

    @property
    def track_count(self) -> int:
        """Return how many tracks the script asks for: one for a base alone."""
        return max(1, len(self.variations))

    def prompt_for(self, index: int) -> str:
        """Return the final prompt for track ``index``.

        A one-track set (no variations) returns ``base``. An agent
        set composes ``base`` with the ``index``-th variation so the pool spans
        the agent's genre-accurate descriptions.
        """
        if not self.variations:
            return self.base
        return f"{self.base} {self.variations[index % len(self.variations)]}"
