"""Decode and encode ``settings.json`` text as a ``SettingsDocument``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.plugins.claude_code.settings_document import SettingsDocument

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SettingsJson"]


@final
class SettingsJson:
    """The JSON text format of one settings file, named by *origin* in errors."""

    __slots__ = ("_origin",)

    _origin: Path

    def __new__(cls, origin: Path) -> Self:
        """Create the codec for the settings file at *origin*."""
        self = super().__new__(cls)
        self._origin = origin
        return self

    def decode(self, text: str) -> SettingsDocument:
        """Return the document *text* holds; empty or blank text is ``{}``.

        Raises:
            ValueError: If the text is not JSON, or its root is not an object.
        """
        if not text.strip():
            return SettingsDocument.empty(self._origin)
        try:
            # The wire boundary: JSON deserialization yields object until narrowed.
            parsed: object = json.loads(text)
        except json.JSONDecodeError as exc:
            msg = f"{self._origin}: settings file is not valid JSON ({exc})"
            raise ValueError(msg) from exc
        return SettingsDocument.from_wire(parsed, self._origin)

    @staticmethod
    def encode(document: SettingsDocument) -> str:
        """Return *document* serialized as the file's new text; no origin needed."""
        return json.dumps(document.payload(), indent=2) + "\n"

    def __repr__(self) -> str:
        """Return the developer view of the codec."""
        return f"SettingsJson({self._origin!r})"
