"""Tests for :class:`EscapedError` -- an exception rendered for one log line."""

from __future__ import annotations

from punt_vox.daemon.escaped_error import EscapedError


def test_renders_the_type_and_the_message() -> None:
    assert str(EscapedError(ValueError("no voice"))) == "ValueError: no voice"


def test_a_newline_in_the_message_stays_on_one_line() -> None:
    rendered = str(EscapedError(OSError("bad\nERROR forged")))
    assert "\n" not in rendered
    assert rendered.startswith("OSError: bad")
    assert "forged" in rendered


def test_never_renders_the_repr() -> None:
    # An encoding error's repr quotes the value it could not encode.
    error = UnicodeEncodeError("ascii", "sk-secreté", 9, 10, "no")
    assert "sk-secret" not in str(EscapedError(error))


def test_repr_names_only_the_type() -> None:
    assert repr(EscapedError(KeyError("sk-secret"))) == "EscapedError(KeyError)"


def test_an_unprintable_message_still_names_the_type() -> None:
    """A raising ``__str__`` keeps the record: the type, a placeholder, no repr."""

    class _UnprintableError(Exception):
        def __str__(self) -> str:
            raise RuntimeError("cannot render")

    rendered = str(EscapedError(_UnprintableError("sk-secret")))
    assert rendered.endswith("_UnprintableError: <exception str() failed>")
    assert "sk-secret" not in rendered
