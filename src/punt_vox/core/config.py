"""Read/write for split vox config: ``vox.md`` (durable) + ``vox.local.md`` (ephemeral).

Python components that need config import from here.  Shell hooks read
the same files via their own bash-based reader.  The canonical directory
is ``.punt-labs/vox/`` in the repo root; ``find_config_dir()`` walks up
from cwd to locate it.  All fields return safe defaults when files are
missing.
"""

from __future__ import annotations

import logging
import uuid
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Self

from punt_vox.core.config_values import ConfigValues
from punt_vox.core.dirs import (
    DEFAULT_CONFIG_DIR,
    find_config_dir,
    find_repo_name,
    find_repo_root,
    resolve_config_dir,
    writable_config_dir,
)
from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.frontmatter import Frontmatter
from punt_vox.core.main_checkout_config import MainCheckoutConfig
from punt_vox.core.paths import config_dir as _global_config_dir
from punt_vox.core.settings_problems import SettingsProblems
from punt_vox.core.tracked_config import TrackedConfig
from punt_vox.core.types.vox_config import VoxConfig

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

__all__ = [
    "ALLOWED_CONFIG_KEYS",
    "DEFAULT_CONFIG_DIR",
    "DURABLE_KEYS",
    "EPHEMERAL_KEYS",
    "PERSONAL_KEYS",
    "ConfigStore",
    "SpeakMode",
    "find_config_dir",
]

# ── Field-to-file routing ────────────────────────────────────────────

# Team-wide durable policy that belongs in tracked ``vox.md``.
DURABLE_KEYS: frozenset[str] = frozenset({"worker_repos"})

# Per-user preferences: writes always land in gitignored ``vox.local.md`` so
# personal toggles never dirty a repository; reads fall back to ``vox.md`` so
# committed team defaults remain honored (tool-enable-disable.md § 2.13).
PERSONAL_KEYS: frozenset[str] = ConfigValues.PERSONAL_KEYS

# Strictly local session state: never read from or written to ``vox.md``, so
# git operations cannot resurrect a stale mood or debug log level.
EPHEMERAL_KEYS: frozenset[str] = frozenset(
    {
        "log_level",
        "vibe",
        "vibe_mode",
        "vibe_nudge_turns",
        "vibe_tags",
    }
)

_LOCAL_WRITE_KEYS: frozenset[str] = PERSONAL_KEYS | EPHEMERAL_KEYS
_DURABLE_READ_KEYS: frozenset[str] = DURABLE_KEYS | PERSONAL_KEYS
ALLOWED_CONFIG_KEYS: frozenset[str] = DURABLE_KEYS | PERSONAL_KEYS | EPHEMERAL_KEYS

DURABLE_FILENAME = "vox.md"
EPHEMERAL_FILENAME = "vox.local.md"


class SpeakMode(StrEnum):
    """The two spoken-notification settings: speak aloud, or chime only."""

    VOICE = "y"
    CHIME = "n"

    @classmethod
    def accepts(cls, mode: str) -> bool:
        """Reject unsupported modes without recording caller-controlled text."""
        if mode in cls:
            return True
        logger.warning(
            "speak rejected reason=invalid_mode id=%s", uuid.uuid4().hex[:12]
        )
        return False


