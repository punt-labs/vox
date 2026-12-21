"""Tests for :mod:`punt_vox.daemon.voice_call.no_echo_watch`."""

from __future__ import annotations

from punt_vox.daemon.voice_call.echo_match import EchoMatch
from punt_vox.daemon.voice_call.no_echo_watch import NoEchoWatch
from punt_vox.daemon.voice_call.reply_correction import ReplyCorrection


def test_nothing_is_an_echo_and_nobody_is_muted() -> None:
    watch = NoEchoWatch()
    watch.note_agent_text("Which worker would you like", "r1")
    watch.note_audio(bytes(640))
    assert not watch.is_echo("Which worker would you like")
    assert not watch.is_muted()
    assert watch.echoes == 0


def test_no_interruption_is_absorbed_and_no_loop_is_found() -> None:
    watch = NoEchoWatch()
    watch.cut()
    watch.note_correction(ReplyCorrection("r1", "a b c", "a..."))
    watch.lift_mute()
    assert watch.absorbs_interruption() is None
    assert not watch.take_notice()


def test_the_last_match_is_empty() -> None:
    assert NoEchoWatch().last_match == EchoMatch(0, 0, 0.0, 0.0)
