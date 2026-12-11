"""Tests for seeding a repo's first vox.local.md from the global one."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

import pytest
from _git_sandbox import init_repo

from punt_vox.config import ConfigStore
from punt_vox.config_target import RepoConfigTarget
from punt_vox.personal_target_guard import PersonalTargetGuard

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_GLOBAL_LOCAL = (
    "---\n"
    "provider: polly\n"
    "voice: joanna\n"
    'vibe: "private mood"\n'
    "---\n"
    "free-form note: never copy me\n"
)


@pytest.fixture
def global_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The user's global config dir, holding personal and private settings."""
    home = tmp_path / "home"
    directory = home / ".punt-labs" / "vox"
    directory.mkdir(parents=True)
    (directory / "vox.local.md").write_text(_GLOBAL_LOCAL)
    monkeypatch.setenv("HOME", str(home))
    yield directory
    directory.chmod(0o700)  # let pytest clean up


@pytest.fixture
def checkout(global_dir: Path) -> Path:
    """A git checkout under the user's home with no vox config."""
    return init_repo(global_dir.parent.parent / "checkout").resolve()


def _first_write(checkout: Path) -> Path:
    return RepoConfigTarget(checkout).prepare(None) / "vox.local.md"


class TestSeedFromGlobalLocal:
    def test_personal_preferences_are_copied(
        self, checkout: Path, global_dir: Path
    ) -> None:
        local = _first_write(checkout)

        fields = ConfigStore(local.parent).read_field("provider")
        assert fields == "polly"

    def test_only_personal_keys_are_copied(
        self, checkout: Path, global_dir: Path
    ) -> None:
        text = _first_write(checkout).read_text()

        assert ("private mood" in text, "never copy me" in text) == (False, False)

    def test_the_new_file_is_private_and_stays_writable_for_a_read_only_source(
        self, checkout: Path, global_dir: Path
    ) -> None:
        (global_dir / "vox.local.md").chmod(0o444)

        local = _first_write(checkout)
        ConfigStore(local.parent).write_field("notify", "y")

        assert stat.S_IMODE(local.stat().st_mode) == 0o600

    def test_an_unconfirmed_ignore_skips_the_seed(
        self,
        checkout: Path,
        global_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:

        def _unconfirmed(_guard: PersonalTargetGuard, _target: Path) -> bool:
            return False

        monkeypatch.setattr(PersonalTargetGuard, "is_ignored", _unconfirmed)

        local = _first_write(checkout)

        assert not local.exists() or "polly" not in local.read_text()

    def test_an_untraversable_global_dir_does_not_abort_the_write(
        self, checkout: Path, global_dir: Path
    ) -> None:
        global_dir.chmod(0o000)

        own = RepoConfigTarget(checkout).prepare(None)

        assert own == checkout / ".punt-labs" / "vox"
