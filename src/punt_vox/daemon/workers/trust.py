"""Add and remove only the exact worker worktree's Claude trust entry."""

from __future__ import annotations

import json
import os
import stat
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Event, Thread
from typing import Self, cast, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.sibling_lock import SiblingLock

__all__ = ["ClaudeConfigLease", "ClaudeTrust"]


@final
class ClaudeConfigLease:
    """Bound acquisition and recover abandoned native leases conservatively."""

    __slots__ = ("_path",)
    _path: Path

    def __new__(cls, config: Path) -> Self:
        """Use the native writer's sibling directory, not a flock on its inode."""
        self = super().__new__(cls)
        self._path = config.with_name(config.name + ".lock")
        return self

    def _acquire(self) -> os.stat_result:
        for _ in range(50):
            try:
                self._path.mkdir(mode=0o700)
                return self._path.stat()
            except FileExistsError:
                with suppress(FileNotFoundError):
                    info = self._path.stat(follow_symlinks=False)
                    if not stat.S_ISDIR(info.st_mode):
                        raise ValueError("Claude lease must be a directory") from None
                    if info.st_mtime < time.time() - 60:
                        self._path.rmdir()
                        continue
                time.sleep(0.1)
        raise TimeoutError("Claude configuration is locked by another writer")

    def _owns(self, identity: os.stat_result) -> bool:
        try:
            current = self._path.stat(follow_symlinks=False)
        except FileNotFoundError:
            return False
        return (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino)

    def _refresh(self, stop: Event, identity: os.stat_result) -> None:
        while not stop.wait(2):
            if not self._owns(identity):
                return
            try:
                os.utime(self._path, follow_symlinks=False)
            except OSError:
                return

    @contextmanager
    def held(self) -> Generator[None]:
        """Refresh ownership until the complete read-modify-write has finished."""
        identity = self._acquire()
        stop = Event()
        heartbeat = Thread(target=self._refresh, args=(stop, identity), daemon=True)
        try:
            heartbeat.start()
            yield
        finally:
            stop.set()
            if heartbeat.ident is not None:
                heartbeat.join()
            if self._owns(identity):
                self._path.rmdir()


@final
class ClaudeTrust:
    """Preserve the user's settings while accepting a worker worktree."""

    __slots__ = ("_path",)
    _path: Path

    def __new__(cls) -> Self:
        """Locate the user's normal inherited configuration."""
        self = super().__new__(cls)
        directory = os.environ.get("CLAUDE_CONFIG_DIR")
        self._path = (
            Path(directory).resolve() / ".claude.json"
            if directory
            else Path.home() / ".claude.json"
        )
        return self

    def update(self, worktree: Path, *, accepted: bool) -> None:
        """Atomically change trust, retaining unrelated config and project keys."""
        with SiblingLock(self._path).held(), ClaudeConfigLease(self._path).held():
            self._replace(worktree, accepted=accepted)

    def _replace(self, worktree: Path, *, accepted: bool) -> None:
        """Keep the JSON edge separate from acquisition and lease ownership."""
        target = AtomicFile(self._path)
        data = json.loads(target.read() or "{}")
        if not isinstance(data, dict):
            raise ValueError("Claude configuration must be a JSON object")
        root = cast("dict[str, object]", data)
        projects = root.setdefault("projects", {})
        if not isinstance(projects, dict):
            raise ValueError("Claude projects configuration must be an object")
        entries = cast("dict[str, object]", projects)
        key = str(worktree.resolve())
        project = entries.setdefault(key, {})
        if not isinstance(project, dict):
            raise ValueError("Claude project configuration must be an object")
        settings = cast("dict[str, object]", project)
        if accepted:
            settings["hasTrustDialogAccepted"] = True
        else:
            settings.pop("hasTrustDialogAccepted", None)
            if not settings:
                entries.pop(key, None)
        target.replace(json.dumps(root, indent=2) + "\n", mode=0o600)
