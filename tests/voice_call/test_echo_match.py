"""Tests for :mod:`punt_vox.daemon.voice_call.echo_match`."""

from __future__ import annotations

from punt_vox.daemon.voice_call.echo_match import EchoMatch


def test_the_wire_form_has_counts_and_rounded_figures_never_words() -> None:
    assert EchoMatch(4, 10, 0.8333, 1.26).wire() == {
        "heard_words": 4,
        "said_words": 10,
        "score": 0.83,
        "age_s": 1.3,
    }
