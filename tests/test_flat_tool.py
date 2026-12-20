"""Tests for FlatTool: an args-object dispatch presented as flat keywords."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Literal, final

import pytest
from fastmcp import Client, FastMCP

from punt_vox.mcp.flat_tool import FlatTool

# Indented like a class constant: FlatTool must clean it as the compiler
# cleans a docstring.
_DESCRIPTION = """Echo the args.

    Args:
        verb: Which verb.
        count: How many.
        label: An optional label.
    """


@final
@dataclass(frozen=True, slots=True)
class _Args:
    verb: Literal["a", "b"]
    count: int = 3
    label: str | None = None


def _dispatch(args: _Args) -> str:
    return f"{args.verb}:{args.count}:{args.label}"


def test_function_signature_is_the_dataclass_fields() -> None:
    params = inspect.signature(
        FlatTool(_Args, _dispatch, _DESCRIPTION, "echo").function()
    )
    assert [(p.name, p.default) for p in params.parameters.values()] == [
        ("verb", inspect.Parameter.empty),
        ("count", 3),
        ("label", None),
    ]


def test_function_builds_the_args_and_dispatches() -> None:
    fn = FlatTool(_Args, _dispatch, _DESCRIPTION, "echo").function()
    assert fn(verb="b", label="x") == "b:3:x"


def test_function_docstring_is_the_description_cleaned_like_a_docstring() -> None:
    fn = FlatTool(_Args, _dispatch, _DESCRIPTION, "echo").function()
    assert fn.__doc__ == (
        "Echo the args.\n\nArgs:\n    verb: Which verb.\n"
        "    count: How many.\n    label: An optional label.\n"
    )


def test_function_is_named_for_the_tool() -> None:
    fn = FlatTool(_Args, _dispatch, _DESCRIPTION, "echo").function()
    assert (fn.__name__, fn.__qualname__) == ("echo", "echo")


def test_function_takes_positional_or_keyword_arguments() -> None:
    fn = FlatTool(_Args, _dispatch, _DESCRIPTION, "echo").function()
    kinds = {p.kind for p in inspect.signature(fn).parameters.values()}
    assert kinds == {inspect.Parameter.POSITIONAL_OR_KEYWORD}


@final
@dataclass(frozen=True, slots=True)
class _FactoryArgs:
    tags: list[str] = field(default_factory=list)


@final
@dataclass(frozen=True, slots=True)
class _NoInitArgs:
    verb: str
    derived: int = field(init=False, default=0)


def test_default_factory_field_is_refused() -> None:
    with pytest.raises(TypeError, match="tags"):
        FlatTool(_FactoryArgs, lambda _a: "", _DESCRIPTION, "t").function()


def test_init_false_field_is_refused() -> None:
    with pytest.raises(TypeError, match="derived"):
        FlatTool(_NoInitArgs, lambda _a: "", _DESCRIPTION, "t").function()


@pytest.mark.asyncio
async def test_fastmcp_serves_a_flat_schema_and_calls_through() -> None:
    app = FastMCP("t")
    fn = FlatTool(_Args, _dispatch, _DESCRIPTION, "echo").function()
    app.tool(fn, name="echo", description=fn.__doc__)
    async with Client(app) as client:
        (tool,) = await client.list_tools()
        result = await client.call_tool("echo", {"verb": "a", "count": 7})
    schema = tool.input_schema
    assert schema["required"] == ["verb"]
    assert schema["properties"]["verb"]["enum"] == ["a", "b"]
    assert schema["properties"]["count"]["description"] == "How many."
    assert result.data == "a:7:None"
