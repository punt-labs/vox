"""A command reads strictly only what it reads or writes, by real discovery."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from _git_sandbox import init_repo
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.core.dirs import (
    find_config_dir as real_find_config_dir,
    writable_config_dir as real_writable_config_dir,
)
from punt_vox.core.repo_config import RepoConfig

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads a mode-000 file and enters any directory"
)


@pytest.fixture
def repo(outside_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a clean repo whose settings are found by the real directory walk."""
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
    monkeypatch.setattr(
        "punt_vox.core.dirs.writable_config_dir", real_writable_config_dir
    )
    monkeypatch.setattr(
        "punt_vox.cli.enablement.writable_config_dir", real_writable_config_dir
    )
    repo = init_repo(outside_repo / "clean")
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture(params=["vox.md", "vox.local.md"])
def global_file(request: pytest.FixtureRequest, hermetic_home: Path) -> Iterator[Path]:
    """Return an unreadable file in the per-user global settings directory."""
    path = hermetic_home / ".punt-labs" / "vox" / str(request.param)
    path.parent.mkdir(parents=True)
    path.write_text('---\nnotify: "n"\n---\n')
    path.chmod(0)
    yield path
    path.chmod(0o600)


class TestAGlobalFileTheCommandNeitherReadsNorCopies:
    @pytest.mark.parametrize(
        "argv",
        [["speak", "y"], ["vibe", "excited"], ["notify", "continuous"]],
        ids=" ".join,
    )
    def test_the_toggle_still_lands_in_the_repo(
        self, repo: Path, global_file: Path, argv: list[str]
    ) -> None:
        result = CliRunner().invoke(app, argv)

        assert result.exit_code == 0, result.output
        assert (repo / ".punt-labs" / "vox" / "vox.local.md").exists()


class TestThePanelStore:
    def test_an_unreadable_tracked_file_does_not_block_a_personal_toggle(
        self, hermetic_config: Path
    ) -> None:
        (hermetic_config / "vox.local.md").write_text('---\nnotify: "y"\n---\n')
        tracked = hermetic_config / "vox.md"
        tracked.chmod(0)
        try:
            RepoConfig(durable_only=True).write_fields({"notify": "c"})
        finally:
            tracked.chmod(0o600)

        assert 'notify: "c"' in (hermetic_config / "vox.local.md").read_text()


class TestARepoWhoseOnlyFileIsAnUnenterableSymlink:
    @pytest.fixture
    def link(self, repo: Path, tmp_path: Path) -> Iterator[Path]:
        sealed = tmp_path / "sealed"
        sealed.mkdir()
        (sealed / "vox.md").write_text('---\nprovider: "polly"\n---\n')
        config = repo / ".punt-labs" / "vox"
        config.mkdir(parents=True)
        (config / "vox.md").symlink_to(sealed / "vox.md")
        sealed.chmod(0o000)
        yield config / "vox.md"
        sealed.chmod(0o700)

    def test_discovery_finds_the_repo_instead_of_skipping_it(
        self, repo: Path, link: Path
    ) -> None:
        assert real_find_config_dir() == link.parent

    def test_status_names_the_file(self, repo: Path, link: Path) -> None:
        result = CliRunner().invoke(app, ["status"])

        assert result.exit_code == 0, result.output
        assert f"settings file unreadable: {link}" in result.output

    def test_a_command_that_derives_from_settings_refuses_by_name(
        self, repo: Path, link: Path
    ) -> None:
        result = CliRunner().invoke(app, ["speak", "y"])

        assert result.exit_code == 1
        assert f"Error: {link}" in result.stderr
