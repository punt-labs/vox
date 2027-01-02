"""The requirement ``make install`` adds is the one the lock pins, in either form."""

from __future__ import annotations

import shlex
import subprocess
from itertools import pairwise
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from _host_tools import MAKE

from tools.locked_requirement import locked_requirement

ROOT = Path(__file__).resolve().parents[1]
_COMMIT = "punt-lux @ git+https://github.com/punt-labs/lux@1c576cac"
_PUBLISHED = "punt-lux==0.42.0"


@pytest.mark.parametrize("pinned", [_COMMIT, _PUBLISHED])
def test_the_line_of_the_named_package_is_returned(
    monkeypatch: pytest.MonkeyPatch, pinned: str
) -> None:
    export = f"idna==3.18\npunt-lux-client==0.41.0\n{pinned}\npunt-observe==0.1.1\n"
    monkeypatch.setattr(
        "tools.locked_requirement.subprocess.check_output",
        MagicMock(return_value=export),
    )

    assert locked_requirement("punt-lux") == pinned


def test_a_package_the_lock_does_not_have_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "tools.locked_requirement.subprocess.check_output",
        MagicMock(return_value="punt-lux-client==0.41.0\n"),
    )

    with pytest.raises(LookupError, match="punt-lux"):
        locked_requirement("punt-lux")


def test_make_install_passes_the_locked_requirement_to_uv() -> None:
    """Without it uv takes the newest version in range.

    While that is also the locked version, the installed-Lux test cannot tell.
    """
    dry_run = subprocess.run(
        [MAKE, "-n", "install"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    [install] = [
        shlex.split(command)
        for command in dry_run.stdout.replace("\\\n", " ").splitlines()
        if "uv tool install" in command and not command.startswith("#")
    ]

    lookup = "uv run --no-project python tools/locked_requirement.py punt-lux"
    assert install[:5] == [f"lux=$({lookup})", "&&", "uv", "tool", "install"]
    assert ("--with", "$lux") in pairwise(install)
