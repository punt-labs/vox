"""Behavioral tests for plugin/hooks/session-start.sh command deployment.

model.md, provider.md, voice.md, and recap.md are namespaced-only
commands (``/vox:model``, never bare ``/model``) because a bare top-level
form collides with a name Claude Code itself may claim — ``/model`` already
does. The deploy loop must skip them, and a user's own command of the same
name must survive untouched. The five
session-scoped verbs (``vox``, ``unmute``, ``mute``, ``vibe``, ``music``) are
unaffected and must keep deploying bare, unchanged. The hook grants no
permissions: it never reads or writes a settings file (``vox enable`` grants
vox's rules in the repo's own ``.claude/settings.json``).

The subprocess uses the real plugin tree, a sandboxed HOME, real system
utilities, and a recording vox-panel stub. An unenabled standalone git root
and a zero-spawn assertion prevent any real panel from reaching the live Lux
hub.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from _host_tools import GIT

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PLUGIN_SRC = _REPO_ROOT / "plugin"

pytestmark = [
    pytest.mark.subprocess,
    pytest.mark.skipif(
        shutil.which("jq") is None, reason="session-start.sh requires jq"
    ),
]

# The four commands that must deploy namespaced-only (never bare).
_NAMESPACED_ONLY = ("model", "provider", "voice", "recap")
# The five commands that must keep deploying bare, unaffected.
_BARE = ("vox", "unmute", "mute", "vibe", "music")


def _make_prod_plugin(root: Path) -> Path:
    """Copy the real plugin/ tree into ``root`` with a prod-named manifest.

    The hook's dev/prod branch reads whether ``.claude-plugin/plugin.json``
    contains the literal ``"vox-dev"``; a prod name is required for the
    deploy loop to run at all (dev mode skips it).
    """
    dest = root / "plugin"
    shutil.copytree(_PLUGIN_SRC, dest)
    manifest = dest / ".claude-plugin" / "plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["name"] = "vox"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    return dest


def _make_dev_plugin(root: Path) -> Path:
    """Copy the real plugin/ tree into ``root`` with a dev-named manifest.

    Mirrors ``_make_prod_plugin`` for the dev branch: the working-tree
    manifest carries ``"vox-dev"`` during development but is swapped to
    ``"vox"`` by ``scripts/release-plugin.sh`` at release time, so a test
    that must exercise dev mode has to force the name into the copy rather
    than trusting whatever the working tree carries.
    """
    dest = root / "plugin"
    shutil.copytree(_PLUGIN_SRC, dest)
    manifest = dest / ".claude-plugin" / "plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["name"] = "vox-dev"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    return dest


# Sentinel files registered by _run, swept at module teardown: the hook's
# panel spawn is backgrounded (`nohup ... & disown`), so a per-call instant
# check loses the race with the stub's write -- 19 of 19 leaked spawns landed
# their record only after the calling test's own assertion had already passed.
_SENTINELS: list[Path] = []


@pytest.fixture(autouse=True, scope="module")
def sweep_panel_sentinels() -> Iterator[None]:
    """Fail the module if any session-start run in it spawned a vox-panel.

    Runs three seconds after the last test: the observed landing tail for a
    backgrounded stub's write exceeds two seconds, and the module's LAST
    `_run` invocation has only this pause as its guard -- every earlier one
    also gets the elapsed time of the tests that followed it. Each sentinel's
    content names the spawning invocation
    (`<stub pid> --session-pid <watched pid>`), and its tmp directory names
    the test. With no registered sentinels (a ``-k`` run that never called
    `_run`) there is nothing to wait for, so the sleep is skipped.
    """
    yield
    if not _SENTINELS:
        return
    time.sleep(3.0)
    spawned = {s: s.read_text(encoding="utf-8") for s in _SENTINELS if s.exists()}
    assert not spawned, f"session-start.sh spawned vox-panels: {spawned}"


def _run(
    plugin_dir: Path, home: Path, *, bash: str = "bash"
) -> subprocess.CompletedProcess[str]:
    home.mkdir(parents=True, exist_ok=True)
    # A standalone git repo: the hook resolves its repo root with `git -C`,
    # and `home` nests under the enabled vox repo via pytest's TMPDIR-pinned
    # tmp_path -- without a boundary here, every run in this file resolved to
    # the real repo root, found the real enablement marker, and spawned a
    # REAL vox-panel against the live Lux hub. `home` itself has
    # no marker, so the spawn block is never reached.
    subprocess.run([GIT, "init", "-q", str(home)], check=True)
    hook = plugin_dir / "hooks" / "session-start.sh"
    stub_bin = home.parent / "panel-stub-bin"
    sentinel = home.parent / "panel-sentinel.log"
    _SENTINELS.append(sentinel)
    if not stub_bin.exists():
        stub_bin.mkdir()
        stub = stub_bin / "vox-panel"
        stub.write_text(
            '#!/usr/bin/env bash\necho "$$ $*" >> "$VOX_PANEL_SENTINEL"\n',
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    env = {
        "HOME": str(home),
        "PATH": os.pathsep.join(
            p for p in (str(stub_bin), _vox_panel_free_path()) if p
        ),
        "VOX_PANEL_SENTINEL": str(sentinel),
    }
    assert shutil.which("vox-panel", path=env["PATH"]) == str(stub_bin / "vox-panel"), (
        "the recording stub must be the only vox-panel this hook run can reach"
    )
    result = subprocess.run(
        [bash, str(hook)],
        input=json.dumps({"cwd": str(home)}),
        env=env,
        text=True,
        capture_output=True,
        cwd=home,
        check=False,
    )
    assert not sentinel.exists(), (
        f"session-start.sh spawned a vox-panel: "
        f"{sentinel.read_text(encoding='utf-8')!r}"
    )
    return result


def _system_path() -> str:
    return os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")


def _vox_panel_free_path() -> str:
    """The system PATH with every directory that contains `vox-panel` removed.

    Under `uv run` the project venv's bin -- which ships the real vox-panel --
    leads PATH, so an unstripped tail leaves the live binary reachable. Same
    helper as test_hook_gate's `_path_without_vox_panel`, local to keep the
    test modules uncoupled. Drops each whole directory, so a host that
    colocates `vox-panel` with tools the hook needs (git, jq) loses those
    tools too -- a loud, if misdirecting, failure rather than a silent one.
    Only absolute entries are kept: relative entries ("", ".", "./x", "..")
    resolve against the hook's cwd, which could still resolve a
    `./vox-panel`.
    """
    entries = _system_path().split(os.pathsep)
    return os.pathsep.join(
        d
        for d in entries
        if (p := Path(d)).is_absolute() and not (p / "vox-panel").exists()
    )


def _commands_dir(home: Path) -> Path:
    return home / ".claude" / "commands"


def _deployed_names(home: Path) -> set[str]:
    d = _commands_dir(home)
    if not d.is_dir():
        return set()
    return {p.name for p in d.glob("*.md")}


def _additional_context(result: subprocess.CompletedProcess[str]) -> str:
    if not result.stdout.strip():
        return ""
    payload = json.loads(result.stdout)
    context = payload["hookSpecificOutput"]["additionalContext"]
    assert isinstance(context, str)
    return context


def _settings_allow(home: Path) -> list[str]:
    settings = home / ".claude" / "settings.json"
    if not settings.is_file():
        return []
    data = json.loads(settings.read_text(encoding="utf-8"))
    allow = data.get("permissions", {}).get("allow", [])
    assert isinstance(allow, list)
    return [str(r) for r in allow]


class TestFreshInstallNamespacesTheFour:
    """A session with no prior deployed commands never acquires the bare four."""

    def test_namespaced_commands_are_not_deployed(self, tmp_path: Path) -> None:
        plugin_dir = _make_prod_plugin(tmp_path)
        result = _run(plugin_dir, tmp_path / "home")
        assert result.returncode == 0, result.stderr
        deployed = _deployed_names(tmp_path / "home")
        for name in _NAMESPACED_ONLY:
            assert f"{name}.md" not in deployed, (
                f"{name}.md must not be deployed bare (namespaced-only)"
            )

    def test_bare_commands_still_deploy(self, tmp_path: Path) -> None:
        plugin_dir = _make_prod_plugin(tmp_path)
        result = _run(plugin_dir, tmp_path / "home")
        assert result.returncode == 0, result.stderr
        deployed = _deployed_names(tmp_path / "home")
        for name in _BARE:
            assert f"{name}.md" in deployed

    def test_deployed_bare_content_matches_source(self, tmp_path: Path) -> None:
        plugin_dir = _make_prod_plugin(tmp_path)
        home = tmp_path / "home"
        _run(plugin_dir, home)
        for name in _BARE:
            src = (plugin_dir / "commands" / f"{name}.md").read_text(encoding="utf-8")
            dest = (_commands_dir(home) / f"{name}.md").read_text(encoding="utf-8")
            assert src == dest


class TestDevModeSkipsDeployment:
    """A vox-dev-named manifest never deploys anything.

    The dev/prod split only runs command deployment in prod mode — dev mode
    relies on the sibling prod plugin (per session-start.sh's own comment).
    A namespace regression must not hide inside "well, dev mode never
    touched it anyway", so this pins that dev mode is a true no-op here.
    """

    def test_dev_manifest_deploys_nothing(self, tmp_path: Path) -> None:
        # Force the copied manifest to "vox-dev": the working tree carries
        # that name during development but scripts/release-plugin.sh swaps
        # it to "vox" at release time, so trusting the source manifest
        # exercises prod mode on the release branch.
        plugin_dir = _make_dev_plugin(tmp_path)
        home = tmp_path / "home"
        result = _run(plugin_dir, home)
        assert result.returncode == 0, result.stderr
        assert not _commands_dir(home).exists() or not _deployed_names(home)


class TestHookWritesNoSettings:
    """The hook never reads or writes a settings file; ``vox enable`` grants."""

    def test_prod_run_creates_no_settings(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        result = _run(_make_prod_plugin(tmp_path), home)
        assert result.returncode == 0, result.stderr
        assert not (home / ".claude" / "settings.json").exists()

    def test_dev_run_creates_no_settings(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        result = _run(_make_dev_plugin(tmp_path), home)
        assert result.returncode == 0, result.stderr
        assert not (home / ".claude" / "settings.json").exists()

    def test_existing_settings_survive_a_deployment(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        settings = home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps({"permissions": {"allow": ["Skill(model)"]}}), encoding="utf-8"
        )
        before = settings.read_bytes()
        result = _run(_make_prod_plugin(tmp_path), home)
        assert result.returncode == 0, result.stderr
        assert "Deployed commands" in _additional_context(result)
        assert settings.read_bytes() == before


class TestUsersOwnCommandSurvives:
    """Session start never deletes a command vox does not ship at top level."""

    @pytest.mark.parametrize("name", ["model.md", "say.md", "enable.md", "notify.md"])
    def test_a_users_own_command_is_left_alone(self, tmp_path: Path, name: str) -> None:
        plugin_dir = _make_prod_plugin(tmp_path)
        home = tmp_path / "home"
        own = _commands_dir(home) / name
        own.parent.mkdir(parents=True)
        content = "# My own command\n\nNothing to do with vox.\n"
        own.write_text(content, encoding="utf-8")
        result = _run(plugin_dir, home)
        assert result.returncode == 0, result.stderr
        assert own.read_text(encoding="utf-8") == content


class TestDeployFailuresAreSurfaced:
    """A failed deployment must name the file and the OS error."""

    def test_undeployable_command_is_reported(self, tmp_path: Path) -> None:
        plugin_dir = _make_prod_plugin(tmp_path)
        home = tmp_path / "home"
        commands_dir = _commands_dir(home)
        commands_dir.mkdir(parents=True)
        # mkdir -p on an already-existing directory returns 0 regardless of
        # its write permission (per the hook's own comment), so a
        # pre-existing read-only commands dir is what actually exercises
        # the cp failure path, not a missing directory.
        commands_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            result = _run(plugin_dir, home)
        finally:
            commands_dir.chmod(stat.S_IRWXU)
        assert result.returncode == 0, result.stderr
        assert not (commands_dir / "vox.md").exists(), (
            "the cp genuinely failed -- nothing should have been written"
        )
        context = _additional_context(result)
        assert "Failed to deploy" in context
        assert "vox.md" in context


_STOCK_BASH = "/bin/bash"
# The empty-array "unbound variable" bug these tests regression-test was
# fixed in bash 4.4 -- a bash at or above that version, whatever binary it
# is, cannot reproduce it.
_MIN_BUGGY_BASH_VERSION = (4, 4)


def _stock_bash_version() -> tuple[int, int] | None:
    """Return (major, minor) for the bash at ``_STOCK_BASH``, or ``None``.

    ``None`` covers both "the binary is absent" and "its version couldn't be
    read" -- either way there is nothing to run the regression against.
    """
    if not Path(_STOCK_BASH).exists():
        return None
    result = subprocess.run(
        [
            _STOCK_BASH,
            "-c",
            'printf "%s.%s" "${BASH_VERSINFO[0]}" "${BASH_VERSINFO[1]}"',
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    major, _, minor = result.stdout.strip().partition(".")
    if not major.isdigit() or not minor.isdigit():
        return None
    return (int(major), int(minor))


def _stock_bash_skip_reason() -> str:
    """Return why ``TestStockMacBashCompatibility`` should skip, or "" to run.

    Checking binary presence alone is not enough: on Linux CI runners
    ``/bin/bash`` exists but is typically bash 5.x, which does not reproduce
    the bug this class regression-tests. Running there would report green
    without ever exercising the buggy code path -- false confidence, not
    coverage. The skip reason names the actual version found so a reader
    knows why the regression coverage isn't live in that environment.
    """
    version = _stock_bash_version()
    if version is None:
        return f"{_STOCK_BASH} not present or its version could not be read"
    if version >= _MIN_BUGGY_BASH_VERSION:
        return (
            f"bash {version[0]}.{version[1]} at {_STOCK_BASH} is >= "
            f"{_MIN_BUGGY_BASH_VERSION[0]}.{_MIN_BUGGY_BASH_VERSION[1]} "
            "(the version the bug was fixed in) -- found a newer bash "
            "where stock macOS's bash 3.2 was expected"
        )
    return ""


class TestStockMacBashCompatibility:
    """The hook must run under the exact bash stock macOS ships, not just PATH.

    Regression test: bash 3.2 (stock /bin/bash on every unmodified Mac, and
    still the default -- Apple has not shipped a newer bash since the GPLv3
    license change) raises "unbound variable" on "${empty_array[@]}" under
    `set -u`, even after `arr=()` -- a real bug in that bash version, fixed
    in 4.4. Every other test in this module spawns "bash" resolved via
    PATH, which on a dev machine is a newer Homebrew bash that doesn't
    reproduce the bug -- these tests spawn /bin/bash explicitly so this
    class of regression can't hide behind a modern shell again.
    """

    pytestmark = pytest.mark.skipif(
        bool(_stock_bash_skip_reason()), reason=_stock_bash_skip_reason()
    )

    def test_fresh_install_does_not_abort(self, tmp_path: Path) -> None:
        plugin_dir = _make_prod_plugin(tmp_path)
        home = tmp_path / "home"
        result = _run(plugin_dir, home, bash=_STOCK_BASH)
        assert result.returncode == 0, result.stderr
        assert "unbound variable" not in result.stderr
        deployed = _deployed_names(home)
        for name in _BARE:
            assert f"{name}.md" in deployed
        assert _settings_allow(home) == []

    def test_steady_state_session_does_not_abort(self, tmp_path: Path) -> None:
        # Nothing is left to deploy, so DEPLOYED is empty: the condition that
        # aborts the hook under bash 3.2 if the array is expanded unguarded.
        plugin_dir = _make_prod_plugin(tmp_path)
        home = tmp_path / "home"
        _run(plugin_dir, home, bash=_STOCK_BASH)
        result = _run(plugin_dir, home, bash=_STOCK_BASH)
        assert result.returncode == 0, result.stderr
        assert "unbound variable" not in result.stderr
