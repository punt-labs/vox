"""``SelectionPick`` -- one ``select_voice`` exchange for a panel control.

A provider, model or voice control sends the daemon one partial request and
shows what the daemon answers: the whole triple and a result code. The panel
holds no cascade rule and checks nothing against a roster. The voices listing it
reads is display data for the dropdowns only: it never chooses, validates or
repairs a selection, because every choice comes from ``select_voice``'s reply.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRejectionError,
)
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import SelectionResult
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.panel.panel_notice import PanelNotice

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.voice_selection import VoiceSelection, VoiceTriple
    from punt_vox.panel.ports import PanelDaemonClient
    from punt_vox.panel.state import PanelState

logger = logging.getLogger(__name__)

__all__ = ["PickOutcome", "SelectionPick"]

# A daemon that is down or answers badly is not a verdict on the pick.
_COMMIT_FAULTS: tuple[type[Exception], ...] = (
    VoxdConnectionError,
    VoxdProtocolError,
    WebSocketException,
    OSError,
    ValueError,
)
# A refresh swallows only the transient: a protocol bug is not hidden by it.
_REFRESH_FAULTS: tuple[type[Exception], ...] = (VoxdConnectionError,)


@final
@dataclass(frozen=True, slots=True)
class PickOutcome:
    """What a pick does to the panel: the state and notice to show.

    ``corrects`` is true when the control the user just touched already moved on
    screen and must be put back to what the daemon holds. ``fault`` is the daemon
    failure behind the notice, when the notice is about the daemon being down or
    refusing the request rather than about the pick.
    """

    state: PanelState
    notice: PanelNotice
    corrects: bool
    fault: Exception | None = None  # None: the daemon answered.

    @classmethod
    def failed(cls, shown: PanelState, fault: Exception) -> Self:
        """Return the outcome of a daemon that was down or refused the request."""
        silent = cls(shown, PanelNotice.silent(), corrects=True, fault=fault)
        notice = silent.fault_notice(
            PanelNotice.voxd_unavailable(), PanelNotice.voxd_rejected
        )
        return replace(silent, notice=notice)

    @classmethod
    def from_roster(
        cls, state: PanelState, notice: PanelNotice, fault: Exception | None
    ) -> Self:
        """Keep a selection refusal visible if listing the saved voices also fails."""
        if fault is None:
            return cls(state, notice, corrects=notice.is_present)
        failed = cls.failed(state, fault)
        if not notice.is_present:
            return failed
        combined = PanelNotice.warning(f"{notice.message}\n{failed.notice.message}")
        return replace(failed, notice=combined)

    def fault_notice(
        self, unavailable: PanelNotice, rejected: Callable[[str], PanelNotice]
    ) -> PanelNotice:
        """Name the notice for this outcome's fault: *rejected* or *unavailable*."""
        if isinstance(self.fault, VoxdRejectionError):
            return rejected(str(self.fault))
        return unavailable


@final
class SelectionPick:
    """Send the daemon a control's partial request for one repo; show its reply."""

    _client: PanelDaemonClient
    _repo: str | None  # None: outside any repo, so the machine default.
    _faults: tuple[type[Exception], ...]
    __slots__ = ("_client", "_faults", "_repo")

    def __new__(
        cls,
        client: PanelDaemonClient,
        repo: str | None,
        faults: tuple[type[Exception], ...] = _COMMIT_FAULTS,
    ) -> Self:
        """Pick over *client*, acting for the repo rooted at *repo*.

        *faults* are the daemon failures shown as a notice; any other propagates.
        """
        self = super().__new__(cls)
        self._client = client
        self._repo = repo
        self._faults = (VoxdRejectionError, *faults)
        return self

    @classmethod
    def for_refresh(cls, client: PanelDaemonClient, repo: str | None) -> Self:
        """Pick for a background refresh, which hides only an unreachable daemon."""
        return cls(client, repo, _REFRESH_FAULTS)

    def provider(self, name: str, shown: PanelState) -> PickOutcome:
        """Ask for provider *name*; the daemon chooses its model and voice."""
        return self._exchange(SelectionRequest(provider=name, repo=self._repo), shown)

    def model(self, name: str, shown: PanelState) -> PickOutcome:
        """Ask for model *name*; the daemon chooses its voice."""
        return self._exchange(SelectionRequest(model=name, repo=self._repo), shown)

    def voice(self, name: str, shown: PanelState) -> PickOutcome:
        """Ask for voice *name*, keeping the provider and model."""
        return self._exchange(SelectionRequest(voice=name, repo=self._repo), shown)

    def read(self, shown: PanelState) -> PickOutcome:
        """Ask for nothing; show the choice the daemon holds for this repo."""
        return self._exchange(SelectionRequest(repo=self._repo), shown)

    def _exchange(self, request: SelectionRequest, shown: PanelState) -> PickOutcome:
        try:
            reply = self._client.select_voice(request)
        except self._faults as exc:
            logger.warning("vox-panel: select_voice failed: %s", exc, exc_info=exc)
            return PickOutcome.failed(shown, exc)
        return self._shown(reply, shown, requested_provider=request.provider)

    def _shown(
        self,
        reply: VoiceSelection,
        shown: PanelState,
        *,
        requested_provider: str | None,
    ) -> PickOutcome:
        notice = self._notice(reply)
        choice = reply.triple
        if choice is None:
            return PickOutcome(shown.without_choice(), notice, corrects=True)
        # A refused switch reports the requested provider's credentials.
        # The returned triple belongs to the saved provider, which may work.
        if self._offline(reply.result, requested_provider, choice.provider):
            state = shown.with_provider(
                choice.provider,
                roster=(),
                model=choice.model or None,
                voice=choice.voice,
            )
            notice = PanelNotice.warning(
                f"{notice.message} Saved speaker: {choice.voice}."
            )
            return PickOutcome(state, notice, corrects=True)
        state, fault = self._with_roster(shown, choice)
        return PickOutcome.from_roster(state, notice, fault)

    @staticmethod
    def _offline(result: SelectionResult, requested: str | None, saved: str) -> bool:
        return result is SelectionResult.no_credentials and (
            requested is None or requested.lower() == saved.lower()
        )

    @staticmethod
    def _notice(reply: VoiceSelection) -> PanelNotice:
        if reply.result is SelectionResult.ok:
            return PanelNotice.silent()
        message = reply.message or f"the daemon answered {reply.result.value}"
        return PanelNotice.warning(f"⚠ {message}")

    def _with_roster(
        self, shown: PanelState, triple: VoiceTriple
    ) -> tuple[PanelState, Exception | None]:
        """Return the triple as a state, with the voice list its provider draws.

        A roster that cannot be read leaves the list empty and returns the
        fault; the triple stays, because the daemon already holds it.
        """
        model = triple.model or None
        fault: Exception | None = None
        roster = shown.roster
        if not shown.draws_roster_for(triple):
            try:
                target = VoiceTarget(triple.provider, model)
                roster = tuple(self._client.voices(target))
            except self._faults as exc:
                logger.warning("vox-panel: roster fetch failed: %s", exc, exc_info=exc)
                roster, fault = (), exc
        return shown.with_provider(
            triple.provider, roster=roster, model=model, voice=triple.voice
        ), fault
