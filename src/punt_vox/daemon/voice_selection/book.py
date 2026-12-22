"""Every voice choice the daemon holds: one per repo, and a machine default."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.core.voice_choice import VoiceChoice
    from punt_vox.daemon.voice_selection.cascade import VoiceCascade

__all__ = ["SelectionBook"]


@final
class SelectionBook:
    """The machine default plus each repo's own choice; never changed in place.

    A repo with no choice of its own reads the machine default. A change is a
    new book, so a caller keeps the old one when writing the new one fails.
    Every choice a book holds has a provider the caller has checked against the
    credentials of the moment; :meth:`replacing_lost` brings it back to that.
    """

    __slots__ = ("_default", "_repos")

    _default: VoiceChoice | None  # None: no default has been computed yet.
    _repos: Mapping[str, VoiceChoice]

    def __new__(
        cls,
        default: VoiceChoice | None = None,  # None: nothing is held.
        repos: Mapping[str, VoiceChoice] | None = None,  # None: no repo has its own.
    ) -> Self:
        """Create a book holding *default* and each repo's choice in *repos*."""
        self = super().__new__(cls)
        self._default = default
        self._repos = dict(repos or {})
        return self

    @property
    def default(self) -> VoiceChoice | None:  # None: no default yet.
        """Return the machine default, or ``None`` before the first is computed."""
        return self._default

    @property
    def repos(self) -> Mapping[str, VoiceChoice]:
        """Return each repo's own choice, keyed by repo root."""
        return self._repos

    @property
    def is_empty(self) -> bool:
        """Return whether the book holds no choice at all."""
        return self._default is None and not self._repos

    def effective(self, repo: str | None) -> VoiceChoice | None:  # None: nothing held.
        """Return the choice a request for *repo* acts on.

        A repo's own choice, else the machine default; ``None`` repo is the
        machine default itself.
        """
        if repo is not None and repo in self._repos:
            return self._repos[repo]
        return self._default

    def in_force(self, repo: str | None) -> VoiceChoice:
        """Return the choice a request for *repo* acts on.

        Raises:
            LookupError: If the book holds no default for the repo to fall to.
        """
        if (choice := self.effective(repo)) is None:
            msg = "no voice choice is held"
            raise LookupError(msg)
        return choice

    def with_choice(self, repo: str | None, choice: VoiceChoice) -> Self:
        """Return a book holding *choice* for *repo*, or as the default for ``None``."""
        if repo is None:
            return type(self)(choice, self._repos)
        return type(self)(self._default, {**self._repos, repo: choice})

    def is_lost(self, repo: str | None, creds: frozenset[str]) -> bool:
        """Return whether the choice a request for *repo* acts on lost its provider."""
        held = self.effective(repo)
        return held is not None and held.provider not in creds

    def replacing_lost(self, creds: frozenset[str], cascade: VoiceCascade) -> Self:
        """Return a book where each choice whose provider lost credentials is replaced.

        A lost default becomes the cascade's default; a lost repo choice is
        dropped, so the repo follows the default again. A default that kept
        its credentials is kept, and the cascade is not asked (it fetches
        rosters), so an outage there cannot fault a request needing no new
        default. With no default left and nothing usable the book is empty.
        """
        held = self._all()
        survivors = self._surviving(held, creds)
        if len(survivors) == len(held):
            return self
        fallback = survivors.get(None) or cascade.default(creds)
        return type(self)() if fallback is None else self._from_all(survivors, fallback)

    @staticmethod
    def _surviving(
        held: dict[str | None, VoiceChoice], creds: frozenset[str]
    ) -> dict[str | None, VoiceChoice]:
        """Return the choices of *held* whose provider still has credentials."""
        return {k: c for k, c in held.items() if c.provider in creds}

    @classmethod
    def _from_all(
        cls, held: dict[str | None, VoiceChoice], fallback: VoiceChoice
    ) -> Self:
        """Return the book holding *held*, with *fallback* as default if it has none."""
        repos = {repo: c for repo, c in held.items() if repo is not None}
        return cls(held.get(None, fallback), repos)

    def _all(self) -> dict[str | None, VoiceChoice]:
        """Return every held choice, the default under the key ``None``."""
        held: dict[str | None, VoiceChoice] = {}
        if self._default is not None:
            held[None] = self._default
        held.update(self._repos.items())
        return held

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SelectionBook):
            return NotImplemented
        return (self._default, self._repos) == (other._default, other._repos)

    def __hash__(self) -> int:
        return hash((SelectionBook, self._default, frozenset(self._repos.items())))

    def __repr__(self) -> str:
        return f"SelectionBook(default={self._default!r}, repos={self._repos!r})"
