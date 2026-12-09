"""Model checking is a one-off run by hand: never in make check, CI or a hook."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = ROOT / "Makefile"
# What a model-check or z-spec step would have to name to run.
MODEL_CHECK_TOKENS = ("probcli", "zspec", "model_check", "fuzz -t")
# Everything that runs without a person asking for it.
AUTOMATIC_DIRECTORIES = (".github", ".githooks", ".punt-labs/ethos/checks")


def automatic_files() -> list[Path]:
    return sorted(
        path
        for directory in AUTOMATIC_DIRECTORIES
        for path in (ROOT / directory).rglob("*")
        if path.is_file()
    )


@pytest.mark.subprocess
def test_make_check_runs_no_model_checking() -> None:
    result = subprocess.run(
        ["make", "-n", "check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for token in MODEL_CHECK_TOKENS:
        assert token not in result.stdout.lower(), token


def test_ci_hooks_and_commit_checks_run_no_model_checking() -> None:
    files = automatic_files()
    assert files, "no workflow, hook or check file found; the scan would be empty"
    for path in files:
        text = path.read_text(errors="replace").lower()
        for token in MODEL_CHECK_TOKENS:
            assert token not in text, f"{path.relative_to(ROOT)} mentions {token}"


def test_model_checking_stays_available_on_demand() -> None:
    makefile = MAKEFILE.read_text()
    recipe = makefile.split("\nzspec-test:", 1)[1].split("\n\n", 1)[0]
    assert "probcli" in recipe or "PROBCLI" in recipe
    assert "on demand" in makefile.lower()
