"""The UserPromptSubmit auto-vibe reminder: advance the cadence, persist, trace.

The hook layer is a thin adapter over :class:`NudgeHook`. The hook owns the
cadence read/write and the reminder envelope so the pure :class:`VibeNudge`
decision stays I/O-free, and it records the stable ``[vibe-trace]`` nudge event
to :class:`VibeTraceLog` -- the durable per-user file a human greps to prove the
auto-vibe link fired (the hook process's stderr is discarded by Claude Code).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Self, final

from punt_vox.core.config import ConfigStore
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.plugins.claude_code.vibe_nudge import NudgeDecision, VibeNudge

__all__ = ["NudgeHook"]

logger = logging.getLogger(__name__)


@final
class NudgeHook:
    """Advance the auto-vibe cadence for one prompt and emit the reminder + trace."""

    __slots__ = ("_config_dir", "_nudge")

    # ``None``: the checkout's config dir could not be prepared, so the counter is
    # never written (persist reports failure) but the hook still runs.
    _config_dir: Path | None
    _nudge: VibeNudge

    def __new__(cls, config_dir: Path | None, nudge: VibeNudge | None = None) -> Self:
        """Create a nudge hook."""
        self = super().__new__(cls)
        self._config_dir = config_dir
        self._nudge = nudge if nudge is not None else VibeNudge()
        return self

    def run(self, config: VoxConfig) -> dict[str, object] | None:
        """Return the reminder envelope, or ``None`` to stay silent.

        In ``auto`` the cadence advances and persists; the reminder fires (and the
        ``[vibe-trace]`` nudge event is recorded) every Nth prompt. The reminder is
        coupled to the reset -- a failed persist stays silent so it never re-fires
        on every later prompt. ``None`` is the documented "no nudge" contract
        (PY-TS-14), not a failure to produce a value.

        The mood only colours synthesized speech, so with notifications or
        speech off the reminder has no audible effect: stay silent and leave the
        counter (and the config file that holds it) untouched.
        """
        if not self._audible(config):
            return None
        decision = self._nudge.advance(
            mode=config.vibe_mode, turns=config.vibe_nudge_turns
        )
        if config.vibe_mode == "auto" and not self.persist(decision.next_turns):
            return None
        return NudgeHook._fire(config, decision)

    @staticmethod
    def _audible(config: VoxConfig) -> bool:
        """Report whether speech can play, so a mood tag can be heard."""
        return config.notify != "n" and config.speak != "n"

    @staticmethod
    def _fire(config: VoxConfig, decision: NudgeDecision) -> dict[str, object] | None:
        """Record the nudge event and wrap its reminder; ``None`` when none is due."""
        if decision.reminder is None:
            return None
        VibeTraceLog.default().record(
            f"nudge fired counter={config.vibe_nudge_turns + 1}->"
            f"{decision.next_turns} mode={config.vibe_mode}"
        )
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": decision.reminder,
            }
        }

    def persist(self, next_turns: int) -> bool:
        """Persist the cadence counter; return ``False`` (and warn) on write failure."""
        if self._config_dir is None:
            return False
        try:
            ConfigStore(self._config_dir).write_field(
                "vibe_nudge_turns", str(next_turns)
            )
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning(
                "vibe-nudge: cannot persist cadence in %s: %s", self._config_dir, exc
            )
            return False
        return True
