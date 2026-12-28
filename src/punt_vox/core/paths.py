"""Resolve shared per-user paths for the daemon and its clients.

Daemon state is per-user, not system-shared. Keep this module stdlib-only so
lightweight clients can resolve paths without importing providers.
"""

from __future__ import annotations

import importlib.metadata
from pathlib import Path

from punt_vox.core.install_incomplete import IncompleteInstall

_STATE_DIR_NAME = ".punt-labs"
_SUBDIR_NAME = "vox"


def user_state_dir() -> Path:
    """Return ``~/.punt-labs/vox`` for the current user.

    Same path on macOS and Linux. No FHS split, no Homebrew prefix.
    """
    return Path.home() / _STATE_DIR_NAME / _SUBDIR_NAME


def config_dir() -> Path:
    """Directory holding ``keys.env`` — same as the state dir root."""
    return user_state_dir()


def log_dir() -> Path:
    """Rotating log files live under ``<state>/logs``."""
    return user_state_dir() / "logs"


def run_dir() -> Path:
    """Runtime state (``serve.port``, ``serve.token``) under ``<state>/run``.

    This directory holds the auth token and is created with mode 0700
    so other local users cannot read it.
    """
    return user_state_dir() / "run"


def recordings_dir() -> Path:
    """Daemon-owned recordings store under ``<state>/recordings``.

    Every ``record`` write lands here under a name the daemon controls; the
    directory is created 0700 so no other local user can read a recording. It
    is the containment root for the path checks in
    :class:`~punt_vox.daemon.record_store.RecordStore` -- a wire client never
    names a path outside it.
    """
    return user_state_dir() / "recordings"


def calls_dir() -> Path:
    """Private call traces and worker recap cursor under ``<state>/calls``.

    Traces can contain transcripts and worker activity, so this directory
    uses the same private permissions as recordings.
    """
    return user_state_dir() / "calls"


def covers_dir() -> Path:
    """Album covers copied out of audio files, for the player window to show.

    Beside the cached speech, so the parent directory's private mode covers it.
    """
    return user_state_dir() / "cache" / "covers"


def keys_env_file() -> Path:
    """Full path to ``keys.env`` inside the config dir."""
    return config_dir() / "keys.env"


def ensure_user_dirs(state_root: Path | None = None) -> None:
    """Create the per-user state dir and its required subdirectories.

    Creates ``<state_root>``, ``<state_root>/logs``, ``<state_root>/run``,
    ``<state_root>/cache``, ``<state_root>/recordings``, and
    ``<state_root>/calls``. When *state_root*
    is ``None``, resolves to the current user's state dir via
    ``user_state_dir()``.

    All dirs are chmod 0700 because every one of them holds private
    per-user state: provider API keys, spoken-text logs, auth token,
    cached synthesis output, saved recordings, call traces. The chmod is
    applied on every call,
    not just at creation time, so pre-existing directories with looser
    permissions (for example 0755 from process umask) are tightened on startup.

    Idempotent: safe to call repeatedly. Does not chown — callers are
    expected to invoke this as the target user.
    """
    if state_root is None:
        state_root = user_state_dir()
    state_root.mkdir(parents=True, exist_ok=True)
    state_root.chmod(0o700)
    for subdir in ("logs", "run", "cache", "recordings", "calls"):
        d = state_root / subdir
        d.mkdir(parents=True, exist_ok=True)
        # Enforce 0700 even on pre-existing dirs with looser permissions.
        d.chmod(0o700)


def installed_version() -> str:
    """Return the installed ``punt-vox`` package version.

    Reads ``importlib.metadata.version("punt-vox")``. An uninstalled
    source tree — no distribution metadata to read — is a broken
    environment for anything that needs the version: fail fast rather
    than fall back to a literal, per the org's "no 0.0.0 fallback"
    version-reporting standard. Used by both the ``vox doctor``
    daemon-staleness check and by voxd at startup when populating the
    health response, so both always resolve the one true version.

    Raises:
        RuntimeError: If no installed package metadata can be found.
    """
    try:
        return importlib.metadata.version("punt-vox")
    except importlib.metadata.PackageNotFoundError as exc:
        # PackageNotFoundError.__str__ hardcodes "No package metadata was
        # found for {args[0]}" -- args[0] is a package NAME, not free text,
        # so raising it with a sentence mangles the message. RuntimeError
        # has no such contract; the hint reaches vox doctor / voxd startup verbatim.
        msg = str(IncompleteInstall("the punt-vox package metadata"))
        raise RuntimeError(msg) from exc
