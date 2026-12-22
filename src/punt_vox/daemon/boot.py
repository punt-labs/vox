"""voxd's boot sequence: crash sinks, then logging, then keys, then the daemon.

Split from the daemon module because the ORDER here is the whole content. The
daemon class composes subsystems; this composes the *startup*, where each step
exists to make the next one's failures visible. Keeping it beside the class it
builds hid that: the sequence read as CLI plumbing rather than as the load-
bearing thing it is.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import ExitStack
from typing import Self, final

from punt_vox.core.logging_config import configure_daemon_logging
from punt_vox.core.paths import ensure_user_dirs
from punt_vox.daemon.config import BindAddress, DaemonConfig
from punt_vox.daemon.crash_logging import CrashLogger
from punt_vox.daemon.daemon import VoxDaemon
from punt_vox.daemon.handler_registry import HandlerRegistry
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.router import WebSocketRouter
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

logger = logging.getLogger(__name__)

__all__ = ["DaemonBoot"]


@final
class DaemonBoot:
    """Bring voxd up in the one order that keeps every failure visible."""

    __slots__ = ("_host", "_port")
    _host: str
    _port: int

    def __new__(cls, host: str, port: int) -> Self:
        """Create a daemon boot."""
        self = super().__new__(cls)
        self._host = host
        self._port = port
        return self

    def run(self) -> None:
        """Boot the daemon and serve until shutdown."""
        config = self._prepare_logging_and_config()
        daemon = self._compose(config)
        bind = BindAddress(self._host, self._port)
        logger.info("Starting voxd on %s", bind.label())
        asyncio.run(daemon.run(bind))

    @staticmethod
    def _prepare_logging_and_config() -> DaemonConfig:
        """Install crash sinks, configure logging, load keys; answer the config.

        The bootstrap excepthook goes in FIRST, before anything can raise and
        before the file handler exists: it writes with raw os syscalls, so a
        crash inside ``ensure_user_dirs`` or ``configure_daemon_logging`` itself
        lands in ``vox-boot.log`` instead of vanishing -- the daemon has no
        stderr to fall back on.
        """
        crash = CrashLogger(logger)
        boot_log = DaemonConfig.user_log_dir() / "vox-boot.log"
        crash.install_bootstrap_excepthook(boot_log)

        ensure_user_dirs()
        config = DaemonConfig.for_user()

        configure_daemon_logging()
        # The file handler is live now: upgrade from the bootstrap sink so the
        # rest of startup, and any asyncio.run crash, lands in vox.log beside
        # everything else.
        crash.install_excepthook()
        config.log_environment()

        loaded = config.load_keys()
        if loaded:
            logger.info(
                "Loaded provider keys from %s: %s", config.config_dir, sorted(loaded)
            )
        else:
            logger.info("No provider keys loaded from %s", config.config_dir)
        return config

    def _compose(self, config: DaemonConfig) -> VoxDaemon:
        """Wire the subsystems and answer the daemon that owns them."""
        # The playback host validates every test-only call switch as it is
        # built, so a malformed one stops the boot here, naming the variable.
        playback = PlaybackQueue(SystemPlaybackHost())
        auth_token = config.read_or_create_token()
        programs = VoxDaemon.build_programs()
        synthesis = VoxDaemon.build_synthesis(playback)

        # Health needs the router's client_count and the router needs health, so
        # the count is read through a lambda that resolves after both exist.
        health = DaemonHealth(playback, lambda: router.client_count, self._port)
        lifetime = ExitStack()
        router = WebSocketRouter(
            handlers=HandlerRegistry(
                synthesis=synthesis,
                playback=playback,
                programs=programs,
                health=health,
            ).build(lifetime),
            auth_token=auth_token,
        )
        return VoxDaemon(
            health=health,
            router=router,
            lifetime=VoxDaemon.build_lifetime(
                playback, programs, config.run_dir, lifetime
            ),
        )
