"""The rolling window of a session's last exchanges: a prompt and its reply."""

from __future__ import annotations

import pytest

from punt_vox.voxd.hook_exchanges import Exchange, HookExchanges


def _window(limit: int = 10) -> HookExchanges:
    return HookExchanges(limit)


def test_a_prompt_and_the_reply_that_follows_it_are_one_exchange() -> None:
    window = _window()
    window.prompt(1, "fix the importer")
    window.reply(2, "I changed the retry.")
    assert window.recent() == (Exchange("fix the importer", "I changed the retry."),)


def test_exchanges_are_oldest_first() -> None:
    window = _window()
    for n, text in enumerate("abc"):
        window.prompt(n * 2 + 1, f"q{text}")
        window.reply(n * 2 + 2, f"r{text}")
    assert [e.prompt for e in window.recent()] == ["qa", "qb", "qc"]


def test_only_the_last_n_exchanges_are_kept() -> None:
    window = _window(3)
    for n in range(1, 8):
        window.prompt(n * 2 - 1, f"q{n}")
        window.reply(n * 2, f"r{n}")
    assert [e.prompt for e in window.recent()] == ["q5", "q6", "q7"]


def test_a_prompt_still_waiting_for_its_reply_is_an_exchange_with_no_reply() -> None:
    window = _window()
    window.prompt(1, "run the tests")
    assert window.recent() == (Exchange("run the tests", ""),)


def test_a_reply_attaches_to_the_newest_prompt_before_it_not_to_a_later_one() -> None:
    window = _window()
    window.prompt(1, "first")
    window.prompt(5, "second")
    window.reply(3, "answer to first")
    assert window.recent() == (
        Exchange("first", "answer to first"),
        Exchange("second", ""),
    )


def test_events_arriving_out_of_order_still_pair_by_sequence() -> None:
    window = _window()
    window.reply(2, "answer")
    window.prompt(1, "question")
    assert window.recent() == (Exchange("question", "answer"),)


def test_a_reply_with_no_prompt_before_it_is_dropped() -> None:
    window = _window()
    window.reply(1, "orphan")
    assert window.recent() == ()


def test_a_repeated_prompt_sequence_changes_nothing() -> None:
    window = _window()
    window.prompt(1, "first")
    window.prompt(1, "different")
    assert window.recent() == (Exchange("first", ""),)


def test_a_limit_of_zero_keeps_nothing() -> None:
    window = _window(0)
    window.prompt(1, "q")
    window.reply(2, "r")
    assert window.recent() == ()


def test_the_window_is_bounded_in_memory_whatever_arrives() -> None:
    window = _window(4)
    for n in range(1, 2_000):
        window.prompt(n, "q")
    assert len(window.recent()) == 4


@pytest.mark.parametrize("limit", [-1, 101])
def test_a_limit_out_of_range_is_refused(limit: int) -> None:
    with pytest.raises(ValueError, match="between 0 and 100"):
        HookExchanges(limit)


def test_a_slash_commands_reply_does_not_replace_the_reply_before_it() -> None:
    window = _window()
    window.prompt(1, "fix the failing test")
    window.reply(2, "Fixed the test")
    window.command(3)
    window.reply(4, "Recap: ...")
    assert window.recent() == (Exchange("fix the failing test", "Fixed the test"),)


def test_a_commands_reply_arriving_before_the_command_is_still_dropped() -> None:
    window = _window()
    window.prompt(1, "fix it")
    window.reply(2, "Done")
    window.reply(4, "Recap")
    window.command(3)
    assert window.recent() == (Exchange("fix it", "Done"),)


def test_a_prompt_after_a_command_gets_its_own_reply() -> None:
    window = _window()
    window.prompt(1, "a")
    window.command(2)
    window.prompt(3, "b")
    window.reply(4, "answer b")
    assert window.recent() == (Exchange("a", ""), Exchange("b", "answer b"))


def test_commands_are_bounded_in_memory() -> None:
    window = _window(3)
    for n in range(1, 2_000):
        window.command(n)
    window.prompt(5_000, "q")
    assert len(window.recent()) == 1
