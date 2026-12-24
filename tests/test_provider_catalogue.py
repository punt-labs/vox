"""Tests for punt_vox.daemon.voice_selection.catalogue."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from punt_vox.core.types.voice_selection import ModelRef
from punt_vox.daemon.voice_selection.catalogue import ProviderCatalogue

_GET_PROVIDER = "punt_vox.daemon.voice_selection.catalogue.get_provider"


def _provider(voices: list[str], default: str) -> MagicMock:
    provider = MagicMock()
    provider.list_voices.return_value = voices
    provider.default_voice = default
    return provider


class TestRosterLeadsWithTheProviderDefault:
    """A roster's first voice is the one a cascade picks, so it is the default.

    espeak lists every language alphabetically, so a first-listed pick speaks
    Afrikaans; the cascade must start from the provider's own default.
    """

    def test_default_voice_moves_to_the_front(self) -> None:
        provider = _provider(["af", "am", "en", "zh"], default="en")
        with patch(_GET_PROVIDER, return_value=provider):
            roster = ProviderCatalogue.roster(ModelRef("espeak", ""))
        assert roster == ("en", "af", "am", "zh")

    def test_default_matches_case_insensitively(self) -> None:
        provider = _provider(["Amy", "Joanna", "Matthew"], default="joanna")
        with patch(_GET_PROVIDER, return_value=provider):
            roster = ProviderCatalogue.roster(ModelRef("polly", ""))
        assert roster == ("Joanna", "Amy", "Matthew")

    def test_default_already_first_keeps_the_order(self) -> None:
        provider = _provider(["en", "af"], default="en")
        with patch(_GET_PROVIDER, return_value=provider):
            roster = ProviderCatalogue.roster(ModelRef("espeak", ""))
        assert roster == ("en", "af")

    def test_default_absent_from_the_roster_keeps_the_order(self) -> None:
        provider = _provider(["af", "am"], default="en")
        with patch(_GET_PROVIDER, return_value=provider):
            roster = ProviderCatalogue.roster(ModelRef("espeak", ""))
        assert roster == ("af", "am")

    def test_empty_roster_stays_empty(self) -> None:
        provider = _provider([], default="en")
        with patch(_GET_PROVIDER, return_value=provider):
            roster = ProviderCatalogue.roster(ModelRef("openai", "tts1"))
        assert roster == ()
