"""The one voice choice the daemon holds, and the requests that change it."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.voice_selection import SelectionResult, VoiceSelection
from punt_vox.daemon.voice_selection.cascade import Transition, VoiceCascade

if TYPE_CHECKING:
    from punt_vox.core.voice_catalogue import VoiceCatalogue
    from punt_vox.core.voice_choice import VoiceChoice
    from punt_vox.daemon.voice_selection.request import VoiceRequest
    from punt_vox.daemon.voice_selection.store import SelectionStore

__all__ = ["VoiceSelector"]


@final
class VoiceSelector:
    """Hold at most one coherent choice, whose provider has working credentials.

    Every request first reads which providers have credentials now. A held
    choice whose provider lost them is replaced by the default, and the reply
    says so; with nothing usable the store is emptied. An empty store is
    resolved to the default before any request is applied, so a client never
    sees an empty selection and a refused request on an empty store still
    leaves the default stored. Requests are serialized, so concurrent clients
    see one choice at a time.
    """

    __slots__ = ("_cascade", "_catalogue", "_held", "_is_loaded", "_lock", "_store")

    _catalogue: VoiceCatalogue
    _store: SelectionStore
    _cascade: VoiceCascade
    _lock: threading.Lock
    _held: VoiceChoice | None  # None: the store is empty.
    _is_loaded: bool

    def __new__(cls, catalogue: VoiceCatalogue, store: SelectionStore) -> Self:
        """Create a selector that has not yet read its store."""
        self = super().__new__(cls)
        self._catalogue = catalogue
        self._store = store
        self._cascade = VoiceCascade(catalogue)
        self._lock = threading.Lock()
        self._held = None
        self._is_loaded = False
        return self

    def select(self, request: VoiceRequest) -> VoiceSelection:
        """Apply *request* and return the whole choice now held.

        Raises:
            ValueError: If the request names an unknown provider.
            OSError: If a provider's roster cannot be fetched or the store
                cannot be written; the held choice is then unchanged.
        """
        with self._lock:
            creds = self._catalogue.credentialed()
            reselected = self._refresh(creds)
            current = self._held_or_default(creds)
            if current is None:  # None: no provider is usable.
                return self._nothing_usable(creds)
            transition = request.transition(self._cascade, current, creds)
            self._hold(transition.choice)
            return self._reply(
                transition, reselected=reselected, is_read=request.is_read
            )

    def _refresh(self, creds: frozenset[str]) -> bool:
        """Load on first use, then replace a choice whose provider lost credentials.

        Return whether the default was chosen again.
        """
        if not self._is_loaded:
            self._held = self._store.load(self._catalogue)
            self._is_loaded = True
        held = self._held
        if held is None or held.provider in creds:
            return False
        replacement = self._cascade.default(creds)
        if replacement is None:  # None: nothing usable, so nothing is held.
            self._held = None
            self._store.clear()
            return False
        self._hold(replacement)
        return True

    def _held_or_default(self, creds: frozenset[str]) -> VoiceChoice | None:
        """Return the held choice, storing the default first when none is held."""
        if self._held is None:
            default = self._cascade.default(creds)
            if default is not None:  # None: no provider is usable.
                self._hold(default)
        return self._held

    def _hold(self, choice: VoiceChoice) -> None:
        """Keep *choice*, writing the store only when the choice changed."""
        if choice != self._held:
            self._store.save(choice)
            self._held = choice

    def _nothing_usable(self, creds: frozenset[str]) -> VoiceSelection:
        message = self._cascade.nothing_usable_message(creds)
        return VoiceSelection(
            triple=None,
            result=SelectionResult.nothing_usable,
            reselected=False,
            message=message,
        )

    @staticmethod
    def _reply(
        transition: Transition, *, reselected: bool, is_read: bool
    ) -> VoiceSelection:
        result = transition.result
        if is_read and reselected:
            result = SelectionResult.reselected
        return VoiceSelection(
            triple=transition.choice.triple(),
            result=result,
            reselected=reselected,
            message=transition.message,
        )
