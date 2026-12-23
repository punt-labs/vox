"""Hook dispatchers for Claude Code events.

Thin shell scripts read stdin and delegate to ``vox hook <event>``.
All business logic lives here as testable pure functions.

Audio playback goes through voxd via ``VoxClientSync``. Hooks never
do in-process synthesis, caching, or direct playback.

Events:
- **stop**: task-completion notification (decision-block pattern)
- **vibe-nudge**: cadence-gated reminder for the agent to set the auto vibe
- **notification**: permission/idle prompt audio alerts
- **pre-compact**: playful 'be right back' before context compaction
- **user-prompt-submit**: acknowledgment in continuous mode
- **subagent-start**: subagent spawn announcement in continuous mode
- **subagent-stop**: subagent completion announcement in continuous mode
- **session-end**: farewell speech
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import secrets
import select
import subprocess
import sys
from pathlib import Path
from typing import Self, cast, final

import typer

from punt_vox.client.sync import VoxClientSync
from punt_vox.core.config import ConfigStore
from punt_vox.core.hook_envelope import HookEnvelope
from punt_vox.core.hook_log_context import HookLogContext
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.core.usage import register, span
from punt_vox.plugins.claude_code.hook_cli import LOG_DIR_COMMAND, HookCli
from punt_vox.plugins.claude_code.hook_payload import (
    NotificationPayload,
    StopPayload,
)
from punt_vox.plugins.claude_code.hook_speech import HookSpeech
from punt_vox.plugins.claude_code.nudge_hook import NudgeHook
from punt_vox.plugins.claude_code.quips import (
    ACKNOWLEDGE_PHRASES,
    FAREWELL_PHRASES,
    IDLE_PHRASES,
    PERMISSION_PHRASES,
    PRE_COMPACT_PHRASES,
    STOP_PHRASES,
    SUBAGENT_START_PHRASES,
    SUBAGENT_STOP_PHRASES,
)

logger = logging.getLogger(__name__)


# Shared helpers


def _read_hook_input() -> dict[str, object]:
    """Read JSON hook payload from stdin (non-blocking).

    Uses ``select`` + ``os.read`` to avoid blocking forever when
    Claude Code does not close the stdin pipe.
    """
    try:
        raw_bytes = _read_hook_bytes(sys.stdin.fileno())
    except OSError as exc:
        if exc.errno is not None:
            logger.warning("hook stdin read failed: errno %s (%s)", exc.errno, exc)
        return {}
    if not raw_bytes.strip():
        return {}
    return _decode_hook_payload(raw_bytes)


def _decode_hook_payload(raw_bytes: bytes) -> dict[str, object]:
    """Return the JSON object in *raw_bytes*; anything else is logged and empty."""
    try:
        data: object = json.loads(raw_bytes.decode())
    except (json.JSONDecodeError, UnicodeDecodeError):
        # Byte count only, never the content -- an untrusted payload must not
        # forge a second log line or leak into the log.
        logger.warning(
            "hook: malformed JSON payload on stdin (%d bytes); treated as empty",
            len(raw_bytes),
        )
        return {}
    if not isinstance(data, dict):
        # Type name only: an untrusted payload must not leak into the log.
        logger.warning(
            "hook: stdin JSON is %s, not an object; treated as empty",
            type(data).__name__,
        )
        return {}
    payload = dict(cast("dict[str, object]", data))
    # The one place every hook payload passes through: from here on each log
    # record of this process names the repo and session.
    HookLogContext.bind(payload)
    return payload


def _read_hook_bytes(fd: int) -> bytes:
    chunks: list[bytes] = []
    timeout = 0.1
    while select.select([fd], [], [], timeout)[0]:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
        timeout = 0.05
    return b"".join(chunks)


hook_app = HookCli(_read_hook_input).app()


@hook_app.callback(invoke_without_command=True)
def _hook_callback(ctx: typer.Context) -> None:
    """Initialize logging for hook events, not for path lookups."""
    if ctx.invoked_subcommand not in (None, LOG_DIR_COMMAND):
        from punt_vox.core.logging_config import configure_client_logging

        configure_client_logging(role="hook")
        ctx.call_on_close(HookLogContext.clear)


register(
    "hook", lambda: (info.name or "other" for info in hook_app.registered_commands)
)


def _emit(output: dict[str, object]) -> None:
    """Write JSON response to stdout."""
    typer.echo(json.dumps(output))


# Repo name resolution from session cwd


def _session_dir(cwd: str | None) -> Path | None:
    """Return the hook payload's cwd text as a path; no cwd stays None."""
    return None if cwd is None else Path(cwd)


