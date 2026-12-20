"""Tests for punt_vox.setup.service.keys_env_catalog: vox's names bound to the merge."""

from __future__ import annotations

from punt_vox.core.keys import HEADER_CARRIED_KEY_NAMES, PROVIDER_KEY_NAMES
from punt_vox.setup.service.keys_env_catalog import KeysEnvCatalog


def test_the_catalog_takes_exactly_the_registry_key_names() -> None:
    env = dict.fromkeys(PROVIDER_KEY_NAMES, "v") | {"HOME": "/home/x"}
    assert set(KeysEnvCatalog().admission.taken(env)) == PROVIDER_KEY_NAMES


def test_header_carried_names_are_held_to_the_header_charset() -> None:
    admission = KeysEnvCatalog().admission
    for key in HEADER_CARRIED_KEY_NAMES:
        assert admission.refusal(key, "a b") is not None


def test_merge_parses_the_stored_file_and_adds_the_shell() -> None:
    merge = KeysEnvCatalog().merge(
        "# header\nOPENAI_API_KEY=sk-old\n", {"TTS_PROVIDER": "say", "HOME": "/x"}
    )
    assert dict(merge.merged) == {"OPENAI_API_KEY": "sk-old", "TTS_PROVIDER": "say"}


def test_merge_passes_rotate_through() -> None:
    text = "OPENAI_API_KEY=sk-old\n"
    env = {"OPENAI_API_KEY": "sk-new"}
    assert KeysEnvCatalog().merge(text, env).merged["OPENAI_API_KEY"] == "sk-old"
    rotated = KeysEnvCatalog().merge(text, env, rotate=True)
    assert rotated.merged["OPENAI_API_KEY"] == "sk-new"
    assert rotated.rotated == ("OPENAI_API_KEY",)
