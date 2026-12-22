"""ProviderStatusPayload satisfies the view readers depend on."""

from __future__ import annotations

from punt_vox.core.types.provider import ProviderStatusPayload
from punt_vox.core.types.provider_status_view import ProviderStatusView


def test_the_payload_is_a_provider_status_view() -> None:
    view: ProviderStatusView = ProviderStatusPayload((), None)
    assert view.providers == ()
    assert view.preferred is None
    assert view.find("openai") is None
