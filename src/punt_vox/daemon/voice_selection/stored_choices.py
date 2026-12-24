"""Check just the requested selection without changing the saved destination."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
)
from punt_vox.core.types.voice_selection import SelectionResult, VoiceSelection
from punt_vox.core.voice_choice import UnbackedChoiceError, VoiceChoice

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import VoiceTriple
    from punt_vox.core.voice_catalogue import VoiceCatalogue
    from punt_vox.daemon.voice_selection.book import SelectionBook
    from punt_vox.daemon.voice_selection.request import VoiceRequest
    from punt_vox.daemon.voice_selection.store import SelectionStore

__all__ = ["StoredChoices", "UnmetCredentials"]


@final
class StoredChoices:
    """Cache validation separately from intent, under the selector's lock.

    A credential change invalidates the cache. A failed validation is never
    cached: the next request checks again without replaying earlier speech.
    """

    __slots__ = ("_book", "_catalogue", "_checked", "_creds", "_store")
    _book: SelectionBook | None
    _store: SelectionStore
    _catalogue: VoiceCatalogue
    _creds: frozenset[str]
    _checked: set[VoiceTriple]

    def __new__(cls, catalogue: VoiceCatalogue, store: SelectionStore) -> Self:
        """Bind the live catalogue without probing a stored provider."""
        self = super().__new__(cls)
        self._catalogue = catalogue
        self._book = None
        self._store = store
        self._creds = frozenset()
        self._checked = set()
        return self

    def loaded(self) -> SelectionBook:
        """Read the durable book once, retrying a failed load on the next call."""
        if self._book is None:
            self._book = self._store.load()
        return self._book

    def commit(self, book: SelectionBook) -> None:
        """Publish only successful writes and retire validation of old choices."""
        if book != self._book:
            self._store.save(book)
            self._book = book
            self._checked.clear()

    def credentials(self) -> frozenset[str]:
        """Refresh readiness for each new request, including after restoration."""
        creds = self._catalogue.credentialed()
        if creds != self._creds:
            self._checked.clear()
            self._creds = creds
        return creds

    def refusal(
        self, choice: VoiceTriple, request: VoiceRequest
    ) -> VoiceSelection | None:
        """Report the saved triple and a remedy when it cannot currently speak."""
        if choice.provider not in self._creds:
            missing = ProviderUnavailableError.missing(
                choice.provider, UnmetCredentials(self._catalogue)
            )
            return self._unavailable(choice, missing, request)
        if choice in self._checked:
            return None
        return self._validate(choice, request)

    def _validate(
        self, choice: VoiceTriple, request: VoiceRequest
    ) -> VoiceSelection | None:
        """Validate a selection against the roster, retaining provider refusals."""
        try:
            VoiceChoice.from_triple(self._catalogue, choice)
        except (ProviderUnavailableError, ProviderAuthError) as exc:
            return self._unavailable(choice, exc, request)
        except UnbackedChoiceError as exc:
            # A replacement goes through the normal cascade validation.
            # The retired choice itself never enters the readiness cache.
            if request.replaces_voice(choice):
                return None
            return VoiceSelection(
                choice,
                SelectionResult.empty_roster,
                reselected=False,
                message=f"Saved selection unavailable: {exc}. Check your voice choice.",
            )
        self._checked.add(choice)
        return None

    def _unavailable(
        self,
        choice: VoiceTriple,
        reason: ProviderUnavailableError | ProviderAuthError,
        request: VoiceRequest,
    ) -> VoiceSelection:
        message = str(reason)
        if not self.loaded().may_reselect(request.repo):
            message = (
                f"Saved provider {choice.provider!r} unavailable: {reason}. "
                "Restore its credentials or select another provider. "
                "Your choice is saved."
            )
        return VoiceSelection(
            choice,
            SelectionResult.no_credentials,
            reselected=False,
            message=message,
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
