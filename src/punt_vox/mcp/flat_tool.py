"""Present a tool whose dispatch takes one args object as a flat-argument tool.

FastMCP builds a tool's input schema from the registered callable's signature,
and an agent expects each argument as its own property. A tool's dispatch takes
one frozen args dataclass instead, so :class:`FlatTool` builds the registered
function from that dataclass: one keyword parameter per field, with the field's
type and default, and the tool description as its docstring. The schema
an agent reads stays flat while no Python signature carries the whole fan.
"""

from __future__ import annotations

import inspect
import textwrap
from dataclasses import MISSING, fields
from typing import TYPE_CHECKING, Self, final, get_type_hints

if TYPE_CHECKING:
    from collections.abc import Callable
    from dataclasses import Field

    from _typeshed import DataclassInstance

__all__ = ["FlatTool"]


@final
class FlatTool[A: DataclassInstance]:
    """Bind an args dataclass to the dispatch that consumes it.

    ``args_type`` is the frozen dataclass whose fields are the tool's
    arguments; ``dispatch`` takes one instance of it and returns the reply;
    ``description`` is the docstring FastMCP reads the tool description and
    each argument's description from; ``name`` is the tool's name, which the
    built function carries so a validation error names the tool called.
    """

    __slots__ = ("_args_type", "_description", "_dispatch", "_name")
    _args_type: type[A]
    _dispatch: Callable[[A], str]
    _description: str
    _name: str

    def __new__(
        cls,
        args_type: type[A],
        dispatch: Callable[[A], str],
        description: str,
        name: str,
    ) -> Self:
        """Create a flat view of *dispatch* over the fields of *args_type*."""
        self = super().__new__(cls)
        self._args_type = args_type
        self._dispatch = dispatch
        self._description = description
        self._name = name
        return self

    def function(self) -> Callable[..., str]:
        """Return the function FastMCP registers: flat arguments in, reply out.

        Its signature and annotations are the dataclass fields in field order,
        resolved to real types so the schema builder never evaluates a string
        annotation against the wrong module; its docstring is the tool
        description and its name is the tool's.

        Raises:
            TypeError: A field has a ``default_factory`` or ``init=False``;
                neither can be expressed as a plain parameter default.
        """
        hints = get_type_hints(self._args_type)
        parameters = [
            inspect.Parameter(
                field.name,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                default=self._default(field),
                annotation=hints[field.name],
            )
            for field in fields(self._args_type)
        ]

        def call(*positional: object, **arguments: object) -> str:
            # The dataclass takes its fields in the order the signature lists.
            return self._dispatch(self._args_type(*positional, **arguments))

        call.__name__ = call.__qualname__ = self._name
        call.__doc__ = FlatTool._docstring(self._description)
        call.__annotations__ = {p.name: p.annotation for p in parameters} | {
            "return": str
        }
        call.__dict__["__signature__"] = inspect.Signature(
            parameters, return_annotation=str
        )
        return call

    @staticmethod
    def _docstring(text: str) -> str:
        """Return *text* cleaned the way the compiler cleans a docstring.

        Python strips the common indentation from every line after the first
        of a docstring, but not of a plain string constant; FastMCP serves the
        docstring verbatim, so a description kept as a class constant is
        cleaned here to read exactly as the docstring it replaces.
        """
        first, _, rest = text.partition("\n")
        return f"{first}\n{textwrap.dedent(rest)}"

    def _default(self, field: Field[object]) -> object:
        """Return the field's default, or ``Parameter.empty`` when it is required.

        Raises:
            TypeError: The field has a ``default_factory`` or ``init=False``.
        """
        self._refuse_unrepresentable(field)
        if field.default is MISSING:
            return inspect.Parameter.empty
        return field.default

    def _refuse_unrepresentable(self, field: Field[object]) -> None:
        """Raise when *field* cannot be a plain parameter with a plain default.

        Raises:
            TypeError: The field has a ``default_factory`` or ``init=False``.
        """
        owner = f"{self._args_type.__name__}.{field.name}"
        if not field.init:
            msg = f"{owner} has init=False, so it cannot be a tool argument"
            raise TypeError(msg)
        if field.default_factory is not MISSING:
            msg = f"{owner} has a default_factory; a tool argument needs a default"
            raise TypeError(msg)
