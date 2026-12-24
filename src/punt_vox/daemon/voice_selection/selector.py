"""The voice choices the daemon holds, and the requests that change them."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.daemon.voice_selection.cascade import VoiceCascade
from punt_vox.daemon.voice_selection.catalogue import ProviderCatalogue
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.store import SelectionStore
from punt_vox.daemon.voice_selection.stored_choices import StoredChoices

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import VoiceSelection, VoiceTriple
    from punt_vox.core.voice_catalogue import VoiceCatalogue
    from punt_vox.daemon.voice_selection.book import SelectionBook

__all__ = ["VoiceSelector"]


@final
class VoiceSelector:
    """Serialize changes to the desired selection and check readiness separately.

    A failed write leaves the held book unchanged. A credential failure
    leaves every explicit choice intact, including choices in other repos.
    Only a computed machine default may follow the available providers.
    """

    __slots__ = ("_cascade", "_live", "_lock")
    _cascade: VoiceCascade
    _live: StoredChoices
    _lock: threading.Lock

    def __new__(cls, catalogue: VoiceCatalogue, store: SelectionStore) -> Self:
        """Create a selector that has not yet read its store."""
        self = super().__new__(cls)
        self._cascade = VoiceCascade(catalogue)
        self._live = StoredChoices(catalogue, store)
        self._lock = threading.Lock()
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the selector over this machine's providers and daemon store."""
        return cls(ProviderCatalogue.installed(), SelectionStore.installed())

    def saved_for(self, repo: str | None) -> VoiceTriple | None:
        """Read saved defaults for an override without probing another provider."""
        root = SelectionRequest(repo=repo).root
        with self._lock:
            return self._live.loaded().effective(root)

    def held_for(self, repo: str | None) -> VoiceSelection:
        """Read the selection and readiness for one speech request."""
        with self._lock:
            return self._answer(
                VoiceRequest(SelectionRequest(repo=repo)), self._live.loaded()
            )

    def select(self, request: VoiceRequest) -> VoiceSelection:
        """Apply one request, checking only the requested repo or its default."""
        with self._lock:
            return self._answer(request, self._live.loaded())

    def check_replacement(self, choice: VoiceTriple) -> None:
        """Check a one-request choice without applying a selection transition."""
        with self._lock:
            self._cascade.check_replacement(choice)

    def _answer(self, request: VoiceRequest, book: SelectionBook) -> VoiceSelection:
        creds = self._live.credentials()
        current = book.effective(request.repo)
        if current is None:
            return self._default(request, creds)
        if not request.switches_from(current):
            return self._checked(request, current, creds)
        return self._apply(request, current, creds, reselected=False)

    def _checked(
        self, request: VoiceRequest, current: VoiceTriple, creds: frozenset[str]
    ) -> VoiceSelection:
        refusal = self._live.refusal(current, request)
        if refusal is None:
            return self._apply(request, current, creds, reselected=False)
        if not self._live.loaded().may_reselect(request.repo):
            return refusal
        return self._default(request, creds, refusal)

    def _default(
        self,
        request: VoiceRequest,
        creds: frozenset[str],
        refusal: VoiceSelection | None = None,
    ) -> VoiceSelection:
        default = self._cascade.default(creds, refusal)
        self._live.commit(self._live.loaded().computed(default.triple))
        if default.triple is None:
            return default
        return self._apply(
            request, default.triple, creds, reselected=refusal is not None
        )

    def _apply(
        self,
        request: VoiceRequest,
        current: VoiceTriple,
        creds: frozenset[str],
        *,
        reselected: bool,
    ) -> VoiceSelection:
        transition = request.transition(self._cascade, current, creds)
        self._live.commit(transition.applied_to(self._live.loaded(), request.repo))
        return transition.reply(reselected=reselected)
