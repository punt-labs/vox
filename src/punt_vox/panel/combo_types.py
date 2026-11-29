"""The Lux combo element's wire schema, shared by the panel's three combos.

A combo always carries its id, label, items and selected index. ``handlers``
is present only when the combo can publish: a combo with nothing to choose
omits it rather than sending an empty list, so Lux renders it inert.
"""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

__all__ = ["ComboHandler", "ComboWire"]


class ComboHandler(TypedDict):
    """One event binding: a ``changed`` event publishes to the listed topics."""

    event: Literal["changed"]
    publish: list[str]


class ComboWire(TypedDict):
    """A labeled Lux combo; ``handlers`` is absent while the combo is inert."""

    kind: Literal["combo"]
    id: str
    label: str
    items: list[str]
    selected: int
    handlers: NotRequired[list[ComboHandler]]
