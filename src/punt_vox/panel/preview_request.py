"""Resolve a panel voice preview against the choice the panel is showing."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.panel.panel_notice import PanelNotice

if TYPE_CHECKING:
    import logging

    from punt_vox.panel.state import PanelState

__all__ = ["PreviewRequest"]


@final
class PreviewRequest:
    """Translate the shown provider and model into a wire spec or panel guidance."""

    @staticmethod
    def resolve(
        shown: PanelState, voice: str, logger: logging.Logger
    ) -> SynthesisSpec | PanelNotice:
        """Return the spec that previews *voice* in the shown provider and model.

        The daemon holds the choice and the panel shows it, so a preview names
        the provider and model on screen rather than re-reading any file. With no
        provider shown there is nothing to preview in.
        """
        if shown.provider is None:
            logger.warning("vox-panel: voice preview refused: no provider set")
            return PanelNotice(
                "⚠ pick a provider from the Provider menu to preview a voice"
            )
        return SynthesisSpec(voice=voice, provider=shown.provider, model=shown.model)
