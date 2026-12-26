"""Tests for the spoken opener: a conversational hello, not a product pitch."""

from __future__ import annotations

from punt_vox.daemon.voice_call.greeting import call_greeting

_HELLO = "Hi, it's Vox. What are we working on?"


def test_greeting_is_a_conversational_hello() -> None:
    assert call_greeting(("/home/me/src/repo",)) == _HELLO


def test_greeting_does_not_recite_the_workers_job() -> None:
    greeting = call_greeting(("/a/alpha", "/b/beta"))
    assert "start, steer" not in greeting
    assert "coding workers" not in greeting


def test_greeting_is_the_same_for_any_allowlist_with_a_repository() -> None:
    assert call_greeting(("/a/alpha", "/b/beta")) == _HELLO


def test_greeting_without_repositories_adds_how_to_allowlist_one() -> None:
    assert call_greeting(()) == (
        f"{_HELLO} To have me start coding workers, run vox worker allow "
        "followed by the repository path."
    )


def test_greeting_is_spoken_text_without_paths_or_markup() -> None:
    for projects in ((), ("/a/alpha",)):
        greeting = call_greeting(projects)
        assert "/" not in greeting
        assert not any(mark in greeting for mark in ("*", "`", "#", "<", ">", "\n"))


def test_a_briefed_greeting_names_the_topic() -> None:
    assert call_greeting(
        ("/repo",), topic="which database the importer should use"
    ) == ("Hi, it's Vox. I have the notes on which database the importer should use.")


def test_a_briefed_greeting_keeps_the_topic_on_one_spoken_line() -> None:
    spoken = call_greeting(("/repo",), topic="the  importer\nand: its retries.")
    assert spoken == "Hi, it's Vox. I have the notes on the importer and: its retries."


def test_a_briefed_greeting_has_no_allowlist_hint_because_the_call_clarifies() -> None:
    assert "worker allow" not in call_greeting((), topic="the importer")
