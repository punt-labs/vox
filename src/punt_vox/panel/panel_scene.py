"""``PanelScene`` -- the pure projection of vox's current settings onto a scene.

Four regions top to bottom: a one-line status slot, the Notifications radio,
the Mic Mode radio, and the Voice combo + preview button, separated by rules --
the layout locked in ``docs/vox-control-panel-ui.md``. The status slot renders
empty unless :class:`~punt_vox.panel.panel_notice.PanelNotice` carries a
warning, so the scene's shape never changes between the silent and the
warning case.

The frame uses a fixed ``size`` rather than ``frame.flags.auto_resize``: this
panel's section labels render as ImGui's ``separator_text`` widget, which by
design always spans the full available width -- the same as a plain
separator. That intentional full-width element feeds back into
``auto_resize``'s size computation, so the frame can never converge narrower
than the display's default fill no matter how compact the actual controls
are. A frame sized to the real content is the only fix for a static panel
like this one; ``auto_resize`` remains the right tool for content whose size
genuinely varies. ``frame_size`` only takes effect on a frame's first
creation -- a later push with a different size is silently ignored -- so this
size must be correct from the panel's very first render.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, final

from punt_lux.wire.model import SeparatorElement, TextElement
from punt_lux.wire.operations import FrameSpec, RenderRequest

from punt_vox.core.models import MODEL_TABLE
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.panel.model_control import ModelControl
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.provider_control import ProviderControl
from punt_vox.panel.radio_control import MIC_MODE_SPEC, NOTIFY_SPEC
from punt_vox.panel.topics import PanelTopic
from punt_vox.panel.voice_control import VoiceControl

if TYPE_CHECKING:
    from punt_vox.panel.state import PanelState

__all__ = ["PanelScene"]

_SCENE_ID = "vox.panel"
_TITLE = "Vox"
_STATUS_ID = "vox.panel.status"
_ENGINE_LABEL_ID = "vox.panel.voice_engine"
_ENGINE_LABEL = "Voice engine"
# The widest row (the Voice combo plus its inline preview button) measured
# ~330-350px wide against the locked mockup. Height grew with the Voice engine
# trio (provider combo, model combo, section label) from ~240 to ~340; the
# range test tracks the new bounds.
_FRAME_SIZE = (340, 340)


@final
@dataclass(frozen=True, slots=True)
class PanelScene:
    """Project the panel's current settings and notice onto the ``vox.panel`` scene."""

    FRAME_ID: ClassVar[str] = _SCENE_ID

    state: PanelState
    notice: PanelNotice = field(default_factory=PanelNotice.silent)

    def roster_combo_id(self, topic: PanelTopic) -> str:
        """Bind a roster-indexed combo to the options that give indices meaning."""
        state = self.state
        roster = json.dumps((state.provider, state.model, state.roster))
        revision = hashlib.sha256(roster.encode()).hexdigest()[:16]
        return f"{self.FRAME_ID}.{topic.field_name}.{revision}"

    def render_request(self) -> RenderRequest:
        """Return the whole panel scene: status, radios, Voice engine trio."""
        state = self.state
        elements = [
            TextElement(id=_STATUS_ID, content=self.notice.message).to_dict(),
            NOTIFY_SPEC.control_for(state.notify).to_dict(),
            SeparatorElement(id="vox.panel.sep1").to_dict(),
            MIC_MODE_SPEC.control_for(state.speak).to_dict(),
            SeparatorElement(id="vox.panel.sep2").to_dict(),
            TextElement(id=_ENGINE_LABEL_ID, content=_ENGINE_LABEL).to_dict(),
            ProviderControl(providers=PROVIDER_NAMES, current=state.provider).to_dict(),
            ModelControl(
                models=MODEL_TABLE.available(state.provider), current=state.model
            ).to_dict(element_id=self.roster_combo_id(PanelTopic.MODEL)),
            VoiceControl(roster=state.roster, current=state.voice).to_dict(
                element_id=self.roster_combo_id(PanelTopic.VOICE)
            ),
        ]
        return RenderRequest(
            scene_id=_SCENE_ID,
            elements=elements,
            title=_TITLE,
            # The owner ends the frame, so the user's close reaches the panel and
            # the window stays closed until the Vox entry reopens it.
            frame=FrameSpec(size=_FRAME_SIZE, lifetime="owned", end_action="owner"),
        )
