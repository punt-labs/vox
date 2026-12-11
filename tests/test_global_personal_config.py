"""The user's global ``vox.local.md`` sits beneath every repo's own settings."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from _git_sandbox import commit_all, git, init_repo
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


class TestMostSpecificWins:
    @pytest.fixture
    def worktree(self, global_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        """A linked worktree with no config; global and main both pick a voice."""
        main = init_repo(global_dir.parent.parent / "main")
        (main / "README").write_text("x\n")
        commit_all(main)
        main_vox = main / ".punt-labs" / "vox"
        main_vox.mkdir(parents=True)
        (main_vox / "vox.local.md").write_text("---\nvoice: matthew\n---\n")
        work = global_dir.parent.parent / "work"
        git(main, "worktree", "add", "-q", str(work), "-b", "feature")
        (global_dir / "vox.local.md").write_text("---\nvoice: joanna\n---\n")
        # A store on the global dir finds the main checkout from the cwd.
        monkeypatch.chdir(work)
        return work

    def test_the_main_checkouts_voice_beats_the_global_one(
        self, worktree: Path
    ) -> None:
        assert _read(worktree).read().voice == "matthew"

    def test_and_still_does_after_a_local_write(self, worktree: Path) -> None:
        ConfigStore(writable_config_dir(worktree)).write_field("notify", "y")

        assert _read(worktree).read().voice == "matthew"


class TestProviderOwnsItsModelAndVoice:
    def _repo_dir(self, global_dir: Path) -> Path:
        repo_dir = global_dir.parent.parent / "repo" / ".punt-labs" / "vox"
        repo_dir.mkdir(parents=True)
        return repo_dir

    def test_a_lower_layers_model_does_not_outlive_a_provider_change(
        self, global_dir: Path
    ) -> None:
        repo_dir = self._repo_dir(global_dir)
        (repo_dir / "vox.md").write_text(
            "---\nprovider: elevenlabs\nmodel: eleven_v3\nvoice: adam\n---\n"
        )
        (global_dir / "vox.local.md").write_text("---\nprovider: polly\n---\n")

        cfg = ConfigStore(repo_dir).read()

        assert (cfg.provider, cfg.model, cfg.voice) == ("polly", None, None)

    def test_a_global_model_does_not_leak_into_another_providers_repo(
        self, global_dir: Path
    ) -> None:
        repo_dir = self._repo_dir(global_dir)
        (global_dir / "vox.md").write_text(
            "---\nprovider: elevenlabs\nmodel: eleven_v3\n---\n"
        )
        (repo_dir / "vox.local.md").write_text("---\nprovider: polly\n---\n")

        cfg = ConfigStore(repo_dir).read()

        assert (cfg.provider, cfg.model) == ("polly", None)

    def test_a_layer_that_sets_both_keeps_its_own_model(self, global_dir: Path) -> None:
        repo_dir = self._repo_dir(global_dir)
        (global_dir / "vox.md").write_text(
            "---\nprovider: elevenlabs\nmodel: eleven_v3\n---\n"
        )
        (repo_dir / "vox.local.md").write_text(
            "---\nprovider: openai\nmodel: tts-1\n---\n"
        )

        cfg = ConfigStore(repo_dir).read()

        assert (cfg.provider, cfg.model) == ("openai", "tts-1")


class TestOneLayeredMerge:
    @pytest.fixture
    def repo_dir(self, global_dir: Path) -> Path:
        directory = global_dir.parent.parent / "repo" / ".punt-labs" / "vox"
        directory.mkdir(parents=True)
        return directory

    def test_an_intermediate_provider_change_is_not_collapsed_away(
        self, global_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Tracked ElevenLabs, global Polly, main checkout ElevenLabs again."""
        main = init_repo(global_dir.parent.parent / "main")
        (main / "README").write_text("x\n")
        commit_all(main)
        main_vox = main / ".punt-labs" / "vox"
        main_vox.mkdir(parents=True)
        (main_vox / "vox.local.md").write_text("---\nprovider: elevenlabs\n---\n")
        work = global_dir.parent.parent / "work"
        git(main, "worktree", "add", "-q", str(work), "-b", "feature")
        (global_dir / "vox.md").write_text(
            "---\nprovider: elevenlabs\nmodel: eleven_v3\nvoice: adam\n---\n"
        )
        (global_dir / "vox.local.md").write_text("---\nprovider: polly\n---\n")
        # A repo-shaped store: the worktree has settings of its own, but no
        # provider, model or voice.
        own = work / ".punt-labs" / "vox"
        own.mkdir(parents=True)
        (own / "vox.local.md").write_text('---\nnotify: "y"\n---\n')
        monkeypatch.chdir(work)

        cfg = _read(work).read()

        assert (cfg.provider, cfg.model, cfg.voice) == ("elevenlabs", None, None)

    def test_the_write_check_sees_the_state_the_reader_has(
        self, repo_dir: Path, global_dir: Path
    ) -> None:
        (repo_dir / "vox.md").write_text(
            "---\nprovider: elevenlabs\nmodel: eleven_v3\n---\n"
        )
        (global_dir / "vox.local.md").write_text("---\nprovider: polly\n---\n")
        seen: list[dict[str, str]] = []

        ConfigStore(repo_dir).write_field("voice", "joanna", check=seen.append)

        assert seen
        assert all(state == {"provider": "polly"} for state in seen)

    def test_naming_the_provider_already_effective_keeps_the_model(
        self, repo_dir: Path
    ) -> None:
        (repo_dir / "vox.md").write_text("---\nprovider: polly\nmodel: neural\n---\n")
        (repo_dir / "vox.local.md").write_text("---\nprovider: polly\n---\n")

        assert ConfigStore(repo_dir).read().model == "neural"

    def test_naming_a_provider_where_none_was_named_keeps_the_model(
        self, repo_dir: Path, global_dir: Path
    ) -> None:
        (global_dir / "vox.local.md").write_text('---\nnotify: "y"\n---\n')
        (repo_dir / "vox.md").write_text("---\nmodel: eleven_v3\n---\n")
        (repo_dir / "vox.local.md").write_text("---\nprovider: elevenlabs\n---\n")

        assert ConfigStore(repo_dir).read().model == "eleven_v3"
