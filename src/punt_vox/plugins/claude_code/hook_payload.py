"""Typed payloads for Claude Code event-specific hook stdin data."""

from __future__ import annotations

from dataclasses import dataclass

from punt_vox.core.hook_envelope import HookEnvelope


@dataclass(frozen=True, slots=True)
class StopPayload:
    """Payload for stop hook events."""

    stop_hook_active: bool
    cwd: str | None = None  # PY-TS-14: absent for pre-field / malformed payloads
    # Claude Code sends agent_id only inside a subagent; agent_type alone also
    # appears on the main thread of a --agent session, so it is not the marker.
    # Empty string means absent or blank; a malformed non-string id is kept as
    # "<typename>" so it still marks a subagent without logging its value.
    agent_id: str = ""
    agent_type: str = ""

    @classmethod
    def parse(cls, data: dict[str, object]) -> StopPayload:
        """Return a StopPayload extracted from raw hook data."""
        agent_type = data.get("agent_type")
        return cls(
            stop_hook_active=cls._active(data.get("stop_hook_active", False)),
            cwd=HookEnvelope.cwd_of(data),
            agent_id=cls._agent_id(data.get("agent_id")),
            agent_type=agent_type if isinstance(agent_type, str) else "",
        )

    @property
    def is_subagent(self) -> bool:
        """Return True when the payload came from inside a subagent."""
        return bool(self.agent_id)

    @property
    def agent_label(self) -> str:
        """Return the agent fields as one log fragment, escaped and bounded."""
        return (
            f"agent_id={HookEnvelope.loggable(self.agent_id)} "
            f"agent_type={HookEnvelope.loggable(self.agent_type)}"
        )

    @property
    def quiet_reason(self) -> str | None:
        """Return why this stop stays silent; ``None`` (the contract) lets it sound."""
        # A subagent Stop is fully silent, chime and summary both: the parent
        # session speaks (or chimes) when it finishes, so a subagent doing either
        # would double up.
        if self.is_subagent:
            return f"subagent stop, {self.agent_label}"
        # Already continuing from a previous Stop hook: prevent an infinite loop.
        if self.stop_hook_active is True:
            return "stop_hook_active=True, preventing loop"
        return None

    @staticmethod
    def _active(raw: object) -> bool:
        """Return True for ``True`` or ``1``; warn when the type is not bool/int."""
        if not isinstance(raw, int):
            HookEnvelope.warn_wrong_type("stop_hook_active", raw)
        return raw is True or raw == 1

    @staticmethod
    def _agent_id(raw: object) -> str:
        """Return the id of a subagent, or "" for the main thread.

        None and a blank string mean main thread.  Any other non-string is
        malformed but present, so it still marks a subagent: guessing main
        thread would speak a summary on behalf of a subagent.
        """
        if isinstance(raw, str):
            return raw.strip()
        if raw is None:
            return ""
        HookEnvelope.warn_wrong_type("agent_id", raw)
        return f"<{type(raw).__name__}>"


@dataclass(frozen=True, slots=True)
class NotificationPayload:
    """Payload for notification hook events."""

    notification_type: str
    message: str
    cwd: str | None = None  # PY-TS-14: absent for pre-field / malformed payloads

    @classmethod
    def parse(cls, data: dict[str, object]) -> NotificationPayload:
        """Return a NotificationPayload extracted from raw hook data."""
        return cls(
            notification_type=cls._text(data, "notification_type", "unknown"),
            message=cls._text(data, "message", "Needs your attention"),
            cwd=HookEnvelope.cwd_of(data),
        )

    @staticmethod
    def _text(data: dict[str, object], key: str, default: str) -> str:
        """Return ``data[key]`` when it is a string, else *default*."""
        value = data.get(key, default)
        if isinstance(value, str):
            return value
        HookEnvelope.warn_wrong_type(key, value)
        return default


HookPayload = StopPayload | NotificationPayload

__all__ = [
    "HookPayload",
    "NotificationPayload",
    "StopPayload",
]
