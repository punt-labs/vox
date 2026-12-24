"""Durable voice preferences, independent of the credentials available today."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.voice_selection import VoiceTriple

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["SelectionBook"]


@final
@dataclass(frozen=True, slots=True)
class SelectionBook:
    """Record one machine default and the repos that made their own choice.

    Only a machine default known to have been computed may be replaced
    automatically. An unmarked choice gives no permission to change provider.
    """

    default: VoiceTriple | None = None
    repos: Mapping[str, VoiceTriple] = field(
        default_factory=dict[str, VoiceTriple], hash=False
    )
    automatic: bool = False

    @property
    def is_empty(self) -> bool:
        """Return whether there are no choices to persist."""
        return self.default is None and not self.repos

    def effective(self, repo: str | None) -> VoiceTriple | None:
        """Return the requested triple, even while speech is unavailable."""
        return self.default if repo is None else self.repos.get(repo, self.default)

    def may_reselect(self, repo: str | None) -> bool:
        """Allow fallback only when this request uses a computed default."""
        return self.automatic and repo not in self.repos

    def computed(self, default: VoiceTriple | None) -> Self:
        """Replace only the automatic default, preserving every repo's choice."""
        return type(self)(default, self.repos, automatic=default is not None)

    def to_record(self) -> dict[str, object]:
        """Serialize intent, including the authority to recompute the default."""
        return {
            "default": None if self.default is None else self.default.to_record(),
            "repos": [{"repo": r, **c.to_record()} for r, c in self.repos.items()],
            "automatic": self.automatic,
        }

    def with_choice(self, repo: str | None, choice: VoiceTriple) -> Self:
        """Pin an accepted selection even when it equals the inherited value."""
        if repo is None:
            return replace(self, default=choice, automatic=False)
        return replace(self, repos={**self.repos, repo: choice})
