"""Tests for the host-program lookup the subprocess tests use."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from _host_tools import GIT, HostTool


def test_a_tool_resolves_to_an_absolute_path() -> None:
    path = Path(os.fspath(GIT))
    assert path.is_absolute()
    assert path.name == "git"


def test_a_tool_runs_as_the_first_word_of_a_command() -> None:
    done = subprocess.run(
        [GIT, "--version"], check=True, capture_output=True, text=True
    )
    assert done.stdout.startswith("git version")


def test_a_missing_program_names_itself_in_the_error() -> None:
    with pytest.raises(FileNotFoundError, match="no-such-program-here"):
        os.fspath(HostTool("no-such-program-here"))


def test_the_path_is_read_when_the_command_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "late-tool"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    tool = HostTool("late-tool")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert Path(os.fspath(tool)) == fake


def test_a_tool_is_found_on_the_path_it_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other-bin"
    other.mkdir()
    fake = other / "child-tool"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    tool = HostTool("child-tool")
    assert Path(tool.found_on(str(other))) == fake
    with pytest.raises(FileNotFoundError, match="child-tool"):
        os.fspath(tool)


def test_a_tool_prints_as_the_call_that_builds_it() -> None:
    assert repr(HostTool("tmux")) == "HostTool('tmux')"
