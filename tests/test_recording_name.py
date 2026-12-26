"""Tests for take_id, the id a new recording is stored under."""

from __future__ import annotations

import pytest

from punt_vox.core.types.provider_protocols import generate_filename
from punt_vox.daemon.record_store import take_id


@pytest.mark.parametrize("name", ["", "  ", "\t", " \n ", "\u3000"])
def test_blank_name_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="must not be empty or whitespace"):
        take_id(name, "hello")


def test_bare_name_rules_still_apply() -> None:
    with pytest.raises(ValueError, match="recording name must not contain a path"):
        take_id("a/b.mp3", "hello")


def test_explicit_name_kept_verbatim() -> None:
    assert take_id(" take 1.mp3", "hello") == " take 1.mp3"


def test_absent_name_content_addresses_text() -> None:
    assert take_id(None, "hello") == generate_filename("hello")


def test_explicit_name_wins_over_text() -> None:
    assert take_id("greeting.mp3", "hello") == "greeting.mp3"
