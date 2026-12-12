"""Lint ``.github/dependabot.yml`` for the held-back ``av`` major version."""

from __future__ import annotations

from pathlib import Path

import yaml

_CONFIG = Path(__file__).resolve().parent.parent / ".github" / "dependabot.yml"
_PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def _uv_update() -> dict[str, object]:
    config = yaml.safe_load(_CONFIG.read_text())
    updates: list[dict[str, object]] = config["updates"]
    uv = [u for u in updates if u["package-ecosystem"] == "uv"]
    assert len(uv) == 1
    return uv[0]


def test_dependabot_ignores_av_major_updates() -> None:
    ignore = _uv_update().get("ignore")
    assert isinstance(ignore, list)
    entries = [e for e in ignore if e["dependency-name"] == "av"]
    assert len(entries) == 1
    assert entries[0]["update-types"] == ["version-update:semver-major"]


def test_ignore_matches_the_pin_in_pyproject() -> None:
    # faster-whisper 1.2.1 needs av<19; dependabot must not propose av 19.
    assert '"av<19"' in _PYPROJECT.read_text()
    assert "faster-whisper==1.2.1" in _PYPROJECT.read_text()


def test_config_comment_names_the_reason() -> None:
    assert "faster-whisper 1.2.1" in _CONFIG.read_text()
