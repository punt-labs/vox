"""The voice choices the daemon holds, and the requests that change them."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.daemon.voice_selection.cascade import VoiceCascade
from punt_vox.daemon.voice_selection.catalogue import ProviderCatalogue
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.store import SelectionStore

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import VoiceSelection
    from punt_vox.core.voice_catalogue import VoiceCatalogue
    from punt_vox.daemon.voice_selection.book import SelectionBook
    from punt_vox.daemon.voice_selection.stored_choices import LoadedSelection

__all__ = ["VoiceSelector"]


@final
class VoiceSelector:
    """Hold one coherent choice per repo and a machine default.

    Every request first reads which providers have credentials now. A held
    choice whose provider lost them is replaced, and the reply says so; with
    nothing usable the store is emptied. A repo with no choice of its own acts
    on the machine default, which the daemon computes the first time any
    request needs it and which only a request naming no repo changes. A client
    never sees an empty selection. Requests are serialized, so concurrent
    clients see one book at a time, and a book reaches memory only after it
    reached the store, so a failed write leaves the held choices as they were.
    """

    __slots__ = ("_book", "_cascade", "_catalogue", "_dropped", "_lock", "_store")

    _catalogue: VoiceCatalogue
    _store: SelectionStore
    _cascade: VoiceCascade
    _lock: threading.Lock
    _book: SelectionBook | None  # None: the store has not been read yet.
    _dropped: LoadedSelection | None  # None: the load dropped nothing.

    def __new__(cls, catalogue: VoiceCatalogue, store: SelectionStore) -> Self:
        """Create a selector that has not yet read its store."""
        self = super().__new__(cls)
        self._catalogue = catalogue
        self._store = store
        self._cascade = VoiceCascade(catalogue)
        self._lock = threading.Lock()
        self._book = None
        self._dropped = None
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the selector over this machine's providers and the daemon's store."""
        return cls(ProviderCatalogue.installed(), SelectionStore.installed())

    def held_for(self, repo: str | None) -> VoiceSelection:
        """Return the whole choice in force for *repo*, changing nothing.

        This is the read speech makes: the same code that answers a
        ``select_voice`` naming no field, so one rule decides the choice. It does
        not tell the repo of a dropped choice: speech runs unseen, so the notice
        waits for a requester that shows it.
        """
        return self._apply(VoiceRequest(SelectionRequest(repo=repo)), tell=False)

    def select(self, request: VoiceRequest) -> VoiceSelection:
        """Apply *request* and return the whole choice now in force for its repo.

        Raises:
            UnknownProviderError: If the request names an unknown provider.
            OSError: If the store cannot be read or written.
            Exception: Whatever the catalogue raises while fetching a roster;
                the held choices are then unchanged.
        """
        return self._apply(request, tell=True)

    def _apply(self, request: VoiceRequest, *, tell: bool) -> VoiceSelection:
        """Apply *request*; when *tell*, the repo's dropped-choice notice is spent."""
        with self._lock:
            creds = self._catalogue.credentialed()
            book = self._loaded()
            reselected = self._reselected(book, request.repo, creds)
            held = self._commit(book.replacing_lost(creds, self._cascade))
            reply = self._answer(request, held, creds, reselected=reselected)
            if tell and self._dropped is not None:  # only a faulted request skips it.
                self._dropped = self._dropped.told(request.repo)
            return reply

    def _answer(
        self,
        request: VoiceRequest,
        book: SelectionBook,
        creds: frozenset[str],
        *,
        reselected: bool,
    ) -> VoiceSelection:
        """Apply *request* to *book*, choosing the machine default first if needed."""
        if book.default is None:  # None: no default has been computed yet.
            default = self._cascade.default(creds)
            if default is None:  # None: no provider is usable.
                return self._cascade.nothing_usable(creds)
            book = self._commit(book.with_choice(None, default))
        current = book.in_force(request.repo)
        transition = request.transition(self._cascade, current, creds)
        self._commit(transition.applied_to(book, request.repo))
        return transition.reply(reselected=reselected)

    def _reselected(
        self, book: SelectionBook, repo: str | None, creds: frozenset[str]
    ) -> bool:
        """Return whether the entry a request for *repo* acts on was lost."""
        if book.is_lost(repo, creds):
            return True
        return self._dropped is not None and self._dropped.lost_for(repo)

    def _loaded(self) -> SelectionBook:
        """Return the held book, reading the store on first use.

        An entry the load dropped because its provider lost its credentials is
        dropped from the file too, and each repo's first reply reports it.
        """
        if self._book is None:
            loaded = self._store.load(self._catalogue)
            if loaded.has_lost:
                self._store.save(loaded.book)
                self._dropped = loaded
            self._book = loaded.book
        return self._book

    def _commit(self, book: SelectionBook) -> SelectionBook:
        """Write *book* to the store, then hold it; unchanged books are not written."""
        if book != self._book:
            self._store.save(book)
            self._book = book
        return book
