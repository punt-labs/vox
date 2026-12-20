"""A slash command is the person driving the harness; a leading path is a task."""

from __future__ import annotations

import pytest

from punt_vox.daemon.hook_slash_command import SlashCommand


@pytest.mark.parametrize(
    "prompt",
    ["/vox:call", "/vox:call --headset", "/clear", "  /review the importer", "/call"],
)
def test_a_slash_command_is_typed(prompt: str) -> None:
    assert SlashCommand(prompt).is_typed()


@pytest.mark.parametrize(
    "prompt",
    [
        "/README.md is stale",
        "/src/punt_vox/x.py is broken",
        "/etc/hosts has a typo",
        "/usr/bin/python is broken",
        "fix /vox:call",
        "//x y",
        "",
    ],
)
def test_a_prompt_that_starts_with_a_path_or_mentions_a_command_is_a_goal(
    prompt: str,
) -> None:
    assert not SlashCommand(prompt).is_typed()
