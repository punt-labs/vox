"""A parsed ``settings.json`` object, narrowed only at its ``permissions`` tiers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self, cast, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SettingsDocument"]


@final
class SettingsDocument:
    """The user's whole settings object, read and rewritten at one key path.

    ``dict[str, Any]`` is the JSON wire boundary -- the shape is the user's whole
    settings file, narrowed only at its ``permissions`` tiers, the one place this
    class writes. A *present but malformed* value is a boundary error
    (PY-EH-1/PY-EH-8), never an empty default: resetting it would silently
    discard the user's settings. *origin* names the file in every error.
    """

    __slots__ = ("_data", "_origin")

    _data: dict[str, Any]
    _origin: Path

    def __new__(cls, data: dict[str, Any], origin: Path) -> Self:
        """Create a settings document."""
        self = super().__new__(cls)
        self._data = data
        self._origin = origin
        return self

    @classmethod
    def from_wire(cls, parsed: object, origin: Path) -> Self:
        """Return the document a decoded JSON value holds.

        Raises:
            ValueError: If the root is not a JSON object.
        """
        if not isinstance(parsed, dict):
            msg = f"{origin}: settings root must be a JSON object"
            raise ValueError(msg)
        return cls(cast("dict[str, Any]", parsed), origin)

    @classmethod
    def empty(cls, origin: Path) -> Self:
        """Return the document of an absent or blank settings file."""
        return cls({}, origin)

    def rules(self, tier: str) -> list[str]:
        """Return the current ``permissions.<tier>`` entries as strings, else ``[]``.

        Presence is keyed on membership, never on truthiness -- a present but
        ``null`` ``permissions`` (or tier) is malformed and raises, exactly like
        a string or number would, rather than being read as absent and silently
        overwritten. Only a genuinely *absent* key is safe to treat as empty and
        create later.

        Raises:
            ValueError: If the named permission entry is not a list.
        """
        if "permissions" not in self._data:
            return []
        perms = self._permissions()
        if tier not in perms:
            return []
        rules: Any = perms[tier]
        if not isinstance(rules, list):
            msg = f"{self._origin}: permissions.{tier} must be a JSON array"
            raise ValueError(msg)
        return [str(entry) for entry in cast("list[object]", rules)]

    def edit_rules(
        self, tier: str, added: tuple[str, ...], dropped: tuple[str, ...]
    ) -> bool:
        """Remove *dropped* from a tier and add what it lacks of *added*.

        Entries that stay keep their order, and each new one goes before the
        first entry that sorts after it. Return whether the tier changed; an
        unchanged tier is not written, so an absent one stays absent.

        Raises:
            ValueError: If the permission entry or its parent is malformed.
        """
        current = self.rules(tier)
        updated = [entry for entry in current if entry not in dropped]
        for entry in sorted(set(added).difference(updated)):
            updated.insert(self._position(updated, entry), entry)
        if updated == current:
            return False
        self.set_rules(tier, updated)
        return True

    def set_rules(self, tier: str, rules: list[str]) -> None:
        """Set ``permissions.<tier>`` to *rules*, creating an absent ``permissions``.

        A present ``permissions`` must be an object (``ValueError`` otherwise),
        so this never overwrites the user's data.
        """
        if "permissions" not in self._data:
            self._data["permissions"] = {}
        self._permissions()[tier] = rules

    @staticmethod
    def _position(entries: list[str], entry: str) -> int:
        """Return the index of the first of *entries* that sorts after *entry*."""
        after = (i for i, other in enumerate(entries) if other > entry)
        return next(after, len(entries))

    def payload(self) -> dict[str, Any]:
        """Return a shallow copy of the whole settings object, for encoding."""
        return dict(self._data)

    def _permissions(self) -> dict[str, Any]:
        """Return the present ``permissions`` object, raising if it is not one."""
        perms: Any = self._data["permissions"]
        if not isinstance(perms, dict):
            msg = f"{self._origin}: permissions must be a JSON object"
            raise ValueError(msg)
        return cast("dict[str, Any]", perms)
