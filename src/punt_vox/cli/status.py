"""Present the top-level vox status from local config and daemon health."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.cli.daemon import DaemonCli
from punt_vox.cli.worker_repos import WorkerReposStatus
from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.enablement_status import EffectiveEnablement
from punt_vox.setup.desktop_registration import DesktopRegistration
from punt_vox.setup.service.daemon_status import DaemonState

if TYPE_CHECKING:
    from punt_vox.core.output_formatter import OutputFormatter
    from punt_vox.core.repo_config import RepoConfig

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
        enablement = EnablementState.resolve_cwd()
        info: dict[str, object] = {
            **self._enablement_fields(enablement),
            "daemon": daemon.state.value.replace("_", " "),
            "provider": cfg.provider or "unknown",
            "voice": cfg.voice or None,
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
        state = "on" if enablement.on else "off"
        return f"{state} ({StatusCli._enablement_detail(enablement)})"

    @staticmethod
    def _enablement_detail(enablement: EffectiveEnablement) -> str:
        """Return the status, the file that decided it, and a loading shared guide."""
        detail = (
            f"{enablement.status}, {enablement.deciding_file}"
            if enablement.deciding_file is not None
            else enablement.status
        )
        if enablement.shared_guide_loads and not enablement.on:
            detail += "; shared guide still loads"
        return detail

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
        """Return the vibe, tags and unreadable-settings lines that apply."""
        lines: list[str] = []
        if info["vibe"]:
            lines.append(f"Vibe:      {info['vibe']}")
        if info["vibe_tags"]:
            lines.append(f"Tags:      {info['vibe_tags']}")
        if "settings_unreadable" in info:
            lines.append(f"settings file unreadable: {info['settings_unreadable']}")
        return lines
