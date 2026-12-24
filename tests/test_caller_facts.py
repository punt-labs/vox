"""CallerFacts holds two well-formed ids, or refuses."""

from __future__ import annotations

import pytest

from punt_vox.core.types.caller_facts import CallerFacts


def test_the_argument_round_trips() -> None:
    facts = CallerFacts("0b1c-2", "agent_7")
    assert CallerFacts.from_argument(facts.to_argument()) == facts


@pytest.mark.parametrize(
    "value",
    [
        "s",
        None,
        {},
        {"session_id": "s"},
        {"agent_id": "1"},
        {"session_id": "s", "agent_id": 1},
        {"session_id": "", "agent_id": "1"},
        {"session_id": "../s", "agent_id": "1"},
        {"session_id": "s\n", "agent_id": "1"},
        {"session_id": "s", "agent_id": "a b"},
        {"session_id": "s" * 257, "agent_id": "1"},
    ],
)
def test_a_malformed_argument_is_refused(value: object) -> None:
    with pytest.raises(ValueError, match="_caller"):
        CallerFacts.from_argument(value)
