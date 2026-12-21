"""Hold back session text that holds a named credential shape, naming only the kind."""

from __future__ import annotations

import logging
from typing import Final, Self, final

from punt_vox.daemon.voice_call.brief_screen import BriefScreen

__all__ = ["SessionScreen"]

logger = logging.getLogger(__name__)

WITHHELD: Final = "[withheld]"  # What a turn's slot holds in place of its text.


@final
class SessionScreen:
    """Screen each text bound for the call's model and remember what was held back.

    Redaction ran before storage, but a text can still echo a credential the
    hook did not recognise, so a named shape never reaches the provider. The
    log and the block carry the kind, never the text.
    """

    __slots__ = ("_withheld",)
    _withheld: dict[str, str]

    def __new__(cls) -> Self:
        """Start with nothing withheld."""
        self = super().__new__(cls)
        self._withheld = {}
        return self

    def clean(self, note: str, text: str, *, marker: str = "") -> str:
        """Return ``text``, or ``marker`` when it holds a named credential shape."""
        if (kind := BriefScreen(text).named_kind()) is None:
            return text
        logger.warning("Session block: %s withheld: %s", note, kind)
        self._withheld.setdefault(note, kind)
        return marker

    def adopt(self, other: SessionScreen) -> None:
        """Take on what ``other`` withheld, keeping the kind already recorded."""
        for note, kind in other.withheld.items():
            self._withheld.setdefault(note, kind)

    @property
    def withheld(self) -> dict[str, str]:
        """Return each note that lost text, with the credential kind it matched."""
        return dict(self._withheld)
