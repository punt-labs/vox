"""The rolling window of a session's last exchanges: a prompt and its reply."""

from __future__ import annotations

from punt_vox.daemon.hook_exchanges import Exchange, HookExchanges
from punt_vox.daemon.hook_exchanges.utterance import Utterance


def _window() -> HookExchanges:
    return HookExchanges()


def test_a_prompt_and_the_reply_that_follows_it_are_one_exchange() -> None:
    window = _window()
    window.prompt(Utterance(1, "fix the importer"))
    window.reply(Utterance(2, "I changed the retry."))
    assert window.recent() == (Exchange("fix the importer", "I changed the retry."),)


def test_exchanges_are_oldest_first() -> None:
    window = _window()
    for n, text in enumerate("abc"):
        window.prompt(Utterance(n * 2 + 1, f"q{text}"))
        window.reply(Utterance(n * 2 + 2, f"r{text}"))
    assert [e.prompt for e in window.recent()] == ["qa", "qb", "qc"]


def test_every_exchange_of_a_long_session_is_kept_whole() -> None:
    window = HookExchanges()
    for n in range(1, 1_201):
        window.prompt(Utterance(n * 2 - 1, f"q{n} " + "p" * 5_000))
        window.reply(Utterance(n * 2, f"a{n} " + "r" * 5_000))
    kept = window.recent()
    assert [e.prompt.split()[0] for e in kept] == [f"q{n}" for n in range(1, 1_201)]
    assert all(len(e.reply) > 5_000 for e in kept)


def _no_gap(low: int, high: int) -> bool:
    return False


def test_only_the_newest_reply_of_a_turn_is_retained() -> None:
    window = HookExchanges()
    window.prompt(Utterance(1, "run it"))
    for n in range(2, 2_002):
        window.reply(Utterance(n, f"stop {n}"))
    window.settle(_no_gap)
    window.prompt(
        Utterance(1_000, "late")
    )  # Cannot happen with no gap; shows what was kept.
    assert window.recent() == (Exchange("run it", ""), Exchange("late", "stop 2001"))


def test_an_older_reply_stays_while_a_sequence_after_it_is_missing() -> None:
    window = HookExchanges()
    window.prompt(Utterance(1, "run it"))
    window.reply(Utterance(2, "done"))
    window.reply(Utterance(4, "recap"))
    window.settle(lambda low, high: low < 3 < high)
    window.command(3)  # The late command claims the newer reply.
    assert window.recent() == (Exchange("run it", "done"),)


def test_the_older_reply_goes_once_the_gap_has_closed() -> None:
    window = HookExchanges()
    window.prompt(Utterance(1, "run it"))
    window.reply(Utterance(2, "done"))
    window.reply(Utterance(4, "recap"))
    window.settle(_no_gap)
    window.prompt(Utterance(3, "late"))
    assert window.recent() == (Exchange("run it", ""), Exchange("late", "recap"))


def test_only_the_newest_of_the_replies_before_any_prompt_is_retained() -> None:
    window = HookExchanges()
    window.reply(Utterance(2, "older orphan"))
    window.reply(Utterance(3, "newer orphan"))
    window.settle(_no_gap)
    window.prompt(Utterance(1, "late prompt"))
    window.prompt(Utterance(2, "later prompt"))
    assert window.recent() == (
        Exchange("late prompt", ""),
        Exchange("later prompt", "newer orphan"),
    )


def test_an_exchange_carries_the_sequence_of_its_prompt() -> None:
    window = _window()
    window.prompt(Utterance(7, "q"))
    window.reply(Utterance(8, "r"))
    assert [e.sequence for e in window.recent()] == [7]


def test_a_prompt_still_waiting_for_its_reply_is_an_exchange_with_no_reply() -> None:
    window = _window()
    window.prompt(Utterance(1, "run the tests"))
    assert window.recent() == (Exchange("run the tests", ""),)


def test_a_reply_attaches_to_the_newest_prompt_before_it_not_to_a_later_one() -> None:
    window = _window()
    window.prompt(Utterance(1, "first"))
    window.prompt(Utterance(5, "second"))
    window.reply(Utterance(3, "answer to first"))
    assert window.recent() == (
        Exchange("first", "answer to first"),
        Exchange("second", ""),
    )


def test_events_arriving_out_of_order_still_pair_by_sequence() -> None:
    window = _window()
    window.reply(Utterance(2, "answer"))
    window.prompt(Utterance(1, "question"))
    assert window.recent() == (Exchange("question", "answer"),)


def test_a_reply_with_no_prompt_before_it_is_dropped() -> None:
    window = _window()
    window.reply(Utterance(1, "orphan"))
    assert window.recent() == ()


def test_a_repeated_prompt_sequence_changes_nothing() -> None:
    window = _window()
    window.prompt(Utterance(1, "first"))
    window.prompt(Utterance(1, "different"))
    assert window.recent() == (Exchange("first", ""),)


def test_a_slash_commands_reply_does_not_replace_the_reply_before_it() -> None:
    window = _window()
    window.prompt(Utterance(1, "fix the failing test"))
    window.reply(Utterance(2, "Fixed the test"))
    window.command(3)
    window.reply(Utterance(4, "Recap: ..."))
    assert window.recent() == (Exchange("fix the failing test", "Fixed the test"),)


def test_a_commands_reply_arriving_before_the_command_is_still_dropped() -> None:
    window = _window()
    window.prompt(Utterance(1, "fix it"))
    window.reply(Utterance(2, "Done"))
    window.reply(Utterance(4, "Recap"))
    window.command(3)
    assert window.recent() == (Exchange("fix it", "Done"),)


def test_a_prompt_after_a_command_gets_its_own_reply() -> None:
    window = _window()
    window.prompt(Utterance(1, "a"))
    window.command(2)
    window.prompt(Utterance(3, "b"))
    window.reply(Utterance(4, "answer b"))
    assert window.recent() == (Exchange("a", ""), Exchange("b", "answer b"))


def _two_real_exchanges() -> HookExchanges:
    window = _window()
    window.prompt(Utterance(1, "p1"))
    window.reply(Utterance(2, "r1"))
    window.prompt(Utterance(3, "p2"))
    window.reply(Utterance(4, "r2"))
    return window


def test_thirteen_slash_commands_do_not_evict_the_real_replies() -> None:
    window = _two_real_exchanges()
    for n in range(5, 31, 2):
        window.command(n)
        window.reply(Utterance(n + 1, "reply to a command"))
    assert window.recent() == (Exchange("p1", "r1"), Exchange("p2", "r2"))


def test_thousands_of_commands_and_their_replies_leave_the_real_ones_intact() -> None:
    window = _two_real_exchanges()
    for n in range(5, 6_005, 2):
        window.command(n)
        window.reply(Utterance(n + 1, "reply to a command"))
    window.prompt(Utterance(7_000, "p3"))
    window.reply(Utterance(7_001, "r3"))
    assert [e.reply for e in window.recent()] == ["r1", "r2", "r3"]


def test_a_commands_reply_arriving_before_the_command_is_discarded() -> None:
    window = _two_real_exchanges()
    window.reply(Utterance(6, "reply to a command"))
    window.command(5)
    assert window.recent() == (Exchange("p1", "r1"), Exchange("p2", "r2"))
    window.prompt(Utterance(7, "p3"))
    window.reply(Utterance(8, "r3"))
    assert window.recent()[-1] == Exchange("p3", "r3")
