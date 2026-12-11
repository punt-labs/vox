"""The user's global ``vox.local.md`` sits beneath every repo's own settings."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from _git_sandbox import init_repo
from typer.testing import CliRunner

from punt_vox.config import ConfigStore
from punt_vox.dirs import find_config_dir, resolve_config_dir, writable_config_dir
from punt_vox.enablement import RepoEnablement
from punt_vox.hooks import hook_app

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_GLOBAL_LOCAL = '---\nprovider: polly\nvoice: joanna\nspeak: "n"\nvibe: "mood"\n---\n'


@pytest.fixture
def global_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outside_repo: Path
) -> Iterator[Path]:
    """The user's global config dir, holding personal and private settings."""
    home = tmp_path / "home"
    directory = home / ".punt-labs" / "vox"
    directory.mkdir(parents=True)
    (directory / "vox.local.md").write_text(_GLOBAL_LOCAL)
    monkeypatch.setenv("HOME", str(home))
    # The hermetic_config fixture pins dirs.find_config_dir; walk for real.
    monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)
    yield directory
    directory.chmod(0o700)  # let pytest clean up


def _read(start: Path) -> ConfigStore:
    return ConfigStore(resolve_config_dir(start))


class TestFirstLocalWriteKeepsTheGlobalSettings:
    def test_outside_git_the_provider_survives_creating_the_local_file(
        self, global_dir: Path
    ) -> None:
        plain = global_dir.parent.parent / "plain"
        plain.mkdir()

        before = _read(plain).read().provider
        ConfigStore(writable_config_dir(plain)).write_field("notify", "y")
        after = _read(plain).read().provider

        assert (before, after) == ("polly", "polly")

    def test_in_a_checkout_the_provider_survives_too(self, global_dir: Path) -> None:
        checkout = init_repo(global_dir.parent.parent / "checkout")

        ConfigStore(writable_config_dir(checkout)).write_field("notify", "y")

        assert _read(checkout).read().provider == "polly"


class TestLayering:
    def test_the_repos_own_local_file_wins_per_key(self, global_dir: Path) -> None:
        plain = global_dir.parent.parent / "plain"
        plain.mkdir()
        store = ConfigStore(writable_config_dir(plain))
        store.write_field("voice", "matthew")

        cfg = _read(plain).read()

        assert (cfg.voice, cfg.provider) == ("matthew", "polly")

    def test_ephemeral_keys_are_not_read_from_the_global_file(
        self, global_dir: Path
    ) -> None:
        plain = global_dir.parent.parent / "plain"
        plain.mkdir()
        ConfigStore(writable_config_dir(plain)).write_field("notify", "y")

        assert _read(plain).read().vibe is None

    def test_an_unreadable_global_dir_reads_as_absent(self, global_dir: Path) -> None:
        plain = global_dir.parent.parent / "plain"
        plain.mkdir()
        ConfigStore(writable_config_dir(plain)).write_field("notify", "y")
        global_dir.chmod(0o000)

        assert _read(plain).read().provider is None


class TestStopHookHonoursGlobalSpeak:
    def test_a_global_speak_n_holds_in_an_enabled_checkout(
        self, global_dir: Path
    ) -> None:
        checkout = init_repo(global_dir.parent.parent / "checkout")
        RepoEnablement.for_repo(checkout, scope="local").enable()
        body = json.dumps({"session_id": "s", "cwd": str(checkout)}).encode()
        fake_sys = SimpleNamespace(stdin=SimpleNamespace(fileno=lambda: 0))

        with (
            patch("punt_vox.hooks._read_hook_bytes", return_value=body),
            patch("punt_vox.hooks.sys", fake_sys),
            patch("punt_vox.hooks._chime_via_voxd"),
        ):
            result = CliRunner().invoke(hook_app, ["stop"])

        assert result.output.strip() == ""
