"""Tests for punt_vox.daemon.config: paths, key loading, startup permissions."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from punt_vox.core.paths import ensure_user_dirs
from punt_vox.daemon.config import (
    DaemonConfig,
    _config_dir,
    _log_dir,
    _run_dir,
)


def _load_keys(config_dir: Path) -> frozenset[str]:
    """Build a DaemonConfig and load keys -- replaces the deleted wrapper."""
    cfg = DaemonConfig(run_dir=_run_dir(), config_dir=config_dir, log_dir=_log_dir())
    return cfg.load_keys()


class TestLogEnvironment:
    """Startup diagnostics disclose environment presence, never values."""

    @pytest.mark.parametrize("value", [None, "", "zqxprivate-identity-value"])
    def test_environment_values_are_not_logged(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        value: str | None,
    ) -> None:
        keys = (
            "USER",
            "LOGNAME",
            "USERNAME",
            "SUDO_USER",
            "EMAIL",
            "HOSTNAME",
            "UID",
            "GID",
            "PATH",
            "HOME",
            "DBUS_SESSION_BUS_ADDRESS",
        )
        for key in keys:
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, value)
        config = DaemonConfig(tmp_path, tmp_path, tmp_path)
        checkout = tmp_path / "private-checkout-name"
        checkout.mkdir()
        monkeypatch.chdir(checkout)
        with caplog.at_level(logging.DEBUG, logger="punt_vox.daemon.config"):
            config.log_environment()

        assert "voxd starting" in caplog.text
        assert "voxd environment" in caplog.text
        assert f"'USER': {value is not None}" in caplog.text
        assert f"'PATH': {value is not None}" in caplog.text
        assert f"'HOME': {value is not None}" in caplog.text
        assert "zqxprivate-identity-value" not in caplog.text
        assert "uid=" not in caplog.text
        assert "gid=" not in caplog.text
        assert "private-checkout-name" not in caplog.text
        assert "cwd=" not in caplog.text


class TestVoxdPaths:
    """voxd must read/write state under ~/.punt-labs/vox/, not FHS paths."""

    def test_config_dir_is_user_state(self) -> None:
        assert _config_dir() == Path.home() / ".punt-labs" / "vox"

    def test_log_dir_is_user_state_logs(self) -> None:
        assert _log_dir() == Path.home() / ".punt-labs" / "vox" / "logs"

    def test_run_dir_is_user_state_run(self) -> None:
        assert _run_dir() == Path.home() / ".punt-labs" / "vox" / "run"

    def test_paths_do_not_leak_fhs_dirs(self) -> None:
        forbidden = ("/etc/vox", "/var/log/vox", "/var/run/vox", "/var/cache/vox")
        for helper in (_config_dir, _log_dir, _run_dir):
            resolved = str(helper())
            for bad in forbidden:
                assert bad not in resolved, (
                    f"{helper.__name__} returned forbidden FHS path {resolved}"
                )


class TestLoadKeys:
    """DaemonConfig.load_keys must read from the per-user state dir."""

    def test_loads_keys_from_config_dir(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Keys in keys.env are copied into os.environ."""
        keys_file = tmp_path / "keys.env"
        keys_file.write_text(
            "# header\n"
            "ELEVENLABS_API_KEY=sk-eleven-test\n"
            "OPENAI_API_KEY=sk-openai-test\n"
        )
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        loaded = _load_keys(tmp_path)

        assert "ELEVENLABS_API_KEY" in loaded
        assert "OPENAI_API_KEY" in loaded
        assert os.environ["ELEVENLABS_API_KEY"] == "sk-eleven-test"
        assert os.environ["OPENAI_API_KEY"] == "sk-openai-test"

    def test_missing_keys_file_returns_empty(self, tmp_path: Path) -> None:
        """No keys.env file means no loaded keys — not a crash."""
        loaded = _load_keys(tmp_path)
        assert loaded == frozenset()

    def test_existing_env_not_overwritten(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Keys already in os.environ are preserved (env wins over file)."""
        keys_file = tmp_path / "keys.env"
        keys_file.write_text("ELEVENLABS_API_KEY=from-file\n")
        monkeypatch.setenv("ELEVENLABS_API_KEY", "from-env")

        loaded = _load_keys(tmp_path)

        assert "ELEVENLABS_API_KEY" not in loaded
        assert os.environ["ELEVENLABS_API_KEY"] == "from-env"

    def test_ignores_unknown_keys(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Only known provider keys are loaded — random env vars are ignored."""
        keys_file = tmp_path / "keys.env"
        keys_file.write_text("HACKER_BACKDOOR=root\nELEVENLABS_API_KEY=sk-real\n")
        monkeypatch.delenv("HACKER_BACKDOOR", raising=False)
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

        loaded = _load_keys(tmp_path)

        assert "HACKER_BACKDOOR" not in loaded
        assert "ELEVENLABS_API_KEY" in loaded
        assert "HACKER_BACKDOOR" not in os.environ


class TestLoadKeysFileFormat:
    """load_keys reads keys.env with the same parser the installer writes for."""

    def test_non_utf8_file_logs_the_path_only_and_loads_nothing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A corrupt file never crashes boot, and the log never quotes its bytes."""
        (tmp_path / "keys.env").write_bytes(b"OPENAI_API_KEY=sk-x\n\xff\xfe\n")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        with caplog.at_level(logging.DEBUG, logger="punt_vox.daemon.config"):
            loaded = _load_keys(tmp_path)

        assert loaded == frozenset()
        messages = [r.getMessage() for r in caplog.records]
        assert any(str(tmp_path / "keys.env") in m for m in messages)
        assert all("0xff" not in m and "sk-x" not in m for m in messages)
        assert all(r.exc_info is None for r in caplog.records)

    def test_errno_less_read_failure_logs_its_type_and_loads_nothing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An ``OSError`` with no ``strerror`` is named by type, never ``None``."""
        (tmp_path / "keys.env").write_text("OPENAI_API_KEY=sk-x\n")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        def refuse(*_args: object, **_kwargs: object) -> str:
            msg = "sk-leaked-detail"
            raise OSError(msg)

        monkeypatch.setattr(Path, "read_text", refuse)
        with caplog.at_level(logging.DEBUG, logger="punt_vox.daemon.config"):
            loaded = _load_keys(tmp_path)

        assert loaded == frozenset()
        messages = [r.getMessage() for r in caplog.records]
        assert any(f"{tmp_path / 'keys.env'}: OSError --" in m for m in messages)
        assert all("None" not in m and "sk-leaked-detail" not in m for m in messages)

    def test_values_are_stripped_and_empty_values_skipped(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Surrounding whitespace is trimmed; ``KEY=`` sets nothing."""
        (tmp_path / "keys.env").write_text(
            "  OPENAI_API_KEY =  sk-trim  \nELEVENLABS_API_KEY=\n"
        )
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

        loaded = _load_keys(tmp_path)

        assert loaded == frozenset({"OPENAI_API_KEY"})
        assert os.environ["OPENAI_API_KEY"] == "sk-trim"
        assert "ELEVENLABS_API_KEY" not in os.environ

    def test_later_line_for_the_same_key_wins(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Duplicate lines resolve as ``parse_keys_env`` resolves them."""
        (tmp_path / "keys.env").write_text(
            "OPENAI_API_KEY=sk-first\nOPENAI_API_KEY=sk-second\n"
        )
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        _load_keys(tmp_path)

        assert os.environ["OPENAI_API_KEY"] == "sk-second"


class TestVoxdStartupEnforces0700:
    """voxd.main() must tighten existing state dirs to mode 0700.

    The existing helpers used
    ``Path.mkdir(..., exist_ok=True)`` which respects the process
    umask (``0022`` on most shells -> directories created as ``0755``).
    ``paths.ensure_user_dirs()`` creates-or-chmods each subdir with an
    explicit ``0o700`` so pre-existing directories with looser
    permissions are tightened on the next startup.
    """

    def test_ensure_user_dirs_tightens_preexisting_logs_dir(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A pre-existing 0755 logs dir is chmod'd to 0700."""
        import stat as _stat

        fake_home = tmp_path / "home" / "user"
        state_root = fake_home / ".punt-labs" / "vox"
        logs = state_root / "logs"
        logs.mkdir(parents=True)
        # Pre-create with loose umask-style permissions. This is what
        # an older voxd left behind before the 0700 contract.
        logs.chmod(0o755)
        state_root.chmod(0o755)
        assert _stat.S_IMODE(logs.stat().st_mode) == 0o755

        monkeypatch.setenv("HOME", str(fake_home))

        # The no-arg form resolves the current user's state dir.
        ensure_user_dirs()

        # Every subdir and the root are now 0700.
        for target in (state_root, logs, state_root / "run", state_root / "cache"):
            mode = _stat.S_IMODE(target.stat().st_mode)
            assert mode == 0o700, (
                f"{target} mode is {oct(mode)} after ensure_user_dirs(); expected 0o700"
            )

    def test_ensure_user_dirs_creates_all_subdirs_when_missing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Fresh ``$HOME`` with no state dir: ensure_user_dirs creates it."""
        import stat as _stat

        fake_home = tmp_path / "home" / "fresh"
        fake_home.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(fake_home))

        ensure_user_dirs()

        state_root = fake_home / ".punt-labs" / "vox"
        assert state_root.is_dir()
        for name in ("logs", "run", "cache"):
            d = state_root / name
            assert d.is_dir()
            mode = _stat.S_IMODE(d.stat().st_mode)
            assert mode == 0o700


class TestVoxdPathHelpersArePure:
    """``_log_dir``, ``_run_dir``, ``_config_dir`` must be side-effect free.

    A helper that creates directories leaks mode 0755 (``_log_dir``) and
    is side-effectful, unlike its sibling pure-path helpers. Once ``voxd.main()`` calls
    ``paths.ensure_user_dirs()`` at startup, the helpers no longer
    need to create or chmod anything -- they are pure path views.
    """

    def test_log_dir_is_pure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``_log_dir()`` must not create or modify the directory.

        Calling it twice on a tmp HOME with no pre-existing state dir
        must return the correct path on both calls and leave the
        filesystem untouched.
        """
        fake_home = tmp_path / "home" / "user"
        fake_home.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(fake_home))

        expected = fake_home / ".punt-labs" / "vox" / "logs"
        assert not expected.exists()

        result_1 = _log_dir()
        result_2 = _log_dir()

        assert result_1 == expected
        assert result_2 == expected
        # The helper must not have created the directory.
        assert not expected.exists(), (
            f"_log_dir() created {expected} as a side effect -- "
            "helper should be pure path resolution"
        )

    def test_run_dir_is_pure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``_run_dir()`` must not create or modify the directory."""
        fake_home = tmp_path / "home" / "user"
        fake_home.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(fake_home))

        expected = fake_home / ".punt-labs" / "vox" / "run"
        assert not expected.exists()

        result = _run_dir()

        assert result == expected
        assert not expected.exists()

    def test_config_dir_is_pure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``_config_dir()`` must not create or modify the directory."""
        fake_home = tmp_path / "home" / "user"
        fake_home.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(fake_home))

        expected = fake_home / ".punt-labs" / "vox"
        # The state root parent does not exist yet.
        assert not expected.exists()

        result = _config_dir()

        assert result == expected
        assert not expected.exists()


# Logging is owned by ``logging_config`` (see test_logging_config.py); the daemon
# config no longer configures logging.


class TestSearchKey:
    """The research key rides the same keys.env path as the provider keys."""

    def test_a_key_in_keys_env_reaches_the_search_tool(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from punt_vox.daemon.voice_call.lookup.web_search import ExaSearch

        (tmp_path / "keys.env").write_text("EXA_API_KEY=exa-from-file\n")
        monkeypatch.delenv("EXA_API_KEY", raising=False)

        assert "EXA_API_KEY" in _load_keys(tmp_path)

        assert ExaSearch.from_environment() is not None

    def test_the_installer_snapshots_the_search_key_from_the_environment(self) -> None:
        from punt_vox.setup.service.keys_env_catalog import KeysEnvCatalog

        merged = KeysEnvCatalog().merge("", {"EXA_API_KEY": " exa-key "}).merged

        assert merged["EXA_API_KEY"] == "exa-key"

    def test_the_search_key_is_held_to_the_header_character_set(self) -> None:
        from punt_vox.core.keys import HEADER_CARRIED_KEY_NAMES

        assert "EXA_API_KEY" in HEADER_CARRIED_KEY_NAMES

    def test_the_search_key_never_selects_a_tts_provider(self) -> None:
        from punt_vox.core.provider_credentials import ProviderCredentials

        assert "EXA_API_KEY" not in ProviderCredentials().header_carried_env_vars()