def _with_repo_name(config: VoxConfig, cwd: Path | None) -> VoxConfig:
    """Override config.repo_name from session cwd when config was inherited."""
    repo_name = ConfigStore.repo_name_at(cwd)
    if repo_name and repo_name != config.repo_name:
        return dataclasses.replace(config, repo_name=repo_name)
    return config


# Voxd client helpers


def _make_client() -> VoxClientSync:
    """Create a VoxClientSync for hook use."""
    return VoxClientSync()


# Late-bound so a replaced ``_make_client`` is honoured by speech and chimes.
_voxd_speech = HookSpeech(lambda: _make_client(), logger)
_speak_via_voxd = _voxd_speech.speak


def _chime_via_voxd(signal: str, *, wait: bool = True) -> None:
    """Play a chime via voxd.

    When *wait* is False, spawns a detached subprocess to avoid blocking
    the hook.  Used by sync hooks (Stop) that must return quickly.

    A missing or misbehaving daemon never crashes a hook.
    """
    if wait:
        _voxd_speech.chime(signal)
    else:
        _spawn_chime(signal)


def _spawn_chime(signal: str) -> None:
    """Play a chime from a detached ``vox hook _chime`` process.

    Fire-and-forget so the hook returns immediately -- a side-effect hook must
    not block the event it observes.
    """
    try:
        subprocess.Popen(
            [sys.executable, "-m", "punt_vox", "hook", "_chime", signal],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as e:
        logger.warning("Could not spawn chime subprocess: %s", e)


# Shared phrase helpers


def _pick_notification_phrase(
    notification_type: str,
    message: str,
    *,
    repo_name: str | None = None,
) -> str:
    """Pick a phrase for a notification type.

    When *repo_name* is set, prepends it with a period separator so
    the TTS engine inserts a natural pause.
    """
    if notification_type == "permission_prompt":
        text = secrets.choice(PERMISSION_PHRASES)
    elif notification_type == "idle_prompt":
        text = secrets.choice(IDLE_PHRASES)
    else:
        text = f"Notification: {message[:80]}"
    if repo_name:
        text = f"{repo_name}. {text}"
    return text


# Shared speech helper — used by continuous mode hooks


def _speak_phrase(
    phrases: tuple[str, ...] | list[str],
    config: VoxConfig,
    *,
    chime_signal: str = "done",
) -> None:
    """Pick a random phrase and speak or chime it via voxd.

    Common pattern for async continuous-mode hooks: check speak mode,
    play a chime or synthesize speech.  When ``config.repo_name`` is
    set, prepends it with a period separator so the TTS engine inserts
    a natural pause between the repo name and the phrase.
    """
    if config.speak == "n":
        _chime_via_voxd(chime_signal)
        return

    text = secrets.choice(phrases)
    if config.repo_name:
        text = f"{config.repo_name}. {text}"
    _speak_via_voxd(text, config)


# Continuous-mode announcements (pre-compact, prompt ack, subagent lifecycle)


@dataclasses.dataclass(frozen=True, slots=True)
class _ContinuousAnnouncement:
    """A continuous-mode spoken announcement: a phrase pool, chime, and label.

    The continuous-mode hooks differ only in these three values, so each is a
    constant instance and the shared guard lives in one place.
    """

    phrases: tuple[str, ...]
    chime_signal: str
    event: str

    def announce(self, config: VoxConfig) -> None:
        """Speak the announcement in continuous mode; a no-op otherwise."""
        if config.notify != "c":
            logger.info(
                "%s hook: skip (notify=%s, not continuous)", self.event, config.notify
            )
            return
        logger.info("%s hook: announcing", self.event)
        _speak_phrase(self.phrases, config, chime_signal=self.chime_signal)


_PRE_COMPACT = _ContinuousAnnouncement(PRE_COMPACT_PHRASES, "compact", "PreCompact")
_PROMPT_ACK = _ContinuousAnnouncement(
    ACKNOWLEDGE_PHRASES, "acknowledge", "UserPromptSubmit"
)
_SUBAGENT_START = _ContinuousAnnouncement(
    SUBAGENT_START_PHRASES, "subagent", "SubagentStart"
)
_SUBAGENT_STOP = _ContinuousAnnouncement(
    SUBAGENT_STOP_PHRASES, "subagent", "SubagentStop"
)


# Session hooks — one config, one method per Claude Code event


@final
class SessionHooks:
    """The audio response to each Claude Code hook event for one session's config.

    Every event reads the same resolved config (notify, speak, repo name), so
    the config is the object's state and each event is a method on it.
    """

    __slots__ = ("_config",)

    _config: VoxConfig

    def __new__(cls, config: VoxConfig) -> Self:
        """Hold the resolved config every event of this session reads."""
        self = super().__new__(cls)
        self._config = config
        return self

    def _silenced(self) -> str | None:
        """Return ``notify=n`` when notifications are off; ``None`` (contract) if on."""
        return "notify=n" if self._config.notify == "n" else None

    def stop(self, payload: StopPayload) -> dict[str, object] | None:
        """Decide whether to block Claude from stopping.

        Returns a decision-block dict if Claude should speak a summary, or None
        to let it stop normally.  The summary fires when notifications and
        speech are both enabled and this is not a re-entrant stop; the vibe the
        agent set during the session already colors the synthesized speech via
        config tags.
        """
        # Evidence line: shows in vox.log whether Claude Code ever sends agent_id
        # on a Stop event (the hook docs list Stop as main-agent only).
        logger.info("Stop hook: payload %s", payload.agent_label)

        skip = self._silenced() or payload.quiet_reason
        if skip is not None:
            logger.info("Stop hook: skip (%s)", skip)
            return None

        # Chime mode: fire-and-forget chime, let Claude stop immediately.
        # Must not block — the Stop hook is sync and Claude waits.
        if self._config.speak == "n":
            logger.info("Stop hook: chime mode, requesting done chime from voxd")
            _chime_via_voxd("done", wait=False)
            return None

        # Voice mode: block the stop, ask Claude to summarize and speak. The
        # session vibe tags are already in config; no data goes in the reason.
        logger.info("Stop hook: blocking for voice summary")
        return {
            "decision": "block",
            "reason": self._named(secrets.choice(STOP_PHRASES)),
        }

    def _named(self, phrase: str) -> str:
        """Prefix *phrase* with the repo name and a pause, when there is one."""
        repo_name = self._config.repo_name
        return f"{repo_name}. {phrase}" if repo_name else phrase

    def vibe_nudge(self, config_dir: Path | None) -> dict[str, object] | None:
        """Return a UserPromptSubmit additionalContext envelope, or None to stay silent.

        Thin adapter over :class:`NudgeHook`, which owns the cadence advance,
        the persist, and the ``[vibe-trace]`` nudge event. Non-blocking always
        -- this never emits a decision.
        """
        return NudgeHook(config_dir).run(self._config)

    def notification(self, payload: NotificationPayload) -> None:
        """Handle permission/idle prompt notifications.

        In chime mode, plays a chime via voxd. In voice mode, synthesizes
        and plays a short spoken phrase via voxd.
        """
        if self._config.notify == "n":
            logger.info("Notification hook: skip (notify=n)")
            return
        logger.info("Notification hook: type=%s", payload.notification_type)
        if self._config.speak == "n":
            logger.info(
                "Notification hook: chime mode, requesting prompt chime from voxd"
            )
            _chime_via_voxd("prompt")
            return
        text = _pick_notification_phrase(
            payload.notification_type,
            payload.message,
            repo_name=self._config.repo_name,
        )
        _speak_via_voxd(text, self._config)

    def pre_compact(self) -> None:
        """Play a playful 'be right back' before context compaction."""
        _PRE_COMPACT.announce(self._config)

    def user_prompt_submit(self) -> None:
        """Speak a short acknowledgment when the user submits a prompt."""
        _PROMPT_ACK.announce(self._config)

    def subagent_start(self) -> None:
        """Announce that a subagent is being spawned."""
        _SUBAGENT_START.announce(self._config)

    def subagent_stop(self) -> None:
        """Announce that a subagent has completed."""
        _SUBAGENT_STOP.announce(self._config)

    def session_end(self, config_dir: Path | None) -> None:
        """Speak a farewell and clean up session state.

        The farewell fires when notify != 'n' (both on-demand and continuous).
        The nudge cadence resets whatever notify is: the vibe-nudge hook
        advances it regardless, so a skipped reset would leak the count into
        the next session.
        """
        if self._config.notify == "n":
            logger.info("SessionEnd hook: farewell skipped (notify=n)")
        else:
            logger.info("SessionEnd hook: farewell")
            _speak_phrase(FAREWELL_PHRASES, self._config, chime_signal="farewell")
        if self._config.vibe_nudge_turns:
            NudgeHook(config_dir).persist(0)  # no write dir: persist degrades to False


# CLI commands


def _resolve_continuous_config() -> tuple[VoxConfig, Path, Path | None] | None:
    """Read stdin, resolve the session's repo config from its cwd.

    Returns ``(config, config_dir, cwd)`` or None when the session's cwd
    resolves to no ``.punt-labs/vox`` config — the hook stays silent.
    Shared by the continuous-mode commands that carry only a cwd.
    """
    cwd = _session_dir(HookEnvelope.parse(_read_hook_input()).cwd)
    # An enabled repo with no settings files of its own still reads its config.
    config_dir = ConfigStore.hook_dir(cwd)
    if config_dir is None:
        # DEBUG, not INFO: hooks are globally installed, so this fires on every
        # event in every non-vox repo -- noise at the default level, visible only
        # when the operator raises log_level to debug for wiring diagnosis.
        logger.debug("hook: no vox config for cwd; staying silent")
        return None
    config = ConfigStore(config_dir, start=cwd).read()
    return _with_repo_name(config, cwd), config_dir, cwd


@hook_app.command("stop")
def stop_cmd() -> None:
    """Stop hook: task-completion notification."""
    payload = StopPayload.parse(_read_hook_input())
    cwd = _session_dir(payload.cwd)
    config_dir = ConfigStore.hook_dir(cwd)
    if config_dir is None:
        logger.debug("hook stop: no vox config for cwd; staying silent")
        return
    with span("hook", "stop"):
        stored = ConfigStore(config_dir, start=cwd).read()
        config = _with_repo_name(stored, cwd)
        result = SessionHooks(config).stop(payload)
        if result is not None:
            _emit(result)


@hook_app.command("vibe-nudge")
def vibe_nudge_cmd() -> None:
    """UserPromptSubmit hook: cadence-gated auto-vibe reminder."""
    resolved = _resolve_continuous_config()
    if resolved is None:
        return
    config, config_dir, cwd = resolved
    with span("hook", "vibe-nudge"):
        result = SessionHooks(config).vibe_nudge(
            ConfigStore.nudge_write_dir(config_dir, cwd)
        )
        if result is not None:
            _emit(result)


@hook_app.command("notification")
def notification_cmd() -> None:
    """Notification hook: permission/idle prompt audio alerts."""
    payload = NotificationPayload.parse(_read_hook_input())
    cwd = _session_dir(payload.cwd)
    config_dir = ConfigStore.hook_dir(cwd)
    if config_dir is None:
        logger.debug("hook notification: no vox config for cwd; staying silent")
        return
    with span("hook", "notification"):
        stored = ConfigStore(config_dir, start=cwd).read()
        config = _with_repo_name(stored, cwd)
        SessionHooks(config).notification(payload)


@hook_app.command("pre-compact")
def pre_compact_cmd() -> None:
    """PreCompact hook: playful 'be right back' message."""
    resolved = _resolve_continuous_config()
    if resolved is not None:
        with span("hook", "pre-compact"):
            SessionHooks(resolved[0]).pre_compact()


@hook_app.command("user-prompt-submit")
def user_prompt_submit_cmd() -> None:
    """UserPromptSubmit hook: acknowledgment in continuous mode."""
    resolved = _resolve_continuous_config()
    if resolved is not None:
        with span("hook", "user-prompt-submit"):
            SessionHooks(resolved[0]).user_prompt_submit()


@hook_app.command("subagent-start")
def subagent_start_cmd() -> None:
    """SubagentStart hook: announce subagent spawn."""
    resolved = _resolve_continuous_config()
    if resolved is not None:
        with span("hook", "subagent-start"):
            SessionHooks(resolved[0]).subagent_start()


@hook_app.command("subagent-stop")
def subagent_stop_cmd() -> None:
    """SubagentStop hook: announce subagent completion."""
    resolved = _resolve_continuous_config()
    if resolved is not None:
        with span("hook", "subagent-stop"):
            SessionHooks(resolved[0]).subagent_stop()


@hook_app.command("session-end")
def session_end_cmd() -> None:
    """SessionEnd hook: farewell speech."""
    resolved = _resolve_continuous_config()
    if resolved is None:
        return
    config, config_dir, cwd = resolved
    with span("hook", "session-end"):
        SessionHooks(config).session_end(ConfigStore.nudge_write_dir(config_dir, cwd))


@hook_app.command("_chime", hidden=True)
def chime_cmd(signal: str) -> None:
    """Play a chime in a detached process."""
    with span("hook", "_chime"):
        _chime_via_voxd(signal)
