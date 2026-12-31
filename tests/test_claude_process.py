"""ClaudeProcess believes CLAUDE_PID only of a live ancestor."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from punt_vox.plugins.claude_code.claude_process import ClaudeProcess

if TYPE_CHECKING:
    from collections.abc import Callable


def _tree(parents: dict[int, int]) -> Callable[[int], int]:
    """Return a process tree above this process: its parent, then *parents*."""
    return lambda pid: parents.get(pid, 0)


def test_a_grandparent_is_the_main_agent() -> None:
    parents = _tree({os.getppid(): 4242, 4242: 1})
    assert ClaudeProcess("4242", parents).agent_id() == "4242"


@pytest.mark.parametrize("claimed", ["", "0", "1", "4243", "not-a-pid"])
def test_a_process_that_is_no_ancestor_is_refused(claimed: str) -> None:
    parents = _tree({os.getppid(): 4242, 4242: 1})
    with pytest.raises(ValueError, match="CLAUDE_PID"):
        ClaudeProcess(claimed, parents).agent_id()


def test_the_real_parent_chain_is_walked(monkeypatch: pytest.MonkeyPatch) -> None:
    done = subprocess.run(
        ["/bin/ps", "-o", "ppid=", "-p", str(os.getppid())],
        capture_output=True,
        text=True,
        check=True,
    )
    grandparent = done.stdout.strip()
    monkeypatch.setenv("CLAUDE_PID", grandparent)
    if grandparent in {"0", "1"}:
        with pytest.raises(ValueError, match="CLAUDE_PID"):
            ClaudeProcess.from_environment().agent_id()
    else:
        assert ClaudeProcess.from_environment().agent_id() == grandparent


def test_ps_answers_where_there_is_no_proc() -> None:
    assert ClaudeProcess._parent_from_ps(os.getpid()) == os.getppid()


def test_a_process_that_has_gone_has_no_parent() -> None:
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    assert gone.wait() == 0
    assert ClaudeProcess._parent(gone.pid) == 0


def test_a_command_name_with_spaces_and_parentheses_is_read_past(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stat(_path: Path, encoding: str) -> str:
        del encoding
        return "77 (odd ) name (x) S 4242 77 77 0"

    monkeypatch.setattr(Path, "read_text", stat)
    assert ClaudeProcess._parent(77) == 4242


def test_a_ps_that_fails_is_a_system_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired("ps", 5)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(OSError, match="ps did not answer"):
        ClaudeProcess._parent_from_ps(77)
