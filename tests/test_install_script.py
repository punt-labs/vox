"""End-to-end behavioural tests for ``install.sh``.

``install.sh`` cannot be unit-tested in-process, so these tests run the real
script under a sandboxed ``PATH`` of stub executables that log their argv. The
stubs make every external command (``uv``, ``claude``, ``git``, ``ssh``,
``vox``) succeed without touching the network or the real system, so the test
observes exactly which steps ran.

There is one install and it installs everything: it takes no options and has
no opt-outs. The plugin steps (the ``claude plugin ...`` calls) are skipped
only when ``claude`` or ``git`` is absent; the binary install and daemon always
run. A host that cannot install a system package vox needs fails the install,
naming the packages. Any argument but ``--help`` exits 2.

vox's agent guide is repo-scoped: only ``vox enable`` deposits it. The
installer never touches the user's ``~/.claude/CLAUDE.md`` or a user-scope
``~/.punt-labs/vox/CLAUDE.md``.
"""

from __future__ import annotations

import ipaddress
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from _host_tools import SH

_INSTALL_SH = Path(__file__).resolve().parent.parent / "install.sh"

# Every test spawns a real `sh install.sh` subprocess under a sandboxed PATH.
pytestmark = pytest.mark.subprocess

# Each stub logs its own name + argv to $VOX_TEST_LOG, then behaves just enough
# for install.sh to proceed. `claude plugin list` must echo the installed
# plugin id so the post-install verification grep passes; `ssh` must report
# "successfully authenticated" so the HTTPS-rewrite fallback (and any real
# `git config --global` write) never fires.
_STUBS: dict[str, str] = {
    "uv": '#!/bin/sh\nprintf "uv %s\\n" "$*" >> "$VOX_TEST_LOG"\nexit 0\n',
    "claude": (
        "#!/bin/sh\n"
        'printf "claude %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
        'case "$*" in\n'
        '  "plugin list") echo "vox@punt-labs" ;;\n'
        "esac\n"
        "exit 0\n"
    ),
    "git": '#!/bin/sh\nprintf "git %s\\n" "$*" >> "$VOX_TEST_LOG"\nexit 0\n',
    # `mpv --version` must echo a parseable version line so install.sh's version
    # gate (mirroring `MpvCheck` in doctor_mpv.py) can read it. The reported
    # version comes from MPV_FAKE_VERSION (set by the sandbox); an empty value
    # simulates a build whose `--version` carries no version token (unreadable).
    "mpv": (
        "#!/bin/sh\n"
        'printf "mpv %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
        'case "$*" in\n'
        "  *--version*)\n"
        '    if [ -n "${MPV_FAKE_VERSION-}" ]; then\n'
        '      echo "mpv ${MPV_FAKE_VERSION} Copyright (c) test build"\n'
        "    else\n"
        '      echo "mpv (unknown build)"\n'
        "    fi\n"
        "    ;;\n"
        "esac\n"
        "exit 0\n"
    ),
    "espeak-ng": (
        '#!/bin/sh\nprintf "espeak-ng %s\\n" "$*" >> "$VOX_TEST_LOG"\nexit 0\n'
    ),
    "ffmpeg": '#!/bin/sh\nprintf "ffmpeg %s\\n" "$*" >> "$VOX_TEST_LOG"\nexit 0\n',
    "ssh": (
        "#!/bin/sh\n"
        'printf "ssh %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
        'echo "successfully authenticated"\n'
        "exit 0\n"
    ),
    "vox": '#!/bin/sh\nprintf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\nexit 0\n',
    # install.sh asks python3 how ctypes finds PortAudio, so the stub answers
    # `find_library('portaudio')` from the VOX_TEST_PORTAUDIO marker (see
    # ldconfig below) and reports 3.13 to the version probe.
    "python3": (
        "#!/bin/sh\n"
        'printf "python3 %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
        'case "$*" in\n'
        '  *find_library*) [ -e "$VOX_TEST_PORTAUDIO" ]; exit ;;\n'
        "  *major*) echo 3 ;;\n"
        "  *minor*) echo 13 ;;\n"
        "esac\n"
        "exit 0\n"
    ),
    # `ldconfig -p` lists the PortAudio library while the file named by
    # VOX_TEST_PORTAUDIO exists; a package-manager stub creates it to model
    # an install. The sandbox creates it by default (PortAudio present). It is
    # the fallback detector when python3 is absent.
    "ldconfig": (
        "#!/bin/sh\n"
        'printf "ldconfig %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
        'if [ -e "$VOX_TEST_PORTAUDIO" ]; then\n'
        '  echo "	libportaudio.so.2 (libc6,x86-64) => /usr/lib/libportaudio.so.2"\n'
        "fi\n"
        "exit 0\n"
    ),
}


