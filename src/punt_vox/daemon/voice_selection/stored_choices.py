"""The stored choices the catalogue still backs, and those dropped for lost keys."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.provider_errors import ProviderUnavailableError
from punt_vox.core.voice_choice import UnbackedChoiceError, VoiceChoice
from punt_vox.daemon.voice_selection.book import SelectionBook

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import VoiceTriple
    from punt_vox.core.voice_catalogue import VoiceCatalogue

__all__ = ["LoadedSelection", "StoredChoices", "UnmetCredentials"]

logger = logging.getLogger(__name__)


@final
class LoadedSelection:
    """A book read from the store, and which entries were dropped from it.

    An entry is dropped as lost when its provider lost its credentials: the
    selector then chooses again and the reply says so. Entries are named as
    the store names them: the machine default as ``None``, a repo by its root.
    """

    __slots__ = ("_book", "_lost", "_told")

    _book: SelectionBook
    _lost: frozenset[str | None]
    _told: frozenset[str | None]  # the requesters already told of the loss.

    def __new__(
        cls,
        book: SelectionBook,
        lost: frozenset[str | None],
        told: frozenset[str | None] = frozenset(),
    ) -> Self:
        """Create the selection holding *book*, from which *lost* were dropped.

        *told* names the requesters (a repo, or ``None`` for a request naming
        none) that were already told of the loss.
        """
        self = super().__new__(cls)
        self._book = book
        self._lost = lost
        self._told = told
        return self

    @property
    def book(self) -> SelectionBook:
        """Return the choices that were kept."""
        return self._book

    @property
    def has_lost(self) -> bool:
        """Return whether any entry was dropped as lost."""
        return bool(self._lost)

    def lost_for(self, repo: str | None) -> bool:
        """Return whether *repo* is yet to be told its entry was dropped.

        A repo with an entry of its own (kept or dropped) acts on it; any
        other repo, like ``None``, acts on the machine default. Each repo is
        told once, whichever repo asked before it.
        """
        if repo in self._told:
            return False
        has_own = repo in self._book.repos or repo in self._lost
        return (repo if has_own else None) in self._lost

    def told(self, repo: str | None) -> LoadedSelection:
        """Return this selection once *repo* has been told what was dropped."""
        return LoadedSelection(self._book, self._lost, self._told | {repo})


@final
class StoredChoices:
    """The triples a store file names, checked against the catalogue of the moment."""

    __slots__ = ("_catalogue", "_creds", "_name")

    _catalogue: VoiceCatalogue
    _creds: frozenset[str]
    _name: str

    def __new__(cls, catalogue: VoiceCatalogue, name: str) -> Self:
        """Create the check of the file called *name* against *catalogue* now."""
        self = super().__new__(cls)
        self._catalogue = catalogue
        self._creds = catalogue.credentialed()
        self._name = name
        return self

    def loaded(self, entries: dict[str | None, VoiceTriple]) -> LoadedSelection:
        """Return the entries the catalogue backs, as a book, and those dropped.

        An entry whose provider lost its credentials, by the credential check or
        by the provider gate refusing the roster fetch, is dropped as lost. One
        the catalogue answered no to is dropped without that record. Any other
        fault propagates.
        """
        kept: dict[str | None, VoiceChoice] = {}
        lost: set[str | None] = set()
        for key, triple in entries.items():
            try:
                kept[key] = self._backed(triple)
            except UnbackedChoiceError as exc:
                self._dropped(key, exc)
            except ProviderUnavailableError as exc:
                lost.add(key)
                self._dropped(key, exc)
        repos = {repo: choice for repo, choice in kept.items() if repo is not None}
        return LoadedSelection(SelectionBook(kept.get(None), repos), frozenset(lost))

    def _backed(self, triple: VoiceTriple) -> VoiceChoice:
        if triple.provider not in self._creds:
            raise ProviderUnavailableError.missing(
                triple.provider, UnmetCredentials(self._catalogue)
            )
        return VoiceChoice.from_triple(self._catalogue, triple)

    def _dropped(self, key: str | None, why: object) -> None:
        where = "default" if key is None else key
        logger.warning(
            "dropping stored voice choice for %r in %s: %s", where, self._name, why
        )


@final
class UnmetCredentials:
    """The credential requirement in the words the catalogue gives for it."""

    __slots__ = ("_catalogue",)

    _catalogue: VoiceCatalogue

    def __new__(cls, catalogue: VoiceCatalogue) -> Self:
        """Adapt *catalogue* to say why a provider cannot run here."""
        self = super().__new__(cls)
        self._catalogue = catalogue
        return self

    def unmet_message(self, provider: str) -> str:
        """Return what *provider* lacks to run here."""
        return self._catalogue.unmet_reason(provider)
