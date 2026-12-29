"""What Lux draws of the key that starts a table's row."""

from __future__ import annotations

__all__ = ["shown"]


def shown(key: object) -> str:
    """Return what Lux draws of ``key``, and makes a fitted column wide enough for.

    In a table with row selection the first cell is the label of the row: ImGui stops
    at two number signs, and gives a carriage return no width. Blanks do have one.
    """
    return str(key).partition("##")[0].replace("\r", "")
