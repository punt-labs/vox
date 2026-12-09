"""Model checking is a one-off run by hand: never in make check, CI or a hook.

The checks are dry runs and file reads, so they run in the default tier: a
developer who adds model checking to a make target sees this fail in
`make check` and in the pre-push hook, not only in CI.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = ROOT / "Makefile"
THIS_FILE = Path(__file__).resolve()
# What a model-check or z-spec step would have to name to run.
MODEL_CHECK_TOKENS = ("probcli", "zspec", "z-spec", "model_check", "fuzz -t")
# Files that run without a person asking for them: CI, git hooks, the commit
# checks, the Claude Code plugin hooks and the Claude Code settings.
AUTOMATIC_DIRECTORIES = (
    ".github",
    ".githooks",
    ".punt-labs/ethos/checks",
    "plugin/hooks",
)
SETTINGS_FILE = ".claude/settings.json"
# Code those entry points run. Only the ProB binary's name is checked here:
# prose in these files may mention the z-spec tools without running them.
CALLED_DIRECTORIES = ("scripts", "tools", "tests")
CALLED_SUFFIXES = {".py", ".sh"}


def files_under(directory: str) -> list[Path]:
    """Return every file under *directory*, failing loudly when there is none."""
    root = ROOT / directory
    found = sorted(path for path in root.rglob("*") if path.is_file())
    assert found, f"{directory} holds no file; the scan would silently skip it"
    return found


def automatic_files() -> list[Path]:
    return [
        path for directory in AUTOMATIC_DIRECTORIES for path in files_under(directory)
    ]


def settings_hooks_text() -> str:
    """Return the hooks of the Claude Code settings as text.

    The rest of the file is a permission list naming the z-spec skills an agent
    may run on request, which is on demand by definition.
    """
    settings = json.loads((ROOT / SETTINGS_FILE).read_text())
    return json.dumps(settings.get("hooks", {})).lower()


def make_targets() -> set[str]:
    return set(re.findall(r"^([A-Za-z][\w-]*):", MAKEFILE.read_text(), re.MULTILINE))


def targets_run_automatically() -> list[str]:
    """Return every make target an automatic file could run.

    Any word of an automatic file that names a make target counts: an over-
    approximation, which can only make the dry run cover more, never less.
    """
    words: set[str] = set()
    for path in automatic_files():
        words.update(
            re.findall(r"[a-z][a-z0-9_-]*", path.read_text(errors="replace").lower())
        )
    return sorted((words & make_targets()) | {"check"})


def dry_run(targets: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["make", "-n", *targets],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_make_targets_run_automatically_run_no_model_checking() -> None:
    targets = targets_run_automatically()
    assert len(targets) > 5, targets
    result = dry_run(targets)
    assert result.returncode == 0, result.stderr
    for token in MODEL_CHECK_TOKENS:
        assert token not in result.stdout.lower(), (
            f"{token} in the dry run of {targets}"
        )


def test_automatic_files_name_no_model_checking() -> None:
    for path in automatic_files():
        text = path.read_text(errors="replace").lower()
        for token in MODEL_CHECK_TOKENS:
            assert token not in text, f"{path.relative_to(ROOT)} mentions {token}"
    hooks = settings_hooks_text()
    for token in MODEL_CHECK_TOKENS:
        assert token not in hooks, f"a hook in {SETTINGS_FILE} mentions {token}"


def test_scripts_tools_and_tests_never_run_model_checking() -> None:
    for directory in CALLED_DIRECTORIES:
        for path in files_under(directory):
            if path.suffix not in CALLED_SUFFIXES or path.resolve() == THIS_FILE:
                continue
            text = path.read_text(errors="replace").lower()
            for token in MODEL_CHECK_TOKENS:
                assert token not in text, (
                    f"{path.relative_to(ROOT)} mentions {token}"
                )


def test_model_checking_stays_available_on_demand() -> None:
    result = dry_run(["zspec-test"])
    assert result.returncode == 0, result.stderr
    assert "probcli" in result.stdout.lower()
