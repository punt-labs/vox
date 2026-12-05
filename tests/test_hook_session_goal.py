"""A slash command typed into a session is never the goal a call continues."""

from __future__ import annotations

import pytest

from punt_vox.voxd.hook_context_store import HookContextStore


def _prompt(sequence: int, text: str) -> dict[str, object]:
    return {
        "session_id": "s",
        "hook_event_name": "UserPromptSubmit",
        "relay_seq": sequence,
        "prompt": text,
    }


@pytest.mark.parametrize(
    "command",
    ["/vox:call", "/vox:call --aec", "  /call", "/review the importer", "/clear"],
)
def test_a_slash_command_leaves_the_previous_goal_in_place(command: str) -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, "fix the importer"))
    store.ingest(_prompt(2, command))
    assert store.snapshot("s")["goal"] == "fix the importer"


def test_a_slash_command_alone_leaves_no_goal() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, "/vox:call"))
    assert store.snapshot("s")["goal"] is None


@pytest.mark.parametrize(
    "text", ["/usr/bin/python is broken", "fix /vox:call", "use a / b", "//x y"]
)
def test_a_prompt_that_only_mentions_a_path_or_a_command_is_a_goal(text: str) -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, text))
    assert store.snapshot("s")["goal"] == text


def test_a_slash_command_still_ends_the_turn_of_the_tool_before_it() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, "fix the importer"))
    before = store.snapshot("s")["turn_seq"]
    store.ingest(_prompt(5, "/vox:call"))
    assert store.snapshot("s")["turn_seq"] > before


_PASTE = (
    "<pasted_content id=1>jfreeman@keble vox % make check\nFAILED x</pasted_content>"
)


def test_a_prompt_that_is_all_paste_leaves_the_previous_goal_in_place() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, "fix the importer"))
    store.ingest(_prompt(2, _PASTE))
    assert store.snapshot("s")["goal"] == "fix the importer"


def test_a_paste_alone_leaves_no_goal() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, _PASTE))
    assert store.snapshot("s")["goal"] is None


def test_the_goal_is_the_words_outside_the_paste() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, f"why does this fail? {_PASTE}"))
    assert store.snapshot("s")["goal"] == "why does this fail?"


def test_a_long_untagged_terminal_paste_is_not_the_goal() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, "fix the importer"))
    store.ingest(
        _prompt(2, "\n".join(f"jfreeman@keble vox % cmd {n}" for n in range(20)))
    )
    assert store.snapshot("s")["goal"] == "fix the importer"


def test_a_long_typed_prompt_replaces_the_previous_goal() -> None:
    store = HookContextStore()
    store.ingest(_prompt(1, "fix the importer"))
    steps = "\n".join(f"{n}. do step {n} of the migration" for n in range(1, 16))
    store.ingest(
        _prompt(
            2,
            f"Migrate the importer.\nKeep the API.\nNo deps.\nTests first.\n\n{steps}",
        )
    )
    goal = store.snapshot("s")["goal"]
    assert goal is not None
    assert goal.startswith("Migrate the importer.")
