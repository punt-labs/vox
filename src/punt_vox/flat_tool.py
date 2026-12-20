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
    each argument's description from.
    """

    __slots__ = ("_args_type", "_description", "_dispatch")
    _args_type: type[A]
    _dispatch: Callable[[A], str]
    _description: str

    def __new__(
        cls, args_type: type[A], dispatch: Callable[[A], str], description: str
    ) -> Self:
        """Create a flat view of *dispatch* over the fields of *args_type*."""
        self = super().__new__(cls)
        self._args_type = args_type
        self._dispatch = dispatch
        self._description = description
        return self

    def function(self) -> Callable[..., str]:
        """Return the function FastMCP registers: flat keywords in, reply out.

        Its signature and annotations are the dataclass fields, resolved to
        real types so the schema builder never evaluates a string annotation
        against the wrong module; its docstring is the tool description.
        """
        hints = get_type_hints(self._args_type)
        parameters = [
            inspect.Parameter(
                field.name,
                inspect.Parameter.KEYWORD_ONLY,
                default=FlatTool._default(field),
                annotation=hints[field.name],
            )
            for field in fields(self._args_type)
        ]

        def call(**arguments: object) -> str:
            return self._dispatch(self._args_type(**arguments))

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

    @staticmethod
    def _default(field: Field[object]) -> object:
        """Return the field's default, or ``Parameter.empty`` when it is required."""
        if field.default is MISSING:
            return inspect.Parameter.empty
        return field.default
