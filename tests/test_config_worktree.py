"""A linked worktree follows the main checkout's personal settings."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from _host_tools import GIT
from _settings_daemon import InProcessSettingsDaemon
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.config import PERSONAL_KEYS, ConfigStore
from punt_vox.core.dirs import find_config_dir, writable_config_dir
from punt_vox.core.types.vibe_nudge import NudgeRequest
from punt_vox.daemon.session_settings.sessions import SessionRecord, SessionStore

_TRACKED = '---\nnotify: "y"\nspeak: "y"\n---\n'


def _config_dir(root: Path) -> Path:
    return root / ".punt-labs" / "vox"


def _write(root: Path, name: str, body: str) -> None:
    config = _config_dir(root)
    config.mkdir(parents=True, exist_ok=True)
    (config / name).write_text(body)


def _fields(**values: str) -> str:
    return "---\n" + "".join(f'{k}: "{v}"\n' for k, v in values.items()) + "---\n"


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path]:
    """Return a main checkout and a linked worktree, both with tracked vox.md."""
    main = tmp_path / "vox"
    (main / ".git").mkdir(parents=True)
    gitdir = main / ".git" / "worktrees" / "agent-1"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    work = tmp_path / "agent-1"
    work.mkdir()
    (work / ".git").write_text(f"gitdir: {gitdir}\n")
    _write(main, "vox.md", _TRACKED)
    _write(work, "vox.md", _TRACKED)
    return main, work


def _no_config_dir(_start: Path | None = None) -> None:
    """Stand in for ``find_config_dir`` in a tree with no settings files."""


def _ignore_call(*_args: object, **_kwargs: object) -> None:
    """Accept and drop any call."""


def _store(root: Path) -> ConfigStore:
    return ConfigStore(_config_dir(root))


def test_worktree_follows_the_main_checkouts_local_value(
    trees: tuple[Path, Path],
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    assert _store(work).read().notify == "n"
    assert _store(work).read_field("notify") == "n"


def test_worktree_keeps_its_own_local_value(trees: tuple[Path, Path]) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    _write(work, "vox.local.md", _fields(notify="y"))
    assert _store(work).read().notify == "y"
    assert _store(work).read_field("notify") == "y"


def test_worktree_reads_the_tracked_value_when_main_has_no_local_file(
    trees: tuple[Path, Path],
) -> None:
    _, work = trees
    assert _store(work).read().notify == "y"
    assert _store(work).read_field("notify") == "y"


def test_an_ephemeral_key_is_not_read_from_the_main_checkout(
    trees: tuple[Path, Path],
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(vibe_mode="off", log_level="debug"))
    assert _store(work).read().vibe_mode == "auto"
    assert _store(work).read().log_level == "info"
    assert _store(work).read_field("vibe_mode") is None


@pytest.mark.parametrize("key", sorted(PERSONAL_KEYS))
def test_a_worktree_setter_writes_only_its_own_local_file(
    key: str, trees: tuple[Path, Path]
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    before = {
        "tracked": (_config_dir(work) / "vox.md").read_bytes(),
        "main_tracked": (_config_dir(main) / "vox.md").read_bytes(),
        "main_local": (_config_dir(main) / "vox.local.md").read_bytes(),
    }
    values = {
        "model": "m1",
        "notify": "c",
        "provider": "polly",
        "speak": "n",
        "voice": "joanna",
    }
    _store(work).write_fields({key: values[key]})
    assert (_config_dir(work) / "vox.md").read_bytes() == before["tracked"]
    assert (_config_dir(main) / "vox.md").read_bytes() == before["main_tracked"]
    assert (_config_dir(main) / "vox.local.md").read_bytes() == before["main_local"]
    assert f'{key}: "{values[key]}"' in (_config_dir(work) / "vox.local.md").read_text()


def test_a_bare_layout_has_no_main_checkout_so_the_tracked_value_wins(
    tmp_path: Path,
) -> None:
    common = tmp_path / "proj" / ".bare"
    gitdir = common / "worktrees" / "main"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    work = tmp_path / "proj" / "main"
    work.mkdir()
    (work / ".git").write_text(f"gitdir: {gitdir}\n")
    _write(work, "vox.md", _TRACKED)
    _write(tmp_path / "proj", "vox.local.md", _fields(notify="n"))
    assert _store(work).read().notify == "y"


def test_a_malformed_layout_falls_through_with_one_fixed_warning(
    trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    (work / ".git").write_text("gitdir: /nowhere/at/all\n")
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        assert _store(work).read().notify == "y"
    warned = [
        r.getMessage() for r in caplog.records if "main checkout" in r.getMessage()
    ]
    expected = (
        f"main checkout lookup failed for {work} (gitdir missing); "
        "reading this tree only"
    )
    assert warned == [expected]


def test_a_missing_main_local_file_is_silent(
    trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    _, work = trees
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        _store(work).read()
    assert caplog.records == []


def test_the_main_checkout_itself_reads_as_before(trees: tuple[Path, Path]) -> None:
    main, _ = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    assert _store(main).read().notify == "n"


@pytest.mark.subprocess
def test_the_cli_in_a_real_worktree_follows_the_main_checkout(tmp_path: Path) -> None:
    """Drive `vox status` and `vox hook stop` in a worktree of a real git repo."""

    def vox(cwd: Path, *args: str, stdin: str = "") -> str:
        done = subprocess.run(
            [sys.executable, "-m", "punt_vox", *args],
            cwd=cwd,
            input=stdin,
            text=True,
            capture_output=True,
            env={**os.environ, "HOME": str(tmp_path / "home")},
            timeout=120,
            check=True,
        )
        return done.stdout

    def git(cwd: Path, *args: str) -> None:
        subprocess.run([GIT, *args], cwd=cwd, check=True, capture_output=True)

    # /tmp has no vox config above it, so only the throwaway repo's counts.
    with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
        base = Path(scratch)
        (tmp_path / "home").mkdir()
        main = base / "myrepo"
        main.mkdir()
        git(main, "init", "-q", ".")
        vox(main, "enable", "--scope", "project")
        git(main, "add", "-A")
        git(main, "-c", "user.email=a@b", "-c", "user.name=n", "commit", "-qm", "x")
        work = base / "agent-xyz"
        git(main, "worktree", "add", "-q", str(work), "-b", "feat")
        assert "Notify:    y" in vox(work, "status")
        _write(main, "vox.local.md", _fields(notify="n"))
        assert "Notify:    n" in vox(work, "status")
        stop = json.dumps({"cwd": str(work), "stop_hook_active": False})
        assert vox(work, "hook", "stop", stdin=stop) == ""


# -- review round: invalid values, strict reads, hostile layouts --------------


def _main_local(trees: tuple[Path, Path]) -> Path:
    return _config_dir(trees[0]) / "vox.local.md"


@pytest.mark.parametrize(
    ("key", "bad"), [("notify", "[unterminated"), ("speak", "maybe")]
)
def test_an_invalid_main_value_is_coerced_with_a_warning_naming_the_main_file(
    key: str,
    bad: str,
    trees: tuple[Path, Path],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, work = trees
    _main_local(trees).parent.mkdir(parents=True, exist_ok=True)
    _main_local(trees).write_text(f"---\n{key}: {bad}\n---\n")
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        config = _store(work).read()
    # Coerced like HEAD coerces a tree's own invalid value: it wins over the
    # valid tracked "y", quietly on purpose, as a muting typo should stay muted.
    assert getattr(config, key) == ("n" if key == "notify" else "y")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert str(_main_local(trees)) in text
    assert key in text
    assert bad not in text


@pytest.mark.parametrize(("key", "bad"), [("notify", "maybe"), ("speak", "perhaps")])
def test_a_trees_own_invalid_value_warns_when_coerced(
    key: str,
    bad: str,
    trees: tuple[Path, Path],
    caplog: pytest.LogCaptureFixture,
) -> None:
    main, _ = trees
    _write(main, "vox.local.md", f'---\n{key}: "{bad}"\n---\n')
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        _store(main).read()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert key in text
    assert bad not in text


def _break(path: Path, kind: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "unreadable":
        path.write_text(_fields(notify="n"))
        path.chmod(0)
    elif kind == "unclosed":
        path.write_text('---\nnotify: "n"\n')
    else:
        path.write_bytes(b"---\nnotify: \xff\xfe\n---\n")


@pytest.mark.parametrize("kind", ["unreadable", "unclosed", "binary"])
def test_a_broken_main_file_never_raises_and_is_named_in_a_warning(
    kind: str, trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    broken = _config_dir(trees[0]) / "vox.local.md"
    _, work = trees
    try:
        _break(broken, kind)
        with caplog.at_level(logging.WARNING, logger="punt_vox"):
            panel = ConfigStore(_config_dir(work), durable_only=True).read()
            hook = _store(work).read()
            field = ConfigStore(_config_dir(work)).read_field("notify", strict=True)
    finally:
        broken.chmod(0o600)
    assert (panel.notify, hook.notify, field) == ("y", "y", "y")  # the tracked value
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert str(broken) in text
    assert "ignoring it" in text
    assert "using defaults" not in text


def test_a_symlinked_git_directory_does_not_read_another_checkout(
    tmp_path: Path,
) -> None:
    other = tmp_path / "elsewhere" / "proj"
    (other / ".git").mkdir(parents=True)
    _write(other, "vox.local.md", _fields(notify="n"))
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / ".git").symlink_to(other / ".git")
    _write(clone, "vox.md", _TRACKED)
    assert _store(clone).read().notify == "y"


def test_the_layout_warning_is_logged_once_and_names_the_repo(
    trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    _, work = trees
    (work / ".git").write_text("gitdir: /nowhere/at/all\n")
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        store = _store(work)
        store.read()
        store.read()
        store.read_field("notify")
        store.read_field("voice")
    warned = [
        r.getMessage() for r in caplog.records if "main checkout" in r.getMessage()
    ]
    assert len(warned) == 1
    assert str(work) in warned[0]


@pytest.mark.parametrize("via_symlink", [False, True])
def test_a_fifo_at_the_main_local_path_cannot_hang_a_read(
    via_symlink: bool, trees: tuple[Path, Path], tmp_path: Path
) -> None:
    _, work = trees
    target = tmp_path / "pipe"
    os.mkfifo(target)
    local = _main_local(trees)
    local.parent.mkdir(parents=True, exist_ok=True)
    if via_symlink:
        local.symlink_to(target)
    else:
        os.mkfifo(local)
    seen: list[str] = []
    reader = threading.Thread(
        target=lambda: seen.append(_store(work).read().notify), daemon=True
    )
    reader.start()
    reader.join(timeout=10)
    assert not reader.is_alive()
    assert seen == ["y"]


def test_a_nested_repo_seeded_inside_a_worktree_keeps_the_inherited_values(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n", provider="polly"))
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    own = writable_config_dir(inner)
    assert own is not None
    ConfigStore(own).write_fields({"voice": "brian"})
    config = ConfigStore(own).read()
    assert (config.notify, config.provider, config.voice) == ("n", "polly", "brian")


class TestNotifyInAWorktree:
    @staticmethod
    def _run(work: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
        monkeypatch.chdir(work)
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", writable_config_dir
        )
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
        result = CliRunner().invoke(app, ["notify", mode])
        assert result.exit_code == 0, result.output

    def test_a_related_default_does_not_override_an_inherited_speak(
        self, trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main, work = trees
        _write(work, "vox.md", '---\nvoice: "x"\n---\n')  # no notify, no speak
        _write(main, "vox.local.md", _fields(speak="n"))
        self._run(work, monkeypatch, "normal")
        assert _store(work).read().speak == "n"
        assert "speak" not in (_config_dir(work) / "vox.local.md").read_text()

    def test_a_main_set_notify_means_this_is_not_a_first_init(
        self, trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main, work = trees
        _write(work, "vox.md", '---\nvoice: "x"\n---\n')
        _write(main, "vox.local.md", _fields(notify="n"))
        self._run(work, monkeypatch, "normal")
        assert "speak" not in (_config_dir(work) / "vox.local.md").read_text()

    def test_continuous_preserves_inherited_mute(
        self, trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main, work = trees
        _write(main, "vox.local.md", _fields(speak="n"))
        self._run(work, monkeypatch, "continuous")
        assert _store(work).read().speak == "n"
        assert "speak" not in (_config_dir(work) / "vox.local.md").read_text()


# -- round 7: one reader, one rule --------------------------------------------


def _write_main_local(trees: tuple[Path, Path], text: str) -> None:
    _write(trees[0], "vox.local.md", text)


def test_a_main_file_over_4kb_reads_the_same_in_main_and_in_the_worktree(
    trees: tuple[Path, Path],
) -> None:
    main, work = trees
    _write_main_local(trees, f'---\njunk: "{"x" * 5000}"\nnotify: "n"\n---\n')
    assert _store(main).read().notify == "n"
    assert _store(work).read().notify == "n"
    assert ConfigStore(_config_dir(work), durable_only=True).read().notify == "n"


def test_a_multibyte_character_at_the_old_4096_byte_boundary_is_read(
    trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    _, work = trees
    prefix = '---\njunk: "'
    pad = "a" * (4095 - len(prefix.encode()))
    _write_main_local(trees, f'{prefix}{pad}\u00e9"\nnotify: "n"\n---\n')
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        assert _store(work).read().notify == "n"
        assert ConfigStore(_config_dir(work), durable_only=True).read().notify == "n"
    assert caplog.records == []


@pytest.mark.parametrize(
    ("own", "main", "tracked", "expected"),
    [
        ("C", "c", "y", "n"),  # an invalid own value is coerced and wins
        (None, "Z", "y", "n"),  # an invalid main value is coerced and wins
        (None, "c", "Q", "c"),  # main valid beats an invalid tracked value
        (None, "c", "y", "c"),
        ("n", "c", "y", "n"),
    ],
)
def test_one_rule_for_an_invalid_value_in_every_layer_in_read_and_read_field(
    own: str | None,
    main: str,
    tracked: str,
    expected: str,
    trees: tuple[Path, Path],
) -> None:
    _, work = trees
    _write(trees[0], "vox.local.md", _fields(notify=main))
    _write(work, "vox.md", _fields(notify=tracked))
    if own is not None:
        _write(work, "vox.local.md", _fields(notify=own))
    assert _store(work).read_field("notify") == expected
    assert _store(work).read().notify == expected


def test_an_invalid_value_warns_naming_the_file_that_holds_it(
    trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    _, work = trees
    _write(work, "vox.md", _fields(speak="maybe"))  # tracked, no local file
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        _store(work).read()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert str(_config_dir(work) / "vox.md") in text
    assert "vox.local.md" not in text
    assert "maybe" not in text


def test_the_main_files_warning_is_logged_once_across_many_reads(
    trees: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    _, work = trees
    _write_main_local(trees, _fields(notify="Z"))
    store = _store(work)
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        store.read()
        store.read_field("voice")
        store.read_field("model")
        store.read_field("notify")
    warned = [r for r in caplog.records if "notify" in r.getMessage()]
    assert len(warned) == 1


def test_seeding_never_rewrites_a_source_that_is_not_closed_frontmatter(
    trees: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    source = '---\nspeak: "n"\n'
    _write(work, "vox.local.md", source)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        own = writable_config_dir(inner)
    assert own is not None
    assert (own / "vox.local.md").read_text() == source
    warned = [r.getMessage() for r in caplog.records if "inherited" in r.getMessage()]
    assert len(warned) == 1
    assert str(_config_dir(work) / "vox.local.md") in warned[0]
    assert ".vox-seed-" not in warned[0]


def test_seeding_keeps_prose_and_existing_keys_when_it_merges(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n", provider="polly"))
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    _write(work, "vox.local.md", '---\nprovider: "say"\n---\nmy notes\n')
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    own = writable_config_dir(inner)
    assert own is not None
    text = (own / "vox.local.md").read_text()
    assert "my notes" in text
    assert 'provider: "say"' in text
    assert 'notify: "n"' in text


def test_seeding_drops_a_main_model_the_copys_provider_outgrows(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(provider="elevenlabs", model="eleven_v3"))
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    _write(work, "vox.local.md", _fields(provider="polly", notify="n"))
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    own = writable_config_dir(inner)
    assert own is not None
    text = (own / "vox.local.md").read_text()
    assert 'provider: "polly"' in text
    assert "model" not in text


def test_a_config_below_the_repository_root_inherits_too(
    trees: tuple[Path, Path],
) -> None:
    main, work = trees
    for root in (main, work):
        _write(root / "packages" / "app", "vox.md", _TRACKED)
    _write(main / "packages" / "app", "vox.local.md", _fields(notify="n"))
    assert _store(work / "packages" / "app").read().notify == "n"
    assert _store(work / "packages" / "app").read_field("notify") == "n"


# -- round 8: coerce, never fall through --------------------------------------


@pytest.mark.parametrize("bad", ["bogus", "off", "Y", "C", "yes"])
@pytest.mark.parametrize("tracked", [None, "y"])
def test_an_invalid_own_notify_reads_n_in_an_ordinary_checkout(
    bad: str, tracked: str | None, tmp_path: Path
) -> None:
    repo = tmp_path / "plain"
    (repo / ".git").mkdir(parents=True)
    if tracked is not None:
        _write(repo, "vox.md", _fields(notify=tracked))
    _write(repo, "vox.local.md", f"---\nnotify: {bad}\n---\n")
    assert _store(repo).read().notify == "n"
    assert ConfigStore(_config_dir(repo), durable_only=True).read().notify == "n"
    assert _store(repo).read_field("notify") == "n"


def test_an_invalid_own_speak_reads_what_head_read(tmp_path: Path) -> None:
    repo = tmp_path / "plain"
    (repo / ".git").mkdir(parents=True)
    _write(repo, "vox.local.md", "---\nspeak: maybe\n---\n")
    assert _store(repo).read().speak == "y"


def test_the_warning_is_logged_once_across_fresh_stores_until_the_file_changes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repo = tmp_path / "plain"
    (repo / ".git").mkdir(parents=True)
    _write(repo, "vox.local.md", "---\nnotify: bogus\n---\n")
    local = _config_dir(repo) / "vox.local.md"
    with caplog.at_level(logging.WARNING, logger="punt_vox"):
        for _ in range(4):
            _store(repo).read()
        assert len([r for r in caplog.records if "notify" in r.getMessage()]) == 1
        stat = local.stat()
        os.utime(local, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
        _store(repo).read()
    assert len([r for r in caplog.records if "notify" in r.getMessage()]) == 2


def test_the_write_check_sees_the_same_tracked_values_as_a_read(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "plain"
    (repo / ".git").mkdir(parents=True)
    _write(repo, "vox.md", _fields(notify="bogus"))
    seen: list[dict[str, str]] = []
    _store(repo).write_fields({"voice": "x"}, check=seen.append)
    assert seen[0]["notify"] == "n"


def test_a_nested_repo_reads_an_invalid_source_value_as_the_source_does(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    _write(work, "vox.local.md", "---\nnotify: off\n---\n")
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    own = writable_config_dir(inner)
    assert own is not None
    assert ConfigStore(own).read().notify == _store(work).read().notify == "n"


# -- Qodo round: hostile files, relative dirs, locks ---------------------------


def _fifo_that_looks_like_a_file(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a real FIFO at *path* and make is_file() say yes, as a lost race would."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(path)
    real = Path.is_file

    def is_file(self: Path) -> bool:
        return True if self == path else real(self)

    monkeypatch.setattr(Path, "is_file", is_file)


def _within(seconds: float, call: object) -> bool:
    done = threading.Event()

    def run() -> None:
        try:
            call()  # type: ignore[operator]
        finally:
            done.set()

    threading.Thread(target=run, daemon=True).start()
    return done.wait(seconds)


def test_a_fifo_swapped_in_after_the_regular_file_check_cannot_hang_the_main_read(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, work = trees
    _fifo_that_looks_like_a_file(_main_local(trees), monkeypatch)
    assert _within(10, lambda: _store(work).read())


def test_a_fifo_swapped_in_for_a_gitdir_file_cannot_hang_the_git_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from punt_vox.core.git_checkout import GitCheckout, GitLayoutError

    (tmp_path / "w").mkdir()
    _fifo_that_looks_like_a_file(tmp_path / "w" / ".git", monkeypatch)
    outcome: list[str] = []

    def probe() -> None:
        try:
            GitCheckout(tmp_path / "w").repo_name()
        except GitLayoutError as exc:
            outcome.append(str(exc))

    assert _within(10, probe)
    assert outcome


def test_a_relative_config_dir_below_the_worktree_root_still_inherits(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    for root in (main, work):
        _write(root / "sub", "vox.md", _TRACKED)
    _write(main / "sub", "vox.local.md", _fields(notify="n"))
    monkeypatch.chdir(work / "sub")
    assert ConfigStore(Path(".punt-labs") / "vox").read().notify == "n"


def test_an_enabled_repo_with_no_settings_files_still_reads_its_config_in_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from punt_vox.plugins.claude_code import hooks

    repo = tmp_path / "enabled"
    (repo / ".git").mkdir(parents=True)
    marker = repo / ".punt-labs" / "vox" / "enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    monkeypatch.setattr(
        hooks, "_read_hook_input", lambda: {"cwd": str(repo), "session_id": "s"}
    )

    def no_config(_cwd: Path | None = None) -> None:
        return None

    monkeypatch.setattr("punt_vox.core.config.find_config_dir", no_config)
    client = MagicMock()
    monkeypatch.setattr(hooks, "_make_client", lambda: client)
    resolved = hooks._resolve_continuous_config()  # pyright: ignore[reportPrivateUsage]
    assert resolved is not None
    resolved[1].reset()
    client.vibe_nudge.assert_called_once_with(
        NudgeRequest(repo=str(repo), session="s", reset=True)
    )


def test_a_hook_reading_the_global_dir_resolves_the_main_checkout_from_its_cwd(
    trees: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main, work = trees
    shutil.rmtree(_config_dir(work))
    marker = _config_dir(work) / "enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    _write(main, "vox.local.md", _fields(notify="c"))
    home = tmp_path / "home"
    (home / ".punt-labs" / "vox").mkdir(parents=True)
    (home / ".punt-labs" / "vox" / "vox.md").write_text(_TRACKED)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(elsewhere)
    # The scratch tree sits inside a repo that has a config; the hook's repo has none.
    monkeypatch.setattr("punt_vox.core.config.find_config_dir", _no_config_dir)

    config_dir = ConfigStore.hook_dir(work)

    assert config_dir == home / ".punt-labs" / "vox"
    assert ConfigStore(config_dir, start=work).read().notify == "c"


@pytest.mark.parametrize("command", ["vibe_nudge_cmd", "session_end_cmd"])
def test_a_hook_never_writes_the_count_into_the_user_or_repo_settings(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from punt_vox.plugins.claude_code import hooks

    repo = tmp_path / "enabled"
    (repo / ".git").mkdir(parents=True)
    marker = repo / ".punt-labs" / "vox" / "enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    user = tmp_path / "home" / ".punt-labs" / "vox"
    user.mkdir(parents=True)
    (user / "vox.local.md").write_text(
        '---\nnotify: "y"\nspeak: "y"\nvibe_mode: "auto"\n---\n'
    )
    before = (user / "vox.local.md").read_text()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        hooks, "_read_hook_input", lambda: {"cwd": str(repo), "session_id": "s"}
    )
    # The scratch tree sits inside a repo that has a config; the hook's repo has none.
    monkeypatch.setattr("punt_vox.core.config.find_config_dir", _no_config_dir)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", _no_config_dir)
    monkeypatch.setattr(hooks, "_speak_phrase", _ignore_call)
    monkeypatch.setattr(hooks, "_make_client", InProcessSettingsDaemon)

    getattr(hooks, command)()

    assert (user / "vox.local.md").read_text() == before
    assert not (repo / ".punt-labs" / "vox" / "vox.local.md").exists()


@pytest.mark.parametrize(
    "error", [PermissionError(13, "denied"), OSError(30, "read-only")]
)
@pytest.mark.parametrize("command", ["vibe_nudge_cmd", "session_end_cmd"])
def test_a_count_that_cannot_be_saved_never_stops_the_hook(
    command: str,
    error: OSError,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from punt_vox.plugins.claude_code import hooks

    repo = tmp_path / "enabled"
    (repo / ".git").mkdir(parents=True)
    marker = repo / ".punt-labs" / "vox" / "enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    user = tmp_path / "home" / ".punt-labs" / "vox"
    user.mkdir(parents=True)
    (user / "vox.local.md").write_text(
        '---\nnotify: "y"\nspeak: "y"\nvibe_mode: "auto"\n---\n'
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        hooks, "_read_hook_input", lambda: {"cwd": str(repo), "session_id": "s"}
    )
    monkeypatch.setattr("punt_vox.core.config.find_config_dir", _no_config_dir)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", _no_config_dir)

    SessionStore.installed().put("s", SessionRecord(turns=2))
    monkeypatch.setattr(AtomicFile, "replace", MagicMock(side_effect=error))
    spoken: list[object] = []

    def speak(*args: object, **_kwargs: object) -> None:
        spoken.append(args)

    monkeypatch.setattr(hooks, "_speak_phrase", speak)
    monkeypatch.setattr(hooks, "_make_client", InProcessSettingsDaemon)

    getattr(hooks, command)()

    assert "vibe-nudge: count not saved" in caplog.text
    assert bool(spoken) is (command == "session_end_cmd")


def _enabled_repo_with_unreadable_global_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """Return an enabled repo and the global dir whose files cannot be stat'ed."""
    repo = tmp_path / "enabled"
    (repo / ".git").mkdir(parents=True)
    marker = repo / ".punt-labs" / "vox" / "enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    user = tmp_path / "home" / ".punt-labs" / "vox"
    user.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("punt_vox.core.config.find_config_dir", _no_config_dir)
    real_exists = Path.exists

    def exists(self: Path, **kwargs: bool) -> bool:
        if user in self.parents:
            raise PermissionError(13, "Permission denied", str(self))
        return real_exists(self, **kwargs)

    monkeypatch.setattr(Path, "exists", exists)
    return repo, user


