"""``SelectionPick`` -- one ``select_voice`` exchange for a panel control.

A provider, model or voice control sends the daemon one partial request and
shows what the daemon answers: the whole triple and a result code. The panel
holds no cascade rule and checks nothing against a roster. The roster it fetches
afterwards is only what the voice list draws, never a check on the pick.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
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
    from punt_vox.core.types.voice_selection import VoiceSelection, VoiceTriple
    from punt_vox.panel.ports import PanelDaemonClient
    from punt_vox.panel.state import PanelState

logger = logging.getLogger(__name__)

__all__ = ["PickOutcome", "SelectionPick"]

# A daemon that is down or answers badly is not a verdict on the pick.
_DAEMON_FAULTS = (
    VoxdConnectionError,
    VoxdProtocolError,
    WebSocketException,
    OSError,
    ValueError,
)


@final
@dataclass(frozen=True, slots=True)
class PickOutcome:
    """What a pick does to the panel: the state and notice to show.

    ``corrects`` is true when the control the user just touched already moved on
    screen and must be put back to what the daemon holds.
    """

    state: PanelState
    notice: PanelNotice
    corrects: bool


@final
class SelectionPick:
    """Send the daemon a control's partial request for one repo; show its reply."""

    _client: PanelDaemonClient
    _repo: str | None  # None: outside any repo, so the machine default.
    __slots__ = ("_client", "_repo")

    def __new__(cls, client: PanelDaemonClient, repo: str | None) -> Self:
        """Pick over *client*, acting for the repo rooted at *repo*."""
        self = super().__new__(cls)
        self._client = client
        self._repo = repo
        return self

    def provider(self, name: str, shown: PanelState) -> PickOutcome:
        """Ask for provider *name*; the daemon chooses its model and voice."""
        return self._exchange(SelectionRequest(provider=name, repo=self._repo), shown)

    def model(self, name: str, shown: PanelState) -> PickOutcome:
        """Ask for model *name*; the daemon chooses its voice."""
        return self._exchange(SelectionRequest(model=name, repo=self._repo), shown)

    def voice(self, name: str, shown: PanelState) -> PickOutcome:
        """Ask for voice *name*, keeping the provider and model."""
        return self._exchange(SelectionRequest(voice=name, repo=self._repo), shown)

    def _exchange(self, request: SelectionRequest, shown: PanelState) -> PickOutcome:
        try:
            reply = self._client.select_voice(request)
        except VoxdRejectionError as exc:
            return PickOutcome(
                shown, PanelNotice.voxd_rejected(str(exc)), corrects=True
            )
        except _DAEMON_FAULTS as exc:
            logger.warning("vox-panel: select_voice failed: %s", exc, exc_info=exc)
            return PickOutcome(shown, PanelNotice.voxd_unavailable(), corrects=True)
        return self._shown(reply, shown)

    def _shown(self, reply: VoiceSelection, shown: PanelState) -> PickOutcome:
        corrects = reply.result is not SelectionResult.ok
        notice = (
            PanelNotice.silent()
            if not corrects
            else PanelNotice.warning(f"⚠ {reply.message or self._default_text(reply)}")
        )
        if reply.triple is None:
            return PickOutcome(shown.without_choice(), notice, corrects=True)
        state, fault = self._with_roster(shown, reply.triple)
        return PickOutcome(state, fault or notice, corrects or fault is not None)

    @staticmethod
    def _default_text(reply: VoiceSelection) -> str:
        return f"the daemon answered {reply.result.value}"

    def _with_roster(
        self, shown: PanelState, triple: VoiceTriple
    ) -> tuple[PanelState, PanelNotice | None]:
        """Return the triple as a state, with the voice list its provider draws.

        A roster that cannot be read leaves the list empty and says why; the
        triple stays, because the daemon already holds it.
        """
        model = triple.model or None
        roster = shown.roster
        if not self._roster_serves(shown, triple):
            try:
                roster = tuple(self._client.voices(VoiceTarget(triple.provider, model)))
            except VoxdRejectionError as exc:
                return self._rostered(shown, triple, ()), PanelNotice.voxd_rejected(
                    str(exc)
                )
            except _DAEMON_FAULTS as exc:
                logger.warning("vox-panel: roster fetch failed: %s", exc, exc_info=exc)
                return self._rostered(shown, triple, ()), PanelNotice.voxd_unavailable()
        return self._rostered(shown, triple, roster), None

    @staticmethod
    def _roster_serves(shown: PanelState, triple: VoiceTriple) -> bool:
        return (shown.provider, shown.model) == (
            triple.provider,
            triple.model or None,
        ) and triple.voice in shown.roster

    @staticmethod
    def _rostered(
        shown: PanelState, triple: VoiceTriple, roster: tuple[str, ...]
    ) -> PanelState:
        return shown.with_provider(
            triple.provider,
            roster=roster,
            model=triple.model or None,
            voice=triple.voice,
        )
