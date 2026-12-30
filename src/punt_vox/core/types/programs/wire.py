"""Typed access to a parsed JSON object at the deserialization boundary.

``JsonObject`` wraps the ``dict[str, object]`` that ``json.loads`` yields and
turns every field read into a typed accessor that *raises* on a missing or
wrong-typed field (PY-EH-8), never returning ``None`` for "couldn't produce a
value". This is the one place the Programs domain meets untyped data; keeping
the coercion on a value object (not scattered free functions) is the WireContext
pattern (PY-OO-7).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, cast, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["JsonObject"]


@final
class JsonObject:
    """A parsed JSON object with typed, raising field access."""

    __slots__ = ("_data", "_where")
    _data: dict[str, object]
    _where: str

    def __new__(cls, data: dict[str, object], where: str) -> Self:
        """Create a json object."""
        self = super().__new__(cls)
        self._data = data
        self._where = where
        return self

    @classmethod
    def parse(cls, text: str, where: str) -> Self:
        """Parse ``text`` as a JSON object, raising if it is not one.

        Raises:
            ValueError: If the text is not a JSON object.
        """
        parsed: object = json.loads(text)
        return cls.coerce(parsed, where)

    @classmethod
    def coerce(cls, value: object, where: str) -> Self:
        """Wrap an already-parsed value, raising if it is not an object.

        Raises:
            ValueError: If value is not a dictionary.
        """
        if not isinstance(value, dict):
            msg = f"{where} must be a JSON object"
            raise ValueError(msg)
        return cls(cast("dict[str, object]", value), where)

    @staticmethod
    def literal(value: object) -> str:
        """Return *value* as one line of ASCII JSON, every quote and control escaped."""
        return json.dumps(value)

    def canonical(self) -> str:
        """Return the object as ASCII JSON with sorted keys, equal for equal data.

        Key order and non-ASCII spelling never change the text, so a hash of it
        names the data and not the order it arrived in.
        """
        return json.dumps(self._data, ensure_ascii=True, sort_keys=True)

    def pretty(self) -> str:
        """Return the object as indented JSON, non-ASCII text kept as written.

        The inverse of :meth:`parse`, so a record written here reads back equal.
        """
        return json.dumps(self._data, indent=2, ensure_ascii=False)

    def compact(self) -> str:
        """Return the object as one line of JSON with no newline in it.

        Every newline inside a string is escaped, so the text frames safely on a
        newline-delimited wire.
        """
        return json.dumps(self._data)

    def require_str(self, field: str) -> str:
        """Return a required string field, raising if absent or wrong-typed.

        Raises:
            ValueError: If a required field is missing or a present field has the wrong
                type.
        """
        value = self._require(field)
        if not isinstance(value, str):
            raise self._wrong(field, "a string")
        return value

    def require_int(self, field: str) -> int:
        """Return a required integer field (``bool`` is rejected).

        Raises:
            ValueError: If a required field is missing or a present field has the wrong
                type.
        """
        value = self._require(field)
        if isinstance(value, bool) or not isinstance(value, int):
            raise self._wrong(field, "an integer")
        return value

    def require_number(self, field: str) -> float:
        """Return a required number field, whole or not (``bool`` is rejected).

        Raises:
            ValueError: If a required field is missing or a present field has the wrong
                type.
        """
        value = self._require(field)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise self._wrong(field, "a number")
        return float(value)

    def require_bool(self, field: str) -> bool:
        """Return a required boolean field, raising if absent or wrong-typed.

        Raises:
            ValueError: If a required field is missing or a present field has the wrong
                type.
        """
        value = self._require(field)
        if not isinstance(value, bool):
            raise self._wrong(field, "a boolean")
        return value

    def require_object(self, field: str) -> JsonObject:
        """Return a required nested object as a :class:`JsonObject`.

        Raises:
            ValueError: If a required field is missing or a present field has the wrong
                type.
        """
        return JsonObject.coerce(self._require(field), f"{self._where}.{field}")

    def require_list(self, field: str) -> tuple[object, ...]:
        """Return a required array field as a tuple of raw elements.

        Raises:
            ValueError: If a required field is missing or a present field has the wrong
                type.
        """
        value = self._require(field)
        if not isinstance(value, list):
            raise self._wrong(field, "a list")
        return tuple(cast("list[object]", value))

    def opt_strings(self, field: str) -> tuple[str, ...]:
        """Return an optional array of strings; an absent field is empty.

        Raises:
            ValueError: If a present field is not a list of strings.
        """
        if field not in self._data:
            return ()
        items = self.require_list(field)
        strings = tuple(item for item in items if isinstance(item, str))
        if len(strings) != len(items):
            raise self._wrong(field, "a list of strings")
        return strings

    def opt_object(self, field: str) -> JsonObject | None:
        """Return a nested object field, or ``None`` when the key is absent or null.

        ``None`` is the documented "field not present" contract (a nullable wire
        object such as ``now_playing``), not a parse failure -- a present,
        non-null, non-object value still raises.

        Raises:
            ValueError: If a present, non-null field has the wrong type.
        """
        value = self._data.get(field)
        if value is None:
            return None
        return JsonObject.coerce(value, f"{self._where}.{field}")

    def opt_built[T](self, field: str, build: Callable[[JsonObject], T]) -> T | None:
        """Return what *build* makes of a nested object, or ``None`` without one.

        Raises:
            ValueError: If a present, non-null field has the wrong type, or *build*
                refuses the object.
        """
        nested = self.opt_object(field)
        return None if nested is None else build(nested)

    def opt_int(self, field: str) -> int | None:
        """Return an integer field, or ``None`` when the key is absent or null.

        ``None`` here is the documented "field not present" contract, not a
        parse failure -- a present-but-wrong-typed value still raises. A JSON
        ``null`` is treated as absence, matching :meth:`opt_object`.

        Raises:
            ValueError: If a present, non-null field has the wrong type.
        """
        if self._data.get(field) is None:
            return None
        return self.require_int(field)

    # None is the documented "field not present" contract, as for :meth:`opt_int`.
    def opt_number(self, field: str) -> float | None:
        """Return a number field, or ``None`` when absent or null; else raises.

        Raises:
            ValueError: If a present, non-null field has the wrong type.
        """
        if self._data.get(field) is None:
            return None
        return self.require_number(field)

    def opt_str(self, field: str) -> str | None:
        """Return a string field, or ``None`` when the key is absent or null.

        Raises:
            ValueError: If a present, non-null field has the wrong type.
        """
        if self._data.get(field) is None:
            return None
        return self.require_str(field)

    def opt_bool(self, field: str) -> bool | None:
        """Return a boolean field, or ``None`` when absent or null; else raises.

        Raises:
            ValueError: If a present, non-null field has the wrong type.
        """
        if self._data.get(field) is None:
            return None
        return self.require_bool(field)

    def opt_value(self, field: str) -> object:
        """Return a field of any type as parsed, or ``None`` when it is absent.

        For a field whose type depends on what was asked; its reader checks it.
        """
        return self._data.get(field)

    def _require(self, field: str) -> object:
        if field not in self._data:
            msg = f"{self._where} is missing required field {field!r}"
            raise ValueError(msg)
        return self._data[field]

    def _wrong(self, field: str, expected: str) -> ValueError:
        return ValueError(f"{self._where} field {field!r} must be {expected}")
