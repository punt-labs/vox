"""The settings requests waiting for the daemon, oldest first."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.core.types.session_settings import SettingsRequest

__all__ = ["HeldSettings"]


@final
class HeldSettings:
    """An ordered queue holding only the requests that still decide something.

    A vibe change may name part of the vibe, so a newer one does not always
    replace an older one: "auto" followed by a mood needs both, in that order.
    A request leaves the queue only when a newer one overwrites every field it
    writes. The queue stays short because the fields are few.

    Not thread-safe: the owner holds its own lock around every call.
    """

    __slots__ = ("_requests",)

    _requests: list[SettingsRequest]

    def __new__(cls) -> Self:
        """Create an empty queue."""
        self = super().__new__(cls)
        self._requests = []
        return self

    def __len__(self) -> int:
        """Return how many requests are held."""
        return len(self._requests)

    def add(self, request: SettingsRequest) -> None:
        """Hold *request* last, dropping those it overwrites."""
        self.settle(request)
        self._requests.append(request)

    def settle(self, request: SettingsRequest) -> None:
        """Drop the held requests that a landed or newer *request* overwrites."""
        self._requests = [r for r in self._requests if not request.supersedes(r)]

    def discard(self, request: SettingsRequest) -> None:
        """Stop holding exactly *request*, if it is still held."""
        self._requests = [r for r in self._requests if r is not request]

    def before(self, request: SettingsRequest) -> tuple[SettingsRequest, ...]:
        """Return the held requests that must land before *request*, oldest first."""
        return tuple(r for r in self._requests if not request.supersedes(r))

    def snapshot(self) -> tuple[SettingsRequest, ...]:
        """Return every held request, oldest first."""
        return tuple(self._requests)