def test_an_unstattable_global_settings_file_leaves_the_enabled_checkout_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _ = _enabled_repo_with_unreadable_global_config(tmp_path, monkeypatch)

    assert ConfigStore.hook_dir(repo) == repo / ".punt-labs" / "vox"


def test_an_undecodable_worktree_local_file_is_not_editable(
    trees: tuple[Path, Path],
) -> None:
    from punt_vox.core.frontmatter import Frontmatter

    _, work = trees
    local = _config_dir(work) / "vox.local.md"
    local.write_bytes(b"---\nnotify: \xff\xfe\n---\n")
    with pytest.raises(UnicodeDecodeError):
        Frontmatter(local).closed_fields()
    assert Frontmatter(_config_dir(work) / "absent.md").closed_fields() == {}


def test_seeding_a_nested_repo_from_an_undecodable_local_file_keeps_its_bytes(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    raw = b"---\nnotify: \xff\xfe\n---\n"
    (_config_dir(work) / "vox.local.md").write_bytes(raw)
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    own = writable_config_dir(inner)
    assert own is not None
    assert (own / "vox.local.md").read_bytes() == raw


def test_seeding_leaves_no_lock_file_behind(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    inner = work / "packages" / "inner"
    (inner / ".git").mkdir(parents=True)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    own = writable_config_dir(inner)
    assert own is not None
    from punt_vox.core.paths import run_dir

    assert not list(inner.rglob("*.lock"))
    assert not list((run_dir() / "config-locks").glob("*"))


def test_the_main_read_does_not_wait_behind_a_writers_lock(
    trees: tuple[Path, Path],
) -> None:
    from punt_vox.core.config_lock import ConfigLock

    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    local = _config_dir(main) / "vox.local.md"
    started = time.monotonic()
    with ConfigLock(local).sibling().held():
        assert _within(2, lambda: _store(work).read())
    assert time.monotonic() - started < 2


# -- descriptor hygiene, honest causes, write-side FIFO ------------------------


def _open_fds() -> int:
    return len(list(Path("/dev/fd").iterdir()))


def test_reading_a_directory_as_config_text_leaks_no_descriptors(
    tmp_path: Path,
) -> None:
    from punt_vox.core.config_text import ConfigText

    before = _open_fds()
    for _ in range(50):
        with pytest.raises(OSError):
            ConfigText(tmp_path).read()
    assert _open_fds() <= before + 1


def test_reading_a_directory_as_git_metadata_leaks_no_descriptors(
    tmp_path: Path,
) -> None:
    from punt_vox.core.git_checkout import GitCheckout, GitLayoutError

    before = _open_fds()
    for _ in range(50):
        with pytest.raises(GitLayoutError):
            GitCheckout._read_small(tmp_path, "not a file")  # pyright: ignore[reportPrivateUsage]
    assert _open_fds() <= before + 1


def _seed_from_worktree(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> str:
    main, work = trees
    _write(main, "vox.local.md", _fields(notify="n"))
    (_config_dir(work) / "vox.local.md").write_bytes(raw)
    inner = work / "packages" / "inner"
    shutil.rmtree(inner, ignore_errors=True)
    (inner / ".git").mkdir(parents=True)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    return str(writable_config_dir(inner))


def test_seeding_names_the_real_reason_a_copy_is_not_merged(
    trees: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def reason(raw: bytes) -> str:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="punt_vox.core.config_seed"):
            _seed_from_worktree(trees, monkeypatch, raw)
        found = [
            r.getMessage() for r in caplog.records if "Not merging" in r.getMessage()
        ]
        assert len(found) == 1
        return found[0]

    undecodable = reason(b"---\nnotify: \xff\xfe\n---\n")
    unfenced = reason(b"just prose\n")
    assert undecodable != unfenced
    assert "not a closed frontmatter file" in unfenced
    assert "not a closed frontmatter file" not in undecodable
    assert "xff" not in undecodable.lower()


def test_a_fifo_swapped_in_before_a_config_write_fails_instead_of_blocking(
    tmp_path: Path,
) -> None:
    from punt_vox.core.config_text import ConfigText

    fifo = tmp_path / "vox.md"
    os.mkfifo(fifo)
    outcome: list[BaseException] = []

    def write() -> None:
        try:
            ConfigText(fifo).replace("---\n---\n")
        except OSError as exc:
            outcome.append(exc)

    assert _within(10, write)
    assert outcome


def test_a_worktree_with_only_the_global_config_still_follows_the_main_checkout(
    trees: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A read that falls back to the global dir still finds the main checkout."""
    main, work = trees
    shutil.rmtree(_config_dir(work))
    _write(main, "vox.local.md", _fields(notify="n"))
    home = tmp_path / "home2"
    (home / ".punt-labs" / "vox").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(work)

    store = ConfigStore(ConfigStore.global_dir())

    assert store.read_field("notify") == "n"
