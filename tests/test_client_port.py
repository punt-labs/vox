"""Decimal port parsing at the client discovery boundary."""

from __future__ import annotations

import pytest

from punt_vox.client.port import PortText


@pytest.mark.parametrize(("text", "port"), [("1", 1), ("8421", 8421), ("65535", 65535)])
def test_parse_a_decimal_port(text: str, port: int) -> None:
    assert PortText(text).number == port


@pytest.mark.parametrize("text", ["", " ", " 1 ", "+1", "-1", "1_000", "0", "65536"])
def test_reject_a_non_port_at_construction(text: str) -> None:
    with pytest.raises(ValueError, match=r"is not a port \(1-65535\)"):
        PortText(text)


@pytest.mark.parametrize(
    "text",
    [
        "\u0661\u0662\u0663",  # Arabic-Indic 123
        "\uff10\uff11",  # fullwidth 01
        "\u0968\u0966",  # Devanagari 20
    ],
)
def test_reject_non_ascii_digits(text: str) -> None:
    with pytest.raises(ValueError, match=r"is not a port \(1-65535\)"):
        PortText(text)


def test_preview_only_the_start_of_an_oversized_decimal() -> None:
    with pytest.raises(ValueError) as caught:
        PortText("9" * 4301)
    assert str(caught.value) == f"{'9' * 32!r}... is not a port (1-65535)"
