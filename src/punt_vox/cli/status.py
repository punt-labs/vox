"""Present the top-level vox status from local config and daemon health."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.cli.commands.selection import SelectionReport
from punt_vox.cli.daemon import DaemonCli
from punt_vox.cli.worker_repos import WorkerReposStatus
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.dirs import find_repo_root
from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.setup.desktop_registration import DesktopRegistration
from punt_vox.setup.service.daemon_status import DaemonState

if TYPE_CHECKING:
    from punt_vox.cli.output_formatter import OutputFormatter
    from punt_vox.core.enablement_status import EffectiveEnablement
    from punt_vox.core.repo_config import RepoConfig
    from punt_vox.core.types.voice_selection import VoiceSelection

_PROVIDER_DISPLAY = {
    "elevenlabs": "ElevenLabs",
    "polly": "Polly",
    "openai": "OpenAI",
    "say": "Say",
    "espeak": "eSpeak",
}

_LOG_UNKNOWN_REASON = {
    DaemonState.RUNNING: "daemon did not report a level",
    DaemonState.NOT_RUNNING: "daemon not reachable",
}


# Everything a read of voxd can raise: its own errors, a websocket failure, the socket.
_DAEMON_FAULTS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)


@final
class StatusCli:
    """Report repo settings alongside the running daemon's state."""

    __slots__ = ("_formatter", "_repo")

    _formatter: OutputFormatter
    _repo: RepoConfig

    def __new__(cls, formatter: OutputFormatter, repo: RepoConfig) -> Self:
        """Report *repo*'s settings and the daemon's state through *formatter*."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._repo = repo
        return self

    def emit(self) -> None:
        """Emit the top-level CLI's current status.

        Reading stays lenient, so a settings file that cannot be read shows as
        defaults; the status names that file instead of looking healthy.
        """
        cfg, unreadable = self._repo.read_reporting()
        daemon = DaemonCli.probe_status()
        health = daemon.health
        log_level = health.log_level if health is not None else "unknown"
        workers = WorkerReposStatus(daemon.state)
        held = StatusCli._held(daemon.state)
        enablement = EnablementState.resolve_cwd()
        info: dict[str, object] = {
            **self._enablement_fields(enablement),
            "daemon": daemon.state.value.replace("_", " "),
            **StatusCli._choice_fields(held),
            "notify": cfg.notify,
            "speak": cfg.speak,
            "vibe_mode": cfg.vibe_mode,
            "vibe": cfg.vibe,
            "vibe_tags": cfg.vibe_tags,
            "log_level": log_level,
            "desktop": DesktopRegistration.read(),
            **workers.fields(),
            **self._unreadable_fields(unreadable),
        }
        label = self._log_label(log_level, daemon.state)
        self._formatter.emit(info, self._text(info, label, workers.label(), enablement))

    @staticmethod
    def _choice_fields(
        held: VoiceSelection | None,  # None: voxd could not be asked
    ) -> dict[str, object]:
        """Report saved settings separately from a current failure to use them."""
        unknown: dict[str, object] = {
            "provider": "unknown",
            "model": None,
            "voice": None,
        }
        if held is None:
            return unknown
        choice = unknown if held.triple is None else held.triple.to_record()
        if SelectionReport(held).refused:
            choice["selection_error"] = held.message
        return choice

    @staticmethod
    def _held(state: DaemonState) -> VoiceSelection | None:
        """Return the selection reply for this repo, or None if voxd is unreachable."""
        if state is not DaemonState.RUNNING:
            return None
        root = find_repo_root()
        request = SelectionRequest(repo=None if root is None else str(root))
        try:
            return VoxClientSync().select_voice(request)
        except _DAEMON_FAULTS:
            return None

    @staticmethod
    def _unreadable_fields(unreadable: str | None) -> dict[str, object]:
        """Name the unreadable settings file, or add nothing when all read."""
        return {} if unreadable is None else {"settings_unreadable": unreadable}

    @staticmethod
    def _enablement_fields(
        enablement: EffectiveEnablement | None,
    ) -> dict[str, object]:
        if enablement is None:
            return {
                "enabled": None,
                "enablement_status": "no_repo",
                "deciding_file": None,
                "shared_guide_loads": False,
            }
        return {
            "enabled": enablement.on,
            "enablement_status": enablement.status,
            "deciding_file": (
                str(enablement.deciding_file)
                if enablement.deciding_file is not None
                else None
            ),
            "shared_guide_loads": enablement.shared_guide_loads,
        }

    @staticmethod
    def _log_label(level: str, state: DaemonState) -> str:
        if level != "unknown":
            return level
        reason = _LOG_UNKNOWN_REASON.get(state, "daemon health unavailable")
        return f"unknown ({reason})"

    @staticmethod
    def _enablement_label(enablement: EffectiveEnablement | None) -> str:
        if enablement is None:
            return "outside a git repository"
        return enablement.label()

    @classmethod
    def _text(
        cls,
        info: dict[str, object],
        log_level: str,
        workers: str,
        enablement: EffectiveEnablement | None,
    ) -> str:
        provider = str(info["provider"] or "unknown")
        lines = [
            f"Enabled:   {cls._enablement_label(enablement)}",
            f"Daemon:    {info['daemon']}",
            f"Provider:  {_PROVIDER_DISPLAY.get(provider, provider)}",
            f"Voice:     {info['voice'] or '(default)'}",
            f"Notify:    {info['notify']}",
            f"Speak:     {info['speak']}",
            f"Vibe mode: {info['vibe_mode']}",
            f"Log level: {log_level}",
            f"Desktop:   {info['desktop']}",
            f"Workers:   {workers}",
            *StatusCli._optional_lines(info),
        ]
        return "\n".join(lines)

    @staticmethod
    def _optional_lines(info: dict[str, object]) -> list[str]:
        """Return the vibe, tags and diagnostic lines that apply."""
        labels = {
            "vibe": "Vibe:      ",
            "vibe_tags": "Tags:      ",
            "settings_unreadable": "settings file unreadable: ",
            "selection_error": "Speech unavailable: ",
        }
        return [f"{label}{info[key]}" for key, label in labels.items() if info.get(key)]