class ConfigStore:
    """Owns a config directory and provides read/write access to vox config."""

    __slots__ = (
        "_dir",
        "_durable",
        "_durable_only",
        "_ephemeral",
        "_main",
        "_repo_name",
        "_start",
    )

    _dir: Path
    # ``vox.md``: this dir's for writes; for reads, this dir's else the global.
    _durable: TrackedConfig
    _ephemeral: Frontmatter
    _main: MainCheckoutConfig
    _repo_name: str | None
    _durable_only: bool
    # Where the session works, for a store that reads the global dir on its behalf.
    _start: Path | None

    def __new__(
        cls,
        config_dir: Path | None = None,
        *,
        durable_only: bool = False,
        start: Path | None = None,
    ) -> Self:
        """Create a config store.

        *start* is the directory a hook fired from.  A store that fell back to
        the global dir uses it, not the process working directory, to find the
        main checkout and the repo's enablement.
        """
        self = super().__new__(cls)
        self._start = start
        self._dir = config_dir or resolve_config_dir()
        own = Frontmatter(self._dir / DURABLE_FILENAME)
        # Only a repo's ``.punt-labs/vox`` falls back to the global ``vox.md``.
        # Any other directory (a test's tmp dir, an explicit path) reads exactly
        # what it holds, so the user's real global file never leaks into it.
        inherits = cls._repo_name_for(self._dir) is not None
        self._durable = TrackedConfig(
            own,
            Frontmatter(_global_config_dir() / DURABLE_FILENAME) if inherits else own,
        )
        self._ephemeral = Frontmatter(self._dir / EPHEMERAL_FILENAME)
        self._main = MainCheckoutConfig(cls._main_anchor(self._dir, start))
        self._repo_name = cls._repo_name_for(self._dir)
        self._durable_only = durable_only
        return self

    @staticmethod
    def enabled_dir(start: Path | None = None) -> Path | None:
        """Return ``<repo>/.punt-labs/vox`` when *start* is in an enabled repo."""
        return EnablementState.enabled_config_dir(start)

    @classmethod
    def hook_dir(cls, start: Path | None = None) -> Path | None:
        """Return the config directory a hook fired from *start* reads.

        The nearest repo config, else the enabled repo's own directory.  A repo
        enabled by its marker alone has no settings files of its own, so it
        reads the per-user global ones when they exist.  ``None`` when *start*
        is in neither: the hook stays silent.
        """
        if (found := find_config_dir(start)) is not None:
            return found
        if (enabled := cls.enabled_dir(start)) is None:
            return None
        user = _global_config_dir()
        has_user_config = any(
            cls._is_statable_file(user / name)
            for name in (DURABLE_FILENAME, EPHEMERAL_FILENAME)
        )
        return user if has_user_config else enabled

    @staticmethod
    def _is_statable_file(path: Path) -> bool:
        """Report whether *path* exists; one that cannot be stat'ed counts as absent.

        A hook must not die on a permission error in the per-user global dir:
        the enabled checkout's own dir is still a valid place to read.
        """
        try:
            return path.exists()
        except OSError as exc:
            logger.warning("hook: cannot stat %s: %s", path, exc)
            return False

    @staticmethod
    def _repo_name_for(config_dir: Path) -> str | None:
        """Return the repo name only when *config_dir* is a repo's ``.punt-labs/vox``.

        A global ``~/.punt-labs/vox`` shares that shape but sits directly under
        ``$HOME``; a tmp dir matches neither.  Deriving a name from a non-repo
        path would prefix spoken phrases with an unrelated directory name, so
        both cases yield ``None``.  The expected shape is read off
        ``DEFAULT_CONFIG_DIR`` to keep the two in lockstep.
        """
        expected = (DEFAULT_CONFIG_DIR.parent.name, DEFAULT_CONFIG_DIR.name)
        repo_root = config_dir.parent.parent
        if (config_dir.parent.name, config_dir.name) != expected:
            return None
        if repo_root == Path.home() or not repo_root.name:
            return None
        return repo_root.name

    @staticmethod
    def _main_anchor(config_dir: Path, start: Path | None) -> Path:
        """Return the directory the main checkout is located from.

        A read that fell back to the global dir would look for the main
        checkout from the home directory; from a linked worktree it must look
        from the worktree's own ``.punt-labs/vox`` instead.  The worktree is
        the one holding *start* (default: the working directory).
        """
        if config_dir != _global_config_dir():
            return config_dir
        root = find_repo_root(start)
        return config_dir if root is None else root / ConfigValues.CONFIG_DIR

    @property
    def dir(self) -> Path:
        """Return the config directory."""
        return self._dir

    def read(
        self,
        *,
        strict: bool = False,
        problems: SettingsProblems | None = None,  # None: nobody asked what failed.
    ) -> VoxConfig:
        """Read all config fields in three layers, later over earlier.

        1. ``vox.md``: team policy (``DURABLE_KEYS``) and team defaults
           (``PERSONAL_KEYS``).
        2. The main checkout's ``vox.local.md``, only in a linked worktree and
           only for ``PERSONAL_KEYS``: a worktree's tracked files come from its
           commit, so this is how it follows the user's personal choices.
        3. This tree's own ``vox.local.md``: personal overrides and strictly
           local session state (``EPHEMERAL_KEYS``, never read from the main
           checkout).

        Each layer's values are judged by the same rule: an invalid ``notify``
        or ``speak`` is coerced (to ``"n"`` and ``"y"``), with one WARNING
        naming the file and key, and the coerced value is what that layer
        supplies.  It does not fall through: a muting typo stays muted, in a
        worktree's main-checkout file too, quietly on purpose.  A main-checkout
        file that cannot be read is ignored with a WARNING, never raised.

        Filtering each side keeps ``EPHEMERAL_KEYS`` drift-proof so stale
        session state in ``vox.md`` is never resurrected.

        When the repository is effectively enabled and neither file sets
        ``notify``, ``notify`` defaults to ``"y"`` without writing durable
        config.

        By default a settings file that exists but cannot be read counts as
        empty, so a hook never dies on it.  With *strict* a ``vox.md`` or this
        tree's ``vox.local.md`` that cannot be read raises instead:
        ``ConfigUnreadableError``, or ``ConfigEncodingError`` for a file that
        is not UTF-8.  The main checkout's ``vox.local.md`` stays lenient by
        design: it is another tree's file, never this tree's settings.  A
        lenient read tells *problems* of each file it passed over.
        """
        local_keys = PERSONAL_KEYS if self._durable_only else _LOCAL_WRITE_KEYS
        fields = self._merged(
            local_keys, strict=strict or self._durable_only, problems=problems
        )

        if (
            not self._durable_only
            and "notify" not in fields
            and self._is_repo_enabled()
        ):
            fields["notify"] = "y"

        return VoxConfig.from_fields(
            fields, repo_name=self._repo_name, source=str(self._ephemeral.path)
        )

    @classmethod
    def read_reporting(
        cls, config_dir: Path, *, strict: bool = False, durable_only: bool = False
    ) -> tuple[VoxConfig, str | None]:
        """Return the config of *config_dir* and what a lenient read passed over.

        The second item is the file and cause of the first settings file read
        as empty (unreadable, or no closing fence), or ``None``.  It comes from
        the same read as the values, so the two never describe different
        snapshots.
        """
        problems = SettingsProblems()
        store = cls(config_dir, durable_only=durable_only)
        return store.read(strict=strict, problems=problems), problems.reason

    @classmethod
    def refuse_unreadable(cls, config_dir: Path | None, *, strict: bool = True) -> None:
        """Raise if the settings in *config_dir* cannot be read, when *strict*.

        ``None`` means there is no config to start from, so nothing to read.
        """
        if strict and config_dir is not None:
            cls(config_dir).read(strict=True)

    def _is_repo_enabled(self) -> bool:
        """Return whether this config dir belongs to an enabled repository."""
        if self._repo_name is not None:
            owner = self._dir.parent.parent
            if EnablementState.resolve(owner).on:
                return True
            if Path.cwd().resolve().is_relative_to(owner.resolve()):
                state = EnablementState.resolve_cwd()
                return state is not None and state.on
            return False
        if self._dir == _global_config_dir():
            state = EnablementState.resolve_cwd(self._start)
            return state is not None and state.on
        return False

    def read_field(self, field: str, *, strict: bool = False) -> str | None:
        """Read a single config field from the appropriate layer.

        ``EPHEMERAL_KEYS`` read only ``vox.local.md``; ``PERSONAL_KEYS`` read
        ``vox.local.md``, then the main checkout's ``vox.local.md`` when this is
        a linked worktree, then ``vox.md``; ``DURABLE_KEYS`` read ``vox.md``.
        """
        return self._merged(_LOCAL_WRITE_KEYS, strict=strict, field=field).get(field)

    def _merged(
        self,
        local_keys: frozenset[str],
        *,
        strict: bool,
        # None reads every layer; a name reads only the layers that can hold it.
        field: str | None = None,
        problems: SettingsProblems | None = None,  # None: nobody asked what failed.
    ) -> dict[str, str]:
        """Return the valid fields of the three layers, later over earlier.

        The one precedence rule for ``read`` and ``read_field``: tracked
        ``vox.md``, then the main checkout's ``vox.local.md`` (personal keys
        only), then this tree's own ``vox.local.md``.  Each layer drops its
        own invalid values, so the next layer applies.
        """
        merged: dict[str, str] = {}
        if field is None or field in _DURABLE_READ_KEYS:
            tracked_file = self._durable.source(strict=strict, problems=problems)
            tracked = tracked_file.read_fields(strict=strict, problems=problems)
            ConfigValues.overlay(
                merged,
                ConfigValues.valid(tracked, _DURABLE_READ_KEYS, tracked_file.path),
            )
        if field is None or field in PERSONAL_KEYS:
            ConfigValues.overlay(merged, self._main.personal(problems))
        if field is None or field in local_keys:
            own = self._ephemeral.read_fields(strict=strict, problems=problems)
            ConfigValues.overlay(
                merged, ConfigValues.valid(own, local_keys, self._ephemeral.path)
            )
        return merged

    @staticmethod
    def repo_name_at(cwd: Path | None) -> str | None:
        """Return the repository's name for the session's cwd, from any worktree.

        The same resolver names the repo in the log and in the spoken phrase.  A
        cwd with no repo, or one whose git metadata cannot be read, gives no name.
        """
        if cwd is None:
            return None
        try:
            return find_repo_name(cwd)
        except (OSError, ValueError) as exc:
            logger.debug("repo name unavailable: %s", type(exc).__name__)
            return None

    @classmethod
    def nudge_write_dir(cls, config_dir: Path, cwd: Path | None) -> Path | None:
        """Return where the cadence counter is written: never the shared global dir.

        Reads may fall back to the per-user global config, but a write there would
        change the counter for every repo that falls back to it.  ``None`` when the
        checkout's own dir cannot be prepared: the counter is skipped and the rest
        of the hook still runs, because a hook must never crash on a config path
        error.
        """
        if config_dir != cls.global_dir():
            return config_dir
        try:
            return writable_config_dir(cwd)
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("hook: no writable config dir for cwd %s: %s", cwd, exc)
            return None

    @classmethod
    def global_dir(cls) -> Path:
        """Return the per-user global config dir (``~/.punt-labs/vox``).

        This is the one location a service-started ``voxd`` -- which never runs
        from a repo -- can read, so ``vox log`` writes ``log_level`` here.
        """
        return _global_config_dir()

    @classmethod
    def resolve_log_level(cls) -> str:
        """Return the effective ``log_level``: repo override, else global, else info.

        ``vox log`` writes the global setting so the daemon (which never runs
        from a repo) reads a value the setter actually wrote; a repo may still
        pin ``log_level`` in its own ``vox.local.md`` to raise only its clients.
        """
        repo = find_config_dir()
        if repo is not None and (level := cls(repo).read_field("log_level")):
            return cls._normalize_level(level)
        return cls._normalize_level(cls(cls.global_dir()).read_field("log_level"))

    @staticmethod
    def _normalize_level(raw: str | None) -> str:
        """Return ``debug`` only when explicitly set, else the quiet ``info``."""
        return "debug" if (raw or "").strip().lower() == "debug" else "info"

    def _layered_check(
        self, check: Callable[[dict[str, str]], None]
    ) -> Callable[[dict[str, str]], None]:
        """Overlay locked local fields onto durable personal defaults for *check*."""

        def _check(held: dict[str, str]) -> None:
            tracked_file = self._durable.source()
            merged: dict[str, str] = {}
            ConfigValues.overlay(
                merged,
                ConfigValues.valid(
                    tracked_file.read_fields(), PERSONAL_KEYS, tracked_file.path
                ),
            )
            ConfigValues.overlay(merged, self._main.personal())
            ConfigValues.overlay(merged, held)
            check(merged)

        return _check

    def _resolve_check(
        self,
        check: Callable[[dict[str, str]], None] | None,
        store: Frontmatter,
    ) -> Callable[[dict[str, str]], None] | None:
        """Return *check* layered over durable personal defaults for local writes."""
        if check is None or store is not self._ephemeral:
            return check
        return self._layered_check(check)

    def write_field(
        self,
        key: str,
        value: str,
        *,
        # Most field writes have no precondition; check only when supplied.
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write one field, optionally checking that file under its write lock."""
        self._reject_unknown(key)
        store = self._ephemeral if key in _LOCAL_WRITE_KEYS else self._durable.own
        store.write_fields({key: value}, check=self._resolve_check(check, store))

    def update_field(
        self,
        key: str,
        transform: Callable[[str | None], str],
        *,
        # Most field updates have no precondition; check only when supplied.
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> str:
        """Replace *key* with ``transform(current)`` under the file's lock.

        One locked read-modify-write: a concurrent writer waits rather than
        being overwritten. Returns the stored value.
        """
        self._reject_unknown(key)
        store = self._ephemeral if key in _LOCAL_WRITE_KEYS else self._durable.own
        return store.update_field(
            key, transform, check=self._resolve_check(check, store)
        )

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Route config fields to their files; a checked write must use one file."""
        for key, value in updates.items():
            self._reject_unknown(key)
            Frontmatter.validate_value(value)

        if check is not None and not (
            updates.keys() <= _LOCAL_WRITE_KEYS or updates.keys() <= DURABLE_KEYS
        ):
            msg = "A checked config write must target one file."
            raise ValueError(msg)

        routes = (
            (self._durable.own, DURABLE_KEYS),
            (self._ephemeral, _LOCAL_WRITE_KEYS),
        )
        for store, keys in routes:
            subset = {k: v for k, v in updates.items() if k in keys}
            if subset:
                store.write_fields(subset, check=self._resolve_check(check, store))

    @staticmethod
    def _reject_unknown(key: str) -> None:
        """Raise if *key* is not a routable config key."""
        if key not in ALLOWED_CONFIG_KEYS:
            allowed = ", ".join(sorted(ALLOWED_CONFIG_KEYS))
            msg = f"Unknown config key '{key}'. Allowed: {allowed}"
            raise ValueError(msg)
