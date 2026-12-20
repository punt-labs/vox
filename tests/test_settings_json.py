"""SettingsJson decodes and encodes settings.json text; errors name the file."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from punt_vox.plugins.claude_code.settings_document import SettingsDocument
from punt_vox.plugins.claude_code.settings_json import SettingsJson

_ORIGIN = Path("/repo/.claude/settings.json")


def test_blank_text_is_an_empty_document() -> None:
    document = SettingsJson(_ORIGIN).decode("  \n")

    assert document.payload() == {}


def test_decode_keeps_every_key() -> None:
    text = '{"model": "x", "permissions": {"allow": ["a"]}}'

    document = SettingsJson(_ORIGIN).decode(text)

    assert document.payload() == {"model": "x", "permissions": {"allow": ["a"]}}
    assert document.rules("allow") == ["a"]


def test_invalid_json_names_the_file() -> None:
    with pytest.raises(ValueError, match=r"settings.json: settings file is not valid"):
        SettingsJson(_ORIGIN).decode("{not json")


def test_a_non_object_root_names_the_file() -> None:
    with pytest.raises(ValueError, match="settings root must be a JSON object"):
        SettingsJson(_ORIGIN).decode("[1, 2]")


def test_encode_round_trips_with_a_trailing_newline() -> None:
    document = SettingsDocument.from_wire({"keep": 1}, _ORIGIN)
    document.set_rules("allow", ["b"])

    text = SettingsJson.encode(document)

    assert text.endswith("}\n")
    assert json.loads(text) == {"keep": 1, "permissions": {"allow": ["b"]}}


def test_repr_names_the_origin() -> None:
    assert repr(SettingsJson(_ORIGIN)) == f"SettingsJson({_ORIGIN!r})"
