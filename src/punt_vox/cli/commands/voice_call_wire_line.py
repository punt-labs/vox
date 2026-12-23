"""Make a free-text field of a handoff reply one line before it is printed."""

from __future__ import annotations

import unicodedata
from typing import Final, Self, final

__all__ = ["WireLine"]

_BREAKING: Final = frozenset({"Cc", "Zl", "Zp"})


@final
class WireLine:
    """The only way a handoff reply's free text reaches the session's output.

    The session acts on lines that start ``handoff answer``, ``handoff decision``
    or ``handoff instruction``; a field with a line break in it must not be able
    to start one.
    """

    __slots__ = ("_value",)
    _value: object  # Reply fields are untrusted JSON; only their text is printed.

    def __new__(cls, value: object) -> Self:
        """Wrap the reply field *value* for printing."""
        self = super().__new__(cls)
        self._value = value
        return self

    def line(self) -> str:
        """Return the value as text on one line: breaks and controls become spaces."""
        cleaned = (
            " " if unicodedata.category(c) in _BREAKING else c for c in str(self._value)
        )
        return " ".join("".join(cleaned).split())

    def path(self) -> str:
        """Return a file path as printed: spaces kept, breaks and controls marked.

        Collapsing whitespace would turn ``my  dir`` into ``my dir``, a path
        that no longer opens; a line break or terminal control is replaced
        by ``?`` so it can neither start a line nor move the cursor.
        """
        return "".join(
            "?" if unicodedata.category(c) in _BREAKING else c for c in str(self._value)
        )
