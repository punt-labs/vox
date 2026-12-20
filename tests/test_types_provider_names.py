"""Tests for the closed provider-name vocabulary."""

from __future__ import annotations

from typing import get_args

from punt_vox.core.types.provider_names import PROVIDER_NAMES, ProviderName


def test_the_tuple_and_the_literal_name_the_same_providers() -> None:
    assert set(PROVIDER_NAMES) == set(get_args(ProviderName))


def test_pickers_list_providers_in_this_order() -> None:
    assert PROVIDER_NAMES == ("elevenlabs", "openai", "polly", "say", "espeak")
