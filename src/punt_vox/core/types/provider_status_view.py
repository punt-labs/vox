"""What a reader of a ``provider_status`` reply may ask of it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.core.types.provider import ProviderReadiness

__all__ = ["ProviderStatusView"]


class ProviderStatusView(Protocol):
    """The parsed ``provider_status`` reply, read but never built by its callers.

    :class:`~punt_vox.core.types.provider.ProviderStatusPayload` is the one
    implementation; clients that only pass the reply on, and the doctor that
    renders it, depend on this view instead of the concrete class.
    """

    @property
    def providers(self) -> tuple[ProviderReadiness, ...]:
        """Return each provider's readiness in the daemon's preference order."""
        ...

    @property
    def preferred(self) -> str | None:
        """Return the daemon's proposal for a fresh repo, or ``None`` if unusable."""
        ...

    def find(self, name: str) -> ProviderReadiness | None:
        """Return the readiness for *name*, or ``None`` if it is not reported."""
        ...
