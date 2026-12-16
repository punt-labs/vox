"""Tests for the option bundle that declares Typer options on templates."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

import typer

from punt_vox.cli_option_bundle import OptionBundle

if TYPE_CHECKING:
    from typer._click import Context


def _first(
    *,
    colour: Annotated[str, typer.Option("--colour", help="A colour.")] = "red",
    loud: Annotated[bool, typer.Option("--loud", "-l", help="Be loud.")] = False,
) -> None:
    """Declare two options."""


def _second(
    *, count: Annotated[int, typer.Option("--count", help="How many.")] = 3
) -> None:
    """Declare one option."""


def _keep(ctx: Context, values: dict[str, object]) -> None:
    """Keep the folded values in the context, where a test can read them."""
    ctx.meta["kept"] = values


def _context(params: dict[str, object]) -> typer.Context:
    app = typer.Typer()
    app.command()(_second)
    ctx = typer.Context(typer.main.get_command(app))
    ctx.params = dict(params)
    return ctx


def test_params_are_the_declared_options_in_order() -> None:
    bundle = OptionBundle(_keep, _first, _second)
    assert [param.name for param in bundle.params()] == ["colour", "loud", "count"]
    assert bundle.params()[1].opts == ["--loud", "-l"]


def test_params_leave_out_the_completion_options() -> None:
    names = {param.name for param in OptionBundle(_keep, _first).params()}
    assert names == {"colour", "loud"}


def test_params_are_built_once_and_shared_between_bundles() -> None:
    assert OptionBundle(_keep, _first).params() is OptionBundle(_keep, _first).params()


def test_fold_hands_only_the_bundle_values_to_its_fold() -> None:
    ctx = _context({"colour": "green", "loud": False, "count": 2, "text": "hi"})
    OptionBundle(_keep, _first).fold(ctx)
    assert ctx.meta["kept"] == {"colour": "green", "loud": False}
    assert ctx.params == {"count": 2, "text": "hi"}
