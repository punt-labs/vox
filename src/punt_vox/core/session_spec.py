"""``SessionSpec`` -- what a client adds to a speech request before it is sent.

A client names no provider, model or voice: the daemon holds that choice and
fills what a request leaves unset (see ``SpeechDefaults`` in the daemon). The
client adds the two things only it knows: the root of the repo it speaks for,
which is the key the daemon holds that repo's choice under, and the session's
vibe tags.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Self, final

from punt_vox.core.dirs import find_repo_root
from punt_vox.core.types.synthesis import SynthesisSpec

__all__ = ["SessionSpec"]


@final
class SessionSpec:
    """Stamp a :class:`SynthesisSpec` with its repo and the session's vibe tags."""

    __slots__ = ("_repo", "_vibe_tags")
    _repo: str | None
    _vibe_tags: str | None

    def __new__(
        cls,
        vibe_tags: str | None,  # unset: the session has no expressive tags
        repo: str | None = None,  # unset: outside a repo, the machine default
    ) -> Self:
        """Create a session spec for *repo* carrying *vibe_tags*."""
        self = super().__new__(cls)
        self._repo = repo
        self._vibe_tags = vibe_tags
        return self

    @classmethod
    def for_cwd(cls, vibe_tags: str | None) -> Self:
        """Return a session spec for the repo the process runs in."""
        return cls.working_in(Path.cwd(), vibe_tags)

    @classmethod
    def working_in(cls, directory: Path, vibe_tags: str | None) -> Self:
        """Return a session spec for the repo enclosing *directory*."""
        root = find_repo_root(directory)
        return cls(vibe_tags, None if root is None else str(root))

    def fill(self, override: SynthesisSpec) -> SynthesisSpec:
        """Return *override* with its repo set and unset vibe tags taken from here.

        A field the caller set wins; provider, model and voice are left as the
        caller gave them, for the daemon to fill.
        """
        vibe_tags = (
            self._vibe_tags if override.vibe_tags is None else override.vibe_tags
        )
        return replace(override, repo=self._repo, vibe_tags=vibe_tags)
