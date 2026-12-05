"""The rolling window of a session's last exchanges: a prompt and its reply."""

from __future__ import annotations

import pytest

from punt_vox.voxd.hook_exchanges import Exchange, HookExchanges


def _window(budget: int = 10_000) -> HookExchanges:
    return HookExchanges(budget)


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


def test_the_oldest_exchanges_age_out_past_the_memory_budget() -> None:
    window = _window(40)  # Room for four exchanges of ten characters.
    for n in range(1, 8):
        window.prompt(n * 2 - 1, f"q{n}".ljust(5, "."))
        window.reply(n * 2, f"r{n}".ljust(5, "."))
    assert [e.prompt[:2] for e in window.recent()] == ["q4", "q5", "q6", "q7"]


def test_exchanges_are_kept_whole_until_the_budget_is_reached() -> None:
    window = _window(100_000)
    window.prompt(1, "p" * 9_000)
    window.reply(2, "r" * 9_000)
    (kept,) = window.recent()
    assert (len(kept.prompt), len(kept.reply)) == (9_000, 9_000)


def test_an_exchange_carries_the_sequence_of_its_prompt() -> None:
    window = _window()
    window.prompt(7, "q")
    window.reply(8, "r")
    assert [e.sequence for e in window.recent()] == [7]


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


def test_the_store_is_bounded_in_memory_whatever_arrives() -> None:
    window = _window(400)
    for n in range(1, 3_000):
        window.prompt(n, "q" * 10)
        window.reply(n + 10_000, "r" * 10)
    assert sum(len(e.prompt) + len(e.reply) for e in window.recent()) <= 400


def test_a_negative_budget_is_refused() -> None:
    with pytest.raises(ValueError, match="must not be negative"):
        HookExchanges(-1)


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


def _two_real_exchanges() -> HookExchanges:
    window = _window()
    window.prompt(1, "p1")
    window.reply(2, "r1")
    window.prompt(3, "p2")
    window.reply(4, "r2")
    return window


def test_thirteen_slash_commands_do_not_evict_the_real_replies() -> None:
    window = _two_real_exchanges()
    for n in range(5, 31, 2):
        window.command(n)
        window.reply(n + 1, "reply to a command")
    assert window.recent() == (Exchange("p1", "r1"), Exchange("p2", "r2"))


def test_thousands_of_commands_and_their_replies_leave_the_real_ones_intact() -> None:
    window = _two_real_exchanges()
    for n in range(5, 6_005, 2):
        window.command(n)
        window.reply(n + 1, "reply to a command")
    window.prompt(7_000, "p3")
    window.reply(7_001, "r3")
    assert [e.reply for e in window.recent()] == ["r1", "r2", "r3"]


def test_a_commands_reply_arriving_before_the_command_is_discarded() -> None:
    window = _two_real_exchanges()
    window.reply(6, "reply to a command")
    window.command(5)
    assert window.recent() == (Exchange("p1", "r1"), Exchange("p2", "r2"))
    window.prompt(7, "p3")
    window.reply(8, "r3")
    assert window.recent()[-1] == Exchange("p3", "r3")


def test_an_exchange_remembers_which_of_its_messages_was_clipped() -> None:
    window = _window()
    window.prompt(1, "p" * 10, clipped=True)
    window.reply(2, "r" * 10, clipped=False)
    window.prompt(3, "q", clipped=False)
    window.reply(4, "s" * 10, clipped=True)
    first, second = window.recent()
    assert (first.prompt_clipped, first.reply_clipped) == (True, False)
    assert (second.prompt_clipped, second.reply_clipped) == (False, True)


def test_the_clipped_bit_does_not_change_what_makes_two_exchanges_equal() -> None:
    assert Exchange("p", "r", 1, True, True) == Exchange("p", "r", 1)


def test_the_flag_of_an_aged_out_message_goes_with_it() -> None:
    window = _window(30)
    window.prompt(1, "p" * 20, clipped=True)
    window.reply(2, "r" * 5)
    window.prompt(3, "q" * 20)
    window.reply(4, "s" * 5)
    (kept,) = window.recent()
    assert kept.prompt_clipped is False


def test_the_window_counts_the_prompts_it_aged_out() -> None:
    window = _window(30)
    assert window.dropped == 0
    for n in (1, 3, 5):
        window.prompt(n, "p" * 20)
        window.reply(n + 1, "r" * 5)
    assert window.dropped == 2
    assert len(window.recent()) == 1
