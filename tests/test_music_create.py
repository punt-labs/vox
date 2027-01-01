"""Tests for :class:`CreateArgs` -- the script a ``music_create`` call carries.

Each call becomes one frozen :class:`CreateArgs`, which asks for a creation in
the form the CLI's script takes: a blank tag is absent, never an explicit
``""`` that the daemon would store.
"""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.mcp.music_create import CreateArgs


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_tags_are_absent(blank: str) -> None:
    args = CreateArgs("pads", style=blank, vibe=blank)
    assert args.request() == CreateArgs("pads").request()


def test_values_are_trimmed() -> None:
    padded = CreateArgs("pads", style=" trance ", vibe=" calm ", title=" Mix ")
    plain = CreateArgs("pads", style="trance", vibe="calm", title="Mix")
    assert padded.request() == plain.request()


@pytest.mark.parametrize("variations", [None, [f"take {n}" for n in range(12)]])
def test_a_call_and_a_script_ask_for_the_same_creation(
    variations: list[str] | None,  # None: a script for one track
) -> None:
    script = {
        "base_prompt": "pads",
        "variations": variations,
        "style": "ambient",
        "user_request": "something calm",
    }
    args = CreateArgs("pads", variations, "ambient", user_request="something calm")
    assert args.request() == StartRequest.from_wire(script)