@dataclass(frozen=True)
class InstallRun:
    """The observable result of one sandboxed ``install.sh`` invocation."""

    returncode: int
    stdout: str
    stderr: str
    log: str
    home: Path

    def ran(self, fragment: str) -> bool:
        """Return whether any stub logged an argv line containing ``fragment``."""
        return fragment in self.log

    def wrote_home_file(self, relative: str) -> bool:
        """Return whether the run left a file at ``relative`` under its HOME."""
        return (self.home / relative).exists()


class InstallSandbox:
    """A stubbed ``PATH`` and workdir for running ``install.sh`` harmlessly."""

    _bin: Path
    _work: Path
    _xdg: Path
    _log: Path
    _portaudio: Path

    def __new__(cls, root: Path) -> InstallSandbox:
        self = super().__new__(cls)
        self._bin = root / "bin"
        self._work = root / "work"
        self._xdg = root / "xdg"
        self._log = root / "invocations.log"
        self._portaudio = root / "portaudio-installed"
        for directory in (self._bin, self._work, self._xdg):
            directory.mkdir(parents=True, exist_ok=True)
        self._write_stubs()
        return self

    @property
    def work(self) -> Path:
        """The directory ``install.sh`` runs in (also its ``HOME``)."""
        return self._work

    @property
    def portaudio(self) -> Path:
        """The marker whose presence makes the stub ``ldconfig`` list PortAudio."""
        return self._portaudio

    def _write_stubs(self) -> None:
        for name, body in _STUBS.items():
            path = self._bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)

    def stub(self, name: str, body: str) -> None:
        """Write a ``/bin/sh`` stub called ``name`` running ``body``."""
        path = self._bin / name
        path.write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
        path.chmod(0o755)

    def strip_to_base(self, uid: str = "1000", os_name: str = "Linux") -> None:
        """Leave only base tools in the sandbox: no mpv, no sudo.

        ``uname`` and ``id`` are stubs so the result does not depend on the
        host OS or the user running the tests.
        """
        (self._bin / "mpv").unlink()
        for name in ("sh", "awk", "grep", "mkdir"):
            executable = shutil.which(name)
            assert executable is not None
            (self._bin / name).symlink_to(executable)
        self.stub("uname", f"echo {os_name}\n")
        self.stub("id", f"echo {uid}\n")
        # A root-owned __pycache__ is reported for any `-user root` probe, so
        # the cleanup step runs; every other call finds nothing.
        self.stub(
            "find",
            'case "$*" in\n  *"-user root"*) echo "$1/x" ;;\nesac\nexit 0\n',
        )

    def restore_mpv(self) -> None:
        """Put the stub ``mpv`` back after :meth:`strip_to_base` removed it."""
        path = self._bin / "mpv"
        path.write_text(_STUBS["mpv"], encoding="utf-8")
        path.chmod(0o755)

    def remove(self, name: str) -> None:
        """Take the stub command ``name`` out of the sandbox."""
        (self._bin / name).unlink()

    def package_manager_providing(self, *tools: str, name: str = "apt-get") -> None:
        """Stub *name* so installing a package named after a tool provides it.

        The stub can only use builtins and symlinked tools, so a provided tool
        is a pre-written stub that it copies into the sandbox ``bin``. An
        install naming PortAudio makes PortAudio visible, as before.
        """
        pending = self._bin.parent / "pending"
        pending.mkdir(exist_ok=True)
        cp = shutil.which("cp")
        assert cp is not None
        if not (self._bin / "cp").exists():
            (self._bin / "cp").symlink_to(cp)
        body = f'printf "{name} %s\\n" "$*" >> "$VOX_TEST_LOG"\ncase "$*" in\n'
        for tool in tools:
            (pending / tool).write_text(_STUBS[tool], encoding="utf-8")
            (pending / tool).chmod(0o755)
            copy = f"cp '{pending}/{tool}' '{self._bin}/{tool}'"
            body += f'  *install*" {tool}"*) {copy} ;;\n'
        body += f"  *portaudio*) : > '{self._portaudio}' ;;\nesac\nexit 0\n"
        self.stub(name, body)

    def run(
        self,
        *args: str,
        mpv_version: str = "0.38.0",
        portaudio: bool = True,
        system_path: bool = True,
        extra_env: dict[str, str] | None = None,
    ) -> InstallRun:
        """Run ``install.sh`` with ``args`` under the sandbox, return the result.

        ``mpv_version`` is the version the stub ``mpv``
        reports from ``--version`` (default a value well above the pinned
        minimum so the version gate passes); an empty string makes the stub
        emit a build line with no version token, exercising the unreadable
        path. Only the stub ``bin`` is on ``PATH`` besides the base system
        dirs, and ``XDG_DATA_HOME`` points at an empty temp tree so the
        root-owned-``__pycache__`` cleanup (which would ``sudo``) never fires.
        ``system_path=False`` restricts command discovery to the sandbox alone.
        ``portaudio=False`` starts the run with the stub ``ldconfig`` listing
        no PortAudio library.
        ``extra_env`` adds further variables to the script's environment.
        """
        if self._log.exists():
            self._log.unlink()
        if portaudio:
            self._portaudio.touch()
        elif self._portaudio.exists():
            self._portaudio.unlink()
        env = {
            "PATH": (
                f"{self._bin}:/usr/bin:/bin:/usr/sbin:/sbin"
                if system_path
                else str(self._bin)
            ),
            "HOME": str(self._work),
            "XDG_DATA_HOME": str(self._xdg),
            "VOX_TEST_LOG": str(self._log),
            "VOX_TEST_PORTAUDIO": str(self._portaudio),
            "MPV_FAKE_VERSION": mpv_version,
            "TERM": "dumb",
        }
        env.update(extra_env or {})
        proc = subprocess.run(
            [SH, str(_INSTALL_SH), *args],
            cwd=self._work,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        log = self._log.read_text(encoding="utf-8") if self._log.exists() else ""
        return InstallRun(proc.returncode, proc.stdout, proc.stderr, log, self._work)


@pytest.fixture
def sandbox(tmp_path: Path) -> InstallSandbox:
    return InstallSandbox(tmp_path)


class TestPluginInstallDefault:
    """With no flag and both capabilities present, the plugin is installed."""

    def test_default_installs_plugin(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run()
        assert result.returncode == 0, result.stderr
        assert result.ran("claude plugin install vox@punt-labs")
        assert result.ran("claude plugin marketplace")

    def test_default_still_installs_cli(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run()
        assert result.ran("uv tool install")


def test_missing_git_is_installed_for_the_plugin(sandbox: InstallSandbox) -> None:
    # The plugin needs git; with Claude Code present the installer installs
    # git like any other system package rather than skipping the plugin.
    sandbox.strip_to_base(uid="0")
    sandbox.restore_mpv()
    sandbox.remove("git")
    sandbox.package_manager_providing("git")
    result = sandbox.run(system_path=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.ran("apt-get install -y git")
    assert "git installed" in result.stdout
    assert result.ran("claude plugin install vox@punt-labs")


def test_missing_git_without_claude_is_not_installed(
    sandbox: InstallSandbox,
) -> None:
    sandbox.strip_to_base(uid="0")
    sandbox.restore_mpv()
    sandbox.remove("git")
    sandbox.remove("claude")
    sandbox.package_manager_providing("git")
    result = sandbox.run(system_path=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not result.ran("install -y git")
    assert not result.ran("claude plugin")


def test_missing_claude_installs_the_cli_only(
    sandbox: InstallSandbox, tmp_path: Path
) -> None:
    (tmp_path / "bin" / "claude").unlink()
    result = sandbox.run()
    assert result.returncode == 0, result.stderr
    assert "'claude' CLI not found" in result.stdout
    assert result.ran("uv tool install")
    assert result.ran("vox daemon install")
    assert "vox CLI is ready" in result.stdout
    assert "Restart Claude Code" not in result.stdout
    assert "install Claude Code and re-run this installer" in result.stdout


class TestNoVariants:
    """There is one install: no flag or variable changes what it installs."""

    @pytest.mark.parametrize("flag", ["--no-plugin", "--cli-only"])
    def test_a_variant_flag_is_an_unknown_option(
        self, sandbox: InstallSandbox, flag: str
    ) -> None:
        result = sandbox.run(flag)
        assert result.returncode == 2
        assert f"unknown option: {flag}" in result.stderr
        assert not result.ran("uv tool install")

    def test_the_old_plugin_opt_out_variable_changes_nothing(
        self, sandbox: InstallSandbox
    ) -> None:
        result = sandbox.run(extra_env={"VOX_NO_PLUGIN": "1"})
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("claude plugin install vox@punt-labs")
        assert "VOX_NO_PLUGIN" not in result.stdout

    def test_the_old_system_deps_opt_out_variable_changes_nothing(
        self, sandbox: InstallSandbox
    ) -> None:
        # Every system package is missing, so the variable would have to
        # suppress real installs for the old behavior to show.
        sandbox.strip_to_base(uid="0")
        sandbox.remove("espeak-ng")
        sandbox.package_manager_providing("mpv", "espeak-ng")
        result = sandbox.run(
            system_path=False,
            portaudio=False,
            extra_env={"VOX_NO_SYSTEM_DEPS": "1"},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("apt-get install -y espeak-ng")
        assert result.ran("apt-get install -y mpv")
        assert result.ran("apt-get install -y libportaudio2")
        assert "VOX_NO_SYSTEM_DEPS" not in result.stdout

    @pytest.mark.parametrize(
        "name", ["VOX_NO_PLUGIN", "VOX_NO_SYSTEM_DEPS", "--no-plugin"]
    )
    def test_installer_text_names_no_variant(self, name: str) -> None:
        assert name not in _INSTALL_SH.read_text(encoding="utf-8")


class TestNoUserScopeGuide:
    """The installer never registers a user-scope guide.

    The agent guide is deposited per repo by ``vox enable``; a user-scope
    ``@``-import would load vox guidance into every session, enabled or not.
    """

    def test_never_invokes_register_guidance(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run()
        assert result.returncode == 0, result.stderr
        assert not result.ran("register-guidance")

    def test_never_writes_user_claude_md(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run()
        assert not result.wrote_home_file(".claude/CLAUDE.md")

    def test_never_writes_user_scope_vox_guide(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run()
        assert not result.wrote_home_file(".punt-labs/vox/CLAUDE.md")

    def test_installer_text_never_names_register_guidance(self) -> None:
        # The stubbed vox cannot write files, so pin the script text too: a
        # reintroduced call would be caught even where the stub hides its effect.
        assert "register-guidance" not in _INSTALL_SH.read_text(encoding="utf-8")


class TestMpvVersionGate:
    """The mpv gate enforces MPV_MIN_VERSION, not mere presence.

    ``vox doctor`` (``MpvCheck`` in doctor_mpv.py) fails an mpv older than
    the pinned ``MPV_MIN_VERSION`` (0.35.0). The installer must fail at the
    same tier so a box that passes install also passes doctor -- otherwise a
    distro shipping an older mpv installs "successfully" then cannot play
    program audio. The gate runs BEFORE the package install (Step 4), so a
    too-old or unreadable mpv stops the install before ``uv tool install``.
    """

    def test_new_enough_mpv_passes_and_installs(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run(mpv_version="0.38.0")
        assert result.returncode == 0, result.stderr
        assert result.ran("uv tool install")

    def test_exact_minimum_mpv_passes(self, sandbox: InstallSandbox) -> None:
        # 0.35.0 is the pinned floor; equal must pass (>=, not >).
        result = sandbox.run(mpv_version="0.35.0")
        assert result.returncode == 0, result.stderr
        assert result.ran("uv tool install")

    def test_too_old_mpv_is_upgraded_and_fails_when_still_too_old(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.package_manager_providing("mpv")
        result = sandbox.run(system_path=False, mpv_version="0.34.0")
        assert result.returncode == 1
        assert result.ran("apt-get install -y mpv")
        assert "too old" in result.stdout
        assert "0.35.0" in result.stdout
        # The installer knows only that the mpv on PATH is still old, not why:
        # it names that binary, and claims nothing about what is available.
        assert (
            f"the mpv on PATH ({result.home.parent / 'bin' / 'mpv'})" in result.stdout
        )
        assert "is still 0.34.0 after the package manager ran" in result.stdout
        assert "newest" not in result.stdout
        # Hard-tier failure: it stops before the package install (Step 4).
        assert not result.ran("uv tool install")

    def test_too_old_mpv_is_upgraded(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.package_manager_providing("mpv")
        # The upgraded mpv reports a new enough version whatever the env says.
        newer = tmp_path / "pending" / "mpv"
        newer.write_text(
            '#!/bin/sh\nprintf "mpv %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'echo "mpv 0.38.0 Copyright (c) test build"\n',
            encoding="utf-8",
        )
        result = sandbox.run(system_path=False, mpv_version="0.34.0")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Upgrading mpv 0.34.0" in result.stdout
        assert "mpv 0.38.0 (>= 0.35.0)" in result.stdout
        assert result.ran("uv tool install")

    def test_unreadable_mpv_version_fails_before_install(
        self, sandbox: InstallSandbox
    ) -> None:
        # An mpv whose --version carries no version token is a hard failure,
        # not a silent pass.
        result = sandbox.run(mpv_version="")
        assert result.returncode == 1
        assert "unreadable" in result.stdout
        assert not result.ran("uv tool install")


class TestCallExtraInstalled:
    """The standard install carries everything ``vox call`` needs.

    ``sounddevice`` ships in the ``call`` extra, so a bare ``punt-vox`` install
    leaves ``vox doctor`` reporting microphone capture as unavailable.
    """

    def test_installs_the_call_extra(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run()
        assert result.returncode == 0, result.stdout + result.stderr
        (install,) = [
            line for line in result.log.splitlines() if "uv tool install" in line
        ]
        assert "punt-vox[call]==" in install


class TestPortAudioProvisioning:
    """Linux installs PortAudio the way it installs mpv.

    ``sounddevice`` binds the PortAudio C library. Its macOS wheel bundles
    the library; on Linux it loads the system's ``libportaudio.so.2``, found
    through ``ldconfig``.
    """

    @staticmethod
    def _package_manager(
        sandbox: InstallSandbox,
        name: str = "apt-get",
        *,
        succeeds: bool = True,
        provides: bool = True,
    ) -> None:
        """Stub *name*: it logs, and an install naming PortAudio provides it.

        ``succeeds=False`` makes every call fail; ``provides=False`` makes the
        install succeed without the library becoming visible to the loader.
        """
        body = f'printf "{name} %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
        if not succeeds:
            body += "exit 100\n"
        elif provides:
            marker = sandbox.portaudio
            body += f"case \"$*\" in *portaudio*) : > '{marker}' ;; esac\n"
        sandbox.stub(name, body)

    @classmethod
    def _apt_get(cls, sandbox: InstallSandbox, *, succeeds: bool = True) -> None:
        cls._package_manager(sandbox, succeeds=succeeds)

    def test_present_portaudio_is_not_installed(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        self._apt_get(sandbox)
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "PortAudio found" in result.stdout
        assert not result.ran("apt-get")

    def test_missing_portaudio_is_installed_with_apt(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        self._apt_get(sandbox)
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("apt-get install -y libportaudio2")
        assert "PortAudio installed" in result.stdout
        assert result.log.index("apt-get install -y libportaudio2") < result.log.index(
            "uv tool install"
        )

    def test_failed_portaudio_install_stops_before_the_package(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        self._apt_get(sandbox, succeeds=False)
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 1
        assert "Could not install PortAudio" in result.stdout
        assert "libportaudio2" in result.stdout
        assert not result.ran("uv tool install")

    def test_apt_refreshes_its_package_lists_first(
        self, sandbox: InstallSandbox
    ) -> None:
        # A fresh container has empty lists; the install fails without them.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        self._apt_get(sandbox)
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.log.index("apt-get update") < result.log.index(
            "apt-get install -y libportaudio2"
        )

    @pytest.mark.parametrize(
        ("manager", "command"),
        [
            ("dnf", "dnf install -y portaudio"),
            ("pacman", "pacman -S --noconfirm portaudio"),
        ],
    )
    def test_missing_portaudio_is_installed_with_other_managers(
        self, sandbox: InstallSandbox, manager: str, command: str
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        self._package_manager(sandbox, manager)
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran(command)
        assert "PortAudio installed" in result.stdout

    def test_no_package_manager_is_named(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 1
        assert "no supported package manager (apt-get, dnf, pacman) found" in (
            result.stdout
        )
        assert not result.ran("uv tool install")

    def test_an_install_the_loader_still_cannot_find_fails(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        self._package_manager(sandbox, provides=False)
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 1
        assert result.ran("apt-get install -y libportaudio2")
        assert "Could not install PortAudio" in result.stdout
        assert not result.ran("uv tool install")

    def test_detection_asks_python_how_ctypes_finds_portaudio(
        self, sandbox: InstallSandbox
    ) -> None:
        # sounddevice loads PortAudio through ctypes.util.find_library, so
        # the installer asks the same question rather than reading ldconfig.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("find_library('portaudio')")
        assert not result.ran("ldconfig")

    def test_detection_runs_python_isolated(self, sandbox: InstallSandbox) -> None:
        # install.sh runs in the user's current directory; without -I a
        # ctypes.py planted there would be imported and run as the user.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        (detect,) = [line for line in result.log.splitlines() if "find_library" in line]
        assert detect.startswith("python3 -I -c ")

    def test_ldconfig_is_the_fallback_without_python3(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        (tmp_path / "bin" / "python3").unlink()
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "PortAudio found" in result.stdout
        assert result.ran("ldconfig -p")

    def test_missing_sudo_fails_naming_the_packages(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 1
        assert (
            "Could not install PortAudio (apt: libportaudio2; dnf or pacman:"
            " portaudio): sudo not found, and this user is not root."
        ) in result.stdout
        assert not result.ran("uv tool install")

    def test_macos_needs_no_portaudio_step(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base(os_name="Darwin")
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert not result.ran("ldconfig")
        assert "PortAudio" not in result.stdout


class TestNoLegacyConfigMigration:
    """The installer carries no migration code: a legacy ``.vox/`` is left alone."""

    def test_legacy_config_is_neither_moved_nor_mentioned(
        self, sandbox: InstallSandbox
    ) -> None:
        legacy = sandbox.work / ".vox" / "config.md"
        legacy.parent.mkdir()
        legacy.write_text("notify: y\n", encoding="utf-8")
        result = sandbox.run()
        assert result.returncode == 0, result.stderr
        assert legacy.read_text(encoding="utf-8") == "notify: y\n"
        assert not (sandbox.work / ".punt-labs" / "vox" / "config.md").exists()
        output = result.stdout + result.stderr
        assert ".vox/config.md" not in output
        assert "legacy migration" not in output

    def test_installer_text_has_no_migration_block(self) -> None:
        assert "_migrate_legacy_config" not in _INSTALL_SH.read_text(encoding="utf-8")


class TestSystemDeps:
    """System packages vox needs are installed, or the install fails naming them.

    A non-root Linux user without ``sudo`` cannot install packages, so the
    installer stops with the packages it could not install; nothing is skipped
    and the CLI is not installed half-provisioned.
    """

    def test_missing_sudo_fails_naming_mpv(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base()
        result = sandbox.run(system_path=False)
        assert result.returncode == 1
        assert (
            "Could not install mpv (macOS: brew mpv; apt, dnf or pacman: mpv):"
            " sudo not found, and this user is not root."
        ) in result.stdout
        assert not result.ran("uv tool install")
        assert not result.ran("vox daemon install")

    def test_missing_sudo_with_root_owned_pycache_fails(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        (tmp_path / "xdg" / "uv" / "tools" / "punt-vox").mkdir(parents=True)
        result = sandbox.run(system_path=False)
        assert result.returncode == 1
        assert "Could not remove the root-owned __pycache__" in result.stdout
        assert "sudo not found, and this user is not root" in result.stdout
        assert not result.ran("uv tool install")

    def test_sudo_cleans_a_root_owned_pycache(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub("sudo", 'printf "sudo %s\\n" "$*" >> "$VOX_TEST_LOG"\n')
        (tmp_path / "xdg" / "uv" / "tools" / "punt-vox").mkdir(parents=True)
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("sudo find")
        assert result.ran("uv tool install")

    @pytest.mark.parametrize("directory", ["plain", "with space"])
    def test_root_without_sudo_installs_mpv_directly(
        self, tmp_path: Path, directory: str
    ) -> None:
        # A checkout or pytest base temp with a space must not break the stub.
        root = tmp_path / directory
        sandbox = InstallSandbox(root)
        sandbox.strip_to_base(uid="0")
        # The apt-get stub can only use builtins and symlinked tools, so the
        # mpv it "installs" is a pre-written executable that it copies in.
        pending = root / "pending"
        pending.mkdir()
        (pending / "mpv").write_text(_STUBS["mpv"], encoding="utf-8")
        (pending / "mpv").chmod(0o755)
        cp = shutil.which("cp")
        assert cp is not None
        (root / "bin" / "cp").symlink_to(cp)
        sandbox.stub(
            "apt-get",
            'printf "apt-get %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            f"cp '{pending}/mpv' '{root}/bin/mpv'\n",
        )
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("apt-get install -y mpv")
        assert "skipped mpv" not in result.stdout
        assert "mpv installed" in result.stdout

    @staticmethod
    def _failing_daemon_vox() -> str:
        """A ``vox`` whose daemon install fails after registering the unit."""
        return (
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in\n'
            '  "daemon install")\n'
            '    echo "vox daemon install failed: health check timed out" >&2\n'
            "    exit 1 ;;\n"
            '  "daemon status")\n'
            '    printf "status-env host=%s port=%s token=%s bind=%s\\n" '
            '"${VOXD_HOST-unset}" "${VOXD_PORT-unset}" "${VOXD_TOKEN-unset}" '
            '"${VOXD_BIND-unset}" >> "$VOX_TEST_LOG"\n'
            '    echo "voxd registered but not serving" ;;\n'
            "esac\nexit 0\n"
        )

    def test_failed_daemon_install_reports_its_own_error_and_state(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub("vox", self._failing_daemon_vox())
        result = sandbox.run(system_path=False)
        assert result.returncode == 1, result.stdout + result.stderr
        daemon_part = result.stdout[result.stdout.index("Installing vox daemon") :]
        # The command's own error and its real registration state are shown;
        # the package-install policy is not blamed for a command that ran.
        assert "health check timed out" in daemon_part
        assert "voxd registered but not serving" in daemon_part
        assert "sudo not found" not in daemon_part
        assert "NOT ready" in daemon_part
        assert "is not installed" not in daemon_part
        assert "CLI is ready" not in result.stdout
        assert "is ready!" not in result.stdout

    def test_failed_install_is_reported_even_when_an_old_daemon_answers(
        self, sandbox: InstallSandbox
    ) -> None:
        # `vox daemon install` can fail before it stops the previous voxd
        # (preflight, the keys write, a refused bootout); that old voxd still
        # answers `vox daemon status`. The installer reports install's own
        # result, never "ready" on the strength of a daemon that answers.
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        vox = (
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in\n'
            '  "daemon install")\n'
            '    echo "vox daemon install failed: launchctl bootout refused" >&2\n'
            "    exit 1 ;;\n"
            '  "daemon status")\n'
            '    echo "Daemon: ok on port 8421" ;;\n'
            "esac\nexit 0\n"
        )
        sandbox.stub("vox", vox)
        result = sandbox.run(system_path=False)
        assert result.returncode == 1, result.stdout + result.stderr
        assert "launchctl bootout refused" in result.stdout
        assert "NOT ready" in result.stdout
        assert "is ready!" not in result.stdout
        assert "CLI is ready" not in result.stdout

    def test_status_check_ignores_a_remote_daemon_in_the_environment(
        self, sandbox: InstallSandbox
    ) -> None:
        # A healthy remote daemon must not be shown for a failed local install.
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub("vox", self._failing_daemon_vox())
        remote = {
            "VOXD_HOST": "remote.example",
            "VOXD_PORT": "9999",
            "VOXD_TOKEN": "secret",
            "VOXD_BIND": "192.0.2.1",
        }
        result = sandbox.run(system_path=False, extra_env=remote)
        assert result.ran("vox daemon status")
        assert result.ran("status-env host=unset port=unset token=unset bind=unset")

    def test_doctor_checks_the_local_install_from_home(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        # The gate judges what this run installed: the local daemon, not one a
        # VOXD_* setting names, and no repo the user happens to be standing in
        # (doctor checks an enabled repo's guide, which install.sh cannot fix).
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub(
            "vox",
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in\n'
            "  doctor)\n"
            '    printf "doctor-env dir=%s host=%s port=%s token=%s bind=%s\\n" '
            '"$PWD" "${VOXD_HOST-unset}" "${VOXD_PORT-unset}" '
            '"${VOXD_TOKEN-unset}" "${VOXD_BIND-unset}" >> "$VOX_TEST_LOG" ;;\n'
            "esac\nexit 0\n",
        )
        home = tmp_path / "home"
        home.mkdir()
        remote = {
            "HOME": str(home),
            "VOXD_HOST": "remote.example",
            "VOXD_PORT": "9999",
            "VOXD_TOKEN": "secret",
            "VOXD_BIND": "192.0.2.1",
        }
        result = sandbox.run(system_path=False, extra_env=remote)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran(
            f"doctor-env dir={home} host=unset port=unset token=unset bind=unset"
        )

    @pytest.mark.parametrize(
        "bind",
        [str(ipaddress.IPv4Address(0)), str(ipaddress.IPv4Address("127.0.0.1"))],
    )
    def test_doctor_reaches_a_loopback_reachable_bind_on_127_0_0_1(
        self, sandbox: InstallSandbox, bind: str
    ) -> None:
        # The remote-setup guide installs with VOXD_BIND=0.0.0.0, which voxd
        # also serves on 127.0.0.1, so doctor's default local address reaches
        # the daemon this run installed.
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub(
            "vox",
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in\n'
            "  doctor)\n"
            '    printf "doctor-env host=%s bind=%s\\n" '
            '"${VOXD_HOST-unset}" "${VOXD_BIND-unset}" >> "$VOX_TEST_LOG" ;;\n'
            "esac\nexit 0\n",
        )
        result = sandbox.run(
            system_path=False,
            extra_env={"VOXD_BIND": bind, "VOXD_HOST": "remote.example"},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("doctor-env host=unset bind=unset\n")

    def test_doctor_runs_when_home_cannot_be_entered(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        # A HOME that cannot be entered must not read as a doctor failure:
        # doctor still runs, from /, and its own result decides.
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub(
            "vox",
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in\n'
            '  doctor) printf "doctor-dir=%s\\n" "$PWD" >> "$VOX_TEST_LOG" ;;\n'
            "esac\nexit 0\n",
        )
        result = sandbox.run(
            system_path=False, extra_env={"HOME": str(tmp_path / "gone")}
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("doctor-dir=/\n")
        assert "NOT ready" not in result.stdout

    def test_logging_advisory_on_stderr_does_not_replace_daemon_state(
        self, sandbox: InstallSandbox
    ) -> None:
        # A stderr warning from `daemon status` must not be taken as the state,
        # even when the status command exits nonzero after printing its reading.
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        vox = (
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in\n'
            '  "daemon install")\n'
            '    echo "vox daemon install failed: health check timed out" >&2\n'
            "    exit 1 ;;\n"
            '  "daemon status")\n'
            '    echo "warning: could not open private log" >&2\n'
            '    echo "voxd registered but not serving"\n'
            "    exit 1 ;;\n"
            "esac\nexit 0\n"
        )
        sandbox.stub("vox", vox)
        result = sandbox.run(system_path=False)
        assert result.returncode == 1, result.stdout + result.stderr
        assert "Daemon state: voxd registered but not serving" in result.stdout
        assert "Daemon state: warning: could not open private log" not in result.stdout

    def test_root_is_not_told_to_rerun_daemon_install_unchanged(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        # The daemon installer refuses UID 0, so the same command fails again.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.stub("vox", self._failing_daemon_vox())
        result = sandbox.run(system_path=False)
        banner = result.stdout[result.stdout.index("NOT ready") :]
        assert "normal user" in banner
        assert f"{tmp_path}/bin/vox daemon install" not in banner

    def test_non_root_is_told_to_rerun_daemon_install(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub("vox", self._failing_daemon_vox())
        result = sandbox.run(system_path=False)
        banner = result.stdout[result.stdout.index("NOT ready") :]
        assert f"{tmp_path}/bin/vox daemon install" in banner

    def test_a_too_old_mpv_without_sudo_fails_naming_mpv(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False, mpv_version="0.30.0")
        assert result.returncode == 1
        assert "Could not install mpv" in result.stdout
        assert "sudo not found" in result.stdout


class TestArgumentErrors:
    """Unknown flags are a usage error; --help is informational."""

    def test_unknown_flag_exits_2(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run("--no-plguin")
        assert result.returncode == 2
        assert "unknown option: --no-plguin" in result.stderr
        assert "Usage:" in result.stderr
        # It must exit before touching the system — nothing installed.
        assert not result.ran("uv tool install")

    def test_help_exits_zero(self, sandbox: InstallSandbox) -> None:
        result = sandbox.run("--help")
        assert result.returncode == 0
        assert "Usage: install.sh\n" in result.stdout
        assert "It takes no options." in result.stdout
        assert not result.ran("uv tool install")


class TestEverythingInstalledOrNamed:
    """Every system package is installed, or the run fails saying why.

    The installer never tells the user to install something themselves, and
    it never reports ready when ``vox doctor`` failed.
    """

    def test_a_failed_doctor_is_not_ready(self, sandbox: InstallSandbox) -> None:
        sandbox.stub(
            "vox",
            'printf "vox %s\\n" "$*" >> "$VOX_TEST_LOG"\n'
            'case "$*" in doctor) exit 1 ;; esac\nexit 0\n',
        )
        result = sandbox.run()
        assert result.returncode == 1
        assert "NOT ready" in result.stdout
        assert "vox doctor" in result.stdout
        assert "is ready!" not in result.stdout

    def test_apt_lists_refresh_once_before_the_first_install(
        self, sandbox: InstallSandbox
    ) -> None:
        # A fresh container has no package lists; mpv is the first install.
        sandbox.strip_to_base(uid="0")
        sandbox.package_manager_providing("mpv")
        result = sandbox.run(system_path=False, portaudio=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.log.index("apt-get update") < result.log.index(
            "apt-get install -y mpv"
        )
        assert result.log.count("apt-get update") == 1
        assert result.ran("apt-get install -y libportaudio2")

    def test_missing_espeak_ng_is_installed(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.remove("espeak-ng")
        sandbox.package_manager_providing("espeak-ng")
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("apt-get install -y espeak-ng")
        assert "espeak-ng installed" in result.stdout

    def test_failed_espeak_ng_install_stops_the_run(
        self, sandbox: InstallSandbox
    ) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.remove("espeak-ng")
        sandbox.package_manager_providing()
        result = sandbox.run(system_path=False)
        assert result.returncode == 1
        assert "Could not install espeak-ng" in result.stdout
        assert not result.ran("uv tool install")

    def test_missing_ffmpeg_is_installed(self, sandbox: InstallSandbox) -> None:
        # vox doctor requires ffmpeg, and Linux mpv packages do not pull it in.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.remove("ffmpeg")
        sandbox.package_manager_providing("ffmpeg")
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("apt-get install -y ffmpeg")
        assert "ffmpeg installed" in result.stdout

    def test_dnf_installs_fedoras_ffmpeg_package(self, sandbox: InstallSandbox) -> None:
        # Fedora's base repositories ship ffmpeg as ffmpeg-free.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.remove("ffmpeg")
        sandbox.package_manager_providing("ffmpeg", name="dnf")
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.ran("dnf install -y ffmpeg-free")

    def test_failed_ffmpeg_install_stops_the_run(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        sandbox.remove("ffmpeg")
        sandbox.package_manager_providing()
        result = sandbox.run(system_path=False)
        assert result.returncode == 1
        assert "Could not install ffmpeg" in result.stdout
        assert not result.ran("uv tool install")

    def test_macos_without_homebrew_names_it(self, sandbox: InstallSandbox) -> None:
        sandbox.strip_to_base(os_name="Darwin")
        result = sandbox.run(system_path=False)
        assert result.returncode == 1
        assert "Could not install mpv" in result.stdout
        assert "Homebrew (brew) not found" in result.stdout
        assert not result.ran("uv tool install")

    def test_portaudio_detection_loads_the_library(
        self, sandbox: InstallSandbox
    ) -> None:
        # A library the loader finds but cannot load fails sounddevice too.
        sandbox.strip_to_base(uid="0")
        sandbox.restore_mpv()
        result = sandbox.run(system_path=False)
        assert result.returncode == 0, result.stdout + result.stderr
        (detect,) = [line for line in result.log.splitlines() if "find_library" in line]
        assert "ctypes.CDLL(" in detect

    def test_failed_pycache_cleanup_stops_the_run(
        self, sandbox: InstallSandbox, tmp_path: Path
    ) -> None:
        sandbox.strip_to_base()
        sandbox.restore_mpv()
        sandbox.stub("sudo", 'printf "sudo %s\\n" "$*" >> "$VOX_TEST_LOG"\nexit 1\n')
        (tmp_path / "xdg" / "uv" / "tools" / "punt-vox").mkdir(parents=True)
        result = sandbox.run(system_path=False)
        assert result.returncode == 1
        assert "Could not remove the root-owned __pycache__" in result.stdout
        assert not result.ran("uv tool install")

    @pytest.mark.parametrize(
        "phrase",
        [
            "manually",
            "sudo apt-get install",
            "install for offline",
            "install it yourself",
        ],
    )
    def test_installer_never_tells_the_user_to_install(self, phrase: str) -> None:
        assert phrase not in _INSTALL_SH.read_text(encoding="utf-8").lower()
